"""Generate original Wave 1 evaluation media and frame-exact annotations."""
import argparse
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .fixtures import FONT, encode

WIDTH, HEIGHT = 640, 360
ALPHABET = "ABCDEFGHJKLMNPQRTUVWXYZ"
DIGITS = "23456789"
SPECS = {
    # Train only on the short tuning clip. Validation has independent seeds,
    # placements, durations, distractors, and codes.
    "tuning": (4101, 8, 8, 6, 25),
    "validation-short": (8203, 12, 6, 8, 33),
    "validation-long": (9701, 4, 180, 15, 29),
}


def fixture(directory, name):
    seed, fps, seconds, count, crf = SPECS[name]
    randomizer = random.Random(seed)
    directory.mkdir(parents=True, exist_ok=True)
    total = fps * seconds

    def segment():
        return "".join(randomizer.choice(pool) for pool in (ALPHABET, DIGITS, ALPHABET, DIGITS))

    codes = [f"{segment()}-{segment()}" for _ in range(count)]
    codes[-1] = codes[0]
    appearances = []
    for index, code in enumerate(codes):
        appearances.append(dict(
            text=code, first_frame=(index + 1) * total // (count + 1) + index % 2,
            frames=(1, 2, 1, 3)[index % 4],
            font_px=(27, 21, 13, 17, 25)[index % 5],
            blur_px=(0, 0.6, 1.0, 0.8, 0)[index % 5],
            low_contrast=index % 5 in (2, 3),
            position=(35 + index % 3 * 137, 213 + index % 2 * 37),
        ))
    slots = {frame: appearance for appearance in appearances
             for frame in range(appearance["first_frame"], appearance["first_frame"] + appearance["frames"])}
    label_font = ImageFont.truetype(str(FONT / "Arial.ttf"), 18)
    code_fonts = {size: ImageFont.truetype(str(FONT / "Courier New Bold.ttf"), size)
                  for size in {item["font_px"] for item in appearances}}
    panels = []
    for panel in range((total - 1) // (3 * fps) + 1):
        image = Image.new("RGB", (WIDTH, HEIGHT), "#182637")
        draw = ImageDraw.Draw(image)
        for index in range(15):
            x = randomizer.randrange(WIDTH - 30)
            y = randomizer.randrange(154, HEIGHT - 25)
            draw.line((x, y, x + 85, y + 23), fill="#263e53", width=4)
        for index in range(4):
            x = 25 + index % 2 * 302
            y = 16 + index // 2 * 55
            draw.rounded_rectangle((x, y, x + 255, y + 43), radius=7, fill="#293d59")
            suffix = randomizer.randrange(1000, 9999)
            # Some unrelated IDs deliberately match the target's structure.
            marker = (f"{segment()}-{segment()}" if index == 3 and panel % 3 == 0 else
                      (f"BOX_{suffix}" if index == 3 else f"{('CHANNEL', 'TRACK', 'REV')[index]}-{suffix}"))
            label = ("SENSOR", "PREVIEW", "INTERNAL", "ARCHIVE")[index]
            draw.text((x + 8, y + 9), f"{label}  {marker}", font=label_font, fill="#f3f5ff")
        draw.text((22, 130), "Status online    Audio level    Input settings", font=label_font, fill="#b5c8de")
        panels.append(image)

    def images():
        for frame in range(total):
            image = panels[frame // (3 * fps)].copy()
            draw = ImageDraw.Draw(image)
            x = frame * 11 % (WIDTH - 60)
            draw.rectangle((x, HEIGHT - 11, x + 60, HEIGHT - 7), fill="#6796a1")
            if item := slots.get(frame):
                tile = Image.new("RGB", (290, 40), "#243750")
                ink = "#7889a1" if item["low_contrast"] else "#ffffff"
                ImageDraw.Draw(tile).text((7, 3), "REWARD " + item["text"],
                                          font=code_fonts[item["font_px"]], fill=ink)
                if item["blur_px"]:
                    tile = tile.filter(ImageFilter.GaussianBlur(item["blur_px"]))
                x, y = item["position"]
                # Preserve the full text even at the rightmost placement.
                image.paste(tile, (x, y))
            yield image

    video = directory / f"{name}.mp4"
    encode(video, WIDTH, HEIGHT, fps, images(), crf)
    truth = dict(name=name, seed=seed, frames=total, fps=fps, crf=crf, appearances=appearances)
    (directory / f"{name}.json").write_text(json.dumps(truth, indent=2) + "\n")
    return video, truth


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    for name in SPECS:
        fixture(args.directory, name)
