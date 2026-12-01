"""Generate a small annotated clip with nonconsecutive exact pixel repeats."""
import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


WIDTH, HEIGHT, FPS, FRAMES = 640, 360, 30, 300
STATES = ("K7DX-83QP", "", "VX4P-67HT")


def frame_pixels(text):
    image = Image.new("RGB", (WIDTH, HEIGHT), "#172331")
    if text:
        draw = ImageDraw.Draw(image)
        draw.text((40, 130), text, font=ImageFont.load_default(size=60), fill="white")
    return image.tobytes()


def write_fixture(directory):
    video = directory / "repeated.mp4"
    pixels = tuple(frame_pixels(text) for text in STATES)
    command = [
        "ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}",
        "-framerate", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "0",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for index in range(FRAMES):
            encoder.stdin.write(pixels[index % len(pixels)])
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise RuntimeError("FFmpeg could not generate the repeated-frame fixture")
    truth = {"fps": FPS, "frames": FRAMES, "appearances": [
        {"text": text, "first_frame": index, "frames": 1}
        for index in range(FRAMES) if (text := STATES[index % len(STATES)])
    ]}
    (directory / "repeated-truth.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("Use an empty directory for a fresh fixture.")
    args.output.mkdir(parents=True, exist_ok=True)
    write_fixture(args.output)


if __name__ == "__main__":
    main()
