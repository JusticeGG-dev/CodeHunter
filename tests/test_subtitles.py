import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from codehunter.correlation import correlate_subtitles
from codehunter.decoding import decoded_video
from codehunter.search import SearchProfile
from codehunter.subtitles import SubtitleObservation, extract_subtitles, subtitle_results


class TestSubtitleObservations(unittest.TestCase):
    def test_missing_original_clock_stays_explicit(self):
        observation = SubtitleObservation(1, None, "Texto", None, None, None, None, 0, 100)
        self.assertIsNone(observation.as_dict()["start_ms"])
        self.assertIsNone(observation.as_dict()["end_ms"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required for the subtitle fixture.")
    def test_local_mkv_and_mp4_keep_original_timing(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source = root / "text.srt"
            source.write_text(
                "1\n00:00:00,125 --> 00:00:00,500\nCafé <i>verde</i>\n\n"
                "2\n00:00:00,625 --> 00:00:01,100\nLínea uno\nLínea dos\n",
                encoding="utf-8",
            )
            for suffix, codec in (("mkv", "srt"), ("mkv", "ass"), ("mp4", "mov_text")):
                with self.subTest(container=suffix, codec=codec):
                    target = root / f"source-{codec}.{suffix}"
                    subprocess.run([
                        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=25:d=1.5",
                        "-i", str(source), "-map", "0:v:0", "-map", "1:s:0", "-metadata:s:s:0", "language=spa",
                        "-c:v", "libx264", "-c:s", codec, str(target),
                    ], check=True, capture_output=True)
                    observations = list(extract_subtitles(target, stream_index=1))
                    self.assertEqual(len(observations), 2)
                    self.assertEqual([item.text for item in observations], ["Café verde", "Línea uno\nLínea dos"])
                    self.assertEqual([item.language for item in observations], ["spa", "spa"])
                    self.assertEqual([item.pts * item.time_base * 1000 for item in observations], [125, 625])
                    self.assertEqual([(item.as_dict()["start_ms"], item.as_dict()["end_ms"]) for item in observations],
                                     [(125, 500), (625, 1100)])
                    with self.assertRaises(ValueError):
                        list(extract_subtitles(target, stream_index=0))
                    profile = SearchProfile.from_mapping({"examples": ["Café verde"]})
                    ranked = list(subtitle_results(target, profile=profile))
                    self.assertEqual(len(ranked), 2)
                    self.assertEqual(ranked[0]["relevance"], 1)
                    self.assertEqual(ranked[0]["relevance_reasons"], ("example",))
                    self.assertEqual(ranked[1]["relevance"], 0)
                    self.assertEqual(ranked[1]["start_ms"], 625)
            shifted = root / "shifted.mkv"
            subprocess.run([
                "ffmpeg", "-v", "error", "-i", str(root / "source-srt.mkv"), "-map", "0",
                "-c", "copy", "-output_ts_offset", "1.25", str(shifted),
            ], check=True, capture_output=True)
            first_cue, _ = extract_subtitles(shifted)
            first = first_cue.as_dict()
            self.assertEqual((first["pts"], first["timeline_origin"], first["start_ms"]), (1375, "5/4", 125))
            with decoded_video(shifted, lambda: None) as video:
                frames = [{"id": index, "pts": frame.pts, "time_base": str(frame.time_base)}
                          for index, frame in enumerate(video.frames)]
            matching_ids = [index for index, _ in correlate_subtitles({"detections": frames}, [first_cue])]
            self.assertEqual(matching_ids, list(range(4, 13)))
