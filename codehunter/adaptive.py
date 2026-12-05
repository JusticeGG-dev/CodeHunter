"""Experimental single-worker policies for evaluating OCR verification in the lab."""
from collections import Counter
from time import perf_counter

from PIL import Image, ImageChops, ImageFilter

from .engines import Hit


class VisualTextGate:
    """Locate changes in edge structure independently of the recognition results."""

    def __init__(self):
        self.previous = None
        self.last_region = None
        self.trailing_frames = 0

    def region(self, image):
        width, height = image.size
        sample = image.resize((192, 108), Image.Resampling.BOX).convert("L")
        edges = sample.filter(ImageFilter.FIND_EDGES)
        inner = (1, 1, edges.width - 1, edges.height - 1)
        edges = edges.crop(inner)
        delta = ImageChops.difference(edges, self.previous) if self.previous is not None else edges
        self.previous = edges

        w, h = edges.size
        strongest = 0
        region = None
        for y in range(3):
            for x in range(4):
                left, top = x * w // 4, y * h // 3
                right, bottom = (x + 1) * w // 4, (y + 1) * h // 3
                bounds = (left, top, right, bottom)
                edge_fraction = sum(edges.crop(bounds).histogram()[24:]) / ((right - left) * (bottom - top))
                if edge_fraction < 0.015:
                    continue
                change = sum(delta.crop(bounds).histogram()[16:]) / ((right - left) * (bottom - top))
                if change >= 0.025 and change > strongest:
                    strongest = change
                    region = (max(0, (left + 1) * width // 192 - width // 10),
                              max(0, (top + 1) * height // 108 - height // 10),
                              min(width, (right + 1) * width // 192 + width // 10),
                              min(height, (bottom + 1) * height // 108 + height // 10))

        if region is not None:
            self.last_region = region
            self.trailing_frames = 2
            return region, "visual_change"
        if self.trailing_frames:
            self.trailing_frames -= 1
            return self.last_region, "visual_followup"
        return None, None


class AdaptiveEngine:
    """Keep rapid reads and add observations from the current frame on verification."""

    POLICIES = ("confidence", "visual", "regions", "full")

    def __init__(self, fast, precise, policy):
        if policy not in self.POLICIES:
            raise ValueError("Política experimental de OCR desconocida.")
        self.fast = fast
        self.precise = precise
        self.policy = policy
        self.gate = VisualTextGate() if policy in ("visual", "regions") else None
        self.counts = Counter()
        self.seconds = Counter()
        self.frames = 0

    def analyze(self, image):
        self.frames += 1
        began = perf_counter()
        quick = self.fast.analyze(image)
        self.seconds["fast"] += perf_counter() - began
        region = reason = None
        if self.gate is not None:
            began = perf_counter()
            region, reason = self.gate.region(image)
            self.seconds["gate"] += perf_counter() - began

        weak = any((hit.confidence if isinstance(hit, Hit) else hit[0]) < 0.65 for hit in quick.values())
        if self.policy == "full":
            reason = "full"
        elif self.gate is not None and (self.frames - 1) % 30 == 0:
            reason = "audit"
        elif weak:
            reason = "weak_read"
        if reason is None:
            return quick

        began = perf_counter()
        if self.policy == "regions" and reason in ("visual_change", "visual_followup"):
            verified = self.precise.analyze(image.crop(region))
            self.counts["crop_calls"] += 1
        else:
            verified = self.precise.analyze(image)
            self.counts["full_calls"] += 1
        self.seconds["precise"] += perf_counter() - began
        self.counts[reason] += 1
        if not quick:
            self.counts["empty_fast_verified"] += 1
            self.counts["empty_fast_with_hits"] += bool(verified)
        merged = dict(quick)
        for text, value in verified.items():
            merged.setdefault(text, value)
        return merged
