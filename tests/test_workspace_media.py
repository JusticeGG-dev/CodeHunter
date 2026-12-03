import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from codehunter.core import scan, settings
from codehunter.speech import SpeechSegment
from codehunter.web import Jobs
from codehunter.workspace_media import observe_workspace, playback_caption_tracks, playback_captions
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
    def test_playback_caps_preroll_and_projects_legacy_cues_without_mutation(self):
        cues = [
            {"stream_index": 1, "pts": -1, "time_base": "1/4", "duration": 3,
             "display_start_ms": 0, "display_end_ms": 750, "start_ms": 20, "end_ms": 770, "text": "Inicio"},
            {"stream_index": 1, "pts": -6, "time_base": "1/4", "duration": 3, "text": "Fuera"},
            {"stream_index": 2, "start_ms": 100, "end_ms": 500, "timeline_origin": "5/4", "text": "Anterior"},
            {"stream_index": 3, "start_ms": 200, "end_ms": 900, "text": "Sin origen"},
        ]
        before = [cue.copy() for cue in cues]
        tracks = playback_caption_tracks({"subtitles": {"state": "done", "cues": cues}})
        self.assertIn("00:00:00.000 --> 00:00:00.500\nInicio", playback_captions(tracks, 1))
        self.assertNotIn("Fuera", playback_captions(tracks, 1))
        self.assertIn("00:00:01.350 --> 00:00:01.750\nAnterior", playback_captions(tracks, 2))
        self.assertIn("00:00:00.200 --> 00:00:00.900\nSin origen", playback_captions(tracks, 3))
        self.assertEqual(cues, before)

    def test_visual_reference_and_optional_failure_preserve_ocr_evidence(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source = make_multimedia(root)
            config = settings({})
            baseline = scan(source, root / "baseline", config, engine=VisibleCode())
            expected = baseline["detections"][0]
            png = (root / "baseline" / "frames" / expected["image"]).read_bytes()
            jobs = Jobs(root / "jobs", object_model=root / "model.onnx")

            def scan_test(path, output, options, progress, *, checkpoint):
                return scan(path, output, options, progress, engine=VisibleCode(), checkpoint=checkpoint)

            try:
                previous, complete = jobs.create("Anterior", config, "done")
                frame_path = previous / "frames" / expected["image"]
                frame_path.parent.mkdir()
                frame_path.write_bytes(png)
                reference = {"visual_mode": "reference",
                             "visual_reference": complete["id"] + "/frames/" + expected["image"]}
                with self.assertRaisesRegex(ValueError, "descarga completa"):
                    jobs.visual_options(reference, "stream")
                visual = jobs.visual_options(reference, None)
                with (patch("codehunter.web.scan", scan_test),
                      patch("codehunter.web.YOLOXCPU", side_effect=ValueError("Modelo de prueba inválido."))):
                    modes = (visual, jobs.visual_options({"visual_mode": "objects"}, None))
                    results = []
                    for option in modes:
                        folder, job = jobs.create("Vídeo", config, "queued", visual=option)
                        (folder / "source").write_bytes(source.read_bytes())
                        jobs.enqueue(folder, job)
                        status, _ = wait_for_job(lambda: jobs.status(folder), timeout=12)
                        self.assertEqual(status["state"], "done")
                        result = jobs.result(folder)
                        self.assertEqual(result["decoded"], baseline["decoded"])
                        row = result["detections"][0]
                        self.assertEqual(row["pts"], expected["pts"])
                        self.assertEqual((folder / "frames" / row["image"]).read_bytes(), png)
                        results.append((folder, result["visual"]))
                folder, report = results[0]
                self.assertEqual(report["engine"], "image-reference")
                match = next(row for row in report["observations"] if row["pts"] == expected["pts"])
                with (Image.open(folder / "visual" / "frames" / match["image"]) as visual_png,
                      Image.open(io.BytesIO(png)) as original_png):
                    self.assertEqual(visual_png.size, original_png.size)
                    self.assertEqual(visual_png.tobytes(), original_png.tobytes())
                self.assertEqual(results[1][1]["state"], "failed")
            finally:
                jobs.shutdown()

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

    def test_speech_adds_estimated_cross_references_and_keeps_source_evidence(self):
        class FixtureSpeech:
            name = "fixture"

            def transcribe(self, audio, *, language, checkpoint):
                return [SpeechSegment("Café verde", 50, 400), SpeechSegment("Fuera", 700, 800)]

        with tempfile.TemporaryDirectory() as name:
            source = make_multimedia(Path(name))
            config = settings({"kind": "intelligent", "profile": {"description": "Busca café"},
                               "modalities": ["speech", "subtitles"]})
            result = {"detections": [{"id": 7, "text": "K7DX-83QP", "timestamp_ms": 199, "image": "7.png"},
                                     {"id": 9, "text": "VX4P-67HT", "timestamp_ms": 700, "image": "9.png"}]}
            output = observe_workspace(source, result, config, lambda: None, streaming=False, speech_engine=FixtureSpeech())
        speech = output["speech"]
        first, outside = speech["segments"]
        self.assertEqual((speech["state"], speech["first_sample_seconds"], first["timing"]), ("done", "1/8", "estimated"))
        self.assertEqual((first["start_ms"], first["end_ms"], first["relevance"]), (175, 525, 0.58))
        self.assertEqual((first["detection_ids"], first["subtitle_indices"]), ([7], [0]))
        self.assertEqual((outside["timing"], outside["start_ms"]), ("outside_audio", None))
        self.assertEqual([row["image"] for row in result["detections"]], ["7.png", "9.png"])
