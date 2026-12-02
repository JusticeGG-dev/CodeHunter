import json
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from codehunter.acquisition import Cancelled
from codehunter.speech import SpeechSegment, WhisperCPP, transcribe_recording, transcribe_window, vosk_segments, whisper_segments


class TestSpeech(unittest.TestCase):
    def test_parser_rejects_bad_offsets(self):
        value = {"transcription": [{"text": "Café", "offsets": {"from": 0, "to": 100}}]}
        self.assertEqual(whisper_segments(json.dumps(value)), [SpeechSegment("Café", 0, 100)])
        for invalid in (-1, 200, "0", True):
            value["transcription"][0]["offsets"]["from"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                whisper_segments(json.dumps(value))

        vosk = {"text": "café verde", "result": [{"start": 0.3}, {"end": 0.81}]}
        self.assertEqual(vosk_segments(json.dumps(vosk)), [SpeechSegment("café verde", 300, 810)])
        self.assertEqual(vosk_segments('{"text": ""}'), [])
        vosk["result"][0]["start"] = -0.1
        with self.assertRaises(ValueError):
            vosk_segments(json.dumps(vosk))

    def test_original_audio_offset_and_explicit_estimated_clock(self):
        class FixtureEngine:
            name = "fixture"

            def transcribe(engine, audio, *, language, checkpoint):
                with wave.open(str(audio), "rb") as wav:
                    self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
                    self.assertEqual(wav.getnframes(), 2800)
                return [SpeechSegment("Café verde", 50, 900), SpeechSegment("Estimación fuera", 800, 900)]

        with tempfile.TemporaryDirectory() as name:
            source = Path(name) / "offset.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=25:d=1",
                            "-itsoffset", "0.125", "-f", "lavfi", "-i", "sine=sample_rate=48000:d=0.5",
                            "-c:v", "libx264", "-c:a", "pcm_s16le", str(source)], check=True, capture_output=True)
            result = transcribe_window(source, FixtureEngine(), start_ms=100, duration_ms=200, language="es")
        self.assertEqual(result["first_sample_seconds"], "1/8")
        first, second = result["segments"]
        self.assertEqual((first["start_ms"], first["end_ms"], first["engine_end_ms"], first["timing"]),
                         (175, 300, 900, "clamped"))
        self.assertEqual((second["start_ms"], second["end_ms"], second["timing"]), (None, None, "outside_audio"))

    def test_limit_is_enforced_before_opening_media(self):
        with self.assertRaises(ValueError):
            transcribe_window("absent.mp4", None, duration_ms=30_001)

    def test_recording_uses_bounded_overlapping_windows_and_marks_cutoff(self):
        class FixtureEngine:
            name = "fixture"

            def __init__(self):
                self.audio = []

            def transcribe(engine, audio, *, language, checkpoint):
                with wave.open(str(audio), "rb") as wav:
                    engine.audio.append(wav.readframes(wav.getnframes()))
                return [SpeechSegment("Café", 100, 200)]

        with tempfile.TemporaryDirectory() as name:
            wav_source = Path(name) / "three-seconds.wav"
            source = wav_source.with_suffix(".mkv")
            pcm = bytes(range(256)) * 375
            with wave.open(str(wav_source), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(pcm)
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav_source), "-c:a", "copy", str(source)],
                           check=True, capture_output=True)
            engine = FixtureEngine()
            with patch("codehunter.speech.MAX_WINDOW_MS", 1000), patch("codehunter.speech.OVERLAP_MS", 200), \
                    patch("codehunter.speech.MAX_RECORDING_MS", 2600):
                speech = transcribe_recording(source, engine, language="es")
            self.assertEqual((speech["samples"], speech["windows"], speech["coverage_limited"]), (41600, 3, True))
            self.assertEqual(engine.audio, [pcm[:32000], pcm[25600:57600], pcm[51200:83200]])
            self.assertEqual([(row["window"], row["start_ms"]) for row in speech["segments"]], [(1, 100), (2, 900), (3, 1700)])
            with patch("codehunter.speech.MAX_WINDOW_MS", 1000), patch("codehunter.speech.OVERLAP_MS", 200):
                speech = transcribe_recording(source, FixtureEngine(), language="es")
            self.assertEqual((speech["samples"], speech["windows"], speech["coverage_limited"]), (48000, 4, False))

    def test_cancellation_stops_the_local_process(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            binary = model = root / "fixture"
            binary.touch()
            audio = root / "window.wav"
            engine = WhisperCPP(binary, model)
            with patch("codehunter.speech.subprocess.Popen") as start:
                process = start.return_value.__enter__.return_value
                process.poll.return_value = None
                calls = iter((False, True))

                def checkpoint():
                    if next(calls):
                        raise Cancelled

                with self.assertRaises(Cancelled):
                    engine.transcribe(audio, language="es", checkpoint=checkpoint)
                process.kill.assert_called_once()
                process.wait.assert_called_once()
