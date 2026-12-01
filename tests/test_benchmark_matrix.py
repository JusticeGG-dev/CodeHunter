import unittest

from tests.benchmark_matrix import select_configuration


class TestConfigurationSelection(unittest.TestCase):
    def test_requires_result_parity_and_respects_the_largest_measured_rss(self):
        configurations = {
            "broken": {"parity": False, "medians": {"frames_per_second": 100},
                       "runs": [{"process_peak_rss_bytes": 100}]},
            "memory-spike": {"parity": True, "medians": {"frames_per_second": 50},
                             "runs": [{"process_peak_rss_bytes": 90}, {"process_peak_rss_bytes": 150}]},
            "slow": {"parity": True, "medians": {"frames_per_second": 10},
                     "runs": [{"process_peak_rss_bytes": 80}]},
            "fast": {"parity": True, "medians": {"frames_per_second": 20},
                     "runs": [{"process_peak_rss_bytes": 100}]},
        }
        self.assertEqual(select_configuration(configurations, 100), "fast")
        self.assertEqual(select_configuration(configurations, 90), "slow")
        self.assertIsNone(select_configuration(configurations, 79))
