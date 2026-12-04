"""Measure full-frame local OCR on an annotated clip with short, blurred and moving text."""
import argparse
import hashlib
import json
import platform
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.core import scan
from codehunter.decoding import decoded_video, display_image
from codehunter.engines import default_registry
from tests.fixtures import encode


FRAMES = 48
FPS = 30
SIZE = 640, 360
TARGETS = (
    ("Q7M", 3, 1, 0, False),
    ("P4K", 8, 2, 0, True),
    ("V8Z", 13, 1, 1.1, True),
    ("T2H", 17, 3, 1.6, True),
    ("M6Y", 26, 1, 0.6, False),
    ("J9W", 32, 4, 0, False),
    ("G5R", 42, 2, 2.3, True),
)
NEGATIVES = (("N6L", 5, 2), ("C8X", 22, 3), ("B6Q", 37, 2))
PATTERN = r"\b[A-Z][0-9][A-Z]\b"


def make_clip(path):
    font = ImageFont.load_default(size=34)
    small = ImageFont.load_default(size=19)
    slots = {frame: (text, blur, moving, True) for text, start, count, blur, moving in TARGETS
             for frame in range(start, start + count)}
    slots.update({frame: (text, 0, False, False) for text, start, count in NEGATIVES
                  for frame in range(start, start + count)})

    def images():
        for frame in range(FRAMES):
            image = Image.new("RGB", SIZE, "#172338")
            draw = ImageDraw.Draw(image)
            draw.text((24, 20), "Prueba de legibilidad", font=small, fill="white")
            if frame < 29:
                x = 25 + frame * 19 % 550
                draw.rectangle((x, 286, x + 40, 327), fill="#53739d")
            if frame in slots:
                text, blur, moving, target = slots[frame]
                tile = Image.new("RGB", (248, 64), "#172338")
                label = f"{'CUPON' if target else 'LOTE'} {text}"
                ImageDraw.Draw(tile).text((7, 7), label, font=font, fill="#ffffff" if blur < 1 else "#adbbc9")
                if blur:
                    tile = tile.filter(ImageFilter.GaussianBlur(blur))
                x = 24 + frame * 37 % 340 if moving else 56
                y = 100 + frame * 11 % 95 if moving else 115
                image.paste(tile, (x, y))
            yield image

    encode(path, *SIZE, FPS, images(), 18)


def decode_only(path, frames=FRAMES, width=SIZE[0]):
    began = perf_counter()
    with decoded_video(path, lambda: None) as video:
        originals = [(frame.pts, str(frame.time_base)) for frame in video.frames]
    decode_seconds = perf_counter() - began
    began = perf_counter()
    with decoded_video(path, lambda: None) as video:
        converted = sum(display_image(frame).width == width for frame in video.frames)
    convert_seconds = perf_counter() - began
    assert len(originals) == converted == frames
    return {"pts": originals, "decode_fps": frames / decode_seconds,
            "decode_plus_rgb_fps": frames / convert_seconds}


def evaluate(path, output, config, frames=FRAMES, targets=TARGETS):
    durations = []
    registry = default_registry()
    build = registry.build

    def timed_engine(*args):
        engine = build(*args)
        recognize = engine.ocr.recognize

        def timed_read(image):
            began = perf_counter()
            lines = list(recognize(image))
            durations.append(perf_counter() - began)
            return lines

        engine.ocr.recognize = timed_read
        return engine

    with patch.object(registry, "build", side_effect=timed_engine):
        result = scan(path, output, config, registry=registry)
    assert len(durations) == result["ocr_frames"]
    assert result["decoded"] == result["analyzed"] == frames and result["skipped_frames"] == 0
    observed = {(row["text"], frame) for row in result["detections"]
                for frame in range(row["first_frame"], row["last_frame"] + 1)}
    wanted = {(text, frame) for text, start, count, _, _ in targets for frame in range(start, start + count)}
    matched = observed & wanted
    extra, missed = observed - wanted, wanted - observed
    evidence = {item.name: hashlib.sha256(item.read_bytes()).hexdigest()
                for item in (output / "frames").glob("*.png")}
    return {
        "config": config, "decoded": result["decoded"], "analyzed": result["analyzed"],
        "ocr_frames": result["ocr_frames"], "reused_frames": result["reused_frames"], "metrics": result["metrics"],
        "ocr_mean_call_ms": 1000 * sum(durations) / len(durations),
        "ocr_fps_per_serial_call_time": len(durations) / sum(durations),
        "appearance_recall": len({text for text, _ in matched}) / len(targets),
        "frame_precision": len(matched) / len(observed) if observed else None,
        "frame_recall": len(matched) / len(wanted),
        "frame_true_positives": len(matched), "frame_false_positives": sorted(extra),
        "frame_false_negatives": sorted(missed), "detections": result["detections"], "png_sha256": evidence,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--engine", choices=("vision", "paddle"), required=True)
    parser.add_argument("--level", choices=("fast", "accurate"), default="accurate")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    source = args.directory / "short-codes.mp4"
    if not source.exists():
        make_clip(source)
    config = {"mode": "all", "kind": "pattern", "pattern": PATTERN, "engines": args.engine,
              "level": args.level, "workers": args.workers, "reuse_identical": args.reuse}
    name = f"{args.engine}-{args.level}-{args.workers}-reuse-{args.reuse}"
    report = decode_only(source)
    report.update(evaluate(source, args.directory / name, config))
    report.update(platform=platform.platform(), input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  targets=TARGETS, negatives=NEGATIVES, resolution=SIZE, source_fps=FPS)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
