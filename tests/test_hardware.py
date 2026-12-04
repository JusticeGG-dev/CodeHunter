import json
import platform
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from codehunter.hardware import gpu_inventory, inventory, process_cpu_count
from codehunter.ocr_probe import run_probe
from codehunter.resources import ResourceBudget, suggested_budget


class TestHardware(unittest.TestCase):
    def test_native_inventory_reports_platform_cpu_and_memory(self):
        report = inventory()
        self.assertEqual(report["system"], platform.system())
        self.assertEqual(report["architecture"], platform.machine())
        self.assertGreater(report["logical_cpu_count"], 0)
        if report["system"] in {"Darwin", "Linux", "Windows"}:
            self.assertGreater(report["physical_memory_bytes"], 0)
        if report["process_cpu_count"] is not None:
            self.assertGreater(report["process_cpu_count"], 0)
        self.assertIn("libavcodec", report["ffmpeg_library_versions"])
        self.assertEqual(report["compiled_decoder_devices"], sorted(set(report["compiled_decoder_devices"])))

    def test_python_312_uses_affinity_when_available(self):
        with patch("codehunter.hardware.os", SimpleNamespace(sched_getaffinity=lambda pid: {0, 3})):
            self.assertEqual(process_cpu_count(), 2)
        with patch("codehunter.hardware.os", SimpleNamespace()):
            self.assertIsNone(process_cpu_count())

    def test_windows_inventory_handles_a_single_adapter(self):
        with patch("codehunter.hardware.command_output", return_value='{"Name":"Test GPU"}'):
            self.assertEqual(gpu_inventory("Windows"), [{"name": "Test GPU"}])

    def test_profile_is_conservative_when_hardware_is_unknown(self):
        gib = 1024**3
        self.assertEqual(suggested_budget(None, 64 * gib), ResourceBudget(1, 0))
        self.assertEqual(suggested_budget(4, 8 * gib), ResourceBudget(2, 64))
        self.assertEqual(suggested_budget(10, 16 * gib), ResourceBudget(4, 256))
        with self.assertRaises(ValueError):
            ResourceBudget(0, 0)

    def test_probe_never_promotes_a_missing_engine(self):
        with patch("codehunter.ocr_probe.ocr_available", return_value=False):
            self.assertEqual(run_probe("vision", None), {"probe": "unavailable"})
        with patch("codehunter.ocr_probe.ocr_available", return_value=True), patch(
            "codehunter.ocr_probe.subprocess.run", side_effect=subprocess.TimeoutExpired("probe", 60)
        ):
            self.assertEqual(run_probe("vision", None), {"probe": "timeout"})

    def test_cli_prints_a_json_report(self):
        output = subprocess.check_output([sys.executable, "-m", "codehunter.hardware"], text=True, timeout=15)
        self.assertEqual(json.loads(output)["system"], platform.system())
