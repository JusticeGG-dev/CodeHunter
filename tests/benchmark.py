"""Benchmark the core against annotated videos in a fresh process."""
import argparse
import json
from collections import Counter
from pathlib import Path

from codehunter.core import scan, settings
from codehunter.results import write_json

PATTERN = r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b"


def score(result, truth, mode):
    expected, correct = Counter(), Counter()
    missed, matched, boundary_errors = [], set(), []
    by_text = {}
    for row in result["detections"]:
        by_text.setdefault(row["text"], []).append(row)

    for item in truth["appearances"]:
        first, length = item["first_frame"], item["frames"]
        expected[length] += 1
        for row in by_text.get(item["text"], ()):
            if row["id"] not in matched and first <= row["frame"] < first + length:
                correct[length] += 1
                matched.add(row["id"])
                assert row["timestamp_ms"] == round(row["frame"] * 1000 / truth["fps"])
                if not first <= row["first_frame"] <= row["last_frame"] < first + length:
                    boundary_errors.append(dict(expected=item, observed=row))
                break
        else:
            fps = truth["fps"]
            sampled = mode == "all" or any(
                frame == 0 or frame * int(mode) // fps > (frame - 1) * int(mode) // fps
                for frame in range(first, first + length)
            )
            missed.append(dict(item, reason="ocr" if sampled else "sampling"))
    return dict(expected=dict(expected), correct=dict(correct), missed=missed, boundary_errors=boundary_errors,
                unmatched=[row for row in result["detections"] if row["id"] not in matched])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["2", "4", "10", "all"])
    parser.add_argument("output", type=Path)
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--stress", action="store_true")
    media.add_argument("--video", type=Path)
    parser.add_argument("--truth", type=Path)
    parser.add_argument("--engines", choices=["vision", "paddle", "hybrid"], default="vision")
    parser.add_argument("--paddle", action="store_const", dest="engines", const="paddle")
    parser.add_argument("--workers", choices=[1, 2, 3, 4], type=int)
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--reuse-identical", action="store_true")
    parser.add_argument("--reuse-cache-mib", type=int, default=0)
    args = parser.parse_args()
    if bool(args.video) != bool(args.truth):
        parser.error("--video y --truth deben usarse juntos.")
    media = Path(__file__).parent / "media"
    video = args.video or media / ("stress-720p.mp4" if args.stress else "flashes-1080p.mp4")
    truth = json.loads((args.truth or media / ("stress-truth.json" if args.stress else "truth.json")).read_text())
    config = settings(dict(mode=args.mode, kind="pattern", pattern=PATTERN, engines=args.engines,
                           workers=args.workers or "auto", detail=args.detail,
                           reuse_identical=args.reuse_identical, reuse_cache_mib=args.reuse_cache_mib))
    result = scan(video, args.output, config)
    assert result["decoded"] == truth["frames"]
    if args.mode == "all":
        assert result["analyzed"] == truth["frames"]
        if not config["reuse_identical"]:
            assert result["ocr_frames"] == truth["frames"]
    files = list((args.output / "frames").glob("*.png"))
    assert {p.name for p in files} == {row["image"] for row in result["detections"]}
    write_json(args.output / "results.json", result)
    summary = {key: value for key, value in result.items() if key not in ("detections", "metrics")}
    latency = {key: result["metrics"][key] for key in ("first_frame_seconds", "first_detection_seconds")}
    summary.update(result["metrics"], **score(result, truth, args.mode), mode=args.mode, video=video.name,
                   reuse_cache_mib=config.get("reuse_cache_mib", 0), latency=latency,
                   source_bytes=video.stat().st_size, result_bytes=(args.output / "results.json").stat().st_size)
    write_json(args.output / "benchmark.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
