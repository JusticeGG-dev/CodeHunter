import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from codehunter.benchmark_lab import MAX_REPORT_BYTES, load_reports, validate_report
from tests.test_portable_workspace import native_workspace


def example_report():
    return {
        "schema_version": 1, "corpus": "Clips locales", "platform": "macOS arm64", "input_sha256": "a" * 64,
        "runs": [{"configuration": "Vision preciso", "scope": "single", "source_fps": 60,
                  "run_seconds": 2, "end_to_end_fps": 48, "original_frames": 96, "analyzed": 96,
                  "accuracy": {"tp": 8, "fp": 2, "fn": 4, "precision": 1}, "gpu_percent": None}],
    }


class TestBenchmarkLab(unittest.TestCase):
    def test_metrics_keep_missing_gpu_and_compute_accuracy(self):
        run = validate_report(example_report())["runs"][0]
        self.assertIsNone(run["gpu_percent"])
        self.assertEqual(run["accuracy"]["precision"], 0.8)
        self.assertAlmostEqual(run["accuracy"]["recall"], 2 / 3)
        for key, value in (("analyzed", 97), ("run_seconds", 0), ("end_to_end_fps", float("inf")),
                           ("original_frames", True), ("scope", "fastest"), ("gpu_percent", 101),
                           ("verification_frames", 97), ("empty_fast_verified", 5),
                           ("repeat_count", 0), ("experimental", "true")):
            with self.subTest(key=key):
                report = example_report()
                report["runs"][0][key] = value
                with self.assertRaises(ValueError):
                    validate_report(report)

    def test_separates_ocr_reuse_and_total_throughput(self):
        report = example_report()
        run = report["runs"][0]
        run.update(ocr_frames=12, reused_frames=84, ocr_wall_fps=99)
        checked = validate_report(report)["runs"][0]
        self.assertEqual(checked["ocr_wall_fps"], 6)
        self.assertEqual(checked["end_to_end_fps"], 48)
        for bad in (12, 84.5, None):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "sumar los analizados"):
                run["reused_frames"] = bad
                validate_report(report)
        run.update(reused_frames=84, run_seconds=5e-324)
        with self.assertRaisesRegex(ValueError, "Rendimiento de OCR derivado inválido"):
            validate_report(report)

    def test_report_size_and_count_are_bounded(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "oversized.json"
            path.write_bytes(b" " * (MAX_REPORT_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "64 KiB"):
                load_reports([path])
            with self.assertRaisesRegex(ValueError, "16 informes"):
                load_reports([path] * 17)

    def test_local_workspace_exposes_only_configured_summary_fields(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            path = root / "report.json"
            report = example_report()
            report["source_path"] = "/private/clip.mp4"
            report["runs"][0]["raw_detections"] = ["private-text"]
            path.write_text(json.dumps(report), encoding="utf-8")
            with native_workspace(root, server_args=("--benchmark-report", str(path))) as origin:
                with urlopen(origin + "/benchmarks", timeout=5) as response:
                    self.assertEqual(json.load(response), [validate_report(report)])
                request = Request(origin + "/benchmarks", headers={"Origin": "https://example.test"})
                with self.assertRaises(HTTPError) as rejected:
                    urlopen(request, timeout=5)
                self.assertEqual(rejected.exception.code, 403)
