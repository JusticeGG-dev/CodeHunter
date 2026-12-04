"""Generate and score a local 1080p60 stress clip with annotated hard negatives."""
import argparse
import hashlib
import json
import platform
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from codehunter.decoding import decoded_video, display_image
from codehunter.search import Candidate, RulesClassifier, SearchProfile
from tests.benchmark_release_ocr import PATTERN, decode_only, evaluate
from tests.fixtures import encode


FRAMES, FPS, SIZE, CRF = 96, 60, (1920, 1080), 30


@dataclass(frozen=True)
class Case:
    text: str
    frame: int
    count: int
    pixels: int
    blur: float = 0
    dim: bool = False
    label: str = "COUPON"


CASES = (
    Case("Q7M", 4, 3, 46),
    Case("N6L", 9, 3, 46, label="BATCH"),
    Case("W4K", 15, 1, 24),
    Case("C8X", 21, 3, 24, label="ORDER"),
    Case("V8Z", 28, 2, 31, 0.9),
    Case("T2H", 35, 1, 40, 1.5, True),
    Case("Q7M", 42, 3, 36, label="BATCH"),
    Case("M6Y", 49, 3, 17, 0, True),
    Case("J9W", 58, 1, 24, 0.7),
    Case("B6Q", 63, 2, 29, 0.6, label="ORDER"),
    Case("G5R", 69, 3, 42, 2.0),
    Case("F3W", 77, 1, 18),
    Case("Z9R", 85, 3, 32, 0.6, True, "BATCH"),
    Case("H4V", 92, 1, 26, 0, True),
)


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def generate(directory):
    slots = {frame: case for case in CASES for frame in range(case.frame, case.frame + case.count)}

    def images():
        fonts = {size: ImageFont.load_default(size=size) for size in {case.pixels for case in CASES}}
        base = Image.new("RGB", SIZE, "#172338")
        draw = ImageDraw.Draw(base)
        draw.text((40, 40), "Inventory and promotion feed", fill="#dae4ef", font=ImageFont.load_default(size=30))
        for index in range(10):
            y = 131 + index * 84
            draw.rectangle((30, y, 1890, y + 67), fill="#24344a")

        for frame in range(FRAMES):
            image = base.copy()
            moving = ImageDraw.Draw(image)
            for index in range(12):
                x = (frame * 37 + index * 164) % 1920
                y = 131 + (index % 10) * 84
                moving.line((x, y + 54, x + 110, y + 62), fill="#32506b", width=5)
            if case := slots.get(frame):
                tile = Image.new("RGB", (380, 66), "#24344a")
                ImageDraw.Draw(tile).text((8, 2), f"{case.label} {case.text}",
                                          fill="#a6b0bd" if case.dim else "#f5f8ff", font=fonts[case.pixels])
                if case.blur:
                    tile = tile.filter(ImageFilter.GaussianBlur(case.blur))
                image.paste(tile, (55 + frame * 61 % 1400, 131 + frame % 10 * 84))
            yield image

    source = directory / "difficult.mp4"
    if source.exists() or (directory / "truth.json").exists():
        raise ValueError("Choose a new directory for the corpus.")
    directory.mkdir(parents=True, exist_ok=True)
    encode(source, *SIZE, FPS, images(), CRF)
    write_json(directory / "truth.json", {
        "input_sha256": sha256(source), "frames": FRAMES, "fps": FPS, "resolution": SIZE, "crf": CRF,
        "ffmpeg": subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
        "cases": [asdict(case) for case in CASES],
    })


def scores(observed, expected):
    matches = observed & expected
    return {"tp": len(matches), "fp": len(observed - expected), "fn": len(expected - observed),
            "precision": len(matches) / len(observed) if observed else None,
            "recall": len(matches) / len(expected)}


def hits(result):
    return {(row["text"], frame) for row in result["detections"]
            for frame in range(row["first_frame"], row["last_frame"] + 1)}


def rank(result, wanted):
    plain = RulesClassifier(SearchProfile("coupon code", ("Q7M",)))
    contextual = RulesClassifier(SearchProfile("coupon code", ("Q7M",), ("batch", "order")))
    candidates = [(Candidate(row["text"], row["ocr_line"]), (row["text"], frame) in wanted)
                  for row in result["detections"] for frame in range(row["first_frame"], row["last_frame"] + 1)]
    reports = {}
    for name, classifier in (("plain", plain), ("with_negative_context", contextual)):
        positives = [classifier.score(candidate).score for candidate, valid in candidates if valid]
        negatives = [classifier.score(candidate).score for candidate, valid in candidates if not valid]
        pairs = len(positives) * len(negatives)
        reports[name] = (sum((p > n) + 0.5 * (p == n) for p in positives for n in negatives) / pairs
                         if pairs else None)
    return reports


def corpus(directory):
    source = directory / "difficult.mp4"
    truth = json.loads((directory / "truth.json").read_text(encoding="utf-8"))
    if sha256(source) != truth["input_sha256"]:
        raise ValueError("Video bytes differ from the corpus manifest.")
    return source, truth


def workspace_report(path, truth, runs):
    write_json(path, {"schema_version": 1, "corpus": "1080p60 · texto difícil",
                      "input_sha256": truth["input_sha256"], "platform": platform.platform(), "runs": runs})


def wanted_targets(truth):
    return [(row["text"], row["frame"], row["count"], row["blur"], True)
            for row in truth["cases"] if row["label"] == "COUPON"]


def measure(directory, name, engine, level, workers, cache_mib, detail):
    source, truth = corpus(directory)
    targets = wanted_targets(truth)
    expected = {(text, frame) for text, start, count, *_ in targets for frame in range(start, start + count)}
    output = directory / name
    config = {"mode": "all", "kind": "pattern", "pattern": PATTERN, "engines": engine,
              "level": level, "workers": workers, "reuse_cache_mib": cache_mib, "detail": detail}
    result = evaluate(source, output, config, truth["frames"], targets)
    decode = decode_only(source, truth["frames"], truth["resolution"][0])
    timestamps = decode.pop("pts")
    for row in result["detections"]:
        for prefix in ("", "first_", "last_"):
            assert (row[prefix + "pts"], row[prefix + "time_base"]) == timestamps[row[prefix + "frame"]]
    reference = {int(Path(name).stem): name for name in result["png_sha256"]}
    with decoded_video(source, lambda: None) as video:
        for index, frame in enumerate(video.frames):
            if index in reference:
                with Image.open(output / "frames" / reference[index]) as image:
                    assert image.tobytes() == display_image(frame).tobytes()
    pts_digest = hashlib.sha256(json.dumps(timestamps, separators=(",", ":")).encode()).hexdigest()
    metrics = result["metrics"]
    result.update(decode=decode, pts_sha256=pts_digest, accuracy=scores(hits(result), expected),
                  ranking=rank(result, expected), input_sha256=truth["input_sha256"],
                  platform=platform.platform(), python_version=platform.python_version(),
                  original_evidence_verified=len(reference),
                  commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    summary = {"configuration": name, "scope": "single", "run_seconds": metrics["seconds"],
               "analyzed": result["analyzed"], "original_frames": truth["frames"],
               "end_to_end_fps": metrics["frames_per_second"], "source_fps": truth["fps"],
               "accuracy": result["accuracy"], "cpu_seconds": metrics["scan_cpu_seconds"],
               "rss_bytes": metrics["process_peak_rss_bytes"], "first_detection_seconds": metrics["first_detection_seconds"],
               "decode_fps": decode["decode_fps"], "decode_rgb_fps": decode["decode_plus_rgb_fps"],
               "ocr_call_fps": result["ocr_fps_per_serial_call_time"], "gpu_percent": None}
    write_json(output / "detail.json", result)
    workspace_report(output / "workspace.json", truth, [summary])


def queue_measurement(directory):
    from tests.benchmark_application_queue import measure as measure_queue

    source, truth = corpus(directory)
    root = directory / "queue"
    sessions = []
    summaries = []
    for jobs in (1, 2):
        run = measure_queue(root / str(jobs), [source, source], jobs, mode="all", level="accurate",
                            engines="vision", kind="pattern", pattern=PATTERN)
        assert run["observed_overlap"] == (jobs == 2)
        assert all(job["frames"] == truth["frames"] for job in run["jobs"])
        sessions.append(run)
        summaries.append({
            "configuration": f"Vision preciso · cola de {jobs}", "scope": "aggregate",
            "source_fps": truth["fps"], "run_seconds": run["wall_seconds"], "original_frames": 2 * truth["frames"],
            "analyzed": sum(job["frames"] for job in run["jobs"]), "end_to_end_fps": run["analyzed_fps"],
            "cpu_seconds": run["process_cpu_seconds"], "rss_bytes": run["sampled_process_peak_rss_bytes"],
        })
    assert len({job["contract_sha256"] for run in sessions for job in run["jobs"]}) == 1
    write_json(root / "detail.json", {"input_sha256": truth["input_sha256"], "runs": sessions})
    workspace_report(root / "workspace.json", truth, summaries)


def compare_engines(directory):
    _, truth = corpus(directory)
    expected = {(text, frame) for text, start, count, *_ in wanted_targets(truth)
                for frame in range(start, start + count)}
    results = [json.loads((directory / engine / "detail.json").read_text(encoding="utf-8"))
               for engine in ("vision-accurate", "paddle-cpu")]
    if any(result["input_sha256"] != truth["input_sha256"] for result in results):
        raise ValueError("Both runs must use the recorded corpus.")
    vision, paddle = (hits(result) for result in results)
    write_json(directory / "verification.json", {
        "input_sha256": truth["input_sha256"],
        "candidates_in_either_engine": scores(vision | paddle, expected),
        "candidates_in_both_engines": scores(vision & paddle, expected),
    })



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--generate", action="store_true")
    action.add_argument("--queue", action="store_true")
    action.add_argument("--compare-engines", action="store_true")
    parser.add_argument("--name", default="vision-accurate")
    parser.add_argument("--engine", choices=("vision", "paddle"), default="vision")
    parser.add_argument("--level", choices=("accurate", "fast"), default="accurate")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--cache-mib", type=int, default=0)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args()
    if args.generate:
        generate(args.directory)
        return
    if args.queue:
        queue_measurement(args.directory)
        return
    if args.compare_engines:
        compare_engines(args.directory)
        return
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,59}", args.name):
        parser.error("--name requires a simple lowercase identifier")
    measure(args.directory, args.name, args.engine, args.level, args.workers, args.cache_mib, args.detail)


if __name__ == "__main__":
    main()
