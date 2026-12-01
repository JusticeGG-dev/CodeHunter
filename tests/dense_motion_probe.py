"""Generate a dense synthetic 1080p60 fixture and profile native Vision stages."""
import argparse
import json
import re
import subprocess
from pathlib import Path
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont

from codehunter.decoding import decoded_video, display_image
from codehunter.engines import VisionCodeEngine


FPS = 60
SECONDS = 6
SIZE = (1920, 1080)
FONT = "/System/Library/Fonts/Supplemental/Courier New Bold.ttf"


def fixture(directory):
    directory.mkdir(parents=True)
    atlas = Image.new("RGB", (SIZE[0], SIZE[1] * SECONDS), "#121d2e")
    draw = ImageDraw.Draw(atlas)
    heading = ImageFont.truetype(FONT, 30)
    fonts = [ImageFont.truetype(FONT, size) for size in (43, 32, 22)]
    appearances = []
    for second in range(SECONDS):
        offset = SIZE[1] * second
        draw.text((64, offset + 40), "Registro de operaciones", font=heading, fill="#e1e9f4")
        for item, letter in enumerate("ABCDEFGHJKLM"):
            column, row = divmod(item, 4)
            x, y = 55 + 620 * column, offset + 140 + 180 * row
            draw.rounded_rectangle((x, y, x + 570, y + 145), radius=16, fill="#263951")
            draw.text((x + 22, y + 16), "Referencia", font=heading, fill="#d2dfec")
            code = f"WX{second:02d}-{letter}7W8"
            draw.text((x + 22, y + 76), code, font=fonts[item % len(fonts)],
                      fill=("#f3f6fa", "#b0c1d5", "#a1b0c4")[item % len(fonts)])
            appearances.append({"text": code, "first_frame": second * FPS, "frames": FPS})
    atlas_path = directory / "labels.png"
    atlas.save(atlas_path)
    video = directory / "dense-1080p60.mp4"
    filters = (
        f"[0:v]tpad=stop_mode=clone:stop_duration={SECONDS},"
        f"crop=w=1920:h=1080:x=0:y='1080*floor(n/{FPS})'[labels];"
        "[labels][1:v]overlay=x='mod(n*11,1780)':y='950+34*sin(n/10)':eval=frame"
    )
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-filter_complex_threads", "2",
        "-framerate", str(FPS), "-i", str(atlas_path),
        "-f", "lavfi", "-i", f"color=c=0x65b9bb:s=112x36:r={FPS}",
        "-filter_complex", filters, "-frames:v", str(FPS * SECONDS), "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-crf", "21",
        str(video),
    ], check=True)
    (directory / "truth.json").write_text(json.dumps({
        "fps": FPS, "frames": FPS * SECONDS, "appearances": appearances,
    }, indent=2) + "\n")


def profile(video):
    pattern = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")
    engine = VisionCodeEngine({"level": "accurate", "kind": "pattern", "confidence": 0.0},
                              lambda text: (match[0] for match in pattern.finditer(text)))
    decoding = conversion = vision = 0.0
    with decoded_video(video, lambda: None) as source:
        for _ in range(24):
            before = perf_counter()
            frame = next(source.frames)
            decoded = perf_counter()
            image = display_image(frame)
            converted = perf_counter()
            engine.analyze(image)
            decoding += decoded - before
            conversion += converted - decoded
            vision += perf_counter() - converted
    print(json.dumps({"frames": 24, "decode_seconds": decoding, "rgb_seconds": conversion,
                      "vision_seconds": vision}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture", "profile"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    (fixture if args.mode == "fixture" else profile)(args.path)
