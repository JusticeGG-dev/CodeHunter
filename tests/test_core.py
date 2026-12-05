"""Regression coverage for engine composition and exhaustive frame accounting."""
import hashlib
import tempfile
import unittest
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from codehunter.core import EngineRegistry, scan, settings
from codehunter.decoding import Video
from codehunter.reuse import PixelReuseCache


def frames(spec):
    @contextmanager
    def decode(source, checkpoint):
        def samples():
            for color, pts in spec:
                checkpoint()
                image = Image.new("RGB", (6, 4), color)
                yield SimpleNamespace(pts=pts, time_base=Fraction(1, 10), rotation=0,
                                      is_corrupt=False, to_image=lambda: image)
        yield Video(samples(), 0, 500, Fraction(0))
    return patch("codehunter.scan.decoded_video", decode)


def evidence_hashes(output):
    return {image.name: hashlib.sha256(image.read_bytes()).hexdigest()
            for image in (output / "frames").iterdir()}


class TestCore(unittest.TestCase):
    def test_automatic_ocr_selection_resolves_installed_engine_before_analysis(self):
        from codehunter.engines import recommended_ocr

        scenarios = (
            ("darwin", {"Vision", "Quartz", "objc", "paddle", "paddleocr"}, "vision"),
            ("darwin", {"Vision", "paddle", "paddleocr"}, "paddle"),
            ("linux", {"Vision", "Quartz", "objc", "paddle", "paddleocr"}, "paddle"),
            ("win32", {"paddle", "paddleocr"}, "paddle"),
            ("linux", {"paddleocr"}, None),
        )
        for platform, available, expected in scenarios:
            with (self.subTest(platform=platform, available=available),
                  patch("codehunter.engines.sys.platform", platform),
                  patch("codehunter.engines.find_spec", side_effect=lambda name: True if name in available else None)):
                self.assertEqual(recommended_ocr(), expected)
                if expected is None:
                    with self.assertRaisesRegex(ValueError, "No hay un motor"):
                        settings({"engines": "auto"})
                else:
                    self.assertEqual(settings({"engines": "auto"})["engines"], [expected])
        self.assertEqual(settings({})["engines"], ["vision"])


    def test_parallel_composition_and_pixel_reuse_preserve_samples(self):
        class Engine:
            def __init__(self, secondary):
                self.secondary = secondary

            def analyze(self, image):
                blue = image.getpixel((0, 0))[2] > 0
                if self.secondary:
                    return {"K7DX-83QP": (0.9, "otro K7DX-83QP"), "P4TX-46PP": (0.8, "P4TX-46PP")}
                return {} if blue else {"K7DX-83QP": (0.5, "K7DX-83QP")}

        registry = EngineRegistry()
        registry.register("primero", lambda *_: Engine(False), reusable=True)
        registry.register("segundo", lambda *_: Engine(True), reusable=True)
        spec = [("blue", 0), ("blue", 1), ("red", 2), ("red", 3), ("green", 4)]
        with tempfile.TemporaryDirectory() as tmp, frames(spec):
            strict = Path(tmp) / "strict"
            cached = Path(tmp) / "cached"
            config = {"engines": ["primero", "segundo"]}
            original = scan(None, strict, config, registry=registry)
            reused = scan(None, cached, dict(config, workers=2, reuse_identical=True), registry=registry)
            self.assertEqual(reused["detections"], original["detections"])
            self.assertEqual(evidence_hashes(strict), evidence_hashes(cached))
            self.assertEqual((reused["analyzed"], reused["ocr_frames"], reused["reused_frames"]), (5, 3, 2))
            self.assertEqual(original["ocr_frames"], 5)
            prefetched = Path(tmp) / "prefetched"
            result = scan(None, prefetched, dict(config, workers=2, reuse_identical=True),
                          registry=registry, max_in_flight=4)
            self.assertEqual(result["detections"], reused["detections"])
            self.assertEqual(evidence_hashes(prefetched), evidence_hashes(cached))
            self.assertEqual(result["ocr_frames"], reused["ocr_frames"])
            with self.assertRaisesRegex(ValueError, "cola de preparación"):
                scan(None, tmp, dict(config, workers=2), registry=registry, max_in_flight=5)
            for result in (original, reused):
                metrics = result["metrics"]
                self.assertGreaterEqual(metrics["scan_cpu_seconds"], 0)
                self.assertLessEqual(0, metrics["first_frame_seconds"])
                self.assertLessEqual(metrics["first_frame_seconds"], metrics["first_detection_seconds"])
                self.assertLessEqual(metrics["first_detection_seconds"], metrics["seconds"])
            primary, secondary = reused["detections"]
            self.assertEqual((primary["frame"], primary["first_frame"], primary["last_frame"]), (2, 0, 4))
            self.assertEqual(primary["confidence"], 0.5)
            self.assertEqual([entry["engine"] for entry in primary["ocr_sources"]], ["primero", "segundo"])
            self.assertEqual(secondary["samples"], 5)

    def test_metrics_and_progress_for_a_scan_without_detections(self):
        class Engine:
            def analyze(self, image):
                return {}

        updates = []
        with tempfile.TemporaryDirectory() as tmp, frames([("red", 0), ("blue", 1)]):
            result = scan(None, tmp, {}, lambda *values: updates.append(values), engine=Engine())
        self.assertEqual(updates, [(1, 1, 0, 500, 0), (2, 2, 100, 500, 0)])
        self.assertEqual(result["detections"], [])
        self.assertLessEqual(result["metrics"]["first_frame_seconds"], result["metrics"]["seconds"])
        self.assertIsNone(result["metrics"]["first_detection_seconds"])

    def test_exact_cache_reuses_nonconsecutive_frames_and_preserves_original_evidence(self):
        class Engine:
            def analyze(self, image):
                color = str(image.getpixel((0, 0)))
                return {color: (1, color)}

        registry = EngineRegistry()
        registry.register("fixture", lambda *_: Engine(), reusable=True)
        colors = ["red", "blue", "red", "green", "blue", "red"]
        spec = [(color, pts) for pts, color in enumerate(colors)]
        config = {"engines": ["fixture"], "workers": 2}
        with tempfile.TemporaryDirectory() as tmp, frames(spec):
            strict = Path(tmp) / "strict"
            reused = Path(tmp) / "reused"
            original = scan(None, strict, config, registry=registry)
            cached = scan(None, reused, dict(config, reuse_cache_mib="1"), registry=registry)
            self.assertEqual(original["detections"], cached["detections"])
            self.assertEqual(original["search"], cached["search"])
            self.assertEqual(evidence_hashes(strict), evidence_hashes(reused))
        self.assertEqual((cached["analyzed"], cached["ocr_frames"], cached["reused_frames"]), (6, 3, 3))

    def test_exact_cache_evicts_least_recently_used_and_skips_oversized_images(self):
        cache = PixelReuseCache(6)
        red, blue, green = (Image.new("RGB", (1, 1), color) for color in ("red", "blue", "green"))
        oversized = Image.new("RGB", (2, 2))
        calls = []

        def submit(image):
            calls.append(image)
            return {}

        for image in (red, blue, red, green, oversized, oversized, blue):
            cache.resolve(image, submit)
        self.assertEqual(calls, [red, blue, green, oversized, oversized, blue])
        self.assertEqual(cache.retained_bytes, 6)

    def test_exact_reuse_preserves_single_pixel_changes_in_every_rgb_channel(self):
        class Engine:
            def analyze(self, image):
                matches = {}
                for name, value in zip(("red", "green", "blue"), image.getpixel((0, 0)), strict=True):
                    if value:
                        matches[name] = (1, name)
                return matches

        black = Image.new("RGB", (6, 4))
        images = [black]
        for color in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            flash = black.copy()
            flash.putpixel((0, 0), color)
            images.extend((flash, black))
        images.append(black)
        registry = EngineRegistry()
        registry.register("fixture", lambda *_: Engine(), reusable=True)
        config = {"engines": ["fixture"], "workers": 2}
        spec = [("black", pts) for pts in range(len(images))]
        with tempfile.TemporaryDirectory() as tmp, frames(spec):
            strict = Path(tmp) / "strict"
            reused = Path(tmp) / "reused"
            with patch("codehunter.scan.display_image", side_effect=images):
                original = scan(None, strict, config, registry=registry)
            with patch("codehunter.scan.display_image", side_effect=images):
                cached = scan(None, reused, dict(config, reuse_identical=True), registry=registry)
            self.assertEqual(original["detections"], cached["detections"])
            self.assertEqual(evidence_hashes(strict), evidence_hashes(reused))
        self.assertEqual([(row["text"], row["pts"]) for row in cached["detections"]],
                         [("red", 1), ("green", 3), ("blue", 5)])
        self.assertEqual((cached["analyzed"], cached["ocr_frames"], cached["reused_frames"]), (8, 7, 1))

    def test_missing_timestamp_preserves_evidence_in_exhaustive_mode(self):
        class Engine:
            def analyze(self, image):
                return {"A": (1, "A")}

        with tempfile.TemporaryDirectory() as tmp, frames([("red", 0), ("blue", None), ("green", 2)]):
            strict = Path(tmp) / "strict"
            result = scan(None, strict, {}, engine=Engine())
            self.assertEqual([row["timestamp_ms"] for row in result["detections"]], [0, None, 200])
            self.assertEqual((result["missing_pts"], result["undated_analyzed"]), (1, 1))
            with Image.open(strict / "frames" / "1.png") as original:
                self.assertEqual(original.getpixel((0, 0)), (0, 0, 255))
            sampled = scan(None, Path(tmp) / "sampled", {"mode": "10"}, engine=Engine())
            self.assertEqual((sampled["skipped_frames"], sampled["missing_pts"]), (1, 1))
            registry = EngineRegistry()
            registry.register("fixture", lambda *_: Engine(), reusable=True)
            cached = scan(None, Path(tmp) / "cached", {"mode": "10", "engines": ["fixture"], "workers": 2,
                                                     "reuse_cache_mib": 1}, registry=registry)
            self.assertEqual(cached["detections"], sampled["detections"])
            self.assertEqual(cached["analyzed"], 2)

    def test_engine_failure_discards_only_this_analysis_files(self):
        class Engine:
            def analyze(self, image):
                if image.getpixel((0, 0))[2]:
                    raise RuntimeError("fallo del motor")
                return {"A": (1, "A")}

        with tempfile.TemporaryDirectory() as tmp, frames([("red", 0), ("blue", 1)]):
            output = Path(tmp)
            (output / "existing.txt").touch()
            with self.assertRaisesRegex(RuntimeError, "fallo del motor"):
                scan(None, output, {}, engine=Engine())
            self.assertEqual(list((output / "frames").iterdir()), [])
            self.assertTrue((output / "existing.txt").is_file())
            prefetched = output / "prefetched"
            registry = EngineRegistry()
            registry.register("fixture", lambda *_: Engine())
            with frames([("red", 0), ("blue", 1), ("green", 2), ("white", 3)]):
                with self.assertRaisesRegex(RuntimeError, "fallo del motor"):
                    scan(None, prefetched, {"engines": "fixture", "workers": 2},
                         registry=registry, max_in_flight=4)
            self.assertEqual(list((prefetched / "frames").iterdir()), [])
            self.assertTrue((output / "existing.txt").is_file())

    def test_engine_settings_reject_unsupported_combinations(self):
        with self.assertRaisesRegex(ValueError, "trabajador"):
            settings({"engines": "hybrid", "workers": 2})
        with self.assertRaisesRegex(ValueError, "Vision"):
            settings({"engines": "paddle", "detail": True})
        registry = EngineRegistry()
        registry.register("custom", lambda *_: None)
        with self.assertRaisesRegex(ValueError, "reutilización"):
            settings({"engines": "custom", "reuse_identical": True}, registry=registry)
        with self.assertRaisesRegex(ValueError, "reutilización"):
            settings({"engines": "custom", "reuse_cache_mib": 2}, registry=registry)
        with self.assertRaisesRegex(ValueError, "caché"):
            settings({"reuse_cache_mib": 257})
