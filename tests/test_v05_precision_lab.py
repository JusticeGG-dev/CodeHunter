"""Contracts for the experimental precision review."""
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageFont

from tests import benchmark_v05_dynamic as dynamic
from tests.benchmark_v05_precision_errors import category, context_score
from tests.benchmark_v05_precision_matrix import ranking


class PrecisionReview(unittest.TestCase):
    def test_long_text_keeps_its_last_glyph_and_fits_the_frame(self):
        case = {"text": "M3C", "label": "COUPON", "font_px": 41, "blur": 0, "x": 400, "y": 120}
        card = dynamic.render_card(case, (600, 200))
        font = ImageFont.load_default(size=41)
        left, _, right, _ = font.getbbox("COUPON M3C")
        self.assertGreater(card.width, 256)
        self.assertGreaterEqual(card.width, right - left + 16)
        self.assertLessEqual(case["x"] + case["width"], 600)
        self.assertLessEqual(case["y"] + case["height"], 200)

    def test_annotations_survive_the_transition_between_background_clips(self):
        @contextmanager
        def fake_video(color, checkpoint):
            yield SimpleNamespace(frames=(Image.new("RGB", (314, 89), color) for _ in range(60)))

        with (patch.object(dynamic, "SIZE", (300, 75)), patch.object(dynamic, "FPS", 1),
              patch.object(dynamic, "decoded_video", new=fake_video),
              patch.object(dynamic, "display_image", new=lambda image: image)):
            case = {"text": "D4U", "label": "COUPON", "font_px": 15, "blur": 0,
                    "frame": 59, "count": 2, "x": 0, "y": 0}
            colors = [image.getpixel((1, 1)) for n, image in enumerate(
                dynamic.fixture_frames(["black", "red"], [case], 62)) if n >= 58]
        self.assertEqual((0, 0, 0), colors[0])
        self.assertNotEqual((0, 0, 0), colors[1])
        self.assertNotEqual((255, 0, 0), colors[2])
        self.assertEqual((255, 0, 0), colors[3])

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
