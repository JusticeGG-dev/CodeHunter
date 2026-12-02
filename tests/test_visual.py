import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

from codehunter.acquisition import Cancelled
from codehunter.decoding import decoded_video, display_image
from codehunter.visual import ImageReference, ObjectDetection, scan_objects
from tests.test_codehunter import VIDEO


class TestVisual(unittest.TestCase):
    def test_reference_matches_resizing_and_mild_brightness_changes(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "reference.png"
            scene = Image.new("RGB", (256, 150), "navy")
            drawing = ImageDraw.Draw(scene)
            drawing.ellipse((9, 15, 117, 128), fill="yellow")
            drawing.rectangle((155, 30, 240, 119), fill="white")
            scene.save(path)
            engine = ImageReference(path)
            exact, = engine.detect(scene)
            adapted, = engine.detect(ImageEnhance.Brightness(scene.resize((512, 300))).enhance(0.90))
            self.assertEqual((exact.score, exact.box), (1.0, (0.0, 0.0, 1.0, 1.0)))
            self.assertLess(adapted.score, exact.score)
            self.assertFalse(engine.detect(scene.transpose(Image.Transpose.FLIP_LEFT_RIGHT)))
            self.assertFalse(engine.detect(Image.new("RGB", scene.size, "green")))

    def test_object_evidence_keeps_original_frame_and_timestamp(self):
        class FixtureEngine:
            name = "fixture"

            def detect(self, image):
                return [ObjectDetection("person", 0.9, (0.25, 0.25, 0.5, 0.5))]

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            output = root / "objects"
            reference = root / "original.png"
            with decoded_video(VIDEO, lambda: None) as video:
                frame = next(video.frames)
                timestamp = (frame.pts, str(frame.time_base))
                display_image(frame).save(reference)
            result = scan_objects(VIDEO, output, FixtureEngine(), max_frames=1)
            first, = result["observations"]
            self.assertEqual((result["frames_analyzed"], result["coverage_limited"]), (1, True))
            self.assertEqual((first["pts"], first["time_base"]), timestamp)
            self.assertEqual((output / "frames" / first["image"]).read_bytes(), reference.read_bytes())
            saved = json.loads((output / "objects.json").read_text())
            self.assertEqual(saved["observations"][0]["objects"][0]["box"], [0.25, 0.25, 0.5, 0.5])
            with self.assertRaises(ValueError):
                scan_objects(VIDEO, output, FixtureEngine(), max_frames=1)

    def test_cancelled_scan_cleans_staged_frames(self):
        class InterruptedEngine:
            name = "fixture"

            def detect(self, image):
                raise Cancelled

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(Cancelled):
                scan_objects(VIDEO, root / "cancelled", InterruptedEngine(), max_frames=1)
            self.assertEqual(list(root.iterdir()), [])
