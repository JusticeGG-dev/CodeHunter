"""Experimental local classifier for the independent benchmark."""
import math
from collections import Counter

from codehunter.search import Candidate, Relevance, code_format, words


def features(candidate):
    text = candidate.text
    shape = "".join("A" if char.isalpha() else "0" if char.isdecimal() else char for char in text)
    return {
        ("shape", shape),
        ("format", code_format(text)),
        ("length", len(text)),
        *(("context", word) for word in words(candidate.context) - words(text)),
    }


class TextModel:
    """A small presence-only Naive Bayes prototype with Laplace smoothing."""

    def __init__(self, examples):
        totals = Counter(label for _, label in examples)
        if not totals[True] or not totals[False]:
            raise ValueError("The tuning set needs recognized positive and negative examples.")
        counts = Counter((feature, label) for item, label in examples for feature in features(item))
        self.prior = math.log(totals[True] / totals[False])
        self.weights = {
            feature: math.log((counts[feature, True] + 1) / (totals[True] + 2))
            - math.log((counts[feature, False] + 1) / (totals[False] + 2))
            for feature, _ in counts
        }
        self.examples = totals

    def score(self, candidate):
        log_odds = self.prior + math.fsum(self.weights.get(feature, 0) for feature in features(candidate))
        score = 1 / (1 + math.exp(-max(-40, min(40, log_odds))))
        return Relevance(score, ("experimental_model",))


def fit(result, truth):
    examples = set()
    for row in result["detections"]:
        positive = any(row["text"] == item["text"] and
                       item["first_frame"] <= row["frame"] < item["first_frame"] + item["frames"]
                       for item in truth["appearances"])
        examples.add((Candidate(row["text"], row["ocr_line"]), positive))
    return TextModel(examples)
