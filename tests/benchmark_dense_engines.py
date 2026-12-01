"""Compare independent OCR engines on the same annotated dense video frames."""
import argparse
import hashlib
import json
import platform
import re
import resource
import subprocess
from pathlib import Path
from time import perf_counter

from codehunter.decoding import decoded_video, display_image
from codehunter.engines import default_registry
from codehunter.scan import candidate_text, settings
from tests.benchmark import PATTERN


def measure(engine_name, source, annotation):
    level = "fast" if engine_name == "vision-fast" else "accurate"
    engine_id = engine_name.split("-")[0]
    registry = default_registry()
    config = settings({"kind": "pattern", "pattern": PATTERN, "workers": 1,
                       "engines": engine_id, "level": level}, registry=registry)
    pattern = re.compile(PATTERN)
    setup_started = perf_counter()
    engine = registry.build(config["engines"], config, lambda line: candidate_text(line, "pattern", pattern))
    setup_seconds = perf_counter() - setup_started
    frames = {row["first_frame"] + int((row["frames"] - 1) * fraction)
              for row in annotation["appearances"] for fraction in (0, 0.5, 1)}
    seen_appearances = set()
    rows = []
    with decoded_video(source, lambda: None) as video:
        for index, frame in enumerate(video.frames):
            if index not in frames:
                continue
            image = display_image(frame)
            expected = {item["text"]: item["first_frame"] for item in annotation["appearances"]
                        if item["first_frame"] <= index < item["first_frame"] + item["frames"]}
            started = perf_counter()
            observed = set(engine.analyze(image))
            seconds = perf_counter() - started
            seen_appearances.update((text, expected[text]) for text in observed & expected.keys())
            rows.append({"frame": index, "pts": frame.pts, "time_base": str(frame.time_base),
                         "rgb_sha256": hashlib.sha256(image.tobytes()).hexdigest(),
                         "ocr_seconds": seconds, "expected": sorted(expected), "observed": sorted(observed),
                         "correct": sorted(observed & expected.keys()), "extra": sorted(observed - expected.keys())})
    assert len(rows) == len(frames)
    ocr_seconds = sum(row["ocr_seconds"] for row in rows)
    return {"engine": engine_name, "host": platform.platform(), "setup_seconds": setup_seconds,
            "source": source.name, "head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            "expected_frame_hits": sum(len(row["expected"]) for row in rows),
            "correct_frame_hits": sum(len(row["correct"]) for row in rows),
            "extra_frame_hits": sum(len(row["extra"]) for row in rows),
            "appearances_seen_in_sample": len(seen_appearances), "expected_appearances": len(annotation["appearances"]),
            "engine_only_frames_per_second": len(rows) / ocr_seconds,
            "process_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "frames": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("vision-fast", "paddle"))
    parser.add_argument("source", type=Path)
    parser.add_argument("truth", type=Path)
    options = parser.parse_args()
    print(json.dumps(measure(options.engine, options.source, json.loads(options.truth.read_text())), indent=2))
