"""Measure HLS program dates against UTC embedded at frame capture in a local live source."""
import io
import json
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import av

from codehunter.acquisition import HTTPSMedia
from codehunter.decoding import INPUT_OPTIONS
from codehunter.hls_live import LiveHLSVideo
from tests.test_hls import FixtureOrigin, hls_origin


FPS = 15
WIDTH, HEIGHT = 384, 64
CELL = WIDTH // 64
CLOCK_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
SEGMENTS = 4


def checkpoint():
    pass


class ClockOrigin(FixtureOrigin):
    def do_GET(self):
        if not re.fullmatch(r"/(?:video\.m3u8|init\.mp4|clock-\d{3}\.m4s)", self.path):
            self.send_error(404)
            return
        try:
            path = self.server.media / self.path[1:]
            payload = path.read_bytes()
        except FileNotFoundError:
            self.send_error(404)
            return
        self.server.requests[self.path] += 1
        self.body(payload, "application/vnd.apple.mpegurl" if path.suffix == ".m3u8" else "video/mp4")


def produce(directory):
    options = {
        "hls_time": "1", "hls_list_size": "8", "hls_segment_type": "fmp4",
        "hls_flags": "independent_segments+program_date_time+temp_file",
        "hls_segment_filename": str(directory / "clock-%03d.m4s"),
    }
    written = []
    with av.open(str(directory / "video.m3u8"), "w", format="hls", options=options) as output:
        stream = output.add_stream("libx264", rate=FPS, options={
            "preset": "ultrafast", "tune": "zerolatency", "sc_threshold": "0",
        })
        stream.width, stream.height, stream.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        stream.codec_context.gop_size = FPS
        stream.codec_context.max_b_frames = 0
        output.start_encoding()
        start = time.monotonic()
        for index in range((SEGMENTS + 1) * FPS):
            time.sleep(max(0, start + index / FPS - time.monotonic()))
            stamp_us = time.time_ns() // 1_000
            written.append(stamp_us)
            stamp = (stamp_us << 10) | index
            frame = av.VideoFrame(WIDTH, HEIGHT, "yuv420p")
            frame.pts = index
            frame.time_base = Fraction(1, FPS)
            luma = frame.planes[0]
            line = b"".join(bytes([238 if stamp & (1 << bit) else 18]) * CELL for bit in range(63, -1, -1))
            luma.update((line + bytes(luma.line_size - WIDTH)) * HEIGHT)
            for chroma in frame.planes[1:]:
                chroma.update(bytes([128]) * chroma.buffer_size)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    return written


def decoded_stamp(frame):
    luma = frame.planes[0]
    row = memoryview(luma)[HEIGHT // 2 * luma.line_size:]
    value = 0
    for bit in range(64):
        value = (value << 1) | (row[bit * CELL + CELL // 2] >= 128)
    return value >> 10, value & 1023


def instant_us(iso):
    delta = datetime.fromisoformat(iso) - CLOCK_EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def observe(url):
    started = time.monotonic()
    with HTTPSMedia(url, {}, checkpoint, streaming=False) as manifest:
        source = LiveHLSVideo(manifest, {}, checkpoint, max_segments=SEGMENTS, idle_limit=6, resumable=True)
    live_at_opening = not source.playlist.closed
    initialization = source.take_part()
    rows = []
    stamps = []
    while part := source.take_part():
        declared_utc = source.program_dates[-1]
        if not declared_utc:
            raise ValueError("The live HLS source did not provide a recognized program date.")
        dates_us = instant_us(declared_utc)
        with av.open(io.BytesIO(initialization + part), options=INPUT_OPTIONS, format="mov") as container:
            frames = [(frame.pts, frame.time_base, *decoded_stamp(frame)) for frame in container.decode(video=0)]
        first_pts, first_base, first_capture, _ = frames[0]
        errors = [round(dates_us + ((pts * base) - (first_pts * first_base)) * 1_000_000 - captured)
                  for pts, base, captured, _ in frames]
        stamps.extend((captured, index) for _, _, captured, index in frames)
        rows.append({
            "sequence": source.start_sequence + source.segments_read - 1,
            "program_date_time": declared_utc,
            "first_capture_utc_us": first_capture,
            "first_pts": first_pts,
            "time_base": str(first_base),
            "frames": len(frames),
            "first_tag_minus_capture_us": errors[0],
            "mapped_frame_minus_capture_us_min": min(errors),
            "mapped_frame_minus_capture_us_max": max(errors),
        })
    return stamps, {
        "playlist_open_at_start": live_at_opening,
        "playlist_loads": source.playlist_loads,
        "segments": rows,
        "acquisition_seconds": time.monotonic() - started,
    }


def main():
    with tempfile.TemporaryDirectory() as temporary, ThreadPoolExecutor(max_workers=1) as pool:
        directory = Path(temporary)
        with hls_origin(directory, directory, ClockOrigin) as (origin, url):
            capture = pool.submit(produce, directory)
            deadline = time.monotonic() + 8
            while not (directory / "video.m3u8").exists():
                if capture.done():
                    capture.result()
                if time.monotonic() >= deadline:
                    raise TimeoutError("The live HLS source did not write its first playlist.")
                time.sleep(0.02)
            stamps, result = observe(url)
            written = capture.result(timeout=8)
            expected = [(value, index) for index, value in enumerate(written[:SEGMENTS * FPS])]
            if stamps != expected or not result["playlist_open_at_start"] or result["playlist_loads"] < 2:
                raise ValueError("The live capture did not preserve the UTC stamps through playlist updates.")
            raw_playlist = (directory / "video.m3u8").read_text()
            raw_tags = [line.partition(":")[2] for line in raw_playlist.splitlines()
                        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:")]
            result.update({
                "raw_program_date_times": raw_tags[:SEGMENTS],
                "decoder": f"PyAV {av.__version__}", "fps": FPS, "capture_clock": "time.time_ns recorded in pixels",
                "hls_clock": "FFmpeg program_date_time", "decoded_frame_stamps": len(stamps),
                "origin_requests": dict(origin.requests),
            })
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
