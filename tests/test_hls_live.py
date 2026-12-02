import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from codehunter.acquisition import HTTPSMedia
from codehunter.hls import HLSError, configured_media_origin
from codehunter.hls_live import LiveHLSVideo, probe
from codehunter.hls_monitor import list_events, run_monitor
from tests.test_hls import SegmentOrigin, create_vod, hashes, hls_origin


def snapshot(start, clips, *, closed=False, independent=False, dates=None):
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:1",
             f"#EXT-X-MEDIA-SEQUENCE:{start}", '#EXT-X-MAP:URI="init.mp4"']
    if independent:
        lines.append("#EXT-X-INDEPENDENT-SEGMENTS")
    for clip in clips:
        if dates and clip in dates:
            lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{dates[clip]}")
        lines.extend(("#EXTINF:1.0,", f"clip-{clip:02d}.m4s"))
    if closed:
        lines.append("#EXT-X-ENDLIST")
    return ("\n".join(lines) + "\n").encode()


class RollingOrigin(SegmentOrigin):
    def do_GET(self):
        if self.path != "/video.m3u8":
            return super().do_GET()
        index = self.server.requests[self.path]
        self.server.requests[self.path] += 1
        content = self.server.snapshots[min(index, len(self.server.snapshots) - 1)]
        if content is None:
            self.send_error(503)
        else:
            self.body(content, "application/vnd.apple.mpegurl")


@contextmanager
def rolling_origin(directory, media, snapshots):
    # Reuse the same local TLS origin and capture request counts.
    with hls_origin(directory, media, handler=RollingOrigin) as (origin, url):
        origin.snapshots = snapshots
        yield origin, url


class TestHLSLive(unittest.TestCase):
    def test_explicit_cdn_origin_reads_complete_segments_and_leaves_ll_parts_unused(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            cdn_root, playlist_root = root / "cdn", root / "playlist"
            cdn_root.mkdir()
            playlist_root.mkdir()
            media = create_vod(cdn_root, fragmented=True, seconds=2)
            with hls_origin(cdn_root, media) as (cdn, _):
                cdn_url = f"https://localhost:{cdn.server_port}"
                playlist = snapshot(100, (0, 1), independent=True).decode()
                playlist = playlist.replace('URI="init.mp4"', f'URI="{cdn_url}/init.mp4"')
                playlist = playlist.replace("\nclip-", f"\n{cdn_url}/clip-")
                playlist = playlist.replace("#EXT-X-VERSION:7", "#EXT-X-VERSION:9\n#EXT-X-SERVER-CONTROL:CAN-BLOCK-RELOAD=YES\n"
                                            "#EXT-X-PART-INF:PART-TARGET=0.25")
                playlist += f'#EXT-X-PART:DURATION=0.25,URI="{cdn_url}/ignored.m4s"\n'
                with hls_origin(playlist_root, {"/video.m3u8": playlist.encode()}, tls_from=cdn_root) as (_, url):
                    with self.assertRaises(HLSError) as error:
                        probe(url, max_segments=2, idle_limit=3)
                    self.assertEqual(error.exception.code, "hls_origin")
                    report = probe(url, max_segments=2, idle_limit=3, media_origins=[configured_media_origin(cdn_url)])
                    self.assertEqual(report["decoded_frames"], 60)
                    self.assertEqual(cdn.requests["/init.mp4"], 1)
                    self.assertEqual(cdn.requests["/ignored.m4s"], 0)
                    self.assertEqual([cdn.requests[f"/clip-{index:02}.m4s"] for index in range(2)], [1, 1])

    def test_sliding_playlist_retries_and_reads_every_segment_once(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            reference = root / "reference.mp4"
            reference.write_bytes(b"".join(data for path, data in media.items() if not path.endswith(".m3u8")))
            snapshots = [snapshot(100, (0, 1)), None, snapshot(101, (1, 2)), snapshot(102, (2, 3), closed=True)]
            with rolling_origin(root, media, snapshots) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=False) as manifest:
                    source = LiveHLSVideo(manifest, {}, lambda: None, max_segments=8, idle_limit=6)
                pixels = hashes(source)
            self.assertEqual(pixels, hashes(reference))
            self.assertEqual(len(pixels), 120)
            self.assertEqual((source.playlist_loads, source.playlist_retries, source.segments_read), (3, 1, 4))
            self.assertEqual([origin.requests[f"/clip-{index:02}.m4s"] for index in range(4)], [1] * 4)

    def test_missing_sequence_stops_without_reading_later_segments(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            snapshots = [snapshot(100, (0,)), snapshot(102, (2, 3), closed=True)]
            with rolling_origin(root, media, snapshots) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=False) as manifest:
                    source = LiveHLSVideo(manifest, {}, lambda: None, max_segments=8, idle_limit=4)
                with self.assertRaises(HLSError) as error:
                    hashes(source)
            self.assertEqual(error.exception.code, "hls_live_gap")
            self.assertEqual(origin.requests["/clip-02.m4s"], 0)

    def test_requested_segment_limit_does_not_poll(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            with rolling_origin(root, media, [snapshot(100, (0, 1))]) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=False) as manifest:
                    source = LiveHLSVideo(manifest, {}, lambda: None, max_segments=1, idle_limit=4)
                self.assertEqual(len(hashes(source)), 30)
            self.assertEqual(origin.requests["/video.m3u8"], 1)
            self.assertEqual(origin.requests["/clip-01.m4s"], 0)

    def test_idle_limit_terminates_open_source(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            with rolling_origin(root, media, [snapshot(100, (0,))]) as (_, url):
                with self.assertRaises(HLSError) as error:
                    probe(url, max_segments=4, idle_limit=1)
            self.assertEqual(error.exception.code, "hls_live_idle")

    def test_probe_reports_time_to_first_frame_and_transport_counts(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            versions = [snapshot(100, (0, 1)), None, snapshot(101, (1, 2, 3), closed=True)]
            with rolling_origin(root, media, versions) as (_, url):
                result = probe(url, max_segments=8, idle_limit=4)
            self.assertEqual((result["decoded_frames"], result["segments"], result["playlist_retries"]), (120, 4, 1))
            self.assertGreater(result["first_frame_seconds"], 0)
            self.assertLess(result["first"]["pts"], result["last"]["pts"])
            self.assertEqual(result["program_date_time"]["tagged_segments"], 0)
            self.assertIsNone(result["program_date_time"]["first_segment_utc"])

    def test_monitor_reopens_and_recovers_without_duplicate_segments_or_events(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            state = root / "monitor.sqlite3"
            reference = root / "reference.mp4"
            reference.write_bytes(b"".join(data for path, data in media.items() if not path.endswith(".m3u8")))
            timestamps = hashes(reference)
            dates = {0: "2026-01-01T10:30:00.123+0100", 1: "2026-01-01T04:30:01.123-0500",
                     2: "2026-01-01T04:30:02.123-05:00", 3: "2026-01-01T04:30:03.123-05:00"}
            versions = [snapshot(100, (0, 1), independent=True, dates=dates), None,
                        snapshot(101, (1, 2, 3), closed=True, independent=True, dates=dates)]
            published = []

            def receive(event):
                self.assertEqual(list_events(state, after=event["event_id"] - 1)[0]["next_sequence"], event["next_sequence"])
                published.append(event)

            with rolling_origin(root, media, versions) as (origin, url):
                self.assertEqual(run_monitor(url, state, batch_segments=2, idle_limit=4, batches=1, on_event=receive), 1)
                self.assertEqual(run_monitor(url, state, batch_segments=2, idle_limit=4, on_event=receive), 1)
                self.assertEqual(run_monitor(url, state, batch_segments=2, idle_limit=4, on_event=receive), 0)
                self.assertEqual([origin.requests[f"/clip-{index:02}.m4s"] for index in range(4)], [1] * 4)
            stable = list_events(state)
            self.assertEqual([(event["event_id"], event["start_sequence"], event["next_sequence"], event["decoded_frames"])
                              for event in stable], [(1, 100, 102, 60), (2, 102, 104, 60)])
            self.assertEqual(list_events(state, after=1), stable[1:])
            for event, start, end in zip(stable, (0, 60), (59, 119), strict=True):
                for position, index in (("first", start), ("last", end)):
                    pts, time_base, _ = timestamps[index]
                    self.assertEqual(event[position], {"pts": pts, "time_base": str(time_base)})
            self.assertEqual(stable[1]["reconnects"], 1)
            self.assertTrue(stable[1]["closed"])
            self.assertTrue(all(event["persist_to_notification_seconds"] >= 0 for event in published))
            self.assertEqual(stable[0]["program_date_time"], {"first_segment_utc": "2026-01-01T09:30:00.123000Z",
                                                             "last_segment_utc": "2026-01-01T09:30:01.123000Z",
                                                             "tagged_segments": 2, "invalid_tags": 0,
                                                             "strictly_increasing": True, "changed_in_playlist": False})
            self.assertTrue(stable[1]["program_date_time"]["increases_from_previous_batch"])

    def test_programme_dates_do_not_substitute_for_original_media_time(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True, seconds=3)
            initial = {0: "2026-01-01T09:30:01Z", 1: "2026-01-01T09:30:00Z"}
            changed = {1: "2026-01-01T09:30:00.5Z", 2: "2026-01-01T09:30:02+00:60"}
            versions = [snapshot(100, (0, 1), dates=initial), snapshot(101, (1, 2), closed=True, dates=changed)]
            with rolling_origin(root, media, versions) as (_, url):
                result = probe(url, max_segments=4, idle_limit=4)
            self.assertEqual(result["decoded_frames"], 90)
            self.assertGreater(result["last"]["pts"], result["first"]["pts"])
            self.assertEqual(result["program_date_time"], {"first_segment_utc": "2026-01-01T09:30:01.000000Z",
                                                           "last_segment_utc": None, "tagged_segments": 2,
                                                           "invalid_tags": 1, "strictly_increasing": False,
                                                           "changed_in_playlist": True})

    def test_monitor_fails_if_saved_segment_leaves_the_playlist(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            state = root / "monitor.sqlite3"
            versions = [snapshot(100, (0,), independent=True), snapshot(102, (2, 3), closed=True, independent=True)]
            with rolling_origin(root, media, versions) as (origin, url):
                self.assertEqual(run_monitor(url, state, batch_segments=1, idle_limit=4, batches=1), 1)
                with self.assertRaises(HLSError) as error:
                    run_monitor(url, state, batch_segments=1, idle_limit=4, batches=1)
                self.assertEqual(error.exception.code, "hls_live_gap")
                self.assertEqual(origin.requests["/clip-02.m4s"], 0)
            self.assertEqual([event["next_sequence"] for event in list_events(state)], [101])
