"""Extract timed text observations from local embedded subtitle tracks."""
import argparse
import json
import os
import re
from dataclasses import dataclass
from fractions import Fraction

import av
from av.subtitles.subtitle import AssSubtitle

from .decoding import INPUT_OPTIONS
from .search import Candidate, RulesClassifier, SearchProfile, example_pattern, tokens


TEXT_CODECS = {"ass", "mov_text", "srt", "ssa", "subrip"}
ASS_OVERRIDES = re.compile(r"\{\\[^{}]*\}")


@dataclass(frozen=True)
class SubtitleObservation:
    stream_index: int
    language: str | None
    text: str
    pts: int | None
    time_base: Fraction | None
    duration: int | None
    timeline_origin: Fraction | None
    display_start_ms: int
    display_end_ms: int | None

    def presentation_interval(self):
        if self.pts is None or self.time_base is None:
            return None, None
        packet = self.pts * self.time_base
        start = packet + Fraction(self.display_start_ms, 1000)
        if self.display_start_ms == 0 and self.duration is not None:
            return start, packet + self.duration * self.time_base
        if self.display_end_ms is not None:
            return start, packet + Fraction(self.display_end_ms, 1000)
        return start, None

    def as_dict(self):
        start = end = None
        if self.timeline_origin is not None:
            begins, ends = self.presentation_interval()
            if begins is not None:
                start = round((begins - self.timeline_origin) * 1000)
            if ends is not None:
                end = round((ends - self.timeline_origin) * 1000)
        return {
            "modality": "subtitle",
            "stream_index": self.stream_index,
            "language": self.language,
            "text": self.text,
            "pts": self.pts,
            "time_base": str(self.time_base) if self.time_base is not None else None,
            "duration": self.duration,
            "timeline_origin": str(self.timeline_origin) if self.timeline_origin is not None else None,
            "display_start_ms": self.display_start_ms,
            "display_end_ms": self.display_end_ms,
            "start_ms": start,
            "end_ms": end,
        }


def extract_subtitles(source, *, stream_index=None, checkpoint=lambda: None):
    """Yield observations in demux order, with timing relative to the source timeline."""
    with av.open(os.fspath(source), options=INPUT_OPTIONS) as container:
        streams = [stream for stream in container.streams.subtitles
                   if stream.codec_context.name in TEXT_CODECS]
        if stream_index is not None:
            streams = [stream for stream in streams if stream.index == stream_index]
            if not streams:
                raise ValueError("La pista indicada no contiene subtítulos de texto compatibles.")
        if not streams:
            return
        origin = Fraction(container.start_time, av.time_base) if container.start_time is not None else None
        for packet in container.demux(*streams):
            checkpoint()
            if not packet.size:
                continue
            decoded = packet.stream.decode2(packet)
            if decoded is None:
                continue
            values = [ASS_OVERRIDES.sub("", rect.dialogue.decode("utf-8", errors="replace")).strip()
                      for rect in decoded.rects if isinstance(rect, AssSubtitle) and rect.dialogue]
            text = "\n".join(filter(None, values))
            if not text:
                continue
            base = packet.time_base
            yield SubtitleObservation(
                stream_index=packet.stream.index,
                language=packet.stream.metadata.get("language"),
                text=text,
                pts=packet.pts,
                time_base=Fraction(base.numerator, base.denominator) if base else None,
                duration=packet.duration if (packet.duration or 0) > 0 else None,
                timeline_origin=origin,
                display_start_ms=decoded.start_display_time,
                display_end_ms=decoded.end_display_time if decoded.end_display_time > decoded.start_display_time else None,
            )


def subtitle_results(source, *, stream_index=None, profile=None):
    classifier = RulesClassifier(profile) if profile is not None else None
    examples = example_pattern(profile.examples) if profile is not None else None
    for observation in extract_subtitles(source, stream_index=stream_index):
        result = observation.as_dict()
        if classifier is not None:
            best = max(
                (classifier.score(Candidate(part, observation.text)) for part in tokens(observation.text, examples)),
                key=lambda relevance: relevance.score,
            )
            result.update(relevance=best.score, relevance_reasons=best.reasons)
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", help="Archivo de vídeo local.")
    parser.add_argument("--stream", type=int, help="Índice de la pista de subtítulos.")
    parser.add_argument("--description", default="", help="Descripción de texto para orientar la búsqueda.")
    parser.add_argument("--example", action="append", default=[], help="Ejemplo de texto para orientar la búsqueda.")
    args = parser.parse_args()
    try:
        profile = SearchProfile.from_mapping({"description": args.description, "examples": args.example}) if (
            args.description or args.example) else None
        for result in subtitle_results(args.video, stream_index=args.stream, profile=profile):
            print(json.dumps(result, ensure_ascii=False))
    except (ValueError, av.FFmpegError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
