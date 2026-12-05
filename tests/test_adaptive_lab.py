import unittest

from PIL import Image, ImageDraw

from codehunter.adaptive import AdaptiveEngine, VisualTextGate


class Recorder:
    def __init__(self, output):
        self.output = output
        self.sizes = []

    def analyze(self, image):
        self.sizes.append(image.size)
        return self.output(image) if callable(self.output) else self.output


class TestAdaptiveLab(unittest.TestCase):
    def test_empty_fast_still_verifies_motion_and_ages_followup(self):
        image = Image.new("RGB", (192, 108))
        flash = image.copy()
        draw = ImageDraw.Draw(flash)
        for x in range(66, 97, 3):
            draw.line((x, 35, x, 55), fill="white")
        empty = Recorder({})
        verifier = Recorder(lambda view: {"V8C": (0.9, "V8C")} if view.getbbox() else {})
        engine = AdaptiveEngine(empty, verifier, "visual")
        self.assertEqual(engine.analyze(image), {})
        self.assertEqual(engine.analyze(flash), {"V8C": (0.9, "V8C")})
        self.assertEqual(engine.analyze(image), {})
        self.assertEqual(engine.counts["audit"], 1)
        self.assertEqual(engine.counts["visual_change"], 1)
        self.assertEqual(engine.counts["visual_followup"], 1)
        self.assertEqual(engine.counts["empty_fast_with_hits"], 1)

    def test_periodic_full_audit_and_crops_keep_original_rapid_observations(self):
        image = Image.new("RGB", (192, 108))
        fast = Recorder({"F6P": (0.8, "fast")})
        precise = Recorder({"F6P": (0.95, "verified"), "S9G": (0.9, "additional")})
        engine = AdaptiveEngine(fast, precise, "regions")
        engine.analyze(image)
        changed = image.copy()
        for x in range(66, 99, 3):
            ImageDraw.Draw(changed).line((x, 35, x, 55), fill="white")
        self.assertEqual(engine.analyze(changed), {"F6P": (0.8, "fast"), "S9G": (0.9, "additional")})
        self.assertEqual(precise.sizes[0], image.size)
        self.assertLess(precise.sizes[1][0], image.width)
        self.assertLess(precise.sizes[1][1], image.height)
        gate = VisualTextGate()
        self.assertEqual(gate.region(image), (None, None))
