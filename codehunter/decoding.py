"""Decode the original video frames through FFmpeg (PyAV)."""
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction

import av

from .hls import HLSError, HLSVideo

FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,mpeg,flv,ogg,asf"
INPUT_OPTIONS = {"protocol_whitelist": "file", "format_whitelist": FORMATS}


class DecodeError(ValueError):
    """The selected input could not provide playable video frames."""


@dataclass
class Video:
    frames: Iterator[av.VideoFrame]
    stream_index: int
    duration_ms: int | None
    origin: Fraction | None


@contextmanager
def decoded_video(source, checkpoint):
    local = isinstance(source, (str, os.PathLike))
    hls = isinstance(source, HLSVideo)
    try:
        with av.open(os.fspath(source) if local else source, options=INPUT_OPTIONS,
                     format=source.format if hls else None) as container:
            stream = next((s for s in container.streams.video if not s.disposition & s.disposition.attached_pic), None)
            if stream is None:
                raise DecodeError("El origen no contiene una pista de vídeo reproducible.")
            stream.codec_context.thread_count = 2
            duration = round(container.duration / 1000) if container.duration is not None else None
            if hls:
                duration = round(source.duration * 1000) if source.duration is not None else None
            origin = Fraction(container.start_time, av.time_base) if container.start_time is not None else None

            def frames():
                previous = None
                for frame in container.decode(stream):
                    checkpoint()
                    if not local and frame.is_corrupt:
                        raise DecodeError("FFmpeg detectó un fotograma dañado en el streaming.")
                    if hls:
                        stamp = frame.pts * frame.time_base if frame.pts is not None and frame.time_base else None
                        if stamp is None or previous is not None and stamp <= previous:
                            raise HLSError("hls_timestamps", "HLS contiene marcas temporales ausentes o discontinuas.")
                        previous = stamp
                    yield frame
                if hls and not source.complete():
                    raise HLSError("hls_incomplete", "FFmpeg terminó antes de leer todos los segmentos HLS.")

            yield Video(frames(), stream.index, duration, origin)
    except av.FFmpegError as error:
        raise DecodeError("FFmpeg no pudo leer el vídeo completo con este modo de adquisición.") from error
    finally:
        if hls and source.failure is not None:
            raise source.failure


def display_image(frame):
    image = frame.to_image()
    if frame.rotation:
        image = image.rotate(frame.rotation, expand=True)
    return image
