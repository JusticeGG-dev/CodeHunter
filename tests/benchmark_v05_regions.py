"""Measure regional verification, exact reuse, and Vision transfer formats on labeled clips."""
import argparse
from collections import Counter
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.adaptive_regions import RegionVerifier
from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.engines import EngineRegistry, PaddleOCR, TextEngine, VisionOCR, default_registry
from tests.benchmark_v05 import corpus, hits, scores, sha256, write_json
from tests.benchmark_v05_adaptive import check_originals, expected_pairs
from tests.fixtures import encode


FPS, FRAMES = 30, 144
PATTERN = r"\b[A-Z][0-9][A-Z]\b"
SOURCE_PAGES = {
    "estuary": "https://science.nasa.gov/svs/ultra-high-definition-video-from-the-international-space-station/",
    "coast": "https://science.nasa.gov/svs/operation-icebridge-western-greenland-sea-ice/",
}
CASES = (
    (7, 2, 34, 120, 80, 0, "COUPON"), (8, 1, 16, 1460, 675, 0.6, "COUPON"),
    (18, 3, 37, 1196, 82, 0, "BATCH"), (27, 1, 24, 787, 377, 1.1, "COUPON"),
    (37, 2, 28, 1491, 628, 0.5, "COUPON"), (47, 2, 23, 164, 712, 0.3, "BATCH"),
    (57, 3, 48, 1207, 805, 0, "COUPON"), (58, 1, 23, 182, 149, 1.6, "COUPON"),
    (73, 1, 19, 1101, 436, 0.7, "COUPON"), (82, 3, 29, 718, 663, 0.9, "BATCH"),
    (94, 1, 24, 1540, 911, 0.5, "COUPON"), (103, 1, 20, 310, 208, 0.6, "COUPON"),
    (115, 3, 34, 583, 305, 0, "BATCH"), (127, 2, 28, 1277, 827, 1.2, "COUPON"),
    (138, 1, 16, 89, 711, 0, "COUPON"),
)
CODES = {
    "estuary": ("Y8F", "M4P", "R2X", "W9Z", "C5V", "Q6K", "M4P", "P6S",
                "G3H", "U2B", "V7K", "D6S", "X4N", "J9V", "K8Q"),
    "coast": ("W4H", "F2Z", "C8K", "B4Q", "M5X", "Y8S", "F2Z", "Z5U",
              "H7M", "N4J", "Q8D", "P3K", "U9A", "S2R", "V6J"),
}


def generate(root, source, variant):
    root.mkdir(parents=True, exist_ok=True)
    clip = root / "difficult.mp4"
    if clip.exists() or (root / "truth.json").exists():
        raise FileExistsError("Choose a new holdout directory.")
    cases = []
    for index, (start, count, size, x, y, blur, kind) in enumerate(CASES):
        if variant == "coast":
            x, y = 1920 - 280 - x, 975 - y
        cases.append({"text": CODES[variant][index], "frame": start, "count": count, "font_px": size,
                      "blur": blur, "x": x, "y": y, "width": 280, "height": 66, "label": kind})
    cut = 100 if variant == "estuary" else 86

    def annotate(background):
        with decoded_video(background, lambda: None) as video:
            for index, frame in enumerate(video.frames):
                image = display_image(frame)
                for case in cases:
                    if case["frame"] <= index < case["frame"] + case["count"]:
                        is_bold = case["font_px"] >= 32
                        tile = Image.new("RGBA", (case["width"], case["height"]),
                                         (22, 38, 40, 159) if variant == "estuary" else (51, 36, 64, 149))
                        prefix = "COUPON" if case["label"] == "COUPON" else "BATCH"
                        draw = ImageDraw.Draw(tile)
                        draw.text((8, 5), f"{prefix} {case['text']}",
                                  font=ImageFont.load_default(size=case["font_px"]),
                                  fill=(253, 247, 239, 255) if is_bold else (214, 218, 223, 215))
                        if case["blur"]:
                            tile = tile.filter(ImageFilter.GaussianBlur(case["blur"]))
                        image.paste(tile, (case["x"], case["y"]), tile)
                yield image

    with TemporaryDirectory() as name:
        background = Path(name) / "background.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(cut), "-i", str(source),
                        "-vf", "fps=30,scale=1920:1080", "-frames:v", str(FRAMES), "-an",
                        "-c:v", "libx264", "-crf", "12", str(background)], check=True)
        encode(clip, 1920, 1080, FPS, annotate(background), 32)
    write_json(root / "truth.json", {"fps": FPS, "frames": FRAMES, "resolution": [1920, 1080],
               "input_sha256": sha256(clip), "background_sha256": sha256(source), "clip_offset_seconds": cut,
               "background_source": SOURCE_PAGES[variant], "cases": cases})


def native_image(bridge, image, packing):
    import Quartz

    width, height = image.size
    if packing == "rgb24" and image.mode == "RGB":
        channels, alpha, pixels = 3, Quartz.kCGImageAlphaNone, image.tobytes()
    elif packing == "rgbx" and image.mode == "RGB":
        channels, alpha, pixels = 4, bridge.alpha, image.tobytes("raw", "RGBX")
    else:
        channels, alpha, pixels = 4, bridge.alpha, image.convert("RGBA").tobytes()
    provider = bridge.provider(pixels)
    value = bridge.create_image(width, height, 8, channels * 8, width * channels, bridge.color_space,
                                alpha, provider, None, False, bridge.intent)
    if value is None:
        raise RuntimeError(f"CoreGraphics rejected {packing}.")
    return value


def results(bridge, image, request, packing):
    handler = bridge.handler_class.alloc().initWithCGImage_options_(native_image(bridge, image, packing), None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision: {error}")
    return request.results() or ()


class VisionPacking(VisionOCR):
    def __init__(self, level, packing, accepts):
        super().__init__(level, accepts)
        self.packing = packing

    def observations(self, image, request):
        with self.autorelease_pool():
            observations = []
            for item in results(self, image, request, self.packing):
                candidates = item.topCandidates_(1)
                if candidates:
                    best = candidates[0]
                    line = " ".join(str(best.string()).split())
                    if line:
                        observations.append((line, float(best.confidence()), item.boundingBox()))
            return observations


class LocateText:
    def __init__(self):
        import Vision

        self.bridge = VisionOCR("fast")
        self.request = Vision.VNDetectTextRectanglesRequest.alloc().init()
        self.request.setReportCharacterBoxes_(False)

    def __call__(self, image):
        width, height = image.size
        with self.bridge.autorelease_pool():
            boxes = [item.boundingBox() for item in results(self.bridge, image, self.request, "rgba")]
            return [(box.origin.x * width, (1 - box.origin.y - box.size.height) * height,
                     box.size.width * width, box.size.height * height) for box in boxes]


MODES = ("fast", "precise", "detail", "paddle", "rgb24", "rgbx", "whole", "tiled", "tracked", "cached")


def measure(root, output, mode, workers, pending, models):
    source, truth = corpus(root)
    registry = EngineRegistry()
    defaults = default_registry()
    instances = []

    def build(config, values):
        if mode in ("rgb24", "rgbx"):
            def accepts(line):
                return next(values(line), None) is not None
            engine = TextEngine(config, values, VisionPacking(config["level"], mode, accepts))
        elif mode == "paddle":
            if models is None:
                raise ValueError("Provide local Paddle weights with --paddle-model-root.")
            engine = TextEngine(config, values, PaddleOCR(local_models=models))
        elif mode in ("whole", "tiled", "tracked", "cached"):
            fast = defaults.build(["vision"], {**config, "level": "fast", "detail": False}, values)
            precise = defaults.build(["vision"], config, values)
            engine = RegionVerifier(fast, precise, LocateText(), tiled=mode != "whole",
                                    track=mode in ("tracked", "cached"), cache_bytes=16 * 1024**2 if mode == "cached" else 0)
        else:
            engine = defaults.build(["vision"], config, values)
        timing = Counter()
        instances.append((engine, timing))

        class Timed:
            def analyze(self, image):
                start = perf_counter()
                found = engine.analyze(image)
                timing["call_seconds"] += perf_counter() - start
                return found

        return Timed()

    registry.register("vision", build, max_workers=1 if mode in ("paddle", "whole", "tiled", "tracked", "cached") else 4)
    result = scan(source, output, {"mode": "all", "kind": "pattern", "pattern": PATTERN, "engines": "vision",
                                   "workers": workers, "level": "fast" if mode == "fast" else "accurate",
                                   "detail": mode == "detail"}, registry=registry, max_in_flight=pending)
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == truth["frames"]
    pts, png = check_originals(source, output, truth, result["detections"])
    points = hits(result)
    seconds = sum(timing["call_seconds"] for _, timing in instances)
    details = {"mode": mode, "workers": workers, "max_in_flight": pending, "input_sha256": truth["input_sha256"],
               "platform": platform.platform(), "analyzed": result["analyzed"], "originals": truth["frames"],
               "pts_sha256": pts, "png_sha256": png, "accuracy": scores(points, expected_pairs(truth)),
               "observed": sorted(points), "detections": result["detections"], "metrics": result["metrics"],
               "engine_call_seconds": seconds, "fps_per_engine_call_time": truth["frames"] / seconds}
    if isinstance(instances[0][0], RegionVerifier):
        engine = instances[0][0]
        details.update(routing=dict(engine.calls), component_seconds=dict(engine.seconds))
    write_json(output / "report.json", details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--source", type=Path)
    actions.add_argument("--mode", choices=MODES)
    parser.add_argument("--variant", choices=CODES, default="estuary")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 5))
    parser.add_argument("--pending", type=int)
    parser.add_argument("--paddle-model-root", type=Path)
    args = parser.parse_args()
    if args.source:
        generate(args.corpus, args.source, args.variant)
    elif args.output:
        measure(args.corpus, args.output, args.mode, args.workers, args.pending, args.paddle_model_root)
    else:
        parser.error("--mode requires --output")
