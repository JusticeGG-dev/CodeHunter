"""Wave 1 tests using deterministic OCR and the loopback HTTP endpoints."""
import csv
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from PIL import Image

from codehunter.core import Candidate, EngineRegistry, Relevance, RulesClassifier, SearchProfile, scan, settings
from codehunter.engines import VisionOCR
from codehunter.web import Handler, Jobs
from tests.test_core import frames

PROFILE = {"description": "Reward code", "examples": ["X2K7-B3L8"]}
CONFIG = {"kind": "intelligent", "profile": PROFILE}


class TestSearch(unittest.TestCase):
    def test_intelligent_search_retains_mixed_script_reread(self):
        original = "Reward X2K7-B3LВ"  # The final letter is Cyrillic.
        corrected = "X2K7-B3L8"
        bounds = SimpleNamespace(origin=SimpleNamespace(x=0.25, y=0.25),
                                 size=SimpleNamespace(width=0.5, height=0.5))

        def fake_setup(ocr, level, accepts=None, *, detail=False):
            ocr.accepts = accepts
            ocr.request = ocr.detail_request = None

        observations = [[(original, 0.8, bounds)], [(corrected, 0.8, bounds)]]
        with (tempfile.TemporaryDirectory() as tmp, frames([("red", 0)]),
              patch.object(VisionOCR, "__init__", fake_setup),
              patch.object(VisionOCR, "observations", side_effect=observations)):
            result = scan(None, tmp, CONFIG)

        self.assertIn(original, {row["text"] for row in result["detections"]})
        self.assertEqual(result["search"]["results"][0]["text"], corrected)
        self.assertEqual(result["search"]["results"][0]["reasons"], ["example"])

    def test_rules_rank_exact_examples_shape_description_and_context(self):
        classifier = RulesClassifier(SearchProfile.from_mapping(PROFILE))
        example = classifier.score(Candidate("x2k7-b3l8"))
        reward = classifier.score(Candidate("D2T8-Q4H6", "Reward D2T8-Q4H6"))
        archive = classifier.score(Candidate("N7G3-Y5J6", "Archive N7G3-Y5J6"))
        description = classifier.score(Candidate("Reward available"))
        unrelated = classifier.score(Candidate("Input settings"))
        self.assertEqual(example, Relevance(1, ("example",)))
        self.assertEqual(reward.reasons, ("format", "context"))
        self.assertEqual(description.reasons, ("description",))
        self.assertGreater(example.score, reward.score)
        self.assertGreater(reward.score, archive.score)
        self.assertEqual(unrelated.score, 0)

    def test_negative_context_only_changes_priority_and_keeps_original_evidence(self):
        class Engine:
            def analyze(self, image):
                red = image.getpixel((0, 0))[0] == 255
                value, context = ("D2T8-Q4H6", "internal preview Reward D2T8-Q4H6") if red else (
                    "P4C2-V5K8", "Reward P4C2-V5K8")
                return {value: (0.90, context)}

        negative = {**PROFILE, "negative_context": ["  INTERNAL   PREVIEW ", ""]}
        samples = [("red", 0), ("blue", 1)]
        with tempfile.TemporaryDirectory() as tmp, frames(samples):
            base = scan(None, Path(tmp) / "base", CONFIG, engine=Engine())
            ranked = scan(None, Path(tmp) / "ranked", {**CONFIG, "profile": negative}, engine=Engine())
            for row in base["detections"]:
                relpath = Path("frames") / row["image"]
                self.assertEqual((Path(tmp) / "base" / relpath).read_bytes(),
                                 (Path(tmp) / "ranked" / relpath).read_bytes())
        self.assertEqual(base["detections"], ranked["detections"])
        self.assertEqual(ranked["ocr_frames"], 2)
        groups = ranked["search"]["results"]
        self.assertEqual([group["text"] for group in groups], ["P4C2-V5K8", "D2T8-Q4H6"])
        self.assertIn("negative_context", groups[1]["reasons"])
        profile = SearchProfile.from_mapping(negative)
        self.assertEqual(profile.as_dict()["negative_context"], ["INTERNAL PREVIEW"])
        scorer = RulesClassifier(profile)
        self.assertEqual(scorer.score(Candidate(PROFILE["examples"][0], "internal preview")),
                         Relevance(0.25, ("example", "negative_context")))
        self.assertEqual(scorer.score(Candidate(PROFILE["examples"][0], "reward now")),
                         Relevance(1.0, ("example",)))
        self.assertNotIn("negative_context", scorer.score(Candidate("P4C2-V5K8", "internal previewer")).reasons)

    def test_same_code_keeps_separate_relevance_for_positive_and_negative_appearances(self):
        class Engine:
            def analyze(self, image):
                red, _, blue = image.getpixel((0, 0))
                context = "Batch" if red else "Reward" if blue else None
                return {"X2K7-B3L8": (0.9, context + " X2K7-B3L8")} if context else {}

        config = {**CONFIG, "profile": {**PROFILE, "negative_context": ["batch"]}}
        with tempfile.TemporaryDirectory() as tmp, frames([("red", 0), ("black", 1), ("blue", 2)]):
            result = scan(None, tmp, config, engine=Engine())
            self.assertEqual(len(list((Path(tmp) / "frames").glob("*.png"))), 2)
        search = result["search"]
        self.assertEqual(search["results"][0]["appearance_ids"], [1, 2])
        self.assertEqual(search["results"][0]["relevance"], 1)
        self.assertEqual(search["appearance_relevance"], {
            "1": {"score": 0.25, "reasons": ["example", "negative_context"]},
            "2": {"score": 1.0, "reasons": ["example"]},
        })
        self.assertEqual([row["pts"] for row in result["detections"]], [0, 2])
        self.assertEqual(result["analyzed"], 3)

    def test_profile_validation_and_literal_text_in_a_line(self):
        profile = SearchProfile.from_mapping({"description": "  Alerte   orange ",
                                             "examples": [" phrase secrète ", "phrase secrète", ""]})
        self.assertEqual(profile.as_dict(), {"description": "Alerte orange", "examples": ["phrase secrète"]})
        for invalid in (None, {}, {"description": []}, {"examples": "ABC"},
                        {"examples": ["a" * 81]}, {"examples": ["A"] * 13}, {"extra": True}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                settings({"kind": "intelligent", "profile": invalid})

        class OCR:
            def recognize(self, image):
                return [("Lire la Phrase Secrète maintenant", 0.55)]

        with tempfile.TemporaryDirectory() as tmp, frames([("red", 0)]):
            result = scan(None, tmp, {"kind": "intelligent", "profile": profile.as_dict()},
                          ocr_factory=lambda level: OCR())
        self.assertEqual(result["search"]["results"][0]["text"], "Phrase Secrète")
        self.assertEqual(result["search"]["results"][0]["relevance"], 1)

    def test_groups_keep_all_appearances_and_count_distinct_frames(self):
        class Engine:
            def analyze(self, image):
                return {
                    (255, 0, 0): {"A2E3-C4D5": (0.25, "Reward A2E3-C4D5"), "noise": (0.99, "noise")},
                    (0, 0, 255): {"A2E3-C4D5": (0.45, "Archive A2E3-C4D5")},
                    (0, 128, 0): {"noise": (0.9, "noise")},
                    (255, 255, 255): {"A2E3-C4D5": (0.1, "Reward A2E3-C4D5")},
                }.get(image.getpixel((0, 0)), {})

        class OtherClassifier:
            def score(self, candidate):
                return Relevance(float(candidate.text == "noise"), ("alternate",))

        samples = [("red", 0), ("blue", 1), ("green", 2), ("white", 3), ("black", 4)]
        with tempfile.TemporaryDirectory() as tmp, frames(samples):
            result = scan(None, Path(tmp) / "rules", CONFIG, engine=Engine())
            custom = scan(None, Path(tmp) / "custom", CONFIG, engine=Engine(), classifier=OtherClassifier())
            self.assertEqual({path.name for path in (Path(tmp) / "rules" / "frames").iterdir()},
                             {row["image"] for row in result["detections"]})
        ranked = result["search"]
        self.assertEqual((ranked["unique_count"], ranked["appearance_count"], ranked["hit_frames"]), (2, 4, 4))
        code, noise = ranked["results"]
        self.assertEqual((code["text"], code["appearance_ids"], code["frames"]), ("A2E3-C4D5", [1, 4], 3))
        self.assertEqual((noise["text"], noise["appearance_ids"], noise["frames"]), ("noise", [2, 3], 2))
        self.assertEqual(noise["relevance"], 0)
        self.assertEqual(code["reasons"], ["format", "context"])
        first = result["detections"][0]
        self.assertEqual((first["first_frame"], first["last_frame"], first["frame"], first["confidence"]),
                         (0, 1, 1, 0.45))
        self.assertEqual(first["ocr_line"], "Archive A2E3-C4D5")
        self.assertEqual(result["analyzed"], 5)
        self.assertEqual(custom["detections"], result["detections"])
        self.assertEqual(custom["search"]["results"][0]["text"], "noise")

    def test_ranked_job_http_export_review_and_visual_reference(self):
        class ReferenceEngine:
            def analyze(self, image):
                if image.mode != "RGB":
                    raise RuntimeError("Expected RGB.")
                return {"EXAMPLE-42": (0.8, "EXAMPLE-42")}

        class OCR:
            def recognize(self, image):
                return {255: [("Reward X2K7-B3L8", 0.25)], 0: []}[image.getpixel((0, 0))[0]]

        registry = EngineRegistry()
        registry.register("vision", lambda *_: ReferenceEngine())
        positions = [("red", 0), ("blue", 1), ("red", 2)]
        with tempfile.TemporaryDirectory() as tmp, frames(positions), ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.jobs = Jobs(Path(tmp))
            server.origin = f"http://127.0.0.1:{server.server_port}"
            server.token = "test-session-token"
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def request(path, data=None, headers=None, raw=False):
                with urlopen(Request(server.origin + path, data=data, headers=headers or {}), timeout=5) as response:
                    return response.read().decode("utf-8-sig") if raw else json.load(response)

            headers = {"X-CodeHunter-Token": server.token}
            try:
                reference = io.BytesIO()
                Image.new("L", (20, 10), 127).save(reference, format="JPEG")
                with patch("codehunter.web.default_registry", return_value=registry):
                    with self.assertRaises(HTTPError) as forbidden:
                        request("/search/reference", reference.getvalue())
                    self.assertEqual(forbidden.exception.code, 403)
                    self.assertEqual(request("/search/reference", reference.getvalue(), headers),
                                     {"examples": ["EXAMPLE-42"]})
                    with self.assertRaises(HTTPError) as invalid:
                        request("/search/reference", b"invalid image", headers)
                    self.assertEqual(invalid.exception.code, 400)

                with patch.object(server.jobs, "enqueue") as enqueue:
                    body = {**CONFIG, "url": "https://example.test/video.mp4", "authorized": True}
                    remote = request("/jobs/url", json.dumps(body).encode(), headers)
                enqueue.assert_called_once()
                self.assertEqual(request("/jobs/" + remote["id"])["config"]["profile"], PROFILE)

                upload_headers = {**headers, "X-CodeHunter-Search-Profile": quote(json.dumps(PROFILE))}
                with patch("codehunter.web.scan", side_effect=lambda *args, **kwargs:
                           scan(*args, **kwargs, ocr_factory=lambda level: OCR())):
                    job = request("/jobs/file?kind=intelligent&name=wave.mp4", b"synthetic", upload_headers)
                    base = "/jobs/" + job["id"]
                    deadline = time.monotonic() + 5
                    while (state := request(base))["state"] not in ("done", "failed") and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(state["state"], "done", state)
                exported = request(base + "/export.json")
                self.assertEqual(exported["config"]["profile"], PROFILE)
                code = exported["search"]["results"][0]
                self.assertEqual(code["text"], "X2K7-B3L8")
                self.assertEqual(len(code["appearance_ids"]), 2)
                second = code["appearance_ids"][1]
                updated = {"status": "confirmed", "corrected_text": "=reviewed"}
                request(base + f"/review/{second}", json.dumps(updated).encode(), headers)
                result = request(base + "/results")
                self.assertEqual(result["detections"][second - 1]["corrected_text"], "=reviewed")
                table = list(csv.DictReader(io.StringIO(request(base + "/export.csv", raw=True))))
                self.assertEqual(table[second - 1]["result_id"], str(code["id"]))
                self.assertEqual(table[second - 1]["relevance"], "1.0")
                self.assertEqual(table[second - 1]["corrected_text"], "'=reviewed")

                saved = Path(tmp) / job["id"] / "result.json"
                alpha_result = json.loads(saved.read_text())
                del alpha_result["search"]
                saved.write_text(json.dumps(alpha_result))
                restored = request(base + "/results")
                self.assertEqual(restored["search"]["appearance_count"], len(restored["detections"]))
                self.assertNotIn("hit_frames", restored["search"])
                self.assertEqual(restored["detections"][second - 1]["corrected_text"], "=reviewed")
                self.assertNotIn("search", json.loads(saved.read_text()))
            finally:
                server.shutdown()
                thread.join()
                server.jobs.shutdown()
