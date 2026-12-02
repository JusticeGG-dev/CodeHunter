"""Rank local visual text evidence and subtitles from the same source."""
from .correlation import correlate_subtitles
from .search import Candidate, RulesClassifier, example_pattern, rank_text


def search_text_observations(result, subtitles, profile, *, classifier=None, checkpoint=lambda: None):
    """Rank every supplied observation by description or examples without losing evidence."""
    if classifier is None:
        classifier = RulesClassifier(profile)
    subtitles = tuple(subtitles)
    rows = {row["id"]: row for row in result["detections"]}
    baseline = {}
    for row in rows.values():
        checkpoint()
        baseline[row["id"]] = classifier.score(Candidate(row["text"], row.get("ocr_line") or ""))
    overlapping = {}
    for detection_id, cue in correlate_subtitles(result, subtitles):
        checkpoint()
        row = rows[detection_id]
        context = row.get("ocr_line") or ""
        ranked = classifier.score(Candidate(row["text"], f"{context}\n{cue.text}"))
        previous, _ = overlapping.get(detection_id, (baseline[detection_id], None))
        if ranked.score > previous.score:
            overlapping[detection_id] = ranked, cue

    matches = []
    for row in result["detections"]:
        checkpoint()
        best, selected = overlapping.get(row["id"], (baseline[row["id"]], None))
        match = {"modality": "ocr", "evidence": row, "relevance": best.score,
                 "relevance_reasons": best.reasons}
        if selected is not None:
            match["relevance_reasons"] += ("subtitle_context",)
            match["context_subtitle"] = selected.as_dict()
        matches.append(match)

    examples = example_pattern(profile.examples)
    for cue in subtitles:
        checkpoint()
        rank = rank_text(cue.text, classifier, examples)
        matches.append({"modality": "subtitle", "evidence": cue.as_dict(), "relevance": rank.score,
                        "relevance_reasons": rank.reasons})
    return sorted(matches, key=lambda match: -match["relevance"])
