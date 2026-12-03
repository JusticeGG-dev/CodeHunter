"""Verify bounded recognition uses original decoded frames and persists with its source batch."""
import tempfile
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av

from codehunter.hls_monitor import list_events, run_monitor
from codehunter.live_recognition import LiveRecognition
from codehunter.speech import SpeechSegment
from tests.test_hls import hls_origin
from tests.test_hls_renditions import cursors, media_fixture, monitor_args


class FixtureOCR:
    def __init__(self):
        self.frames = 0

    def analyze(self, image):
        if image.mode != "RGB":
            raise ValueError("RGB expected")
        self.frames += 1
        return {"CODE-1": (0.9, "CODE-1")}


class FixtureVoice:
    name = "fixture"

    def __init__(self):
        self.lengths = []

    def transcribe(self, audio, *, language, checkpoint):
        checkpoint()
        with wave.open(str(audio), "rb") as source:
            self.lengths.append(source.getnframes())
            if source.getparams()[:3] != (1, 2, 16_000):
                raise ValueError("Invalid PCM format")
        return [SpeechSegment("texto", 20, 200)]


class TestLiveRecognition(unittest.TestCase):
    def test_native_video_and_bounded_pcm_are_analyzed_once_across_reopen(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            ocr, voice = FixtureOCR(), FixtureVoice()
            with hls_origin(root, media_fixture(root)) as (_, root_url):
                url, options = monitor_args(root_url, ocr_engine=ocr, ocr_name="fixture-ocr", speech_engine=voice,
                                            speech_window_ms=1000)
                for _ in range(4):
                    self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
            events = list_events(state)
        self.assertEqual(ocr.frames, 120)
        self.assertTrue(all(0 < size <= 16_000 for size in voice.lengths))
        self.assertEqual(sum(event["recognition"]["speech"]["samples"] for event in events), sum(voice.lengths))
        self.assertEqual(sum(event["recognition"]["speech"]["clock_gaps"] for event in events), 0)
        self.assertEqual([event["recognition"]["ocr"]["frames"] for event in events], [30] * 4)
        for event in events:
            ocr_rows = event["recognition"]["ocr"]["observations"]
            self.assertEqual(len(ocr_rows), 30)
            self.assertEqual(ocr_rows[0]["pts"], event["first"]["pts"])
            self.assertEqual(ocr_rows[-1]["pts"], event["last"]["pts"])
        windows = [row for event in events for row in event["recognition"]["speech"]["observations"]]
        self.assertEqual(windows[0]["window_pts_seconds"], "0")
        self.assertEqual(windows[0]["start_ms"], 20)
        self.assertEqual(windows[0]["timing"], "estimated")
        timed = [row["start_ms"] for row in windows if row["start_ms"] is not None]
        self.assertEqual(timed, sorted(timed))
        self.assertTrue(any(row["start_ms"] is None and row["timing"] == "outside_audio" for row in windows))

    def test_audio_clock_gap_closes_the_window_without_merging_unrelated_timestamps(self):
        voice = FixtureVoice()
        live = LiveRecognition(speech=voice, window_ms=1000, checkpoint=lambda: None)
        for pts in (0, 20_000):
            frame = av.AudioFrame(format="s16", layout="mono", samples=1600)
            frame.sample_rate = 16_000
            frame.pts = pts
            frame.time_base = Fraction(1, 16_000)
            frame.planes[0].update(bytes(frame.planes[0].buffer_size))
            live.observe("audio", frame)
        result = live.finish()["speech"]
        self.assertEqual(result["clock_gaps"], 1)
        self.assertEqual(result["samples"], 3200)
        self.assertEqual(voice.lengths, [1600, 1600])
        self.assertEqual([row["window_pts_seconds"] for row in result["observations"]], ["0", "5/4"])
        self.assertEqual([row["timing"] for row in result["observations"]], ["clamped", "clamped"])

    def test_recognition_limit_keeps_video_audio_and_subtitle_cursors_uncommitted(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            with hls_origin(root, media_fixture(root)) as (_, root_url):
                url, options = monitor_args(root_url, ocr_engine=FixtureOCR())
                with patch("codehunter.live_recognition.MAX_BATCH_ROWS", 4):
                    with self.assertRaisesRegex(ValueError, "presupuesto"):
                        run_monitor(url, state, batches=1, **options)
                self.assertEqual(list_events(state), [])
                self.assertEqual(cursors(state), {"video": 100, "audio": 700, "subtitles": 3})
                self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                self.assertEqual(len(list_events(state)[0]["recognition"]["ocr"]["observations"]), 30)
