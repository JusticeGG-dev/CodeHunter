import json
import platform
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from codehunter.hardware import inventory, process_cpu_count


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

    def test_cli_prints_a_json_report(self):
        output = subprocess.check_output([sys.executable, "-m", "codehunter.hardware"], text=True, timeout=15)
        self.assertEqual(json.loads(output)["system"], platform.system())
