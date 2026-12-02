import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from codehunter.acquisition import HTTPSMedia
from codehunter.hls import HLSError
from codehunter.hls_live import LiveHLSVideo, probe
from codehunter.hls_monitor import list_events, run_monitor
from tests.test_hls import SegmentOrigin, create_vod, hashes, hls_origin


def snapshot(start, clips, *, closed=False, independent=False):
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", "#EXT-X-TARGETDURATION:1",
             f"#EXT-X-MEDIA-SEQUENCE:{start}", '#EXT-X-MAP:URI="init.mp4"']
    if independent:
        lines.append("#EXT-X-INDEPENDENT-SEGMENTS")
    for clip in clips:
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

    def test_monitor_reopens_and_recovers_without_duplicate_segments_or_events(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            state = root / "monitor.sqlite3"
            reference = root / "reference.mp4"
            reference.write_bytes(b"".join(data for path, data in media.items() if not path.endswith(".m3u8")))
            timestamps = hashes(reference)
            versions = [snapshot(100, (0, 1), independent=True), None,
                        snapshot(101, (1, 2, 3), closed=True, independent=True)]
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
