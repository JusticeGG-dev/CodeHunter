import unittest
from fractions import Fraction

from codehunter.multimodal import search_text_observations
from codehunter.search import SearchProfile
from codehunter.subtitles import SubtitleObservation


class TestMultimodalText(unittest.TestCase):
    def test_description_uses_only_subtitle_overlapping_original_evidence(self):
        matched = SubtitleObservation(1, "spa", "La caja contiene café verde", 1300, Fraction(1, 1000),
                                      400, Fraction(5, 4), 0, None)
        untimed = SubtitleObservation(2, "spa", "Café tostado", None, None, None, None, 0, None)
        after = {"id": 2, "text": "VX4P-67HT", "ocr_line": "VX4P-67HT", "pts": 1700,
                 "time_base": "1/1000", "confidence": 0.94, "image": "19.png"}
        during = {**after, "id": 1, "text": "K7DX-83QP", "ocr_line": "K7DX-83QP", "pts": 1500, "image": "7.png"}
        profile = SearchProfile.from_mapping({"description": "Busca café"})
        items = search_text_observations({"detections": [after, during]}, iter((matched, untimed)), profile)

        self.assertEqual([(item["modality"], item["relevance"]) for item in items],
                         [("subtitle", 0.58), ("subtitle", 0.58), ("ocr", 0.24), ("ocr", 0.0)])
        self.assertEqual(items[2]["relevance_reasons"], ("context", "subtitle_context"))
        self.assertEqual(items[2]["context_subtitle"]["pts"], 1300)
        self.assertIs(items[2]["evidence"], during)
        self.assertIs(items[3]["evidence"], after)
        self.assertNotIn("context_subtitle", items[3])
        self.assertIsNone(items[1]["evidence"]["pts"])

    def test_literal_search_keeps_visual_match_and_original_evidence(self):
        profile = SearchProfile.from_mapping({"examples": ["K7DX-83QP"]})
        detection = {"id": 1, "text": "K7DX-83QP", "image": "9.png", "confidence": 0.7}
        match, = search_text_observations({"detections": [detection]}, (), profile)
        self.assertEqual(match["relevance"], 1)
        self.assertEqual(match["relevance_reasons"], ("example",))
        self.assertEqual(match["evidence"]["confidence"], 0.7)
