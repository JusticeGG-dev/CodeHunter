"""Generate and scan a 30-minute non-cached dynamic reference with annotated text."""
import argparse
from collections import defaultdict
import importlib
import json
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.core import scan
from codehunter.decoding import display_image
from codehunter.engines import EngineRegistry, TextEngine, default_registry
from codehunter.results import Evidence
from tests.benchmark_v05 import corpus, hits, scores, sha256, write_json
from tests.benchmark_v05_adaptive import check_originals, expected_pairs
from tests.benchmark_v05_regions import VisionPacking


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


def segments(folder, cases, frames, size):
    blank = folder / "transparent.png"
    Image.new("RGBA", size).save(blank)
    script = folder / "labels.ffconcat"
    with script.open("w", encoding="utf-8") as target:
        target.write("ffconcat version 1.0\n")

        def interval(path, length):
            target.write(f"file '{path.name}'\noption framerate {FPS}\nduration {length / FPS:.9f}\n")

        end = 0
        for number, row in enumerate(cases):
            interval(blank, row["frame"] - end)
            card = Image.new("RGBA", (256, 65), "#16202dde")
            draw = ImageDraw.Draw(card)
            prefix = "COUPON" if row["label"] == "COUPON" else "BATCH"
            font = ImageFont.load_default(size=row["font_px"])
            shade = "#d1dce4" if row["font_px"] <= 24 else "#f5faff"
            draw.text((8, 8), f"{prefix} {row['text']}", fill=shade, font=font)
            if row["blur"]:
                card = card.filter(ImageFilter.GaussianBlur(row["blur"]))
            overlay = Image.new("RGBA", size)
            overlay.paste(card, (row["x"], row["y"]))
            image = folder / f"{number}.png"
            overlay.save(image)
            interval(image, row["count"])
            end = row["frame"] + row["count"]
        interval(blank, frames - end)
        target.write(f"file '{blank.name}'\noption framerate {FPS}\n")
    return script


def generate(directory, sources, seconds):
    target = directory / "difficult.mp4"
    if target.exists() or (directory / "truth.json").exists():
        raise FileExistsError("Choose an empty benchmark directory.")
    directory.mkdir(parents=True, exist_ok=True)
    total = seconds * FPS
    cases = list(scheduled_text(total))
    with TemporaryDirectory() as name:
        work = Path(name)
        clips = []
        for index, (source, offset) in enumerate(zip(sources, (24, 19), strict=True)):
            clip = work / f"source{index}.mp4"
            ffmpeg("-ss", offset, "-i", source, "-t", 60, "-an", "-vf",
                   "fps=30,scale=1296:736:flags=bicubic", "-c:v", "libx264",
                   "-preset", "ultrafast", "-crf", 22, "-pix_fmt", "yuv420p", clip)
            clips.append(clip)
        concat = work / "motion.ffconcat"
        concat.write_text("ffconcat version 1.0\n" + "".join(f"file '{clip.name}'\n" for clip in clips))
        overlay = segments(work, cases, total, SIZE)
        partial = directory / "difficult.part.mp4"
        filters = ("[0:v]crop=1280:720:x='8+6*sin(n/131)':y='8+6*cos(n/197)'[moving];"
                   "[moving][1:v]overlay=eof_action=pass")
        ffmpeg("-stream_loop", -1, "-safe", 0, "-f", "concat", "-i", concat,
               "-safe", 0, "-f", "concat", "-i", overlay, "-filter_complex", filters,
               "-frames:v", total, "-an", "-c:v", "libx264", "-threads", 4,
               "-preset", "ultrafast", "-crf", 29, "-pix_fmt", "yuv420p", partial)
        partial.rename(target)
    write_json(directory / "truth.json", {"fps": FPS, "frames": total, "resolution": SIZE, "cases": cases,
               "input_sha256": sha256(target), "source_sha256": [sha256(p) for p in sources],
               "sources": SOURCE_PAGES, "source_offsets_seconds": [24, 19],
               "source_loop_seconds": 120, "crop_changes_continuously": True, "crf": 29})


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
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--pending-frames", type=int)
    parser.add_argument("--packing", choices=("rgba", "rgb24", "rgbx"), default="rgba")
    args = parser.parse_args()
    if args.background:
        generate(args.directory, args.background, args.seconds)
    else:
        measure(args.directory, args.output, args.workers, args.pending_frames, args.packing)
