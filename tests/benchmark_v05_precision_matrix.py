"""Measure complementary OCR and contextual review on identical independent inputs."""
import argparse
from collections import defaultdict
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.engines import EngineRegistry, PaddleOCR, TextEngine, VisionOCR
from codehunter.search import Candidate, RulesClassifier, SearchProfile
from tests.benchmark_v05 import corpus, hits, scores, sha256, write_json
from tests.benchmark_v05_adaptive import check_originals, expected_pairs
from tests.benchmark_v05_dynamic import PATTERN
from tests.benchmark_v05_precision_errors import PROFILE, RANK_BASE, context_score
from tests.fixtures import encode


APOLLO = "https://svs.gsfc.nasa.gov/10451"
APOLLO_SOURCE_SHA256 = "5cff508fe26252765844f88385edaf8bd52a83d21887586b04c838e4537d7fe6"
FPS = 30
TOTAL = 150
SIZE = 1280, 720
# frame, duration, code, literal context, font, blur, position, opacity
CASES = (
    (5, 1, "T3Q", "Voucher", 17, 0.65, (101, 114), 211),
    (12, 3, "J6R", "MODEL", 38, 0, (846, 350), 255),
    (19, 1, "U5H", "OFFER", 31, 1.0, (480, 436), 220),
    (26, 2, "S1K", "Lot", 23, 0.35, (980, 161), 210),
    (33, 1, "Z6D", "Promo", 20, 0.75, (445, 295), 206),
    (46, 4, "W7N", "COUPON", 34, 0.9, (794, 500), 232),
    (46, 1, "D4U", "Offer", 18, 0.5, (81, 505), 220),
    (55, 2, "C8Y", "SERIAL", 31, 0.6, (402, 191), 229),
    (64, 1, "G9M", "voucher", 25, 1.3, (736, 299), 216),
    (73, 4, "K5F", "Promo", 40, 0.7, (892, 550), 255),
    (88, 2, "L7P", "BATCH", 33, 0.25, (151, 92), 245),
    (97, 1, "Y2N", "COUPON", 17, 0, (960, 247), 231),
    (110, 4, "Q4S", "OFFER", 34, 0, (670, 457), 245),
    (110, 1, "R9C", "Lot", 18, 0.1, (302, 545), 207),
    (119, 1, "P1Z", "Promo", 22, 1, (67, 470), 234),
    (129, 2, "B6T", "Voucher", 29, 0.65, (976, 495), 231),
    (139, 1, "F8L", "COUPON", 16, 0.25, (439, 91), 226),
)
MODE_NAMES = ("precise", "fast", "contrast", "detail", "paddle")
PLAIN = RulesClassifier(SearchProfile(PROFILE.description, PROFILE.examples, ()))


def generate(output, source):
    if sha256(source) != APOLLO_SOURCE_SHA256:
        raise ValueError("Provide the original 960x540 NASA SVS #10451 source.")
    output.mkdir(parents=True, exist_ok=True)
    clip = output / "difficult.mp4"
    if clip.exists() or (output / "truth.json").exists():
        raise FileExistsError("Choose an empty holdout directory.")
    cases = [{"frame": frame, "count": length, "text": code, "prefix": prefix,
              "label": "COUPON" if prefix.casefold() in {"coupon", "offer", "promo", "voucher"} else "NEGATIVE",
              "font_px": size, "blur": blur, "x": x, "y": y, "width": 244, "height": 60, "opacity": opacity}
             for frame, length, code, prefix, size, blur, (x, y), opacity in CASES]

    def annotated_frames(background):
        number = -1
        with decoded_video(background, lambda: None) as video:
            for number, frame in enumerate(video.frames):
                image = display_image(frame)
                for case in cases:
                    if case["frame"] <= number < case["frame"] + case["count"]:
                        tile = Image.new("RGBA", (case["width"], case["height"]), (33, 26, 42, 205))
                        draw = ImageDraw.Draw(tile)
                        draw.text((8, 6), case["prefix"] + " " + case["text"],
                                  font=ImageFont.load_default(size=case["font_px"]),
                                  fill=(223, 229, 244, case["opacity"]))
                        if case["blur"]:
                            tile = tile.filter(ImageFilter.GaussianBlur(case["blur"]))
                        image.paste(tile, (case["x"], case["y"]), tile)
                yield image
        if number + 1 != TOTAL:
            raise ValueError("The Apollo source does not cover the fixed independent window.")

    with TemporaryDirectory() as name:
        background = Path(name) / "background.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", "22", "-i", str(source),
                        "-vf", "fps=30,scale=1280:720", "-frames:v", str(TOTAL), "-an",
                        "-c:v", "libx264", "-threads", "2", "-crf", "12", str(background)], check=True)
        encode(clip, *SIZE, FPS, annotated_frames(background), 30)
    write_json(output / "truth.json", {"fps": FPS, "frames": TOTAL, "resolution": SIZE, "frame_offset_seconds": 22,
               "input_sha256": sha256(clip), "background_sha256": APOLLO_SOURCE_SHA256, "background_source": APOLLO,
               "background_caption_text_unscored": True, "cases": cases})


def measure(directory, output, mode, local_models):
    source, truth = corpus(directory)
    expected = expected_pairs(truth)
    registry = EngineRegistry()
    measured = defaultdict(float)

    def build(config, candidates):
        if mode == "paddle":
            if local_models is None:
                raise ValueError("Provide local Paddle weights.")
            recognizer = PaddleOCR(local_models=local_models)
        else:
            def accepts(line):
                return next(candidates(line), None) is not None
            recognizer = VisionOCR(config["level"], accepts, detail=mode == "detail")
        engine = TextEngine(config, candidates, recognizer)

        class Measured:
            def analyze(self, image):
                start = perf_counter()
                if mode == "contrast":
                    gray = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1)
                    image = gray.filter(ImageFilter.UnsharpMask(radius=1.5, percent=120, threshold=3)).convert("RGB")
                measured["prepare_seconds"] += perf_counter() - start
                start = perf_counter()
                observations = engine.analyze(image)
                measured["ocr_seconds"] += perf_counter() - start
                return observations

        return Measured()

    registry.register("precisionlab", build, max_workers=1)
    result = scan(source, output, {"mode": "all", "kind": "pattern", "pattern": PATTERN,
                                   "level": "fast" if mode == "fast" else "accurate",
                                   "engines": "precisionlab", "workers": 1}, registry=registry)
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == truth["frames"]
    pts, png = check_originals(source, output, truth, result["detections"])
    points = hits(result)
    write_json(output / "report.json", {
        "mode": mode, "input_sha256": truth["input_sha256"], "metrics": result["metrics"], "stages": dict(measured),
        "accuracy": scores(points, expected), "observed": sorted(points),
        "detections": result["detections"], "pts_sha256": pts, "png_sha256": png,
    })


def appearances(reports):
    by_point = defaultdict(list)
    for mode, report in reports.items():
        for hit in report["detections"]:
            for index in range(hit["first_frame"], hit["last_frame"] + 1):
                by_point[hit["text"], index].append((mode, hit["ocr_line"]))
    return by_point


def ranking(reports, expected):
    by_point = appearances(reports)
    variants = defaultdict(list)
    for point, observations in by_point.items():
        code, frame = point
        # Vision transformations use one recognizer family.
        families = [("paddle" if mode == "paddle" else "vision", line) for mode, line in observations]
        variants["plain"].append((max(PLAIN.score(Candidate(code, line)).score for _, line in observations), frame, code))
        variants["explicit_negative_context"].append(
            (max(RANK_BASE.score(Candidate(code, line)).score for _, line in observations), frame, code))
        variants["context_and_engine_agreement"].append((context_score(code, families), frame, code))
    result = {}
    for variant, ordered in variants.items():
        ordered.sort(key=lambda hit: (-hit[0], hit[1], hit[2]))
        top = [(code, frame) for _, frame, code in ordered[:10]]
        correct = 0
        average_precision = 0.0
        for rank, (_, frame, code) in enumerate(ordered, start=1):
            if (code, frame) in expected:
                correct += 1
                average_precision += correct / rank
        result[variant] = {"top_10_true": sum(item in expected for item in top),
                           "top_10_total": len(top), "top_10": top,
                           "average_precision": average_precision / len(expected) if expected else None,
                           "retained_observations": len(ordered),
                           "ordered": [{"text": code, "frame": frame, "score": score}
                                       for score, frame, code in ordered]}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--generate-from", type=Path)
    actions.add_argument("--mode", choices=MODE_NAMES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--paddle-model-root", type=Path)
    args = parser.parse_args()
    if args.generate_from is not None:
        generate(args.corpus, args.generate_from)
    elif args.output is not None:
        measure(args.corpus, args.output, args.mode, args.paddle_model_root)
    else:
        parser.error("--mode requires --output")
