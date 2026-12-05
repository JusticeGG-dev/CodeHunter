"""Measure exact RGB reuse on 30 minutes of strongly repetitive 1080p footage."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFont

from codehunter.core import scan
from codehunter.decoding import decoded_video
from tests.benchmark_v05 import sha256, write_json
from tests.fixtures import encode


FPS, PERIOD, FRAMES = 60, 120, 108_000
TARGETS = {"U7K": 26, "F8P": 85}
PATTERN = r"\b[A-Z][0-9][A-Z]\b"


def build(root):
    root.mkdir(parents=True, exist_ok=True)
    clip, long_clip = root / "cycle.mp4", root / "30min.mp4"
    base = Image.new("RGB", (1920, 1080), "#102236")
    draw = ImageDraw.Draw(base)
    draw.text((80, 65), "Local playback test", font=ImageFont.load_default(size=48), fill="white")
    for band in range(10):
        y = 172 + 79 * band
        draw.rounded_rectangle((70, y, 1840, y + 56), radius=9, fill="#22364c")
    font = ImageFont.load_default(size=62)
    images = []
    for index in range(24):
        image = base.copy()
        local = ImageDraw.Draw(image)
        local.rectangle((83 + index * 64, 190, 123 + index * 64, 206), fill="#a4cdb9")
        images.append(image)
    text_at = {frame: text for text, frame in TARGETS.items()}

    def frames():
        for number in range(PERIOD):
            image = images[number // 5]
            if number in text_at:
                image = image.copy()
                ImageDraw.Draw(image).text((500, 530), text_at[number], font=font, fill="white")
            yield image

    encode(clip, 1920, 1080, FPS, frames(), 0)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-stream_loop", str(FRAMES // PERIOD - 1),
                    "-i", str(clip), "-map", "0:v", "-c", "copy", str(long_clip)], check=True)
    write_json(root / "truth.json", {"fps": FPS, "frames": FRAMES, "period_frames": PERIOD,
                                    "targets": TARGETS, "input_sha256": sha256(long_clip),
                                    "cycle_sha256": sha256(clip)})


def measure(root, repeat):
    root = root.resolve()
    truth = json.loads((root / "truth.json").read_text())
    cycle, long_clip = root / "cycle.mp4", root / "30min.mp4"
    if (sha256(cycle), sha256(long_clip)) != (truth["cycle_sha256"], truth["input_sha256"]):
        raise ValueError("The periodic control differs from its manifest.")
    output = root / f"trial-{repeat}"
    config = {"mode": "all", "kind": "pattern", "pattern": PATTERN, "workers": 1}
    baseline = scan(cycle, output / "baseline", config)
    golden = {row["text"]: (row["frame"], sha256(output / "baseline" / "frames" / row["image"]))
              for row in baseline["detections"]}
    assert {text: number for text, (number, _) in golden.items()} == TARGETS
    result = scan(long_clip, output / "cached", {**config, "reuse_cache_mib": 256})
    assert result["decoded"] == result["analyzed"] == FRAMES
    assert result["skipped_frames"] == result["missing_pts"] == result["corrupt_frames"] == 0
    assert len(result["detections"]) == len(golden) * FRAMES // PERIOD
    expected = {(text, offset + number)
                for offset in range(0, FRAMES, PERIOD) for text, (number, _) in golden.items()}
    stamps = hashlib.sha256()
    rows_by_frame = {row["frame"]: row for row in result["detections"]}
    for row in result["detections"]:
        assert (row["text"], row["frame"]) in expected
        expected.remove((row["text"], row["frame"]))
        assert row["first_frame"] == row["last_frame"] == row["frame"]
        assert sha256(output / "cached" / "frames" / row["image"]) == golden[row["text"]][1]
    assert not expected
    with decoded_video(long_clip, lambda: None) as video:
        for index, frame in enumerate(video.frames):
            stamps.update(f"{frame.pts}/{frame.time_base}\n".encode())
            if row := rows_by_frame.get(index):
                assert frame.pts == row["pts"] and str(frame.time_base) == row["time_base"]
    metrics = result["metrics"]
    write_json(output / "report.json", {
        **truth, "pts_sha256": stamps.hexdigest(), "repeat": repeat, "coverage": result["analyzed"],
        "reuse": result["reused_frames"], "ocr_calls": result["ocr_frames"], "metrics": metrics,
        "accuracy": {"tp": len(rows_by_frame), "fp": 0, "fn": 0},
        "verified_original_png": len(rows_by_frame), "baseline": baseline["metrics"],
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    })
    print(json.dumps({"repeat": repeat, "fps": metrics["frames_per_second"], "frames": FRAMES}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--generate", action="store_true")
    action.add_argument("--repeat", type=int)
    args = parser.parse_args()
    if args.generate:
        build(args.directory)
    else:
        measure(args.directory, args.repeat)
