import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

from codehunter.mcp import AnalysisAccess, load_sources


class TestMCPPermissions(unittest.TestCase):
    def test_operator_configuration_requires_unique_https_sources(self):
        with tempfile.TemporaryDirectory() as name:
            mapping = Path(name) / "sources.json"
            mapping.write_text('{"camera":"https://example.test/stream.m3u8"}')
            self.assertEqual(load_sources(mapping), {"camera": "https://example.test/stream.m3u8"})
            for value in ('{"camera":"http://example.test"}', '{"camera":"https://user@example.test"}',
                          '{"camera":"https://example.test","camera":"https://other.example.test"}',
                          '{"camera":{"url":"https://example.test"}}'):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    mapping.write_text(value)
                    load_sources(mapping)

    def test_explicit_alias_and_session_only_cancellation(self):
        client = Mock()
        client.import_url.return_value = "a" * 32
        client.cancel.return_value = {"state": "cancelled"}
        url = "https://example.test/video.m3u8?access=private"
        access = AnalysisAccess(client, {"camera": url}, max_submissions=1, allow_cancel=True)
        self.assertNotIn(url, str(access.list_sources()))
        with self.assertRaises(ValueError):
            access.submit("camera", False, "vision")
        with self.assertRaises(ValueError):
            access.submit(url, True, "vision")
        client.import_url.assert_not_called()
        identifier = access.submit("camera", True, "paddle")["job_id"]
        client.import_url.assert_called_once_with(url, authorized=True, acquisition="stream", source_type="direct",
                                              same_origin=True, engines="paddle")
        with self.assertRaises(ValueError):
            access.cancel("b" * 32, True)
        with self.assertRaises(ValueError):
            access.cancel(identifier, False)
        self.assertEqual(access.cancel(identifier, True), {"state": "cancelled"})
        with self.assertRaises(ValueError):
            access.submit("camera", True, "paddle")

    def test_concurrent_submission_reserves_its_budget_once(self):
        client = Mock()
        client.import_url.return_value = "a" * 32
        access = AnalysisAccess(client, {"camera": "https://example.test/stream.m3u8"}, max_submissions=1, allow_cancel=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(access.submit, "camera", True, "paddle") for _ in range(2)]
        self.assertEqual(sum(future.exception() is None for future in attempts), 1)
        client.import_url.assert_called_once()
        with self.assertRaises(ValueError):
            access.cancel("a" * 32, True)
