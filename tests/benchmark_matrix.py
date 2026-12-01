"""Reproduce the exhaustive worker and reuse comparison on Apple Vision."""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
from pathlib import Path

from codehunter.hardware import inventory


MEDIA = Path(__file__).parent / "media"
METRICS = ("seconds", "frames_per_second", "ocr_frames_per_second", "scan_cpu_seconds", "process_peak_rss_bytes")
PARITY_FIELDS = (
    "decoded", "analyzed", "missing_pts", "corrupt_frames", "undated_analyzed",
    "duration_ms", "last_ms", "video_stream", "timeline_origin", "detections",
)


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def compare_run(output, stress, workers, reuse):
    command = [sys.executable, "-m", "tests.benchmark", "all", str(output), "--workers", str(workers)]
    if stress:
        command.append("--stress")
    if reuse:
        command.append("--reuse-identical")
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    summary = json.loads((output / "benchmark.json").read_text())
    results = json.loads((output / "results.json").read_text())
    evidence = {image.name: sha256(image) for image in (output / "frames").glob("*.png")}
    contract = {key: results[key] for key in PARITY_FIELDS}
    contract.update(search=results.get("search"), png_sha256=evidence)
    return {
        **{key: summary[key] for key in METRICS},
        "decoded": summary["decoded"],
        "ocr_frames": summary["ocr_frames"],
        "reused_frames": summary["reused_frames"],
        "latency": summary["latency"],
        "contract_sha256": hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest(),
    }


def bench_fixture(output, stress, repeats, variants):
    baseline = None
    results = {}
    for workers, reuse in variants:
        label = f"workers-{workers}" + ("-reuse" if reuse else "")
        runs = [compare_run(output / f"{label}-{repeat}", stress, workers, reuse)
                for repeat in range(1, repeats + 1)]
        if baseline is None:
            baseline = runs[0]["contract_sha256"]
        results[label] = {
            "workers": workers,
            "reuse_identical": reuse,
            "parity": all(run["contract_sha256"] == baseline for run in runs),
            "medians": {key: statistics.median(run[key] for run in runs) for key in METRICS},
            "runs": runs,
        }
    return results


def select_configuration(configurations, rss_budget_bytes):
    eligible = {}
    for label, result in configurations.items():
        measured_peak = max(run["process_peak_rss_bytes"] for run in result["runs"])
        if result["parity"] and measured_peak <= rss_budget_bytes:
            eligible[label] = (result["medians"]["frames_per_second"], -measured_peak)
    return max(eligible, key=eligible.__getitem__, default=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--include-reuse", action="store_true")
    parser.add_argument("--max-rss-mib", type=int, help="Suggest a measured configuration within this peak RSS budget.")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("This benchmark requires Apple Vision on macOS.")
    if args.repeats < 1:
        parser.error("The repeat count must be positive.")
    if args.max_rss_mib is not None and args.max_rss_mib < 1:
        parser.error("The peak RSS budget must be positive.")
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("Use an empty directory for a fresh measurement.")
    args.output.mkdir(parents=True, exist_ok=True)

    variants = [(workers, False) for workers in (1, 2, 4)]
    if args.include_reuse:
        variants.append((1, True))
    rss_budget_bytes = None if args.max_rss_mib is None else args.max_rss_mib * 1024**2
    fixtures = {}
    for filename, stress in (("flashes-1080p.mp4", False), ("stress-720p.mp4", True)):
        configurations = bench_fixture(args.output / Path(filename).stem, stress, args.repeats, variants)
        fixtures[filename] = {
            "input_sha256": sha256(MEDIA / filename),
            "configurations": configurations,
        }
        if rss_budget_bytes is not None:
            fixtures[filename]["recommended_configuration"] = select_configuration(configurations, rss_budget_bytes)
    parity = all(variant["parity"] for fixture in fixtures.values() for variant in fixture["configurations"].values())
    report = {"host": inventory(), "repeats": args.repeats, "rss_budget_bytes": rss_budget_bytes,
              "fixtures": fixtures, "parity": parity}
    path = args.output / "comparison.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(path)
    return 0 if parity else 1


if __name__ == "__main__":
    raise SystemExit(main())
