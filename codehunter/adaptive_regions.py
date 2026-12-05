"""Experimental regional OCR controls. The default engine registry does not enable them."""
from collections import Counter
from itertools import chain
import math
from time import perf_counter

from PIL import Image

from .reuse import PixelReuseCache


def split_views(image):
    """Cover both axes with overlapping views so frame boundaries do not split a text line."""
    width, height = image.size
    overlap_x, overlap_y = math.ceil(width / 12), math.ceil(height / 12)
    for top, bottom in ((0, height // 2 + overlap_y), (max(0, height // 2 - overlap_y), height)):
        for left, right in ((0, width // 2 + overlap_x), (max(0, width // 2 - overlap_x), width)):
            yield image.crop((left, top, right, bottom)), left, top


def padded_box(rect, origin, size):
    x, y, width, height = rect
    dx, dy = origin
    margin_x, margin_y = max(10, width * 0.14), max(8, height * 0.45)
    return (max(0, math.floor(dx + x - margin_x)), max(0, math.floor(dy + y - margin_y)),
            min(size[0], math.ceil(dx + x + width + margin_x)),
            min(size[1], math.ceil(dy + y + height + margin_y)))


class RegionVerifier:
    """Verify current pixels. Coordinates can be inherited for a single frame, text cannot."""

    MAX_REGION_READS = 8

    def __init__(self, fast, precise, locate, *, tiled=False, track=False, cache_bytes=0):
        self.fast = fast
        self.precise = precise
        self.locate = locate
        self.tiled = tiled
        self.track = track
        self.cache = PixelReuseCache(cache_bytes) if cache_bytes else None
        self.previous = ()
        self.size = None
        self.frames = 0
        self.calls = Counter()
        self.seconds = Counter()

    def analyze(self, image):
        frame = self.frames
        self.frames += 1
        if image.size != self.size:
            self.previous = ()
            self.size = image.size
        started = perf_counter()
        quick = self.fast.analyze(image)
        self.calls["fast"] += 1
        self.seconds["fast"] += perf_counter() - started

        candidates = {}
        views = ((image, 0, 0),)
        if self.tiled:
            views = chain(views, split_views(image))
        for view, left, top in views:
            started = perf_counter()
            rectangles = self.locate(view)
            self.seconds["localization"] += perf_counter() - started
            self.calls["localization"] += 1
            for rect in rectangles:
                box = padded_box(rect, (left, top), image.size)
                if box[0] < box[2] and box[1] < box[3]:
                    candidates[box] = None

        prior = self.previous
        self.previous = tuple(candidates) if self.track and len(candidates) <= self.MAX_REGION_READS else ()
        for box in prior:
            if box not in candidates:
                candidates[box] = None
                self.calls["tracked_regions"] += 1
        if frame % 30 == 0 or len(candidates) > self.MAX_REGION_READS:
            self.calls["full_verification"] += 1
            views_to_read = (image,)
        else:
            views_to_read = (image.crop(box) for box in candidates)

        found = dict(quick)
        for crop in views_to_read:
            if crop is not image:
                if self.cache is not None:
                    verified, ran = self.cache.resolve(crop, self.verify_crop)
                    self.calls["region_cache_hits"] += not ran
                else:
                    verified = self.verify_crop(crop)
            else:
                verified = self.verify(crop)
            for text, value in verified.items():
                found.setdefault(text, value)
        return found

    def verify_crop(self, crop):
        started = perf_counter()
        image = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BICUBIC)
        self.seconds["crop_preparation"] += perf_counter() - started
        return self.verify(image)

    def verify(self, image):
        started = perf_counter()
        result = dict(self.precise.analyze(image))
        self.calls["verification"] += 1
        self.seconds["verification"] += perf_counter() - started
        return result
