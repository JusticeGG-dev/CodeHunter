"""Exercise authorized segmented video, real TLS, and the same FFmpeg decoder."""
import hashlib
import os
import re
import tempfile
import unittest
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import av

from codehunter.acquisition import HTTPSMedia
from codehunter.core import scan, settings
from codehunter.decoding import decoded_video, display_image
from codehunter.hls import HLSError, HLSVideo, parse_playlist, program_date_time
from codehunter.web import Jobs
from tests.job_wait import wait_for_job
from tests.test_portable_evidence import FixtureEngine
from tests.test_streaming import FixtureOrigin, fixture_origin


class SegmentOrigin(FixtureOrigin):
    def do_GET(self):
        self.server.requests[self.path] += 1
        payload = self.server.media.get(self.path)
        if self.path == "/busy.ts" and self.server.requests[self.path] == 1:
            self.send_error(503)
        elif (self.path == "/retry.ts" and self.server.requests[self.path] == 1) or self.path == "/cut.ts":
            self.body(payload[:188], "video/mp2t", declared=len(payload))
        elif self.path == "/stall.ts":
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.server.blocked.set()
            self.server.release.wait(5)
        elif payload is None:
            self.send_error(404)
        else:
            super().do_GET()


class RangedSegmentOrigin(SegmentOrigin):
    def do_GET(self):
        if self.path != "/parts.mp4":
            return super().do_GET()
        payload = self.server.media[self.path]
        header = self.headers.get("Range", "")
        self.server.ranges.append(header)
        if self.server.ignore_ranges:
            return self.body(payload, "video/mp4")
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", header)
        if match is None:
            return self.send_error(416)
        start, end = map(int, match.groups())
        self.body(payload[start:end + 1], "video/mp4", byte_range=f"bytes {start}-{end}/{len(payload)}")

    def send_header(self, keyword, value):
        if keyword == "ETag" and self.path == "/parts.mp4" and self.server.replace_resource and len(self.server.ranges) > 1:
            value = '"changed"'
        super().send_header(keyword, value)


@contextmanager
def hls_origin(root, media, handler=SegmentOrigin, *, tls_from=None):
    with fixture_origin(root, media, handler, tls_from=tls_from) as (origin, cert):
        origin.requests = Counter()
        with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
            yield origin, f"https://localhost:{origin.server_port}/video.m3u8"


def create_vod(directory, *, fragmented=False, seconds=4):
    manifest = directory / "video.m3u8"
    suffix = "m4s" if fragmented else "ts"
    options = {"hls_time": "1", "hls_playlist_type": "vod", "hls_segment_type": "fmp4" if fragmented else "mpegts",
               "hls_segment_filename": str(directory / f"clip-%02d.{suffix}")}
    with av.open(str(manifest), "w", format="hls", options=options) as output:
        stream = output.add_stream("libx264", rate=30, options={"sc_threshold": "0"})
        stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
        stream.codec_context.gop_size = 30
        stream.codec_context.max_b_frames = 2
        for index in range(seconds * 30):
            frame = av.VideoFrame(320, 180, "yuv420p")
            for plane, value in zip(frame.planes, ((index * 3) % 192 + 16, 110, 150), strict=True):
                plane.update(bytes([value]) * plane.buffer_size)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    paths = [manifest, *sorted(directory.glob(f"clip-*.{suffix}"))]
    if fragmented:
        paths.insert(1, directory / "init.mp4")
    return {f"/{path.name}": path.read_bytes() for path in paths}


def hashes(source):
    with decoded_video(source, lambda: None) as video:
        return [(frame.pts, frame.time_base, hashlib.sha256(display_image(frame).tobytes()).hexdigest())
                for frame in video.frames]


def scan_fixture(source, output, config, progress, *, checkpoint):
    return scan(source, output, config, progress, engine=FixtureEngine(), checkpoint=checkpoint)


class TestHLS(unittest.TestCase):
    def test_programme_dates_require_a_valid_explicit_timezone(self):
        for suffix in ("", "+0560", "+24:00", "+2400", "+05:30:01", "-05"):
            with self.subTest(suffix=suffix):
                self.assertEqual(program_date_time("2026-01-01T00:00:00.050" + suffix), "")
        for suffix in ("+0530", "+05:30"):
            with self.subTest(suffix=suffix):
                self.assertEqual(program_date_time("2026-01-01T00:00:00.050" + suffix),
                                 "2025-12-31T18:30:00.050000Z")

    def test_exact_byte_ranges_and_implicit_offsets_preserve_video(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            source_media = create_vod(root, fragmented=True, seconds=2)
            chunks = [data for path, data in source_media.items() if not path.endswith(".m3u8")]
            reference = root / "reference.mp4"
            reference.write_bytes(b"".join(chunks))
            init, first, second = map(len, chunks)
            playlist = (f'#EXTM3U\n#EXT-X-MAP:BYTERANGE="{init}@0",URI="parts.mp4"\n'
                        f"#EXTINF:1.0,\n#EXT-X-BYTERANGE:{first}@{init}\nparts.mp4\n"
                        f"#EXTINF:1.0,\n#EXT-X-BYTERANGE:{second}\nparts.mp4\n#EXT-X-ENDLIST\n").encode()
            media = {"/video.m3u8": playlist, "/parts.mp4": reference.read_bytes()}
            for ignore_ranges, replace_resource in ((False, False), (True, False), (False, True)):
                with self.subTest(ignore_ranges=ignore_ranges, replace_resource=replace_resource), \
                        hls_origin(root, media, handler=RangedSegmentOrigin) as (origin, url):
                    origin.ignore_ranges, origin.replace_resource = ignore_ranges, replace_resource
                    with HTTPSMedia(url, {}, lambda: None, streaming=False) as manifest:
                        reader = HLSVideo(manifest, {}, lambda: None)
                    if ignore_ranges or replace_resource:
                        with self.assertRaises(HLSError) as error:
                            hashes(reader)
                        self.assertEqual(error.exception.code, "hls_segment")
                    else:
                        self.assertEqual(hashes(reader), hashes(reference))
                        self.assertEqual(origin.ranges, [f"bytes=0-{init - 1}", f"bytes={init}-{init + first - 1}",
                                                        f"bytes={init + first}-{init + first + second - 1}"])
                        self.assertEqual(reader.bytes_read, init + first + second)

    def test_closed_manifest_and_explicit_rejections(self):
        prefix = b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n"
        clip = b"#EXTINF:1.0,Title\n/sub/clip.ts\n"
        closing = b"#EXT-X-ENDLIST\n"
        url = "https://example.com/vod/video.m3u8"
        playlist = parse_playlist(prefix + clip + closing, url)
        self.assertEqual((playlist.segments, playlist.duration), (("https://example.com/sub/clip.ts",), 1))
        for material, code in ((prefix + clip, "hls_live"),
                               (prefix + b"#EXT-X-DISCONTINUITY\n" + clip + closing, "hls_unsupported"),
                               (prefix + b"#EXT-X-KEY:METHOD=AES-128\n" + clip + closing, "hls_unsupported"),
                               (prefix + clip.replace(b"/sub/", b"https://other.invalid/") + closing, "hls_origin"),
                               (prefix + b"#EXTINF:nan,\nclip.ts\n" + closing, "hls_playlist")):
            with self.subTest(code=code), self.assertRaises(HLSError) as error:
                parse_playlist(material, url)
            self.assertEqual(error.exception.code, code)

    def test_segment_order_and_recovery_preserve_every_frame(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root)
            reference = root / "reference.ts"
            reference.write_bytes(b"".join(data for path, data in media.items() if path.endswith(".ts")))
            media["/busy.ts"] = media.pop("/clip-01.ts")
            media["/retry.ts"] = media.pop("/clip-02.ts")
            media["/video.m3u8"] = media["/video.m3u8"].replace(b"clip-01.ts", b"busy.ts").replace(b"clip-02.ts", b"retry.ts")
            with hls_origin(root, media) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=True) as manifest:
                    source = HLSVideo(manifest, {}, lambda: None)
                    self.assertEqual(dict(origin.requests), {"/video.m3u8": 1})
                    actual = hashes(source)
            expected = hashes(reference)
            self.assertEqual(len(expected), 120)
            self.assertEqual(expected, actual)
            self.assertEqual((source.segments_read, source.retries, source.duration), (4, 2, 4))
            self.assertEqual(dict(origin.requests), {"/video.m3u8": 1, "/clip-00.ts": 1, "/busy.ts": 2,
                                                     "/retry.ts": 2, "/clip-03.ts": 1})

    def test_fragmented_mp4_preserves_timestamps_and_pixels(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            reference = root / "reference.mp4"
            reference.write_bytes(b"".join(data for path, data in media.items() if not path.endswith(".m3u8")))
            with hls_origin(root, media) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=True) as manifest:
                    source = HLSVideo(manifest, {}, lambda: None)
                    actual = hashes(source)
            self.assertEqual(len(actual), 120)
            self.assertEqual(hashes(reference), actual)
            self.assertEqual((source.segments_read, origin.requests["/init.mp4"]), (4, 1))

    def test_analysis_starts_before_the_last_segment_is_requested(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, seconds=16)
            with hls_origin(root, media) as (origin, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=True) as manifest:
                    source = HLSVideo(manifest, {}, lambda: None)
                    with decoded_video(source, lambda: None) as video:
                        self.assertIsNotNone(next(video.frames).pts)
                        self.assertGreater(source.segments_read, 0)
                        self.assertLess(source.segments_read, len(source.segments))
                        self.assertEqual(origin.requests["/clip-15.ts"], 0)

    def test_repeated_timestamps_are_reported(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root, fragmented=True)
            media["/clip-01.m4s"] = media["/clip-00.m4s"]
            with hls_origin(root, media) as (_, url):
                with HTTPSMedia(url, {}, lambda: None, streaming=True) as manifest:
                    source = HLSVideo(manifest, {}, lambda: None)
                    with self.assertRaises(HLSError) as error:
                        hashes(source)
            self.assertEqual(error.exception.code, "hls_timestamps")

    def test_job_persists_only_evidence_and_clears_failed_or_cancelled_work(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            media = create_vod(root)
            media["/cut.ts"] = media["/stall.ts"] = media["/clip-02.ts"]
            playlist = media["/video.m3u8"]
            with hls_origin(root, media) as (origin, url), patch("codehunter.web.scan", scan_fixture):
                jobs = Jobs(root / "jobs")
                self.addCleanup(jobs.shutdown)

                def start():
                    directory, job = jobs.create("VOD", settings({}), "queued", "stream")
                    jobs.enqueue(directory, job, url)
                    return directory

                completed = start()
                state, _ = wait_for_job(lambda: jobs.status(completed), timeout=15)
                self.assertEqual((state["state"], state.get("decoded")), ("done", 120), state)
                self.assertEqual({path.name for path in completed.iterdir()}, {"job.json", "result.json", "frames"})
                result = jobs.result(completed)
                self.assertEqual(result["metrics"]["hls"]["segments"], 4)
                self.assertEqual(result["metrics"]["retained_source_bytes"], 0)
                self.assertEqual(result["detections"][0]["samples"], 120)

                media["/video.m3u8"] = playlist.replace(b"clip-02.ts", b"cut.ts")
                broken = start()
                state, _ = wait_for_job(lambda: jobs.status(broken), timeout=15)
                self.assertEqual((state["state"], state.get("failure_phase"), state.get("error_code")),
                                 ("failed", "streaming", "hls_segment"), state)
                self.assertEqual(origin.requests["/cut.ts"], 3)
                self.assertEqual({path.name for path in broken.iterdir()}, {"job.json"})

                media["/video.m3u8"] = playlist.replace(b"clip-02.ts", b"stall.ts")
                cancelled = start()
                self.assertTrue(origin.blocked.wait(5))
                self.assertEqual(jobs.cancel(cancelled), "cancelling")
                origin.release.set()
                state, _ = wait_for_job(lambda: jobs.status(cancelled), timeout=15)
                self.assertEqual(state["state"], "cancelled", state)
                self.assertEqual({path.name for path in cancelled.iterdir()}, {"job.json"})
