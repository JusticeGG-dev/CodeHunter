"""Measure experimental OCR routing on distinct annotated corpora."""
import argparse
from collections import Counter
import hashlib
import importlib
import json
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.adaptive import AdaptiveEngine
from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.engines import EngineRegistry, PaddleOCR, TextEngine, default_registry
from codehunter.results import Evidence
from codehunter.search import Candidate, RulesClassifier, SearchProfile
from tests.benchmark_v05 import corpus, hits, scores, sha256, write_json
from tests.fixtures import encode


PATTERN = r"\b[A-Z][0-9][A-Z]\b"
VISION = ("fast", "precise", "detail")
MODES = (*VISION, "paddle", *AdaptiveEngine.POLICIES)
FPS, FRAMES = 30, 144
NASA_ORIGINAL_SHA256 = "ff702bb4c184b93cf69ed8ec5ec4ff0d6b4bcb717be0c72675775d78e84d5965"


def real_holdout(directory, source):
    if sha256(source) != NASA_ORIGINAL_SHA256:
        raise ValueError("Provide the original NASA SVS 30623 1080p file.")
    directory.mkdir(parents=True, exist_ok=True)
    clip = directory / "difficult.mp4"
    if clip.exists() or (directory / "truth.json").exists():
        raise FileExistsError("Choose a new holdout directory.")
    cases = (
        ("P3D", 10, 1, 23, True, 0.4), ("J6B", 18, 3, 32, False, 0),
        ("L8V", 26, 2, 29, True, 1), ("R4S", 38, 1, 18, True, 0),
        ("M7K", 51, 2, 33, True, 1.1), ("Z8L", 57, 2, 36, False, 0),
        ("K4F", 68, 1, 26, True, 0.7), ("P3D", 73, 2, 35, False, 0),
        ("H6Q", 83, 3, 24, True, 1.2), ("X7E", 96, 1, 30, True, 1.7),
        ("S3V", 106, 3, 34, False, 0.2), ("A9X", 117, 1, 18, True, 0),
        ("V2H", 128, 2, 28, False, 0.4), ("B4M", 136, 2, 46, True, 0.2),
    )
    slots = {frame: (index, case) for index, case in enumerate(cases)
             for frame in range(case[1], case[1] + case[2])}
    positions = ((101, 144), (819, 317), (1440, 682), (225, 815), (1093, 82), (1188, 460))

    def images(background):
        with decoded_video(background, lambda: None) as video:
            for index, frame in enumerate(video.frames):
                image = display_image(frame)
                if slot := slots.get(index):
                    offset, (text, start, _, size, positive, blur) = slot
                    face = ImageFont.load_default(size=size)
                    label = f"{'Voucher' if positive else 'Batch'} {text}"
                    layer = Image.new("RGBA", (308, 72))
                    draw = ImageDraw.Draw(layer)
                    draw.rounded_rectangle((1, 1, 306, 70), radius=9, fill=(19, 28, 37, 150))
                    tint = (164, 174, 178, 205) if offset % 3 == 2 else (252, 244, 238, 250)
                    draw.text((10, 5), label, font=face, fill=tint, stroke_width=0)
                    if blur:
                        layer = layer.filter(ImageFilter.GaussianBlur(blur))
                    layer = layer.rotate((offset % 3 - 1) * 3, resample=Image.Resampling.BICUBIC)
                    x, y = positions[offset % len(positions)]
                    image.paste(layer, (x + (index - start) * 5, y), layer)
                yield image

    with TemporaryDirectory() as name:
        background = Path(name) / "background.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "62", "-i", str(source),
                        "-vf", "fps=30,scale=1920:1080", "-frames:v", str(FRAMES), "-an",
                        "-c:v", "libx264", "-crf", "12", str(background)], check=True)
        encode(clip, 1920, 1080, FPS, images(background), 30)
    write_json(directory / "truth.json", {
        "input_sha256": sha256(clip), "background_sha256": NASA_ORIGINAL_SHA256, "frames": FRAMES,
        "fps": FPS, "resolution": [1920, 1080], "clip_offset_seconds": 62,
        "background_source": "https://science.nasa.gov/svs/ultra-high-definition-video-from-the-international-space-station/",
        "background_credit": "NASA Scientific Visualization Studio, visualization 30623",
        "cases": [{"text": text, "frame": start, "count": length, "font_px": size, "blur": blur,
                   "label": "COUPON" if positive else "BATCH"} for text, start, length, size, positive, blur in cases],
    })


def expected_pairs(truth):
    return {(case["text"], frame) for case in truth["cases"] if case["label"] == "COUPON"
            for frame in range(case["frame"], case["frame"] + case["count"])}


def check_originals(source, output, truth, detections):
    frames = output / "frames"
    files = {int(path.stem): path for path in frames.glob("*.png")}
    pts_expected = {}
    for row in detections:
        for prefix in ("", "first_", "last_"):
            pts_expected[row[prefix + "frame"]] = (row[prefix + "pts"], row[prefix + "time_base"])
    digest = hashlib.sha256()
    checked = 0
    with decoded_video(source, lambda: None) as video:
        for index, frame in enumerate(video.frames):
            mark = (frame.pts, str(frame.time_base))
            digest.update(f"{index}:{mark[0]}/{mark[1]}\n".encode())
            if index in pts_expected:
                assert pts_expected[index] == mark
            if index in files:
                with Image.open(files[index]) as image:
                    assert image.tobytes() == display_image(frame).tobytes()
                checked += 1
    assert index + 1 == truth["frames"] and checked == len(files)
    return digest.hexdigest(), {path.name: sha256(path) for path in files.values()}


def review_ranking(detections, expected, truth):
    holdout = "background_source" in truth
    description, example = ("voucher code", "Q6T") if holdout else ("coupon code", "Q6T")
    classifier = RulesClassifier(SearchProfile(description, (example,), ("batch", "order")))
    ranked = []
    for row in detections:
        candidate = Candidate(row["text"], row["ocr_line"])
        relevance = classifier.score(candidate)
        for frame in range(row["first_frame"], row["last_frame"] + 1):
            ranked.append((frame, row["text"], relevance.score, row["confidence"]))
    limit = min(10, len(ranked))
    confidence = sorted(ranked, key=lambda row: (-row[3], row[0], row[1]))[:limit]
    context = sorted(ranked, key=lambda row: (-row[2], -row[3], row[0], row[1]))[:limit]
    return {"review_limit": limit,
            "false_positives_by_ocr_confidence": sum((text, frame) not in expected for frame, text, *_ in confidence),
            "false_positives_by_context": sum((text, frame) not in expected for frame, text, *_ in context),
            "observations_retained": len(ranked)}


def measure(directory, output, name, models):
    source, truth = corpus(directory)
    expected = expected_pairs(truth)
    registry = EngineRegistry()
    base = default_registry()
    calls = Counter()
    stage_seconds = Counter()
    staged_engine = None

    def build(config, candidates):
        nonlocal staged_engine

        def vision(mode):
            return base.build(["vision"], {**config, "level": "fast" if mode == "fast" else "accurate",
                                           "detail": mode == "detail"}, candidates)

        if name == "paddle":
            if models is None:
                raise ValueError("Provide local Paddle weights with --paddle-model-root.")
            engine = TextEngine(config, candidates, PaddleOCR(local_models=models))
        elif name in VISION:
            engine = vision(name)
        else:
            staged_engine = engine = AdaptiveEngine(vision("fast"), vision("precise"), name)

        class Timed:
            def analyze(self, image):
                began = perf_counter()
                result = engine.analyze(image)
                stage_seconds["ocr"] += perf_counter() - began
                calls["ocr"] += 1
                return result

        return Timed()

    def convert(frame):
        began = perf_counter()
        image = display_image(frame)
        stage_seconds["rgb"] += perf_counter() - began
        return image

    add = Evidence.add

    def record(evidence, *args):
        began = perf_counter()
        add(evidence, *args)
        stage_seconds["evidence"] += perf_counter() - began

    registry.register("measured", build, max_workers=1)
    config = {"mode": "all", "kind": "pattern", "pattern": PATTERN, "engines": "measured", "workers": 1}
    with (patch.object(importlib.import_module("codehunter.scan"), "display_image", new=convert),
          patch.object(Evidence, "add", new=record)):
        result = scan(source, output, config, registry=registry)
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == calls["ocr"] == truth["frames"]
    pts, png = check_originals(source, output, truth, result["detections"])
    final = {"mode": name, "input_sha256": truth["input_sha256"], "decoded": result["decoded"],
             "analyzed": result["analyzed"], "original_fps": truth["fps"],
             "pts_sha256": pts, "png_sha256": png, "metrics": result["metrics"], "stage_seconds": dict(stage_seconds),
             "accuracy": scores(hits(result), expected), "observed": sorted(hits(result)),
             "evidence_original_matches": len(png), "platform": platform.platform(),
             "review_ranking": review_ranking(result["detections"], expected, truth),
             "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()}
    if staged_engine is not None:
        final["routing"] = {"counts": dict(staged_engine.counts), "seconds": dict(staged_engine.seconds)}
    write_json(output / "report.json", final)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--nasa-background", type=Path)
    actions.add_argument("--mode", choices=MODES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--paddle-model-root", type=Path)
    args = parser.parse_args()
    if args.nasa_background:
        real_holdout(args.directory, args.nasa_background)
    elif args.output:
        measure(args.directory, args.output, args.mode, args.paddle_model_root)
    else:
        parser.error("--mode requires --output")
