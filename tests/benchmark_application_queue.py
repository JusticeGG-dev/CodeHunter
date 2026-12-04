"""Measure two exhaustive analyses through CodeHunter's real HTTP queue."""
import argparse
import hashlib
import json
import platform
import subprocess
import threading
import time
from pathlib import Path

from tests.test_streaming import App, fixture_origin


def process_sample(pid):
    rss, cpu = subprocess.check_output(
        ["ps", "-p", str(pid), "-o", "rss=,time="], text=True,
    ).split()
    cpu_seconds = 0.0
    for field in cpu.split(":"):
        cpu_seconds = cpu_seconds * 60 + float(field)
    return int(rss) * 1024, cpu_seconds


def measure(directory, videos, parallel_jobs, **job_options):
    directory.mkdir(parents=True)
    with fixture_origin(directory, {}) as (origin, cert):
        app = App(origin, cert, directory, parallel_jobs=parallel_jobs)
        done = threading.Event()
        samples = []

        def sample():
            while not done.is_set():
                samples.append(process_sample(app.process.pid)[0])
                done.wait(0.15)

        monitor = threading.Thread(target=sample)
        monitor.start()
        try:
            _, cpu_before = process_sample(app.process.pid)
            started = time.monotonic()
            ids = [app.local(video, **job_options) for video in videos]
            overlap = False
            while True:
                states = [app.get(f"/jobs/{job}")["state"] for job in ids]
                overlap |= states == ["analyzing", "analyzing"]
                if states == ["done", "done"]:
                    break
                if any(state in {"failed", "cancelled"} for state in states):
                    raise RuntimeError([app.get(f"/jobs/{job}") for job in ids])
                if time.monotonic() - started > 240:
                    raise TimeoutError(states)
                time.sleep(0.1)
            wall = time.monotonic() - started
            _, cpu_after = process_sample(app.process.pid)
            measurements = []
            for job in ids:
                result = app.result(job)
                metrics = result.pop("metrics")
                hashes = {image.name: hashlib.sha256(image.read_bytes()).hexdigest()
                          for image in (app.data / job / "frames").glob("*.png")}
                contract = json.dumps([result, hashes], sort_keys=True).encode()
                measurements.append({
                    "contract_sha256": hashlib.sha256(contract).hexdigest(),
                    "frames": result["analyzed"],
                    "detections": len(result["detections"]),
                    "metrics": metrics,
                })
            return {
                "parallel_jobs": parallel_jobs, "observed_overlap": overlap,
                "wall_seconds": wall, "process_cpu_seconds": cpu_after - cpu_before,
                "sampled_process_peak_rss_bytes": max(samples),
                "analyzed_fps": sum(job["frames"] for job in measurements) / wall,
                "jobs": measurements,
            }
        finally:
            done.set()
            monitor.join()
            app.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("videos", type=Path, nargs=2)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    inputs = []
    for path in args.videos:
        with path.open("rb") as video:
            inputs.append({"name": path.name, "sha256": hashlib.file_digest(video, "sha256").hexdigest()})
    args.output.mkdir(parents=True)
    results = []
    for repeat in range(1, args.repeats + 1):
        for parallel_jobs in (1, 2):
            run = measure(args.output / f"{repeat}-jobs-{parallel_jobs}", args.videos, parallel_jobs)
            assert run["observed_overlap"] == (parallel_jobs == 2), run
            results.append(run)
            print(f"{repeat} / {parallel_jobs}: {run['wall_seconds']:.2f} s", flush=True)
    parity = all(len({run["jobs"][index]["contract_sha256"] for run in results}) == 1 for index in range(2))
    report = {"platform": platform.platform(), "python": platform.python_version(), "inputs": inputs,
              "parity": parity, "repeat_count": args.repeats, "runs": results}
    (args.output / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    assert parity


if __name__ == "__main__":
    main()
