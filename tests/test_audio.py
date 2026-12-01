import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from codehunter.audio import decode_audio
from codehunter.correlation import correlate_audio_subtitles
from codehunter.subtitles import extract_subtitles


class TestAudioBlocks(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required for the audio fixture.")
    def test_audio_offset_and_exact_native_sample_interval(self):
        with tempfile.TemporaryDirectory() as name:
            video = Path(name) / "offset.mkv"
            subtitles = Path(name) / "audio.srt"
            subtitles.write_text("1\n00:00:00,126 --> 00:00:00,146\nAudio\n", encoding="utf-8")
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=25:d=1",
                "-itsoffset", "0.125", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:d=0.5",
                "-i", str(subtitles), "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0",
                "-c:v", "libx264", "-c:a", "pcm_s16le", "-c:s", "srt", str(video),
            ], check=True, capture_output=True)
            items = list(decode_audio(video, stream_index=1))
            first = items[0].as_dict()
            self.assertEqual((first["pts"], first["time_base"], first["timeline_origin"]), (125, "1/1000", "0"))
            self.assertEqual((first["sample_rate"], first["samples_per_channel"]), (48000, 1024))
            self.assertEqual(Fraction(first["start_seconds"]), Fraction(1, 8))
            self.assertEqual(Fraction(first["end_seconds"]) - Fraction(first["start_seconds"]), Fraction(1024, 48000))
            self.assertEqual(sum(block.frame.samples for block in items), 24000)
            matches = list(correlate_audio_subtitles(iter(items), extract_subtitles(video)))
            self.assertEqual([(cue.text, block.frame.pts, indices) for cue, block, indices in matches],
                             [("Audio", 125, slice(48, 1008))])
            with self.assertRaises(ValueError):
                list(decode_audio(video, stream_index=0))
