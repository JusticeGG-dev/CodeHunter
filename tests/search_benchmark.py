"""Measure ranked search against the public Alpha in fresh Vision processes."""
import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from codehunter.results import group_detections, read_json, write_json
from codehunter.search import Candidate, RulesClassifier, SearchProfile

from .search_fixtures import SPECS, fixture
from .search_model import fit

ALPHA = "506b7ec4f4a39ded61bcfface2af1c299a8fc64d"
PROFILE = {"description": "Reward code", "examples": ["X2K7-B3L8", "J4P9-R5N2"]}
BUDGET = {"validation-short": 10, "validation-long": 20}

CHILD = """
import json
import sys
from importlib.metadata import version
from pathlib import Path

from codehunter.core import scan

video, output, config = sys.argv[1:]
result = scan(Path(video), Path(output), json.loads(config))
(Path(output) / "result.json").write_text(json.dumps(result, ensure_ascii=False))
"""


def run_scan(checkout, video, output, config):
    print(f"Scanning {video.name} in {output.name}", flush=True)
    env = {**os.environ, "PYTHONPATH": str(checkout)}
    subprocess.run([sys.executable, "-c", CHILD, str(video), str(output), json.dumps(config)],
                   cwd=checkout, env=env, check=True)
    return read_json(output / "result.json")


def counts(expected, correct, candidates):
    return dict(tp=correct, fp=candidates - correct, fn=expected - correct, candidates=candidates,
                precision=round(correct / candidates, 4) if candidates else 0,
                recall=round(correct / expected, 4) if expected else 0)


def scores(result, truth, groups):
    by_id = {row["id"]: row for row in result["detections"]}
    expected = truth["appearances"]
    expected_text = {item["text"] for item in expected}
    matched = set()
    correct_text = set()
    candidate_text = set()
    ranks = {}
    appearances = 0
    for rank, group in enumerate(groups, 1):
        candidate_text.add(group["text"])
        for row_id in group["appearance_ids"]:
            appearances += 1
            row = by_id[row_id]
            for index, item in enumerate(expected):
                if (index not in matched and row["text"] == item["text"] and
                        item["first_frame"] <= row["frame"] < item["first_frame"] + item["frames"]):
                    matched.add(index)
                    correct_text.add(row["text"])
                    ranks.setdefault(row["text"], rank)
                    break
    return dict(unique=counts(len(expected_text), len(correct_text), len(candidate_text)),
                appearances=counts(len(expected), len(matched), appearances), ranks=ranks,
                missed=[item for index, item in enumerate(expected) if index not in matched])


def summary(result, truth, budget):
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == truth["frames"]
    groups = result.get("search") or group_detections(result["detections"])
    groups = groups["results"]
    return dict(metrics=result["metrics"], frames=result["decoded"],
                full=scores(result, truth, groups), top=scores(result, truth, groups[:budget]))


def projected_groups(result, classifier):
    relevance = {}
    for row in result["detections"]:
        text = row["text"]
        score = classifier.score(Candidate(text, row["ocr_line"]))
        if text not in relevance or relevance[text].score < score.score:
            relevance[text] = score
    return group_detections(result["detections"], relevance)["results"]


def git(checkout, *args):
    return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--alpha", type=Path, required=True, help="Checkout of the public v0.3.0-alpha tag")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    alpha = args.alpha.resolve()
    output = args.output.resolve()
    checkout = Path(__file__).resolve().parents[1]
    if git(alpha, "rev-parse", "HEAD") != ALPHA or git(alpha, "status", "--porcelain"):
        parser.error("Use a clean checkout of the public v0.3.0-alpha tag.")
    if output.exists() and any(output.iterdir()):
        parser.error("Use an empty output directory for a fresh measurement.")
    output.mkdir(parents=True, exist_ok=True)
    baseline = dict(mode="all", kind="unknown", engines="vision", level="accurate")
    wave = dict(baseline, kind="intelligent", profile=PROFILE)
    report = dict(alpha=ALPHA, host=platform.platform(), python=sys.version.split()[0],
                  ffmpeg=subprocess.check_output(["ffmpeg", "-version"], text=True).splitlines()[0],
                  dependencies={name: version(name) for name in ("av", "Pillow", "pyobjc-framework-Vision")},
                  versions={"alpha": baseline, "wave1": wave}, validation={})
    for name in SPECS:
        video, truth = fixture(output / "media", name)
        current = run_scan(checkout, video, output / name / "wave1", wave)
        digest = hashlib.sha256(video.read_bytes()).hexdigest()
        if name == "tuning":
            model = fit(current, truth)
            report["tuning"] = {"video_sha256": digest, **summary(current, truth, 10),
                                "model_training_examples": dict(positive=model.examples[True],
                                                                negative=model.examples[False])}
            continue
        original = run_scan(alpha, video, output / name / "alpha", baseline)
        budget = BUDGET[name]
        chronological = group_detections(current["detections"])["results"]
        alpha_rows = [dict(text=row["text"], appearance_ids=[row["id"]])
                      for row in original["detections"][:budget]]
        rules = projected_groups(current, RulesClassifier(SearchProfile.from_mapping(PROFILE)))
        model_groups = projected_groups(current, model)
        entry = dict(
            video_sha256=digest, budget=budget, alpha=summary(original, truth, budget),
            alpha_original_top=scores(original, truth, alpha_rows),
            wave1=summary(current, truth, budget),
            wave1_chronological_top=scores(current, truth, chronological[:budget]),
            rules_representative_top=scores(current, truth, rules[:budget]),
            model_representative_top=scores(current, truth, model_groups[:budget]),
        )
        if name == "validation-short":
            detail = run_scan(checkout, video, output / name / "wave1-detail", dict(wave, detail=True))
            entry["wave1_detail"] = summary(detail, truth, budget)
        report["validation"][name] = entry
    write_json(output / "comparison.json", report)
    print(output / "comparison.json")


if __name__ == "__main__":
    main()
