"""Generate test videos and exact, predetermined ground truth."""
import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = Path("/System/Library/Fonts/Supplemental")
CODES = (
    "K7DX-83QP", "VX4P-67HT", "W8DK-32JX", "G5KX-46TP", "M9HZ-57JD", "X4KR-62ZP",
    "Z7KH-83XD", "V3JT-28MP", "Y6QN-73JK", "H8RV-54MX", "J5QX-26NP", "D4VK-97QH",
    "R7MP-34XD", "P8WX-65TK", "Q5VN-82YH", "T6QD-57JM", "X9HZ-47RP", "V2KT-63MH",
    "Z3TX-75QH", "K4JP-97XV", "M5YX-83HD", "H6DM-54RK", "J7NW-28XP", "D8QV-39KH",
)
STARTS = (0, 7, 15, 23, 30, 38, 45, 52, 60, 68, 75, 82,
          90, 96, 102, 109, 116, 123, 129, 139, 149, 159, 169, 179)


def make_fixture(directory):
    directory.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(str(FONT / "Arial Bold.ttf"), 62)
    label = ImageFont.truetype(str(FONT / "Arial.ttf"), 42)
    count, fps = 192, 30
    rows = [dict(text=code, first_frame=start, frames=(1 if i < 12 else 2 if i < 18 else 8))
            for i, (code, start) in enumerate(zip(CODES, STARTS))]
    rows.append(dict(text=CODES[0], first_frame=189, frames=1))
    slots = {frame: row for row in rows
             for frame in range(row["first_frame"], row["first_frame"] + row["frames"])}
    video = directory / "flashes-1080p.mp4"
    def images():
        for frame in range(count):
            image = Image.new("RGB", (1920, 1080), "#131e30")
            draw = ImageDraw.Draw(image)
            x = frame * 13 % 1760
            draw.ellipse((x, 800, x + 160, 960), fill="#196766")
            draw.text((45, 45), "Texto de control", font=label, fill="white")
            if frame in slots:
                row = slots[frame]
                x, y = (135, 760, 1400)[rows.index(row) % 3], (250, 475, 700)[rows.index(row) % 3]
                draw.text((x, y), row["text"], font=font, fill="white")
            yield image

    encode(video, 1920, 1080, fps, images(), 20)
    expected = dict(fps=fps, frames=count, appearances=rows)
    (directory / "truth.json").write_text(json.dumps(expected, indent=2) + "\n")
    return video, expected


def encode(video, width, height, fps, images, quality, *, workers=None):
    threading = ["-threads", str(workers)] if workers is not None else []
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
               "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "-", "-c:v", "libx264",
               "-preset", "ultrafast", "-crf", str(quality), *threading, "-pix_fmt", "yuv420p", str(video)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for image in images:
            encoder.stdin.write(image.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg no pudo generar el vídeo de prueba")


def make_stress_fixture(directory):
    directory.mkdir(parents=True, exist_ok=True)
    fps, count = 60, 72
    sizes = (36, 29, 24, 20, 17, 15, 14, 13, 12, 11, 10, 9)
    rows = [
        dict(text=text, first_frame=index * 6 + 1, frames=1, font_px=sizes[index],
             contrast=("normal" if index < 4 else "bajo"),
             blur_px=(0 if index < 8 else 1.2))
        for index, text in enumerate(CODES[:len(sizes)])
    ]
    slots = {row["first_frame"]: row for row in rows}

    def images():
        for frame in range(count):
            image = Image.new("RGB", (1280, 720), "#27394b")
            draw = ImageDraw.Draw(image)
            for index in range(12):
                x = (index * 133 + frame * 17) % 1400 - 120
                y = 28 + index * 61 % 600
                draw.line((x, y, x + 190, y + 80), fill="#38546b", width=8)
            if row := slots.get(frame):
                tile = Image.new("RGB", (255, 63), "#27394b")
                font = ImageFont.truetype(str(FONT / "Courier New Bold.ttf"), row["font_px"])
                color = "#eeeeee" if row["contrast"] == "normal" else "#748196"
                ImageDraw.Draw(tile).text((8, 12), row["text"], font=font, fill=color)
                if row["blur_px"]:
                    tile = tile.filter(ImageFilter.GaussianBlur(row["blur_px"]))
                image.paste(tile, (25 + frame * 41 % 970, 17 + frame * 28 % 630))
            yield image

    encode(directory / "stress-720p.mp4", 1280, 720, fps, images(), 31)
    expected = dict(fps=fps, frames=count, appearances=rows)
    (directory / "stress-truth.json").write_text(json.dumps(expected, indent=2) + "\n")


def make_long_fixture(directory, animated):
    directory.mkdir(parents=True, exist_ok=True)
    width, height = 960, 540
    fps, seconds = (12, 300) if animated else (10, 360)
    count = seconds * fps
    name = "long-motion" if animated else "long-static"
    appearances = []
    for index, code in enumerate(CODES):
        start = (8 + index * (seconds - 12) // len(CODES)) * fps + index % 4
        blur = 1.2 if index % 4 == 3 else 0.7 if index % 3 == 1 else 0
        appearance = dict(text=code, first_frame=start, frames=(1, 3, fps)[index % 3],
                          font_px=(32, 18, 14, 12)[index % 4],
                          contrast="bajo" if index % 4 > 0 else "normal",
                          blur_px=blur)
        appearances.append(appearance)
    slots = {frame: row for row in appearances
             for frame in range(row["first_frame"], row["first_frame"] + row["frames"])}
    base = Image.new("RGB", (width, height), "#172331")
    draw = ImageDraw.Draw(base)
    label = ImageFont.truetype(str(FONT / "Arial.ttf"), 26)
    draw.text((35, 28), "Registro de actividad", font=label, fill="#e6edf3")
    draw.text((35, 462), "Fin de la ventana de revisión", font=label, fill="#92a9bb")
    for index in range(6):
        y = 100 + index * 54
        draw.rounded_rectangle((28, y, width - 28, y + 40), radius=8, fill="#263a4b")
        draw.line((width // 3, y + 20, width // 2, y + 20), fill="#38546b", width=3)

    def images():
        for frame in range(count):
            row = slots.get(frame)
            if not animated and row is None:
                yield base
                continue
            image = base.copy()
            if animated:
                x = 42 + frame * 7 % (width - 140)
                ImageDraw.Draw(image).rounded_rectangle(
                    (x, 69, x + 48, 79), radius=4, fill="#73bbbd"
                )
            if row:
                font = ImageFont.truetype(str(FONT / "Courier New Bold.ttf"), row["font_px"])
                color = "#dce4ee" if row["contrast"] == "normal" else "#7a8794"
                tile = Image.new("RGB", (205, 37), "#263a4b")
                ImageDraw.Draw(tile).text((6, 0), row["text"], font=font, fill=color)
                if row["blur_px"]:
                    tile = tile.filter(ImageFilter.GaussianBlur(row["blur_px"]))
                index = appearances.index(row)
                image.paste(tile, ((62, 535, 690)[index % 3], 102 + (index % 6) * 54))
            yield image

    video = directory / f"{name}.mp4"
    quality = 30 if animated else 24
    encode(video, width, height, fps, images(), quality)
    truth = dict(fps=fps, frames=count, appearances=appearances)
    (directory / f"{name}-truth.json").write_text(json.dumps(truth, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?", type=Path, default=Path("tests/media"))
    parser.add_argument("--long", action="store_true")
    args = parser.parse_args()
    if args.long:
        for animated in (False, True):
            make_long_fixture(args.target, animated)
    else:
        make_fixture(args.target)
        make_stress_fixture(args.target)
