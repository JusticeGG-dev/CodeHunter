"""Run a local benchmark in its own killable process tree under a memory and time budget."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import signal
import subprocess
import time

import psutil

from codehunter.resource_monitor import ResourceLimits, ResourceMonitor


def terminate(child):
    try:
        root = psutil.Process(child.pid)
        tracked = [root, *root.children(recursive=True)]
    except psutil.NoSuchProcess:
        tracked = []
    method = "process_tree"
    if os.name == "posix":
        # The benchmark starts a new session. Its workers inherit this group.
        try:
            os.killpg(child.pid, signal.SIGTERM)
            method = "process_group"
        except ProcessLookupError:
            pass
        except PermissionError:
            pass
    if method == "process_tree":
        for process in tracked:
            try:
                process.terminate()
            except psutil.NoSuchProcess:
                pass
    try:
        child.wait(timeout=0.6)
    except subprocess.TimeoutExpired:
        pass
    _, remaining = psutil.wait_procs(tracked[1:], timeout=0.6)
    if method == "process_group" and (remaining or child.poll() is None):
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for process in remaining:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    if child.poll() is None:
        child.kill()
    child.wait(timeout=2)
    # An orphaned zombie has exited and holds no live memory.
    _, remaining = psutil.wait_procs(remaining, timeout=0.6)
    for process in remaining:
        try:
            if process.status() != psutil.STATUS_ZOMBIE:
                raise RuntimeError("The supervisor could not stop every tracked descendant.")
        except psutil.NoSuchProcess:
            continue
    return method


def guarded(command, limits, timeout_seconds, telemetry):
    initial = ResourceMonitor().capture()
    start = time.monotonic()
    stop = limits.stop_reason(initial)
    with telemetry.open("x", encoding="utf-8", buffering=1) as log:
        def record(**fields):
            log.write(json.dumps({"elapsed": time.monotonic() - start, **fields}) + "\n")

        record(event="preflight", sample=asdict(initial), limits=asdict(limits), stop_reason=stop)
        if stop:
            return 75
        child = None

        def interrupted(signum, _frame):
            raise InterruptedError(f"Received signal {signum}")

        previous = signal.signal(signal.SIGTERM, interrupted)
        try:
            child = subprocess.Popen(command, start_new_session=os.name == "posix")
            monitor = ResourceMonitor(pid=child.pid)
            monitor.swap_baseline = initial.swap_used_bytes
            while child.poll() is None:
                try:
                    sample = monitor.capture()
                except psutil.NoSuchProcess:
                    child.wait(timeout=2)
                    break
                decision = limits.stop_reason(sample)
                if time.monotonic() - start >= timeout_seconds:
                    decision = decision or "time_budget"
                record(event="sample", sample=asdict(sample), stop_reason=decision)
                if decision is not None:
                    method = terminate(child)
                    record(event="stopped", stop_reason=decision, returncode=child.returncode, termination=method)
                    return 75
                time.sleep(0.20)
            record(event="complete", returncode=child.returncode, tree_peak_rss_bytes=monitor.peak_tree_rss_bytes)
            return child.returncode
        except (KeyboardInterrupt, InterruptedError):
            if child is not None:
                terminate(child)
            record(event="stopped", stop_reason="operator_interrupt")
            return 130
        except BaseException:
            if child is not None:
                terminate(child)
            raise
        finally:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-resident-mib", type=int, default=1024)
    parser.add_argument("--min-available-mib", type=int, default=3072)
    parser.add_argument("--max-swap-growth-mib", type=int, default=64)
    parser.add_argument("--timeout-seconds", type=float, default=45)
    parser.add_argument("--telemetry", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not 0 < args.timeout_seconds <= 600:
        parser.error("Provide a command and a deadline of up to 600 seconds.")
    raise SystemExit(guarded(command, ResourceLimits(args.max_resident_mib, args.min_available_mib,
                                                    args.max_swap_growth_mib), args.timeout_seconds,
                              args.telemetry))
