"""Verify compressed synthetic annotation glyphs against their pre-encode raster."""
from base64 import b64decode, b64encode
from collections import defaultdict
import math
from zlib import compress, decompress

from PIL import Image, ImageChops, ImageStat

from codehunter.decoding import decoded_video, display_image
from tests.benchmark_v05 import corpus, sha256, write_json


def pixel_distance(first, second):
    return ImageStat.Stat(ImageChops.difference(first, second)).mean[0]


def pack(image):
    return b64encode(compress(image.tobytes())).decode("ascii")


def unpack(size, text):
    return Image.frombytes("L", size, decompress(b64decode(text)))


def witness_card(before, composited, case, font, line, left, top):
    """Fingerprint each literal character against a version of that card without text."""
    blank = before.copy()
    blank_card = Image.new("RGBA", before.size, "#16202dde")
    blank.paste(blank_card, (0, 0), blank_card)
    expected, blank = composited.convert("L"), blank.convert("L")
    positions = []
    offset = len(line) - len(case["text"])
    padding = 8
    for index, character in enumerate(case["text"], start=offset):
        x1 = math.floor(padding - left + font.getlength(line[:index]))
        x2 = math.ceil(padding - left + font.getlength(line[:index + 1]))
        _, top_glyph, _, bottom = font.getbbox(character)
        y1, y2 = padding - top + top_glyph, padding - top + bottom
        if not (0 <= x1 < x2 <= expected.width and 0 <= y1 < y2 <= expected.height):
            raise ValueError(f"El carácter {character} queda fuera de su tarjeta.")
        box = (x1, y1, x2, y2)
        positions.append({"character": character, "box": box, "expected": pack(expected.crop(box)),
                          "blank": pack(blank.crop(box))})
    return positions


def verify_glyph(card, expected):
    x1, y1, x2, y2 = expected["box"]
    actual = card.crop((x1, y1, x2, y2))
    match = unpack(actual.size, expected["expected"])
    blank = unpack(actual.size, expected["blank"])
    error = pixel_distance(actual, match)
    separation = pixel_distance(match, blank)
    blank_error = pixel_distance(actual, blank)
    passed = separation >= 8 and error <= max(9, separation * 0.6) and blank_error - error >= separation * 0.2
    return {"character": expected["character"], "error": round(error, 3),
            "blank_distance": round(blank_error, 3), "template_distance": round(separation, 3), "valid": passed}


def validate(directory):
    source, truth = corpus(directory)
    from codehunter.results import read_json

    witnesses_path = directory / "cards.json"
    manifest = read_json(witnesses_path)
    if manifest["input_sha256"] != truth["input_sha256"]:
        raise ValueError("El vídeo y la prueba de sus tarjetas tienen hashes distintos.")
    annotations = {(case["text"], number): case for case in truth["cases"]
                   for number in range(case["frame"], case["frame"] + case["count"])}
    targets = defaultdict(list)
    for row in manifest["cards"]:
        key = (row["text"], row["frame"])
        if key not in annotations or "".join(glyph["character"] for glyph in row["glyphs"]) != row["text"]:
            raise ValueError(f"Tarjeta o transcripción inesperada en el fotograma {row['frame']}.")
        targets[row["frame"]].append(row)
    keys = [(row["text"], row["frame"]) for row in manifest["cards"]]
    if set(keys) != set(annotations) or len(keys) != len(annotations):
        raise ValueError("Faltan tarjetas anotadas o hay tarjetas duplicadas.")
    records = []
    frame_count = 0
    with decoded_video(source, lambda: None) as video:
        for index, frame in enumerate(video.frames):
            frame_count += 1
            if index not in targets:
                continue
            image = display_image(frame).convert("L")
            for row in targets[index]:
                case = annotations[row["text"], index]
                x, y, w, h = (case[field] for field in ("x", "y", "width", "height"))
                if not (0 <= x < x + w <= image.width and 0 <= y < y + h <= image.height):
                    raise ValueError(f"Tarjeta recortada en el fotograma {index}.")
                grayscale = image.crop((x, y, x + w, y + h))
                glyphs = [verify_glyph(grayscale, glyph) for glyph in row["glyphs"]]
                records.append({"code": row["text"], "frame": index, "pts": frame.pts,
                                "time_base": str(frame.time_base), "valid": all(glyph["valid"] for glyph in glyphs),
                                "glyphs": glyphs})
    if frame_count != truth["frames"] or len(records) != len(annotations):
        raise ValueError("El número de originales o de tarjetas no coincide con el manifiesto.")
    report = {"input_sha256": truth["input_sha256"], "witness_sha256": sha256(witnesses_path),
              "originals": frame_count, "expected_cards": len(annotations),
              "verified_cards": sum(row["valid"] for row in records), "cards": records}
    write_json(directory / "card-validation.json", report)
    if report["verified_cards"] != report["expected_cards"]:
        raise ValueError("Una o más tarjetas no coinciden con sus glifos tras la compresión.")
    return report
