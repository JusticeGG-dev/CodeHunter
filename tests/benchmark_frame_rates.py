"""Probe exhaustive coverage and OCR throughput across synthetic source frame rates."""
import argparse
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from codehunter.hardware import inventory


RATES = (60, 120, 300, 1000)
WIDTH, HEIGHT = 640, 360
CODES = (
    "H3K8-M5Q7", "R4T9-N2V6", "C7L3-Y4A8", "J9B5-U6F2",
    "D2W7-P8G4", "S6E8-K3Z5", "Q5M2-H7X9", "V8G4-N9C3",
)


def fixture(directory, rate):
    video = directory / "source.mp4"
    truth = directory / "truth.json"
    placements = {rate * (index + 1) // (len(CODES) + 1): code for index, code in enumerate(CODES)}
    base = Image.new("RGB", (WIDTH, HEIGHT), "#172331")
    title = ImageFont.load_default(size=28)
    code_font = ImageFont.load_default(size=45)
    ImageDraw.Draw(base).text((40, 35), "Frame-rate test", font=title, fill="white")
    command = [
        "ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}",
        "-framerate", str(rate), "-i", "pipe:0", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "0",
        "-pix_fmt", "yuv420p", "-video_track_timescale", str(rate * 1000), "-movflags", "+faststart", str(video),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for index in range(rate):
            image = base.copy()
            draw = ImageDraw.Draw(image)
            # The blocks encode the frame index and keep each input visually distinct.
            for bit in range(10):
                x = 40 + bit * 24
                color = "#82f2ca" if index & (1 << bit) else "#263343"
                draw.rectangle((x, 300, x + 17, 319), fill=color)
            if code := placements.get(index):
                draw.text((40, 128), code, font=code_font, fill="white")
            encoder.stdin.write(image.tobytes())
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise RuntimeError(f"FFmpeg could not generate the {rate} FPS fixture")
    truth.write_text(json.dumps({
        "fps": rate,
        "frames": rate,
        "appearances": [{"text": code, "first_frame": index, "frames": 1}
                        for index, code in placements.items()],
    }, indent=2) + "\n", encoding="utf-8")
    return video, truth


def measure(directory, rate, workers):
    directory.mkdir()
    video, truth = fixture(directory, rate)
    run = directory / "scan"
    command = [sys.executable, "-m", "tests.benchmark", "all", str(run),
               "--video", str(video), "--truth", str(truth), "--workers", str(workers)]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    summary = json.loads((run / "benchmark.json").read_text())
    with video.open("rb") as source:
        input_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "source_fps": rate,
        "input_sha256": input_sha256,
        "decoded": summary["decoded"],
        "analyzed": summary["analyzed"],
        "ocr_frames": summary["ocr_frames"],
        "expected_one_frame_appearances": len(CODES),
        "correct_one_frame_appearances": summary["correct"].get("1", 0),
        "unmatched_detections": len(summary["unmatched"]),
        "throughput_fps": summary["frames_per_second"],
        "scan_seconds": summary["seconds"],
        "scan_cpu_seconds": summary["scan_cpu_seconds"],
        "process_peak_rss_bytes": summary["process_peak_rss_bytes"],
        "latency": summary["latency"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("This benchmark requires Apple Vision on macOS.")
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("Use an empty directory for a fresh measurement.")
    args.output.mkdir(parents=True, exist_ok=True)

    report = {
        "host": inventory(),
        "ffmpeg_executable_version": subprocess.check_output(
            ["ffmpeg", "-version"], text=True).splitlines()[0],
        "workers": args.workers,
        "fixture_dimensions": [WIDTH, HEIGHT],
        "fixture_duration_seconds": 1,
        "observations": [measure(args.output / f"{rate}fps", rate, args.workers) for rate in RATES],
    }
    summary = args.output / "comparison.json"
    summary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
