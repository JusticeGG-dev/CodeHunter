"""Rank local visual text evidence and subtitles from the same source."""
from collections import defaultdict

from .correlation import correlate_subtitles
from .search import Candidate, RulesClassifier, example_pattern, rank_text


def search_text_observations(result, subtitles, profile, *, classifier=None):
    """Rank every supplied observation by description or examples without losing evidence."""
    if classifier is None:
        classifier = RulesClassifier(profile)
    subtitles = tuple(subtitles)
    overlapping = defaultdict(list)
    for detection_id, cue in correlate_subtitles(result, subtitles):
        overlapping[detection_id].append(cue)

    matches = []
    for row in result["detections"]:
        context = row.get("ocr_line") or ""
        best = classifier.score(Candidate(row["text"], context))
        selected = None
        for cue in overlapping.get(row["id"], ()):
            ranked = classifier.score(Candidate(row["text"], f"{context}\n{cue.text}"))
            if ranked.score > best.score:
                best, selected = ranked, cue
        match = {"modality": "ocr", "evidence": row, "relevance": best.score,
                 "relevance_reasons": best.reasons}
        if selected is not None:
            match["relevance_reasons"] += ("subtitle_context",)
            match["context_subtitle"] = selected.as_dict()
        matches.append(match)

    examples = example_pattern(profile.examples)
    for cue in subtitles:
        rank = rank_text(cue.text, classifier, examples)
        matches.append({"modality": "subtitle", "evidence": cue.as_dict(), "relevance": rank.score,
                        "relevance_reasons": rank.reasons})
    return sorted(matches, key=lambda match: -match["relevance"])
