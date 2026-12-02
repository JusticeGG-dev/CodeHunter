import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codehunter.core import scan, settings
from codehunter.web import Jobs
from codehunter.workspace_media import observe_workspace
from tests.job_wait import wait_for_job


class VisibleCode:
    def analyze(self, image):
        return {"K7DX-83QP": (0.95, "K7DX-83QP")}


def make_multimedia(root):
    source = root / "source.mkv"
    captions = root / "captions.srt"
    captions.write_text("1\n00:00:00,000 --> 00:00:00,500\nCafé verde\n", encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=1",
                    "-itsoffset", "0.125", "-f", "lavfi", "-i", "sine=sample_rate=48000:d=0.5",
                    "-i", str(captions), "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0",
                    "-c:v", "libx264", "-c:a", "pcm_s16le", "-c:s", "srt", str(source)],
                   check=True, capture_output=True)
    return source


class TestWorkspaceMedia(unittest.TestCase):
    def test_job_retains_original_ocr_and_persists_optional_result(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source = make_multimedia(root)
            config = settings({"kind": "intelligent", "profile": {"description": "Busca café"}})
            baseline = scan(source, root / "baseline", config, engine=VisibleCode())
            jobs = Jobs(root / "jobs")
            try:
                config["modalities"] = ["audio", "subtitles"]
                folder, job = jobs.create("Grabación", config, "queued")
                (folder / "source").write_bytes(source.read_bytes())

                def scan_test(path, output, options, progress, *, checkpoint):
                    return scan(path, output, options, progress, engine=VisibleCode(), checkpoint=checkpoint)

                with patch("codehunter.web.scan", scan_test):
                    jobs.enqueue(folder, job)
                    state, _ = wait_for_job(lambda: jobs.status(folder), timeout=12)
                self.assertEqual(state["state"], "done", state)
                result = jobs.result(folder)
                observed = result["multimodal"]
                self.assertEqual(observed["audio"]["first"]["start_seconds"], "1/8")
                self.assertEqual(observed["audio"]["samples_per_channel"], 24_000)
                self.assertEqual(observed["subtitles"]["cues"][0]["relevance"], 0.58)
                self.assertEqual(observed["subtitles"]["related"][0]["relevance"], 0.24)
                self.assertEqual(observed["subtitles"]["related"][0]["cue_index"], 0)
                self.assertEqual(observed["subtitles"]["related"][0]["detection_id"], baseline["detections"][0]["id"])
                self.assertEqual(result["search"], baseline["search"])
                self.assertEqual([(row["id"], row["pts"], row["image"]) for row in result["detections"]],
                                 [(row["id"], row["pts"], row["image"]) for row in baseline["detections"]])
                image = result["detections"][0]["image"]
                self.assertEqual((folder / "frames" / image).read_bytes(), (root / "baseline/frames" / image).read_bytes())
            finally:
                jobs.shutdown()
            recovered = Jobs(root / "jobs")
            try:
                self.assertEqual(recovered.result(folder)["multimodal"], observed)
            finally:
                recovered.shutdown()

    def test_old_job_options_and_streaming_leave_ocr_available(self):
        self.assertNotIn("modalities", settings({}))
        self.assertEqual(settings({"modalities": "audio,subtitles"})["modalities"], ["audio", "subtitles"])
        with self.assertRaises(ValueError):
            settings({"modalities": ["audio", "audio"]})
        with patch("codehunter.workspace_media.decode_audio") as audio:
            output = observe_workspace(None, {}, {"modalities": ["audio", "subtitles"]}, lambda: None, streaming=True)
        self.assertEqual(output, {"audio": {"state": "unavailable"}, "subtitles": {"state": "unavailable"}})
        audio.assert_not_called()

    def test_subtitle_limit_keeps_selected_audio(self):
        with tempfile.TemporaryDirectory() as name:
            source = make_multimedia(Path(name))
            with patch("codehunter.workspace_media.SUBTITLE_BYTES_LIMIT", 1):
                observations = observe_workspace(source, {}, {"modalities": ["subtitles", "audio"]},
                                                 lambda: None, streaming=False)
            self.assertEqual(observations["subtitles"]["state"], "failed")
            self.assertEqual(observations["audio"]["state"], "done")
