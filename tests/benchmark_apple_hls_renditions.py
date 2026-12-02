"""Measure the first two segments of Apple's public Bip Bop development sample."""
import io
import json
import re
from fractions import Fraction
from urllib.parse import urljoin

import av

from codehunter.decoding import INPUT_OPTIONS
from codehunter.hls import HLSVideo, read_bounded, read_playlist
from codehunter.acquisition import HTTPSMedia, https_origin


ROOT = "https://devstreaming-cdn.apple.com/videos/streaming/examples/img_bipbop_adv_example_fmp4/"
MEDIA = {
    "video": "v2/prog_index.m3u8",
    "audio": "a1/prog_index.m3u8",
    "subtitles": "s1/en/prog_index.m3u8",
}
SEGMENTS = 2
VTT_OPTIONS = {"protocol_whitelist": "file", "format_whitelist": "webvtt"}


def checkpoint():
    pass


def mark(pts, time_base):
    return {"pts": pts, "time_base": str(time_base), "seconds_exact": str(pts * time_base)}


def decode_media(kind, path):
    with HTTPSMedia(urljoin(ROOT, path), {}, checkpoint, streaming=False,
                    allowed_origin=https_origin(ROOT)) as manifest:
        reader = HLSVideo(manifest, {}, checkpoint)
    initialization = reader.take_part()
    rows = []
    for index in range(SEGMENTS):
        part = reader.take_part()
        with av.open(io.BytesIO(initialization + part), options=INPUT_OPTIONS, format="mov") as container:
            stream, = container.streams
            if stream.type != kind:
                raise ValueError(f"Expected {kind}, found {stream.type}.")
            first = last = None
            units = samples = 0
            for frame in container.decode(stream):
                stamp = mark(frame.pts, frame.time_base)
                if last is not None and Fraction(last["seconds_exact"]) >= Fraction(stamp["seconds_exact"]):
                    raise ValueError(f"Non-increasing PTS in {kind} segment {index + 1}.")
                first = stamp if first is None else first
                last = stamp
                units += 1
                if kind == "audio":
                    samples += frame.samples
            if not units:
                raise ValueError(f"No {kind} units in segment {index + 1}.")
            row = {
                "sequence": reader.playlist.sequence + index,
                "received_bytes": len(part),
                "units": units,
                "first": first,
                "last": last,
                "program_date_time": reader.playlist.program_date_times[index],
            }
            if kind == "audio":
                row["samples_per_channel"] = samples
            rows.append(row)
    return {"relative_playlist": path, "initialization_bytes": len(initialization), "segments": rows}


def decode_subtitles(path):
    with HTTPSMedia(urljoin(ROOT, path), {}, checkpoint, streaming=False,
                    allowed_origin=https_origin(ROOT)) as manifest:
        playlist = read_playlist(manifest)
    rows = []
    for index in range(SEGMENTS):
        url, byte_range = playlist.part(index)
        with HTTPSMedia(url, {}, checkpoint, streaming=False, allowed_origin=playlist.origin,
                        max_bytes=65536, byte_range=byte_range) as media:
            part = read_bounded(media, 65536)
        header = part.decode("utf-8-sig").split("\n\n", 1)[0].splitlines()
        if header[0] != "WEBVTT":
            raise ValueError("Expected the standalone WebVTT header from the Apple sample.")
        table = next(line for line in header[1:] if line.startswith("X-TIMESTAMP-MAP="))
        pairs = dict(item.split(":", 1) for item in table.partition("=")[2].split(","))
        if not re.fullmatch(r"[0-9]+", pairs["MPEGTS"]) or pairs["LOCAL"] != "00:00:00.000":
            raise ValueError("Expected the zero-local clock mapping from the Apple sample.")
        mpegts = int(pairs["MPEGTS"])
        if not 0 <= mpegts < 2**33:
            raise ValueError("MPEGTS is outside its 33-bit range.")
        with av.open(io.BytesIO(part), options=VTT_OPTIONS, format="webvtt") as container:
            stream, = container.streams
            cues = [
                {
                    "start": mark(packet.pts, packet.time_base),
                    "duration_seconds_exact": str(packet.duration * packet.time_base),
                    "mapped_start_seconds_exact": str(Fraction(mpegts, 90_000) + packet.pts * packet.time_base),
                }
                for packet in container.demux(stream)
                if packet.size
            ]
        rows.append({
            "sequence": playlist.sequence + index,
            "received_bytes": len(part),
            "program_date_time": playlist.program_date_times[index],
            "x_timestamp_map_mpegts": mpegts,
            "x_timestamp_map_local": pairs["LOCAL"],
            "cues": cues,
        })
    return {"relative_playlist": path, "segments": rows}


def observation(video, audio, subtitles):
    comparisons = []
    for video_segment, audio_segment, subtitle_segment in zip(video["segments"], audio["segments"],
                                                               subtitles["segments"], strict=True):
        a = Fraction(audio_segment["first"]["seconds_exact"])
        v = Fraction(video_segment["first"]["seconds_exact"])
        cue = Fraction(subtitle_segment["cues"][0]["mapped_start_seconds_exact"])
        comparisons.append({
            "sequences": [row["sequence"] for row in (video_segment, audio_segment, subtitle_segment)],
            "audio_first_minus_video_first_seconds_exact": str(a - v),
            "cue_first_minus_video_first_seconds_exact": str(cue - v),
        })
    return comparisons


def main():
    video = decode_media("video", MEDIA["video"])
    audio = decode_media("audio", MEDIA["audio"])
    subtitles = decode_subtitles(MEDIA["subtitles"])
    print(json.dumps({
        "source": "Apple Developer Bip Bop fMP4",
        "source_documentation": "https://developer.apple.com/streaming/examples/",
        "pyav": av.__version__,
        "mode": "bounded control with manually selected public media playlists",
        "video": video, "audio": audio, "subtitles": subtitles,
        "clock_comparisons": observation(video, audio, subtitles),
    }, indent=2))


if __name__ == "__main__":
    main()
