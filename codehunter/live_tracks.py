"""Decode the tracks of independent live fMP4 segments on their native clock."""
import io
import time
from datetime import datetime
from fractions import Fraction

import av

from .decoding import INPUT_OPTIONS, DecodeError
from .hls import HLSError
from .subtitles import TEXT_CODECS, decode_subtitle_packet


MAX_MULTITRACK_SEGMENTS = 16
MAX_STREAMS = 16
MAX_CUES = 128
MAX_TEXT_BYTES = 16 * 1024


def presentation(mark):
    return mark["pts"] * Fraction(mark["time_base"])


def clock_deltas(anchors, previous=None):
    for anchor in anchors:
        if previous is not None:
            elapsed = datetime.fromisoformat(anchor["declared_utc"]) - datetime.fromisoformat(previous["declared_utc"])
            civil_us = (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
            native = Fraction(anchor["earliest_packet_pts_seconds"]) - Fraction(previous["earliest_packet_pts_seconds"])
            anchor["delta_residual_us"] = round(civil_us - native * 1_000_000)
        previous = anchor
    return previous


class LiveTracks:
    def __init__(self):
        self.tracks = {}
        self.cues = []
        self.anchors = []
        self.text_bytes = 0
        self.first_frame_at = None
        self.video_index = None

    def observe(self, stream, pts, base):
        if pts is None or not base:
            raise HLSError("hls_track_timestamps", "Una pista HLS contiene una unidad sin PTS.")
        mark = {"pts": pts, "time_base": str(base)}
        track = self.tracks[stream.index]
        if track["last"] is not None and presentation(mark) <= presentation(track["last"]):
            raise HLSError("hls_track_timestamps", "Una pista HLS repitió o retrocedió sus PTS.")
        if track["first"] is None:
            track["first"] = mark
        track["last"] = mark
        track["units"] += 1
        return track

    def read_fragment(self, init, fragment, *, sequence, program_time, checkpoint):
        buffer = io.BytesIO()
        buffer.write(init)
        buffer.write(fragment)
        buffer.seek(0)
        earliest = None
        video_frames = 0
        with av.open(buffer, options=INPUT_OPTIONS, format="mov") as container:
            streams = [stream for stream in container.streams if stream.type in {"video", "audio", "subtitle"}
                       and not (stream.type == "video" and stream.disposition & stream.disposition.attached_pic)]
            if len(streams) > MAX_STREAMS:
                raise HLSError("hls_track_limit", "El directo supera el límite de pistas multimedia.")
            video = next((stream for stream in streams if stream.type == "video"), None)
            if video is None:
                raise DecodeError("El segmento no tiene una pista de vídeo reproducible.")
            self.video_index = video.index
            for stream in streams:
                self.tracks.setdefault(stream.index, {"stream_index": stream.index, "type": stream.type,
                    "codec": stream.codec_context.name, "first": None, "last": None, "units": 0,
                    "decoded": stream == video or stream.type == "audio" or
                               stream.type == "subtitle" and stream.codec_context.name in TEXT_CODECS})
                if stream == video or stream.type == "audio":
                    stream.codec_context.thread_count = 2 if stream == video else 1
            for packet in container.demux(*streams):
                checkpoint()
                stream = packet.stream
                if packet.size and packet.pts is not None and packet.time_base:
                    stamp = packet.pts * packet.time_base
                    earliest = stamp if earliest is None else min(earliest, stamp)
                if not self.tracks[stream.index]["decoded"]:
                    continue
                if stream.type == "subtitle":
                    self.read_subtitle(packet)
                    continue
                for frame in packet.decode():
                    checkpoint()
                    if frame.is_corrupt:
                        raise DecodeError("FFmpeg detectó una unidad dañada en el directo.")
                    track = self.observe(stream, frame.pts, frame.time_base)
                    if stream.type == "audio":
                        track["samples_per_channel"] = track.get("samples_per_channel", 0) + frame.samples
                    else:
                        video_frames += 1
                        if self.first_frame_at is None:
                            self.first_frame_at = time.monotonic()
        if not video_frames:
            raise DecodeError("El segmento independiente no produjo fotogramas de vídeo.")
        if program_time and earliest is not None:
            self.anchors.append({"sequence": sequence, "declared_utc": program_time,
                                 "earliest_packet_pts_seconds": str(earliest)})

    def read_subtitle(self, packet):
        cue = decode_subtitle_packet(packet, None)
        if cue is None:
            return
        self.text_bytes += len(cue.text.encode("utf-8"))
        if len(self.cues) >= MAX_CUES or self.text_bytes > MAX_TEXT_BYTES:
            raise HLSError("hls_track_limit", "Los subtítulos del lote superan el presupuesto de observaciones.")
        self.observe(packet.stream, cue.pts, cue.time_base)
        start, end = cue.presentation_interval()
        self.cues.append({**cue.as_dict(), "start_pts_seconds": str(start),
                          "end_pts_seconds": str(end) if end is not None else None})

    def result(self):
        for cue in self.cues:
            start = Fraction(cue["start_pts_seconds"])
            end = Fraction(cue["end_pts_seconds"]) if cue["end_pts_seconds"] is not None else start
            cue["overlapping_track_ranges"] = [index for index, row in self.tracks.items()
                if row["type"] in {"audio", "video"} and row["first"] is not None
                and presentation(row["first"]) <= end and presentation(row["last"]) >= start]
        clock_deltas(self.anchors)
        return {"tracks": list(self.tracks.values()), "subtitles": self.cues, "clock_candidates": self.anchors}


def read_live_tracks(source):
    tracks = LiveTracks()
    init = source.take_part()
    try:
        while fragment := source.take_part():
            tracks.read_fragment(init, fragment, sequence=source.start_sequence + source.segments_read - 1,
                                 program_time=source.program_dates[-1], checkpoint=source.checkpoint)
    except av.FFmpegError as error:
        raise DecodeError("FFmpeg no pudo leer las pistas del segmento HLS independiente.") from error
    return tracks
