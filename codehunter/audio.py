"""Yield native audio blocks on the same presentation timeline as video."""
import argparse
import json
import os
from dataclasses import dataclass
from fractions import Fraction

import av

from .decoding import INPUT_OPTIONS


@dataclass(frozen=True)
class AudioBlock:
    stream_index: int
    timeline_origin: Fraction | None
    frame: av.AudioFrame

    def as_dict(self):
        frame = self.frame
        base = frame.time_base
        duration = Fraction(frame.samples, frame.sample_rate) if frame.sample_rate else None
        start = end = None
        if frame.pts is not None and base and self.timeline_origin is not None:
            start = frame.pts * Fraction(base.numerator, base.denominator) - self.timeline_origin
            if duration is not None:
                end = start + duration
        return {
            "modality": "audio",
            "stream_index": self.stream_index,
            "pts": frame.pts,
            "time_base": str(base) if base else None,
            "timeline_origin": str(self.timeline_origin) if self.timeline_origin is not None else None,
            "sample_rate": frame.sample_rate,
            "samples_per_channel": frame.samples,
            "layout": frame.layout.name,
            "format": frame.format.name,
            "start_seconds": str(start) if start is not None else None,
            "end_seconds": str(end) if end is not None else None,
        }


def decode_audio(source, *, stream_index=None, checkpoint=lambda: None):
    """Yield the original decoded sample blocks from one local audio stream."""
    with av.open(os.fspath(source), options=INPUT_OPTIONS) as container:
        stream = next((item for item in container.streams.audio
                       if stream_index is None or item.index == stream_index), None)
        if stream is None:
            if stream_index is not None:
                raise ValueError("El índice indicado no corresponde a una pista de audio.")
            return
        origin = Fraction(container.start_time, av.time_base) if container.start_time is not None else None
        for frame in container.decode(stream):
            checkpoint()
            yield AudioBlock(stream.index, origin, frame)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", help="Archivo de vídeo local.")
    parser.add_argument("--stream", type=int, help="Índice original de la pista de audio.")
    args = parser.parse_args()
    try:
        for block in decode_audio(args.video, stream_index=args.stream):
            print(json.dumps(block.as_dict(), ensure_ascii=False))
    except (ValueError, av.FFmpegError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
