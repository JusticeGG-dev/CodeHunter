"""Measure ranking alone against hand-labeled OCR observations with close negatives."""
import json

from codehunter.results import group_detections
from codehunter.search import Candidate, RulesClassifier, SearchProfile


CORPUS = (
    {
        "query": "reward_code",
        "profile": {"description": "Reward code", "examples": ["X2K7-B3L8"],
                    "negative_context": ["internal preview", "archived reward"]},
        "labeled": [
            (False, "D2T8-Q4H6", "INTERNAL PREVIEW Reward code D2T8-Q4H6"),
            (False, "P4C2-V5K8", "ARCHIVED REWARD code P4C2-V5K8"),
            (True, "X2K7-B3L8", "Reward code X2K7-B3L8"),
            (False, "Z8X2-D5L4", "INTERNAL PREVIEW Reward code Z8X2-D5L4"),
            (True, "V2T7-K4J2", "Reward V2T7-K4J2"),
            (True, "V7T4-J3X2", "Reward V7T4-J3X2"),
        ],
    },
    {
        "query": "cupon_es",
        "profile": {"description": "Código cupón", "examples": ["M3G6-F4T8"],
                    "negative_context": ["simulación", "vista previa"]},
        "labeled": [
            (False, "N8V5-Q6L2", "Cupón vista previa N8V5-Q6L2"),
            (False, "C5F6-F2E4", "Código cupón de simulación C5F6-F2E4"),
            (True, "M3G6-F4T8", "Cupón vigente M3G6-F4T8"),
            (False, "W4L8-Z3A2", "CUPÓN VISTA PREVIA W4L8-Z3A2"),
            (True, "T9A2-J4K6", "Cupón T9A2-J4K6"),
            (True, "G4T9-N3A2", "Cupón G4T9-N3A2"),
        ],
    },
    {
        "query": "short_reward_code",
        "profile": {"description": "Cupón", "examples": ["F7X", "R2M"],
                    "negative_context": ["vista previa", "simulación"]},
        "labeled": [
            (False, "F7X", "Vista previa cupón F7X"),
            (False, "R2M", "Simulación cupón R2M"),
            (False, "C8X", "Vista previa cupón C8X"),
            (False, "B6Q", "Código de lote B6Q"),
            (True, "X5D", "Cupón X5D vigente"),
            (True, "S3K", "Cupón S3K vigente"),
            (True, "H9J", "Cupón H9J vigente"),
        ],
    },
    {
        "query": "alert",
        "profile": {"description": "Alerte orange", "examples": [],
                    "negative_context": ["test interne", "ancienne alerte"]},
        "labeled": [
            (False, "Test interne alerte orange", "Test interne alerte orange"),
            (False, "Ancienne alerte orange terminée", "Ancienne alerte orange terminée"),
            (False, "Alerte orange test interne", "Alerte orange test interne"),
            (True, "Alerte orange en cours", "Alerte orange en cours"),
            (True, "Alerte orange orage", "Alerte orange orage"),
            (True, "Alerte orange confirmée", "Alerte orange confirmée"),
        ],
    },
)


def evaluate():
    measurements = []
    for case in CORPUS:
        rows = [dict(id=index, text=text, samples=1, line=line, target=target)
                for index, (target, text, line) in enumerate(case["labeled"], 1)]
        positives = {row["text"] for row in rows if row["target"]}
        k = len(positives)
        ranking = {}
        for mode, profile in (("default", {field: value for field, value in case["profile"].items() if field != "negative_context"}),
                              ("with_context", case["profile"])):
            scorer = RulesClassifier(SearchProfile.from_mapping(profile))
            relevance = {row["text"]: scorer.score(Candidate(row["text"], row["line"])) for row in rows}
            groups = group_detections(rows, relevance)["results"]
            ordered = [group["text"] for group in groups]
            preserved = sorted(identifier for group in groups for identifier in group["appearance_ids"])
            assert preserved == list(range(1, len(rows) + 1))
            matched = len(set(ordered[:k]) & positives)
            ranking[mode] = {"top": ordered[:k], "target_at_k": matched,
                             "precision_at_k": matched / k, "recall_at_k": matched / len(positives),
                             "false_positives_at_k": k - matched, "false_negatives_at_k": len(positives) - matched,
                             "all_targets_present": len(set(ordered) & positives), "appearance_ids": preserved}
        measurements.append({"query": case["query"], "k": k, "targets": sorted(positives), **ranking})
    return measurements


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, ensure_ascii=False))
