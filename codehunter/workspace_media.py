"""Collect optional, bounded observations for a completed local OCR pass."""
from bisect import bisect_left
from fractions import Fraction
from html import escape

import av

from .audio import decode_audio
from .multimodal import search_text_observations
from .search import RulesClassifier, SearchProfile, example_pattern, rank_text
from .speech import transcribe_recording
from .subtitles import extract_subtitles, presentation_interval


SUBTITLE_COUNT_LIMIT = 12_000
SUBTITLE_BYTES_LIMIT = 2 * 1024**2
CONTEXT_PAIR_LIMIT = 2_000_000
SPEECH_LINK_LIMIT = 2000


def audio_summary(source, checkpoint):
    first = last = None
    blocks = samples = 0
    sample_rates = set()
    for block in decode_audio(source, checkpoint=checkpoint):
        if first is None:
            first = block.as_dict()
        last = block
        blocks += 1
        samples += block.frame.samples
        sample_rates.add(block.frame.sample_rate)
    if first is None:
        return {"state": "absent"}
    return {"state": "done", "first": first, "last": last.as_dict(),
            "blocks": blocks, "samples_per_channel": samples, "sample_rates": sorted(sample_rates)}


def cue_key(cue):
    return tuple(cue[name] for name in ("stream_index", "pts", "time_base", "duration", "display_start_ms",
                                       "display_end_ms", "text"))


def subtitle_summary(source, result, profile, checkpoint):
    cues = []
    byte_count = 0
    for cue in extract_subtitles(source, checkpoint=checkpoint):
        byte_count += len(cue.text.encode("utf-8"))
        if len(cues) >= SUBTITLE_COUNT_LIMIT or byte_count > SUBTITLE_BYTES_LIMIT:
            raise ValueError("Los subtítulos superan el límite de observaciones para este trabajo.")
        cues.append(cue)
    if not cues:
        return {"state": "absent"}
    if not profile:
        return {"state": "done", "cues": [cue.as_dict() for cue in cues], "related": []}

    contextual = len(result["detections"]) * len(cues) <= CONTEXT_PAIR_LIMIT
    matches = search_text_observations(result if contextual else {"detections": []}, cues,
                                       SearchProfile.from_mapping(profile), checkpoint=checkpoint)
    rendered = [{**match["evidence"], "relevance": match["relevance"]} for match in matches
                if match["modality"] == "subtitle"]
    indices = {cue_key(cue): index for index, cue in enumerate(rendered)}
    related = []
    for match in matches:
        if cue := match.get("context_subtitle"):
            related.append({"detection_id": match["evidence"]["id"], "relevance": match["relevance"],
                            "cue_index": indices[cue_key(cue)]})
    return {"state": "done", "cues": rendered, "related": related, "contextual": contextual}



def playback_caption_tracks(observations):
    """Project stored cues onto the MP4 presentation timeline without changing analysis data."""
    subtitles = observations.get("subtitles", {})
    tracks = {}
    if subtitles.get("state") != "done":
        return tracks
    for cue in subtitles["cues"]:
        if cue.get("pts") is not None and cue.get("time_base"):
            start, end = presentation_interval(cue["pts"], Fraction(cue["time_base"]),
                                               cue.get("duration"), cue.get("display_start_ms", 0),
                                               cue.get("display_end_ms"))
            if start is None or end is None:
                continue
            start, end = round(start * 1000), round(end * 1000)
        else:
            start, end = cue.get("start_ms"), cue.get("end_ms")
            if type(start) is not int or type(end) is not int:
                continue
            offset = round(Fraction(cue.get("timeline_origin") or 0) * 1000)
            start, end = start + offset, end + offset
        start = max(start, 0)
        if end <= start or not cue["text"].strip():
            continue
        track = tracks.setdefault(cue["stream_index"], {"language": cue.get("language"), "cues": []})
        track["cues"].append((start, end, cue["text"]))
    return tracks


def playback_captions(tracks, stream_index):
    """Render a single projected track as plain WebVTT cues."""
    def stamp(milliseconds):
        seconds, fraction = divmod(milliseconds, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"

    if stream_index not in tracks:
        raise FileNotFoundError
    cues = []
    for start, end, text in sorted(tracks[stream_index]["cues"]):
        lines = [escape(line, quote=False) for line in text.splitlines() if line.strip()]
        cues.append(f"{stamp(start)} --> {stamp(end)}\n" + "\n".join(lines))
    return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"


def speech_summary(source, result, subtitles, config, engine, language, checkpoint):
    speech = transcribe_recording(source, engine, language=language, checkpoint=checkpoint)
    profile = SearchProfile.from_mapping(config["profile"]) if "profile" in config else None
    classifier = RulesClassifier(profile) if profile else None
    literals = example_pattern(profile.examples) if profile else None
    frames = sorted((row["timestamp_ms"], row["id"]) for row in result["detections"] if row["timestamp_ms"] is not None)
    times = [stamp for stamp, _ in frames]
    remaining = SPEECH_LINK_LIMIT
    correlate_subtitles = len(speech["segments"]) * len(subtitles) <= CONTEXT_PAIR_LIMIT
    candidate_cues = subtitles if correlate_subtitles else ()
    limited = not correlate_subtitles
    for segment in speech["segments"]:
        checkpoint()
        if classifier is not None:
            rank = rank_text(segment["text"], classifier, literals)
            segment.update(relevance=rank.score, relevance_reasons=rank.reasons)
        start, end = segment["start_ms"], segment["end_ms"]
        if start is None or end is None or start >= end:
            continue
        first, last = bisect_left(times, start), bisect_left(times, end)
        count = min(last - first, remaining)
        segment["detection_ids"] = [frames[index][1] for index in range(first, first + count)]
        remaining -= count
        limited |= first + count < last
        cues = []
        for index, cue in enumerate(candidate_cues):
            checkpoint()
            if cue["start_ms"] is None or cue["end_ms"] is None or start >= cue["end_ms"] or end <= cue["start_ms"]:
                continue
            if not remaining:
                limited = True
                break
            cues.append(index)
            remaining -= 1
        segment["subtitle_indices"] = cues
    return {"state": "done", **speech, "link_limit_reached": limited}


def observe_workspace(source, result, config, checkpoint, *, streaming, speech_engine=None, speech_language="auto"):
    observations = {}
    selected = config.get("modalities", ())
    for name in (name for name in ("audio", "subtitles", "speech") if name in selected):
        checkpoint()
        if streaming:
            observations[name] = {"state": "unavailable"}
            continue
        try:
            if name == "audio":
                observations[name] = audio_summary(source, checkpoint)
            elif name == "subtitles":
                observations[name] = subtitle_summary(source, result, config.get("profile"), checkpoint)
            elif speech_engine is None:
                observations[name] = {"state": "unavailable", "error": "El servidor local no tiene un motor de voz configurado."}
            else:
                cues = observations.get("subtitles", {}).get("cues", ())
                observations[name] = speech_summary(source, result, cues, config, speech_engine, speech_language, checkpoint)
        except (ValueError, av.FFmpegError, OSError) as error:
            observations[name] = {"state": "failed", "error": str(error)}
    return observations
