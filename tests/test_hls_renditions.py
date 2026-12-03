"""Drive independent timed renditions through the durable HTTPS monitor."""
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

from codehunter.hls import HLSError
from codehunter.hls_monitor import list_events, monitor_store, monitor_summary, run_monitor
from codehunter.hls_renditions import MPEG_RATE, MPEG_WRAP, read_cues
from tests.test_hls import SegmentOrigin, create_vod, hls_origin


def caption(text, stamp_map=0):
    return f"WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:{stamp_map},LOCAL:00:00:00.000\n\n{text}".encode()


def media_fixture(root):
    video = root / "video"
    audio = root / "audio"
    video.mkdir()
    audio.mkdir()
    files = {f"/video{name}": data for name, data in create_vod(video, fragmented=True).items()}
    listing = files["/video/video.m3u8"].decode().replace("#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-MEDIA-SEQUENCE:100")
    listing = listing.replace("#EXTINF", "#EXT-X-INDEPENDENT-SEGMENTS\n#EXTINF", 1)
    files["/video/video.m3u8"] = listing.encode()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=sample_rate=48000:d=4",
                    "-c:a", "aac", "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
                    "-hls_segment_type", "fmp4", "-hls_flags", "independent_segments",
                    "-start_number", "700", "audio.m3u8"], cwd=audio, check=True, capture_output=True)
    # This fixture's audio-only encoder writes independently decodable AAC fragments.
    audio_listing = (audio / "audio.m3u8").read_text()
    if "#EXT-X-INDEPENDENT-SEGMENTS" not in audio_listing:
        audio_listing = audio_listing.replace("#EXTINF", "#EXT-X-INDEPENDENT-SEGMENTS\n#EXTINF", 1)
        (audio / "audio.m3u8").write_text(audio_listing)
    files.update({f"/audio/{item.name}": item.read_bytes() for item in audio.iterdir()})
    files["/sub/list.m3u8"] = (b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:3\n"
                              b"#EXTINF:2,\n0.vtt\n#EXTINF:2,\n1.vtt\n#EXT-X-ENDLIST\n")
    crossing = "00:00:01.750 --> 00:00:02.250\nCruce\n\n"
    files["/sub/0.vtt"] = caption("00:00:00.500 --> 00:00:00.900\nInicio\n\n" + crossing)
    files["/sub/1.vtt"] = caption(crossing + "00:00:03.250 --> 00:00:03.700\nFinal\n")
    return files


def monitor_args(root_url, **overrides):
    base = root_url.rsplit("/", 1)[0]
    return (base + "/video/video.m3u8", {
        "batch_segments": 1, "idle_limit": 3, "audio_url": base + "/audio/audio.m3u8",
        "subtitles_url": base + "/sub/list.m3u8", **overrides,
    })


def cursors(state):
    with closing(sqlite3.connect(state)) as db:
        raw = db.execute("SELECT payload FROM rendition_state WHERE id = 1").fetchone()[0]
    return {role: row["next_sequence"] for role, row in json.loads(raw)["positions"].items()}


class InterruptibleOrigin(SegmentOrigin):
    def do_GET(self):
        if self.path == "/audio/audio700.m4s" and not self.server.release_audio.is_set():
            self.server.waiting_on_audio.set()
            self.server.release_audio.wait(10)
        super().do_GET()


class TestRenditionMonitor(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_monitor_state_is_private_on_create_and_reopen(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "monitor.sqlite3"
            with monitor_store(path) as db, db:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0)
                db.execute("INSERT INTO events(payload) VALUES (?)", ('{"value": "fixture"}',))
            path.chmod(0o644)
            with monitor_store(path):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(list_events(path), [{"event_id": 1, "value": "fixture"}])

    def test_decodes_unaligned_sequences_and_deduplicates_crossing_cues_after_reopen(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            files = media_fixture(root)
            with hls_origin(root, files) as (origin, root_url):
                url, options = monitor_args(root_url)
                for _ in range(4):
                    self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                self.assertEqual(run_monitor(url, state, **options), 0)
                for path in files:
                    if path.endswith((".m4s", ".vtt")):
                        self.assertEqual(origin.requests[path], 1, path)
                with self.assertRaisesRegex(ValueError, "distinto"):
                    run_monitor(url, state, **{**options, "subtitles_url": options["subtitles_url"] + "?changed=1"})
            events = list_events(state)
            self.assertEqual([row["decoded_frames"] for row in events], [30] * 4)
            self.assertEqual([row["rendition_cursors"]["audio"] for row in events[:3]], [701, 701, 702])
            self.assertEqual([row["rendition_cursors"]["subtitles"] for row in events], [4, 4, 5, 5])
            self.assertEqual([row["next_sequence"] for row in events], [101, 102, 103, 104])
            self.assertEqual([[cue["text"] for cue in row["multitrack"]["subtitles"]] for row in events],
                             [["Inicio"], ["Cruce"], [], ["Final"]])
            self.assertTrue(all(cue["overlapping_track_ranges"] == [0, 1]
                                for row in events for cue in row["multitrack"]["subtitles"]))
            self.assertEqual(monitor_summary(state)["state"], "closed")

    def test_killing_process_during_audio_acquisition_reopens_every_uncommitted_cursor(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            files = media_fixture(root)
            with hls_origin(root, files, InterruptibleOrigin) as (origin, root_url):
                origin.waiting_on_audio = threading.Event()
                origin.release_audio = threading.Event()
                url, options = monitor_args(root_url)
                process = subprocess.Popen([sys.executable, "-m", "codehunter.hls_monitor", url, str(state),
                    "--authorized", "--batch-segments", "1", "--batches", "1", "--audio-url", options["audio_url"],
                    "--subtitles-url", options["subtitles_url"]], env=os.environ.copy(), stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE)
                try:
                    self.assertTrue(origin.waiting_on_audio.wait(8))
                    self.assertEqual(origin.requests["/video/clip-00.m4s"], 1)
                    self.assertEqual(cursors(state), {"video": 100, "audio": 700, "subtitles": 3})
                    process.kill()
                    process.communicate(timeout=5)
                    self.assertEqual(list_events(state), [])
                finally:
                    origin.release_audio.set()
                    if process.poll() is None:
                        process.kill()
                        process.communicate(timeout=5)
                self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                self.assertEqual(origin.requests["/video/clip-00.m4s"], 2)
                self.assertEqual(cursors(state), {"video": 101, "audio": 701, "subtitles": 4})
                self.assertEqual([row["event_id"] for row in list_events(state)], [1])

    def test_rolling_live_and_discontinuity_keep_last_atomic_checkpoint(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            files = media_fixture(root)
            wall = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
            for path in ("/video/video.m3u8", "/audio/audio.m3u8", "/sub/list.m3u8"):
                listing = files[path].decode().replace("#EXT-X-ENDLIST\n", "").replace("#EXT-X-PLAYLIST-TYPE:VOD\n", "")
                # ffmpeg starts these audio and video lists on the same UTC epoch.
                tag = f"#EXT-X-PROGRAM-DATE-TIME:{wall.isoformat()}\n#EXTINF"
                files[path] = listing.replace("#EXTINF", tag, 1).encode()
            with hls_origin(root, files) as (_, root_url):
                url, options = monitor_args(root_url)
                self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                initial = cursors(state)
                original = files["/sub/list.m3u8"]
                files["/sub/list.m3u8"] = original.replace(b"0.vtt\n", b"0.vtt\n#EXT-X-DISCONTINUITY\n")
                with self.assertRaisesRegex(HLSError, "DISCONTINUITY"):
                    run_monitor(url, state, batches=1, **options)
                self.assertEqual(cursors(state), initial)
                self.assertEqual(len(list_events(state)), 1)
                files["/sub/list.m3u8"] = original.replace(b"MEDIA-SEQUENCE:3", b"MEDIA-SEQUENCE:5")
                with self.assertRaises(HLSError) as gap:
                    run_monitor(url, state, batches=1, **options)
                self.assertEqual(gap.exception.code, "hls_live_gap")
                self.assertEqual(cursors(state), initial)
                self.assertEqual(len(list_events(state)), 1)
                files["/sub/list.m3u8"] = original
                next_wall = (wall + timedelta(seconds=1)).isoformat()
                video = files["/video/video.m3u8"]
                body = video[video.index(b"#EXTINF"):].splitlines(keepends=True)
                header = video[:video.index(b"#EXT-X-PROGRAM-DATE-TIME")].replace(
                    b"#EXT-X-MEDIA-SEQUENCE:100", b"#EXT-X-MEDIA-SEQUENCE:101")
                files["/video/video.m3u8"] = header + f"#EXT-X-PROGRAM-DATE-TIME:{next_wall}\n".encode() + b"".join(body[2:])
                self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                self.assertEqual(cursors(state), {"video": 102, "audio": 701, "subtitles": 4})

    def test_commits_video_prefix_and_stops_at_saved_discontinuity_after_restart(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            files = media_fixture(root)
            wall = "2026-12-03T10:00:00Z"
            for path in ("/video/video.m3u8", "/audio/audio.m3u8", "/sub/list.m3u8"):
                files[path] = files[path].replace(b"#EXTINF", f"#EXT-X-PROGRAM-DATE-TIME:{wall}\n#EXTINF".encode(), 1)
            video = "/video/video.m3u8"
            original = files[video]
            files[video] = original.replace(b"clip-01.m4s\n", b"clip-01.m4s\n#EXT-X-DISCONTINUITY\n")
            with hls_origin(root, files) as (origin, root_url):
                url, options = monitor_args(root_url)
                self.assertEqual(run_monitor(url, state, batches=1, **{**options, "batch_segments": 4}), 1)
                self.assertEqual(cursors(state), {"video": 102, "audio": 701, "subtitles": 4})
                event, = list_events(state)
                self.assertEqual((event["decoded_frames"], event["segments"], event["closed"]), (60, 2, False))
                files[video] = original  # Restart with a manifest that omitted the observed boundary.
                with self.assertRaises(HLSError) as error:
                    run_monitor(url, state, batches=1, **options)
                self.assertEqual(error.exception.code, "hls_discontinuity")
                self.assertEqual(cursors(state), {"video": 102, "audio": 701, "subtitles": 4})
                self.assertEqual(list_events(state), [event])
                self.assertEqual(origin.requests["/video/clip-02.m4s"], 0)

    def test_finishes_partial_batch_when_video_discontinuity_arrives_while_polling(self):
        class PublishingOrigin(SegmentOrigin):
            def do_GET(self):
                if self.path == "/video/video.m3u8" and self.server.requests[self.path] == 1:
                    self.server.media[self.path] = self.server.next_video_playlist
                super().do_GET()

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            state = root / "monitor.sqlite3"
            files = media_fixture(root)
            wall = "2026-12-03T10:00:00Z"
            for path in ("/video/video.m3u8", "/audio/audio.m3u8", "/sub/list.m3u8"):
                files[path] = files[path].replace(b"#EXTINF", f"#EXT-X-PROGRAM-DATE-TIME:{wall}\n#EXTINF".encode(), 1)
            video = "/video/video.m3u8"
            updated = files[video].replace(b"clip-01.m4s\n", b"clip-01.m4s\n#EXT-X-DISCONTINUITY\n")
            files[video] = files[video].split(b"clip-00.m4s\n", 1)[0] + b"clip-00.m4s\n"
            files[video] = files[video].replace(b"#EXT-X-PLAYLIST-TYPE:VOD\n", b"")
            with hls_origin(root, files, PublishingOrigin) as (origin, root_url):
                origin.next_video_playlist = updated.replace(b"#EXT-X-PLAYLIST-TYPE:VOD\n", b"")
                url, options = monitor_args(root_url)
                self.assertEqual(run_monitor(url, state, batches=1, **{**options, "batch_segments": 4}), 1)
                self.assertEqual(origin.requests["/video/video.m3u8"], 2)
                self.assertEqual(origin.requests["/video/clip-02.m4s"], 0)
                event, = list_events(state)
                self.assertEqual((event["decoded_frames"], event["start_sequence"], event["next_sequence"]), (60, 100, 102))

    def test_crosses_verified_epoch_with_pts_reset_and_retries_atomic_batch(self):
        for rolled in (False, True):
            with self.subTest(rolled=rolled), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                state = root / "monitor.sqlite3"
                files = media_fixture(root)
                clock = "#EXT-X-PROGRAM-DATE-TIME:"
                first, second = clock + "2026-12-03T10:00:00Z\n", clock + "2026-12-03T10:00:02Z\n"
                sources = {
                    "video": ("video.m3u8", "clip-01.m4s", 100, 2),
                    "audio": ("audio.m3u8", "audio700.m4s", 700, 1),
                    "sub": ("list.m3u8", "0.vtt", 3, 1),
                }
                updated = {}
                for role, (name, last, sequence, count) in sources.items():
                    path = f"/{role}/{name}"
                    listing = files[path].decode().replace("#EXT-X-PLAYLIST-TYPE:VOD\n", "")
                    header, _, _ = listing.partition("#EXTINF")
                    old_parts = listing[len(header):].split(last + "\n", 1)[0] + last + "\n"
                    new_parts = []
                    for line in old_parts.splitlines(keepends=True):
                        if not line.startswith("#"):
                            part = line.strip()
                            payload = files[f"/{role}/{part}"]
                            if role == "sub":
                                payload = caption("00:00:00.500 --> 00:00:00.900\nInicio\n")
                            files[f"/{role}/next-{part}"] = payload
                            line = "next-" + line
                        new_parts.append(line)
                    following = "".join(new_parts) + "#EXT-X-ENDLIST\n"
                    files[path] = (header + first + old_parts + "#EXT-X-DISCONTINUITY\n" + second + following).encode()
                    updated[path] = (header.replace(f"MEDIA-SEQUENCE:{sequence}", f"MEDIA-SEQUENCE:{sequence + count}") +
                                     "#EXT-X-DISCONTINUITY-SEQUENCE:1\n" + second + following).encode()
                class DelayedSubtitles(SegmentOrigin):
                    next_manifest = None

                    def do_GET(self):
                        if (self.path == "/sub/list.m3u8" and self.next_manifest is not None
                                and self.server.requests[self.path] >= self.server.publish_subtitles_at):
                            self.server.media[self.path] = self.next_manifest
                        super().do_GET()

                with hls_origin(root, files, DelayedSubtitles) as (origin, root_url):
                    url, options = monitor_args(root_url, batch_segments=4)
                    self.assertEqual(run_monitor(url, state, batches=1, **options), 1)
                    before, = list_events(state)
                    last_cursors = cursors(state)
                    self.assertEqual((before["epoch"], before["decoded_frames"], before["closed"]), (0, 60, False))
                    for key in ["video", "audio", "sub"]:
                        self.assertFalse(any(path.startswith(f"/{key}/next-") for path in origin.requests))
                    if rolled:
                        files.update(updated)
                    # Reject incompatible UTC before starting the new media.
                    sub_manifest = "/sub/list.m3u8"
                    saved_subtitles = files[sub_manifest]
                    files[sub_manifest] = saved_subtitles.replace(b"10:00:02Z", b"10:00:07Z")
                    with self.assertRaises(HLSError) as gap:
                        run_monitor(url, state, **options)
                    self.assertEqual(gap.exception.code, "hls_discontinuity")
                    self.assertEqual(list_events(state), [before])
                    files[sub_manifest] = saved_subtitles
                    # A decoding failure after acquiring video and audio must not commit an epoch.
                    bad = "/sub/next-0.vtt"
                    valid = files[bad]
                    files[bad] = b"invalid"
                    with self.assertRaises(HLSError):
                        run_monitor(url, state, **options)
                    self.assertEqual((cursors(state), list_events(state)), (last_cursors, [before]))
                    files[bad] = valid
                    if not rolled:
                        origin.publish_subtitles_at = origin.requests[sub_manifest] + 1
                        DelayedSubtitles.next_manifest = saved_subtitles
                        files[sub_manifest] = saved_subtitles.split(b"#EXT-X-DISCONTINUITY", 1)[0]
                    self.assertEqual(run_monitor(url, state, **options), 1)
                    self.assertEqual(run_monitor(url, state, **options), 0)
                    earlier, later = list_events(state)
                    self.assertEqual(earlier, before)
                    self.assertEqual(later["epoch_transition"], {"from": 0, "to": 1, "utc": "2026-12-03T10:00:02.000000Z"})
                    self.assertEqual((later["event_id"], later["decoded_frames"], later["closed"]), (2, 60, True))
                    self.assertEqual((earlier["first"], earlier["last"]), (later["first"], later["last"]))
                    self.assertEqual(cursors(state), {"video": 104, "audio": 702, "subtitles": 5})
                    self.assertEqual([cue["text"] for cue in later["multitrack"]["subtitles"]], ["Inicio"])

    def test_webvtt_wrap_preserves_local_pts_and_resolves_expected_epoch(self):
        data = caption("00:00:00.750 --> 00:00:01.250\nReloj\n", MPEG_WRAP - MPEG_RATE // 2)
        start = Fraction(MPEG_WRAP, MPEG_RATE)
        cue, = read_cues(data, start, start + 1, lambda: None)
        self.assertEqual(cue["pts"], 750)
        self.assertEqual(Fraction(cue["start_pts_seconds"]), start + Fraction(1, 4))
        data = caption("00:00:00.250 --> 00:00:00.750\nReloj\n", 0)
        cue, = read_cues(data, start, start + 1, lambda: None)
        self.assertEqual(cue["timestamp_map"]["wrap_epoch"], 1)
        self.assertEqual(Fraction(cue["start_pts_seconds"]), start + Fraction(1, 4))
        with self.assertRaises(HLSError):
            read_cues(b"WEBVTT\n\n", start, start + 1, lambda: None)
