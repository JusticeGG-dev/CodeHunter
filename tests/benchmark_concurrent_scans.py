"""Compare two exhaustive local scans in series and in parallel on Apple Vision."""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path


MEDIA = Path(__file__).parent / "media"
SAMPLE_SECONDS = 0.15
VARIANTS = ((1, 1), (2, 1), (2, 2))
GROUP_METRICS = ("wall_seconds", "analyzed_fps", "scan_cpu_seconds", "sampled_sum_peak_rss_bytes")


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def job_report(output, launched_after):
    result = json.loads((output / "results.json").read_text(encoding="utf-8"))
    metrics = result.pop("metrics")
    result.pop("workers")
    evidence = {path.name: sha256(path) for path in (output / "frames").glob("*.png")}
    contract = json.dumps({"result": result, "png_sha256": evidence}, sort_keys=True).encode()
    return {
        "launched_after_seconds": launched_after,
        "contract_sha256": hashlib.sha256(contract).hexdigest(),
        "frames": result["analyzed"],
        "detections": len(result["detections"]),
        "metrics": metrics,
    }


def combined_rss(processes):
    pids = ",".join(str(process.pid) for process in processes if process.poll() is None)
    if not pids:
        return 0
    usage = subprocess.run(["ps", "-p", pids, "-o", "rss="], capture_output=True, text=True)
    return sum(int(line.strip()) for line in usage.stdout.splitlines() if line.strip()) * 1024


def run_pair(output, parallel_jobs, workers, media_args):
    children = []
    launched = []
    peak_rss = 0
    load_at_start = os.getloadavg()
    started = time.perf_counter()
    try:
        for job in range(2):
            folder = output / f"job-{job + 1}"
            command = [sys.executable, "-m", "tests.benchmark", "all", str(folder),
                       "--workers", str(workers), *media_args]
            launched.append(time.perf_counter() - started)
            children.append(subprocess.Popen(command, stdout=subprocess.DEVNULL))
            if len(children) < parallel_jobs:
                continue
            while any(child.poll() is None for child in children):
                peak_rss = max(peak_rss, combined_rss(children))
                time.sleep(SAMPLE_SECONDS)
            for child in children:
                if child.returncode:
                    raise subprocess.CalledProcessError(child.returncode, child.args)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait()
    wall = time.perf_counter() - started
    if not peak_rss:
        raise RuntimeError("No RSS samples were captured.")

    reports = [job_report(output / f"job-{index}", launch) for index, launch in enumerate(launched, 1)]
    return {
        "wall_seconds": wall,
        "analyzed_fps": sum(report["frames"] for report in reports) / wall,
        "scan_cpu_seconds": sum(report["metrics"]["scan_cpu_seconds"] for report in reports),
        "sampled_sum_peak_rss_bytes": peak_rss,
        "load_average_at_start": load_at_start,
        "load_average_at_end": os.getloadavg(),
        "jobs": reports,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--truth", type=Path)
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("This benchmark requires Apple Vision on macOS.")
    if bool(args.video) != bool(args.truth):
        parser.error("--video and --truth must be used together.")
    if args.repeats < 1:
        parser.error("The repeat count must be positive.")
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("Use an empty output directory.")
    args.output.mkdir(parents=True, exist_ok=True)

    media_args = ["--video", str(args.video), "--truth", str(args.truth)] if args.video else []
    variants = {}
    for repeat in range(1, args.repeats + 1):
        for jobs, workers in VARIANTS:
            label = f"jobs-{jobs}-workers-{workers}"
            runs = variants.setdefault(label, [])
            runs.append(run_pair(args.output / label / str(repeat), jobs, workers, media_args))
    contracts = {job["contract_sha256"] for runs in variants.values() for run in runs for job in run["jobs"]}
    report = {
        "source_sha256": sha256(args.video or MEDIA / "flashes-1080p.mp4"),
        "truth_sha256": sha256(args.truth or MEDIA / "truth.json"),
        "platform": platform.platform(),
        "rss_sample_interval_seconds": SAMPLE_SECONDS,
        "repeats": args.repeats,
        "parity": len(contracts) == 1,
        "configurations": {
            label: {
                "runs": runs,
                "medians": {key: statistics.median(run[key] for run in runs) for key in GROUP_METRICS},
            }
            for label, runs in variants.items()
        },
    }
    path = args.output / "comparison.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(path)
    return 0 if report["parity"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
