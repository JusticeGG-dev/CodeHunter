"""Reproduce individual OCR errors without using annotations to route candidate reads."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from time import perf_counter

from PIL import Image, ImageFilter, ImageOps

from codehunter.decoding import decoded_video, display_image
from codehunter.engines import PaddleOCR, VisionOCR
from codehunter.search import Candidate, RulesClassifier, SearchProfile, words
from tests.benchmark_v05 import corpus, sha256, write_json
from tests.benchmark_v05_adaptive import expected_pairs
from tests.benchmark_v05_dynamic import PATTERN
from tests.benchmark_v05_regions import LocateText

CODE = re.compile(PATTERN)
PROFILE = SearchProfile("coupon offer promo voucher code", ("Q7M",), ("batch", "serial", "model", "lot"))
POSITIVE_CONTEXT = words(PROFILE.description) - {"code"}
RANK_BASE = RulesClassifier(PROFILE)


def normalize_reads(readings):
    """Keep ordered literal lines and their own OCR confidence."""
    return [{"text": line, "confidence": confidence, "codes": CODE.findall(line)}
            for line, confidence in readings]


def codes(readings):
    return {code for entry in readings for code in entry["codes"]}


def close_shape(wanted, actual):
    return (len(actual) == len(wanted)
            and sum(left != right for left, right in zip(actual, wanted, strict=True)) == 1)


def covers(boxes, rectangle):
    x, y, width, height = rectangle
    return any(x <= left + w / 2 < x + width and y <= top + h / 2 < y + height
               for left, top, w, h in boxes)


def evidence_for(case, image):
    x, y = case["x"], case["y"]
    width, height = case.get("width", 256), case.get("height", 65)
    diagnostic = image.crop((x, y, x + width, y + height))
    return (x, y, width, height), diagnostic.resize((width * 3, height * 3), Image.Resampling.LANCZOS)


def context_score(code, observations):
    """Boost independent agreement for review. The underlying observations are retained."""
    relevance = [RANK_BASE.score(Candidate(code, line)) for _, line in observations]
    best = max(item.score for item in relevance)
    negative = any("negative_context" in item.reasons for item in relevance)
    positive = any(POSITIVE_CONTEXT & words(line) for _, line in observations)
    if negative and not positive:
        return min(best, 0.25)
    families = {family for family, _ in observations}
    return min(1.0, best + 0.1 * (len(families) > 1) + 0.08 * positive)


def manifest_cases(truth):
    return {(case["text"], frame): case for case in truth["cases"]
            for frame in range(case["frame"], case["frame"] + case["count"])}


def reference_reads(reference):
    return {(row["text"], i): row for row in reference["detections"]
            for i in range(row["first_frame"], row["last_frame"] + 1)}


def category(point, natural, locator, crop, other_codes):
    code, _frame = point
    if code in natural:
        return "baseline_did_not_reproduce"
    if any(close_shape(code, proposed) for proposed in other_codes):
        return "one_character_substitution"
    if code in crop:
        return "localized_but_not_transcribed" if locator else "not_localized_at_original_scale"
    return "unread_even_in_annotated_crop"


def inspect(root, reference_path, output, local_models):
    source, truth = corpus(root)
    reference = json.loads(reference_path.read_text())
    if reference["input_sha256"] != truth["input_sha256"]:
        raise ValueError("The reference used a different input.")
    if reference["analyzed"] != truth["frames"] or reference["reused_frames"]:
        raise ValueError("The reference must cover every original without reuse.")
    expected = expected_pairs(truth)
    baseline = reference_reads(reference)
    assert set(baseline) == {tuple(point) for point in reference["observed"]}
    missed, extra = expected - baseline.keys(), baseline.keys() - expected
    annotations = manifest_cases(truth)
    index = defaultdict(set)
    for code, frame in sorted(missed | extra):
        index[frame].add(code)
    engines = {"precise": VisionOCR("accurate"), "fast": VisionOCR("fast"),
               "detail": VisionOCR("accurate", detail=True)}
    if local_models is not None:
        engines["paddle"] = PaddleOCR(local_models=local_models)
    locate = LocateText()
    variants = Counter()
    frames = output / "originals"
    frames.mkdir(parents=True, exist_ok=True)
    records = []
    blind = defaultdict(set)
    measured = defaultdict(float)
    with decoded_video(source, lambda: None) as video:
        for frame_number, frame in enumerate(video.frames):
            if frame_number not in index:
                continue
            image = display_image(frame)
            path = frames / f"{frame_number}.png"
            image.save(path, format="PNG", compress_level=1)
            reads = {}
            for name, engine in engines.items():
                started = perf_counter()
                reads[name] = normalize_reads(engine.recognize(image))
                measured[name] += perf_counter() - started
            # This unconditioned variant is an alternate full-frame read.
            contrast = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1)
            sharpened = contrast.filter(ImageFilter.UnsharpMask(radius=1.5, percent=120, threshold=3)).convert("RGB")
            reads["contrast_sharpen"] = normalize_reads(engines["precise"].recognize(sharpened))
            boxes = locate(image)
            for name, rows in reads.items():
                blind[name].update((item, frame_number) for item in codes(rows))
            base_codes = codes(reads["precise"])
            truth_here = [case for (code, number), case in annotations.items() if number == frame_number]
            for code in sorted(index[frame_number]):
                point = (code, frame_number)
                positive = point in missed
                exact_case = annotations.get(point)
                related = [case for case in truth_here if case["label"] == "COUPON"
                           and close_shape(case["text"], code)]
                case = exact_case or (related[0] if len(related) == 1 else None)
                crop_reads = []
                intersects = None
                if case is not None:
                    rectangle, crop = evidence_for(case, image)
                    intersects = covers(boxes, rectangle)
                    crop_reads = normalize_reads(engines["precise"].recognize(crop))
                if positive:
                    competitors = {c for c, at in baseline if at == frame_number}
                    cause = category(point, base_codes, intersects, codes(crop_reads), competitors)
                elif exact_case is not None and exact_case["label"] != "COUPON":
                    cause = "lexically_valid_negative_context"
                elif len(related) == 1:
                    cause = "one_character_substitution"
                else:
                    cause = "unattributed_extra_code"
                variants[cause] += 1
                records.append({"code": code, "frame": frame_number, "kind": "fn" if positive else "fp",
                                "cause": cause, "pts": frame.pts, "time_base": str(frame.time_base),
                                "original_png": path.name, "original_sha256": sha256(path),
                                "annotated_card": case, "whole_frame_localizer_overlap": intersects,
                                "original_observation": baseline.get(point),
                                "blind_reads": reads, "annotated_crop_diagnostic": crop_reads,
                                "engines_that_read_code": [name for name, rows in reads.items() if code in codes(rows)]})
            if len(records) == len(extra) + len(missed):
                break
    assert len(records) == len(extra) + len(missed)
    write_json(output / "error-audit.json", {
        "scope": "original_error_frames_only", "input_sha256": truth["input_sha256"],
        "reference_commit": reference["commit"], "false_negatives": len(missed), "false_positives": len(extra),
        "categories": dict(variants), "blind_recoveries": {
            name: sorted(missed & readings) for name, readings in blind.items()},
        "engine_seconds_on_selected_frames": dict(measured), "records": records,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--paddle-model-root", type=Path)
    args = parser.parse_args()
    inspect(args.corpus, args.reference, args.output, args.paddle_model_root)
