import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import av

from codehunter.audio import decode_audio
from codehunter.hls_monitor import list_events, run_monitor
from codehunter.live_tracks import LiveTracks, presentation
from codehunter.subtitles import extract_subtitles
from tests.test_hls import hashes
from tests.test_hls_live import rolling_origin, snapshot


def fragmented_fixture(directory):
    captions = directory / "cue.srt"
    captions.write_text("1\n00:00:00,125 --> 00:00:00,850\nCafé verde\n\n"
                        "2\n00:00:02,180 --> 00:00:03,150\nCódigo azul\n", encoding="utf-8")
    path = directory / "multitrack.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4",
                    "-f", "lavfi", "-i", "sine=sample_rate=48000:d=4", "-i", str(captions),
                    "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:v", "libx264", "-g", "30",
                    "-sc_threshold", "0", "-bf", "2", "-c:a", "aac", "-c:s", "mov_text",
                    "-movflags", "+empty_moov+default_base_moof+frag_keyframe", str(path)],
                   check=True, capture_output=True)
    raw = path.read_bytes()
    initialization = bytearray()
    parts = []
    offset = 0
    while offset < len(raw):
        length = int.from_bytes(raw[offset:offset + 4])
        kind = raw[offset + 4:offset + 8]
        box = raw[offset:offset + length]
        if kind in (b"ftyp", b"moov"):
            initialization.extend(box)
        elif kind == b"moof":
            parts.append(bytearray(box))
        elif kind == b"mdat":
            parts[-1].extend(box)
        offset += length
    media = {"/init.mp4": bytes(initialization), **{f"/clip-{index:02d}.m4s": bytes(part) for index, part in enumerate(parts)}}
    dates = {}
    wall_origin = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    for index, part in enumerate(parts):
        local = directory / "one-fragment.mp4"
        local.write_bytes(initialization + part)
        with av.open(str(local)) as container:
            first = min(packet.pts * packet.time_base for packet in container.demux() if packet.size and packet.pts is not None)
        dates[index] = (wall_origin + timedelta(microseconds=round(first * 1_000_000))).isoformat()
    return path, media, dates


class TestLiveTracks(unittest.TestCase):
    def test_monitor_decodes_three_tracks_on_one_connection_per_segment(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            reference, media, dates = fragmented_fixture(root)
            reference_video = hashes(reference)
            reference_audio = list(decode_audio(reference))
            reference_cues = list(extract_subtitles(reference))
            observed = {"video": [], "audio": [], "subtitle": []}
            observe = LiveTracks.observe

            def record(tracks, stream, pts, base):
                observed[stream.type].append((pts, base))
                return observe(tracks, stream, pts, base)

            state = root / "monitor.sqlite3"
            versions = [snapshot(100, (0, 1), independent=True, dates=dates), None,
                        snapshot(101, (1, 2, 3), closed=True, independent=True, dates=dates)]
            with rolling_origin(root, media, versions) as (origin, url), patch.object(LiveTracks, "observe", record):
                for _ in range(2):
                    self.assertEqual(run_monitor(url, state, batch_segments=2, idle_limit=4, batches=1, multitrack=True), 1)
                self.assertEqual([origin.requests[f"/clip-{index:02d}.m4s"] for index in range(4)], [1] * 4)
            batches = list_events(state)

        self.assertEqual([batch["decoded_frames"] for batch in batches], [60, 60])
        self.assertEqual(observed["video"], [(pts, base) for pts, base, _ in reference_video])
        self.assertEqual(observed["audio"], [(row.frame.pts, row.frame.time_base) for row in reference_audio])
        for batch, begin, end in zip(batches, (0, 60), (59, 119), strict=True):
            for name, index in (("first", begin), ("last", end)):
                pts, base, _ = reference_video[index]
                self.assertEqual(batch[name], {"pts": pts, "time_base": str(base)})
        audio = [batch["multitrack"]["tracks"][1] for batch in batches]
        self.assertEqual(sum(row["units"] for row in audio), len(reference_audio))
        self.assertEqual(sum(row["samples_per_channel"] for row in audio), sum(row.frame.samples for row in reference_audio))
        self.assertLess(presentation(audio[0]["last"]), presentation(audio[1]["first"]))
        cues = [cue for batch in batches for cue in batch["multitrack"]["subtitles"]]
        self.assertEqual([(cue["text"], cue["pts"], cue["duration"]) for cue in cues],
                         [(cue.text, cue.pts, cue.duration) for cue in reference_cues])
        self.assertTrue(all(cue["overlapping_track_ranges"] == [0, 1] for cue in cues))
        anchors = [anchor for batch in batches for anchor in batch["multitrack"]["clock_candidates"]]
        self.assertEqual([anchor["sequence"] for anchor in anchors], [100, 101, 102, 103])
        self.assertTrue(all(abs(anchor["delta_residual_us"]) <= 1 for anchor in anchors[1:]))
        self.assertEqual(batches[1]["reconnects"], 1)
