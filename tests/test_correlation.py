import unittest
from fractions import Fraction

from codehunter.correlation import correlate_subtitles
from codehunter.subtitles import SubtitleObservation


class TestSubtitleCorrelation(unittest.TestCase):
    def test_exact_boundaries_and_original_evidence_order(self):
        start = 137500
        cue = SubtitleObservation(1, "spa", "Texto", start, Fraction(1, 100000), 37500,
                                  Fraction(5, 4), 0, None)
        frames = [
            {"id": 4, "pts": 175000, "time_base": "1/100000"},
            {"id": 2, "pts": 1375, "time_base": "1/1000"},
            {"id": 3, "pts": 174999, "time_base": "1/100000"},
            {"id": 1, "pts": 137499, "time_base": "1/100000"},
            {"id": 5, "pts": None, "time_base": None},
        ]
        result = {"detections": frames}
        self.assertEqual(list(correlate_subtitles(result, [cue])), [(2, cue), (3, cue)])
        self.assertEqual([frame["id"] for frame in result["detections"]], [4, 2, 3, 1, 5])

    def test_relative_display_interval_and_untimed_subtitle(self):
        displayed = SubtitleObservation(1, None, "Texto", 200, Fraction(1, 1000), 200,
                                        None, 25, 50)
        unknown = SubtitleObservation(1, None, "Otro", None, None, None, None, 0, 100)
        result = {"detections": [
            {"id": index, "pts": stamp, "time_base": "1/1000"}
            for index, stamp in enumerate((220, 225, 250), start=1)
        ]}
        self.assertEqual(list(correlate_subtitles(result, [unknown, displayed])), [(2, displayed)])
