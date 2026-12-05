import unittest

from PIL import Image, ImageDraw

from codehunter.adaptive_regions import RegionVerifier, padded_box, split_views


class EmptyOCR:
    def analyze(self, image):
        return {}


class RedOCR:
    def analyze(self, image):
        pixels = image.getpixel((image.width // 2, image.height // 2))
        return {"F5J": (0.9, "F5J")} if pixels[0] == 255 else {}


class TestRegionalVerification(unittest.TestCase):
    def test_exact_key_ignores_changes_outside_crop_and_preserves_a_pixel_change_inside(self):
        image = Image.new("RGB", (192, 108))
        ImageDraw.Draw(image).rectangle((14, 14, 49, 49), fill="red")
        changed_outside = image.copy()
        changed_outside.putpixel((150, 100), (0, 0, 255))
        changed_inside = image.copy()
        changed_inside.putpixel((22, 22), (254, 0, 0))
        boxes = lambda view: [(15, 15, 32, 32)]
        cached = RegionVerifier(EmptyOCR(), RedOCR(), boxes, cache_bytes=1 << 20)
        plain = RegionVerifier(EmptyOCR(), RedOCR(), boxes)
        for frame in (image, image, changed_outside, changed_inside, image):
            self.assertEqual(cached.analyze(frame), plain.analyze(frame))
        self.assertEqual(cached.calls["region_cache_hits"], 2)
        self.assertEqual(cached.calls["verification"], 3)
        self.assertLessEqual(cached.cache.retained_bytes, 1 << 20)

    def test_tracked_region_rechecks_current_pixels_and_expires(self):
        red = Image.new("RGB", (60, 60), "red")
        black = Image.new("RGB", red.size)
        locate = lambda image: [(20, 20, 20, 20)] if image.getpixel((0, 0))[0] else []
        policy = RegionVerifier(EmptyOCR(), RedOCR(), locate, track=True)
        self.assertIn("F5J", policy.analyze(red))
        self.assertEqual(policy.analyze(black), {})
        self.assertEqual(policy.analyze(black), {})
        self.assertEqual(policy.calls["tracked_regions"], 1)

    def test_overlapping_regions_map_back_to_the_original_image(self):
        image = Image.new("RGB", (192, 108))
        views = list(split_views(image))
        self.assertEqual(len(views), 4)
        right, x, y = views[1]
        self.assertLess(x, image.width // 2)
        self.assertEqual(x + right.width, image.width)
        self.assertEqual(padded_box((100, 0, 20, 10), (x, y), image.size), (170, 0, 192, 18))
