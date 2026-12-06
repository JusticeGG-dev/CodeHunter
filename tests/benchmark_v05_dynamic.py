"""Generate and scan a 30-minute non-cached dynamic reference with annotated text."""
import argparse
from collections import defaultdict
import importlib
from itertools import cycle
import json
import math
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.engines import EngineRegistry, TextEngine, default_registry
from codehunter.results import Evidence
from tests.benchmark_v05 import corpus, hits, scores, sha256, write_json
from tests.benchmark_v05_adaptive import check_originals, expected_pairs
from tests.benchmark_v05_regions import VisionPacking
from tests.fixtures import encode
from tests.corpus_card_validation import validate, witness_card


SIZE = (1280, 720)
FPS = 30
FRAMES = FPS * 1800
PATTERN = r"\b[A-Z][0-9][A-Z]\b"
SOURCE_PAGES = (
    "https://science.nasa.gov/svs/ultra-high-definition-video-from-the-international-space-station/",
    "https://science.nasa.gov/svs/operation-icebridge-western-greenland-sea-ice/",
)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *map(str, args)], check=True)


def scheduled_text(frames):
    letters = "BCDEFGHJKMNPQRSTUVWXYZ"
    for index, frame in enumerate(range(47, frames - 30, FPS * 23)):
        yield {"text": f"{letters[index % len(letters)]}{index % 10}{letters[(index * 7 + 4) % len(letters)]}",
               "frame": frame, "count": (1, 2, 1, 4)[index % 4],
               "font_px": (34, 20, 27, 24, 15, 41)[index % 6], "blur": (0, 0.6, 1.15)[index % 3],
               "x": (38, 390, 822)[index % 3], "y": (102, 560, 245, 381)[index % 4],
               "label": "COUPON" if index % 5 else "BATCH"}


def render_card(case, size):
    line = f"{case['label']} {case['text']}"
    font = ImageFont.load_default(size=case["font_px"])
    left, top, right, bottom = font.getbbox(line)
    padding = 8
    width = max(256, right - left + padding * 2)
    height = max(65, bottom - top + padding * 2)
    if width > size[0] or height > size[1]:
        raise ValueError("The complete annotation does not fit the fixture.")
    x, y = min(case["x"], size[0] - width), min(case["y"], size[1] - height)
    card = Image.new("RGBA", (width, height), "#16202dde")
    shade = "#d1dce4" if case["font_px"] <= 24 else "#f5faff"
    ImageDraw.Draw(card).text((padding - left, padding - top), line, fill=shade, font=font)
    if case["blur"]:
        card = card.filter(ImageFilter.GaussianBlur(case["blur"]))
    case.update(x=x, y=y, width=width, height=height)
    return card


def fixture_frames(clips, cases, total, witnesses=None):
    by_frame = {}
    for case in cases:
        card = render_card(case, SIZE)
        for frame in range(case["frame"], case["frame"] + case["count"]):
            by_frame[frame] = (card, case)
    index = 0
    for clip in cycle(clips):
        begin = index
        with decoded_video(clip, lambda: None) as video:
            for frame in video.frames:
                # The original index is the sole clock for both the crop and annotations.
                x = round(8 + 6 * math.sin(index / 131))
                y = round(8 + 6 * math.cos(index / 197))
                image = display_image(frame).crop((x, y, x + SIZE[0], y + SIZE[1]))
                if index in by_frame:
                    card, case = by_frame[index]
                    left, top = case["x"], case["y"]
                    box = (left, top, left + card.width, top + card.height)
                    before = image.crop(box) if witnesses is not None else None
                    image.paste(card, (left, top), card)
                    if before is not None:
                        line = f"{case['label']} {case['text']}"
                        font = ImageFont.load_default(size=case["font_px"])
                        padding_left, padding_top, _, _ = font.getbbox(line)
                        witnesses.append({"text": case["text"], "frame": index, "glyphs": witness_card(
                            before, image.crop(box), case, font, line, padding_left, padding_top)})
                yield image
                index += 1
                if index == total:
                    return
        if index - begin != 60 * FPS:
            raise ValueError("A background clip differs from the fixed 60-second frame count.")


def generate(directory, sources, seconds):
    if seconds < 1:
        raise ValueError("The fixture must cover at least one second.")
    target = directory / "difficult.mp4"
    partial = directory / "difficult.part.mp4"
    if target.exists() or partial.exists() or (directory / "truth.json").exists():
        raise FileExistsError("Choose an empty benchmark directory.")
    directory.mkdir(parents=True, exist_ok=True)
    total = seconds * FPS
    cases = list(scheduled_text(total))
    witnesses = []
    with TemporaryDirectory() as name:
        work = Path(name)
        clips = []
        for index, (source, offset) in enumerate(zip(sources, (24, 19), strict=True)):
            clip = work / f"source{index}.mp4"
            ffmpeg("-ss", offset, "-i", source, "-an", "-vf",
                   "fps=30,scale=1296:736:flags=bicubic", "-frames:v", 60 * FPS, "-c:v", "libx264",
                   "-preset", "ultrafast", "-crf", 22, "-threads", 2, "-pix_fmt", "yuv420p", clip)
            clips.append(clip)
        encode(partial, *SIZE, FPS, fixture_frames(clips, cases, total, witnesses), 29, workers=2)
        partial.rename(target)
    digest = sha256(target)
    write_json(directory / "truth.json", {"fps": FPS, "frames": total, "resolution": SIZE, "cases": cases,
               "input_sha256": digest, "source_sha256": [sha256(p) for p in sources],
               "sources": SOURCE_PAGES, "source_offsets_seconds": [24, 19],
               "source_loop_seconds": 120, "crop_changes_continuously": True, "crf": 29,
               "annotation_rendering": "original_frame_index_v2"})
    write_json(directory / "cards.json", {"input_sha256": digest, "cards": witnesses})
    validate(directory)


def measure(directory, output, workers, pending_frames=None, packing="rgba"):
    source, truth = corpus(directory)
    source_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    stages = defaultdict(float)
    original_add = Evidence.add

    def convert(frame):
        began = perf_counter()
        image = display_image(frame)
        stages["rgb_seconds"] += perf_counter() - began
        return image

    def record(evidence, *args):
        began = perf_counter()
        original_add(evidence, *args)
        stages["evidence_seconds"] += perf_counter() - began

    ocr_registry = default_registry()
    registry = EngineRegistry()
    components = []
    windows = []
    start = perf_counter()
    last_time = start
    last_frame = 0

    def build(config, values):
        if packing == "rgba":
            engine = ocr_registry.build(["vision"], config, values)
        else:
            def accepts(line):
                return next(values(line), None) is not None
            engine = TextEngine(config, values, VisionPacking(config["level"], packing, accepts))
        timing = defaultdict(float)
        components.append(timing)

        class TimedEngine:
            def analyze(self, image):
                began = perf_counter()
                found = engine.analyze(image)
                timing["call_seconds"] += perf_counter() - began
                timing["calls"] += 1
                return found

        return TimedEngine()

    def progress(_decoded, analyzed, _position, _duration, _found):
        nonlocal last_time, last_frame
        if analyzed and (analyzed % 1800 == 0 or analyzed == truth["frames"]):
            current = perf_counter()
            span = current - last_time
            window = {"end_frame": analyzed, "seconds": span, "fps": (analyzed - last_frame) / span}
            windows.append(window)
            last_time, last_frame = current, analyzed
            print(json.dumps(window), flush=True)

    registry.register("dynamicvision", build)
    config = {"mode": "all", "kind": "pattern", "pattern": PATTERN, "level": "accurate",
              "engines": "dynamicvision", "workers": workers}
    with (patch.object(importlib.import_module("codehunter.scan"), "display_image", new=convert),
          patch.object(Evidence, "add", new=record)):
        result = scan(source, output, config, progress, registry=registry, max_in_flight=pending_frames)
    originals = truth["frames"]
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == originals
    assert result["reused_frames"] == result["skipped_frames"] == result["missing_pts"] == 0
    points = hits(result)
    pts, png = check_originals(source, output, truth, result["detections"])
    call_seconds = sum(item["call_seconds"] for item in components)
    write_json(output / "report.json", {
        "commit": source_commit,
        "scope": "dynamic_exhaustive_ocr", "platform": platform.platform(),
        "vision_packing": packing,
        "input_sha256": truth["input_sha256"], "fps_source": truth["fps"], "source_seconds": originals / truth["fps"],
        "workers": workers, "requested_pending_frames": pending_frames,
        "decoded": result["decoded"], "analyzed": result["analyzed"],
        "ocr_frames": result["ocr_frames"], "reused_frames": result["reused_frames"], "windows": windows,
        "metrics": result["metrics"], "stages": dict(stages), "ocr_sum_call_seconds": call_seconds, "ocr_fps_per_call_time": originals / call_seconds,
        "accuracy": scores(points, expected_pairs(truth)), "pts_sha256": pts, "png_sha256": png,
        "observed": sorted(points), "detections": result["detections"],
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--background", type=Path, nargs=2)
    actions.add_argument("--output", type=Path)
    actions.add_argument("--verify-cards", action="store_true")
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--pending-frames", type=int)
    parser.add_argument("--packing", choices=("rgba", "rgb24", "rgbx"), default="rgba")
    args = parser.parse_args()
    if args.background:
        generate(args.directory, args.background, args.seconds)
    elif args.verify_cards:
        validate(args.directory)
    else:
        measure(args.directory, args.output, args.workers, args.pending_frames, args.packing)
