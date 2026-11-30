import unittest
from unittest.mock import patch

from tests.job_wait import wait_for_job


class TestIntegrationWait(unittest.TestCase):
    def test_slow_progress_can_finish(self):
        queued = {"state": "queued"}
        analyzing = {"state": "analyzing", "decoded": 1}
        done = {"state": "done", "decoded": 8}
        with patch("tests.job_wait.time") as clock:
            clock.monotonic.side_effect = [0, 0, 30, 60]
            result, phases = wait_for_job(iter([queued, analyzing, done]).__next__, timeout=90)
        self.assertEqual(result, done)
        self.assertEqual(phases, {"queued": 0, "analyzing": 30, "done": 60})

    def test_stalled_work_fails_before_its_total_deadline(self):
        state = {"state": "analyzing", "decoded": 65, "analyzed": 65}
        with patch("tests.job_wait.time") as clock:
            clock.monotonic.side_effect = [0, 0, 45]
            with self.assertRaisesRegex(AssertionError, "no progress.*65"):
                wait_for_job(lambda: state, timeout=120)

    def test_progress_does_not_extend_total_deadline(self):
        statuses = iter({"state": "analyzing", "decoded": count} for count in range(3))
        with patch("tests.job_wait.time") as clock:
            clock.monotonic.side_effect = [0, 0, 40, 80]
            with self.assertRaisesRegex(AssertionError, "total deadline"):
                wait_for_job(statuses.__next__, timeout=80)
