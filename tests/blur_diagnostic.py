"""Compare Vision profiles on the annotated blurred windows of both long fixtures."""
import argparse
import json
import re
from pathlib import Path

from codehunter.core import default_registry, settings
from codehunter.decoding import decoded_video, display_image
from codehunter.scan import candidate_text

from .benchmark import PATTERN


def test_windows(video, appearances):
    blurred = [item for item in appearances if item["blur_px"]]
    selected = {frame: item["text"] for item in blurred
                for frame in range(item["first_frame"], item["first_frame"] + item["frames"])}
    pattern = re.compile(PATTERN)

    def candidates(line):
        return candidate_text(line, "pattern", pattern)

    registry = default_registry()
    profiles = {
        name: registry.build(["vision"], settings(dict(kind="pattern", pattern=PATTERN, detail=detail)), candidates)
        for name, detail in (("standard", False), ("detail", True))
    }
    matches = {name: {item["text"]: [] for item in blurred} for name in profiles}
    with decoded_video(video, lambda: None) as decoded:
        for index, frame in enumerate(decoded.frames):
            if (value := selected.get(index)) is not None:
                image = display_image(frame)
                for name, engine in profiles.items():
                    if value in engine.analyze(image):
                        matches[name][value].append(index)
    return [
        dict(video=video.stem, **item, standard=matches["standard"][item["text"]],
             detail=matches["detail"][item["text"]])
        for item in blurred
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    rows = []
    for name in ("long-motion", "long-static"):
        truth = json.loads((args.fixtures / f"{name}-truth.json").read_text())
        rows.extend(test_windows(args.fixtures / f"{name}.mp4", truth["appearances"]))
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
