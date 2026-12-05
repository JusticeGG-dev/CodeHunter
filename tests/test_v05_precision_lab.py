"""Contracts for the experimental precision review."""
import unittest

from tests.benchmark_v05_precision_errors import category, context_score
from tests.benchmark_v05_precision_matrix import ranking


class PrecisionReview(unittest.TestCase):
    def test_explicit_negative_stays_low_when_another_reader_omits_the_context(self):
        combined = [("vision", "BATCH T5R"), ("paddle", "T5R")]
        self.assertLessEqual(context_score("T5R", combined), 0.25)
        self.assertGreater(context_score("T5R", [("vision", "Voucher T5R")]), 0.25)
        self.assertEqual(context_score("T5R", [("vision", "T5R")]), context_score("T5R", [("vision", "T5R")] * 2))

    def test_review_preserves_all_original_code_frame_pairs(self):
        reports = {
            "precise": {"detections": [
                {"text": "B6T", "first_frame": 2, "last_frame": 3, "ocr_line": "BATCH B6T"},
                {"text": "W7N", "first_frame": 4, "last_frame": 4, "ocr_line": "COUPON W7N"},
            ]},
            "paddle": {"detections": [
                {"text": "B6T", "first_frame": 2, "last_frame": 2, "ocr_line": "B6T"},
            ]},
        }
        results = ranking(reports, {("W7N", 4)})
        ranked = results["context_and_engine_agreement"]["ordered"]
        self.assertEqual({("B6T", 2), ("B6T", 3), ("W7N", 4)}, {(row["text"], row["frame"]) for row in ranked})
        self.assertEqual("W7N", ranked[0]["text"])

    def test_diagnostics_distinguish_missed_region_from_wrong_read(self):
        target = ("F5J", 67)
        self.assertEqual("not_localized_at_original_scale", category(target, set(), False, {"F5J"}, set()))
        self.assertEqual("localized_but_not_transcribed", category(target, set(), True, {"F5J"}, set()))
        self.assertEqual("one_character_substitution", category(target, {"F5I"}, True, {"F5J"}, {"F5I"}))
