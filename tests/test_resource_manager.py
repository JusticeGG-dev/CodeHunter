"""Small controls for resource pressure, the process tree and preserved evidence."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from codehunter.core import scan, settings
from codehunter.resource_monitor import MIB, ResourceLimits, ResourceMonitor, ResourceSample
from codehunter.resources import resource_profile
from codehunter.results import read_json
from codehunter.web import Jobs
from tests.test_portable_evidence import FixtureEngine
from tests.test_portable_workspace import short_video
from tests.resource_guard import guarded


HEALTHY = ResourceSample(100 * MIB, 60 * MIB, 52_000 * MIB, 2, 20, 16_384 * MIB, 6000 * MIB, 1024 * MIB, 0, "normal")
LIMITS = ResourceLimits(800, 2000, 100)


class FakeMonitor:
    sample = HEALTHY
    peak_tree_rss_bytes = HEALTHY.tree_rss_bytes

    def start(self, callback):
        self.callback = callback

    def close(self):
        pass

    def publish(self, sample):
        self.sample = sample
        self.callback()


def wait_for(jobs, folder, state):
    limit = time.monotonic() + 8
    while time.monotonic() < limit:
        current = jobs.status(folder)
        if current["state"] == state:
            return current
        if current["state"] in ("failed", "cancelled", "done"):
            raise AssertionError(current)
        time.sleep(0.01)
    raise AssertionError(jobs.status(folder))


class ResourceManagerTests(unittest.TestCase):
    def test_virtual_reservation_does_not_count_as_resident_memory(self):
        self.assertIsNone(LIMITS.stop_reason(HEALTHY))
        for changes, reason in [
            ({"tree_rss_bytes": 800 * MIB}, "tree_rss"),
            ({"swap_growth_bytes": 100 * MIB}, "swap_growth"),
            ({"ram_available_bytes": 1999 * MIB}, "available_memory"),
            ({"pressure": "warning"}, "memory_pressure"),
        ]:
            with self.subTest(reason=reason):
                self.assertEqual(LIMITS.stop_reason(replace(HEALTHY, **changes)), reason)
        self.assertEqual(LIMITS.stop_reason(None), "telemetry_unavailable")
        self.assertTrue(LIMITS.limited_headroom(replace(HEALTHY, tree_rss_bytes=610 * MIB)))
        self.assertFalse(LIMITS.limited_headroom(HEALTHY))

    def test_profiles_bound_memory_and_cache_by_host_capacity(self):
        eco, eco_limits = resource_profile("eco", 16_384 * MIB)
        balanced, balanced_limits = resource_profile("balanced", 16_384 * MIB)
        performance, performance_limits = resource_profile("performance", 4096 * MIB)
        self.assertLess(eco.workers, balanced.workers)
        self.assertLess(balanced.workers, performance.workers)
        self.assertLess(eco_limits.max_rss_mib, balanced_limits.max_rss_mib)
        self.assertEqual(performance_limits.max_rss_mib, 1024)
        self.assertEqual(eco.cache_mib, 0)

    def test_process_tree_counts_a_live_child(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"]) as child:
            try:
                monitor = ResourceMonitor()
                snapshot = monitor.capture()
                self.assertGreaterEqual(snapshot.processes, 2)
                self.assertGreater(snapshot.tree_rss_bytes, snapshot.root_rss_bytes)
            finally:
                child.terminate()

    def test_strict_guard_terminates_the_process_on_warning(self):
        processes = []

        class Watch:
            def __init__(self, pid=None):
                self.pid = pid
                if pid is not None:
                    processes.append(pid)

            def capture(self):
                return (HEALTHY if self.pid is None else replace(HEALTHY, pressure="warning"))

        with tempfile.TemporaryDirectory() as name, patch("tests.resource_guard.ResourceMonitor", new=Watch):
            path = Path(name) / "samples.jsonl"
            command = [sys.executable, "-c", "import time; time.sleep(20)"]
            self.assertEqual(guarded(command, LIMITS, 5, path), 75)
            last = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(last["stop_reason"], "memory_pressure")
            self.assertEqual(last["event"], "stopped")
            import psutil
            self.assertFalse(psutil.pid_exists(processes[0]))

    def test_pressure_pauses_and_reopens_a_job_without_replacing_its_evidence(self):
        monitor = FakeMonitor()
        ready = threading.Event()
        release = threading.Event()
        first = True

        def controlled(source, output, config, progress, **options):
            def progress_hook(decoded, analyzed, *values):
                progress(decoded, analyzed, *values)
                if first and analyzed == 1:
                    ready.set()
                    if not release.wait(5):
                        raise RuntimeError("The test did not release its first frame.")
            return scan(source, output, config, progress_hook, engine=FixtureEngine(), **options)

        with tempfile.TemporaryDirectory() as name, patch("codehunter.web.scan", new=controlled):
            root = Path(name)
            jobs = Jobs(root, monitor=monitor, limits=LIMITS)
            config = settings({"kind": "text", "workers": 1})
            try:
                folder, job = jobs.create("Guarded clip", config, "queued")
                short_video(folder / "source.mp4")
                (folder / "source.mp4").replace(folder / "source")
                monitor.publish(replace(HEALTHY, pressure="warning"))
                jobs.enqueue(folder, job)
                self.assertEqual(jobs.status(folder)["state"], "queued")
                self.assertEqual(jobs.resource_status()["admission_blocked"], "memory_pressure")
                monitor.publish(HEALTHY)
                self.assertTrue(ready.wait(5))
                monitor.publish(replace(HEALTHY, pressure="warning"))
                release.set()
                stopped = wait_for(jobs, folder, "paused")
                self.assertEqual(stopped["pause_reason"], "memory_pressure")
                self.assertTrue(stopped["resumable"])
                archive = folder / "paused-evidence" / stopped["paused_evidence"][0]["id"]
                original = (archive / "frames" / "0.png").read_bytes()
                evidence = read_json(archive / "partial.json")["detections"]
                self.assertEqual(evidence[0]["pts"], 0)
                with self.assertRaisesRegex(ValueError, "memoria"):
                    jobs.resume(folder)
            finally:
                release.set()
                jobs.shutdown()
            first = False
            monitor.publish(HEALTHY)
            recovered = Jobs(root, monitor=monitor, limits=LIMITS)
            try:
                self.assertEqual(recovered.status(folder)["state"], "paused")
                self.assertEqual(recovered.resume(folder), "queued")
                completed = wait_for(recovered, folder, "done")
                self.assertEqual(completed["analyzed"], 8)
                self.assertEqual((archive / "frames" / "0.png").read_bytes(), original)
                self.assertEqual((folder / "frames" / "0.png").read_bytes(), original)
            finally:
                recovered.shutdown()
