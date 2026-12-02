"""Collect optional, bounded observations for a completed local OCR pass."""
import av

from .audio import decode_audio
from .multimodal import search_text_observations
from .search import SearchProfile
from .subtitles import extract_subtitles


SUBTITLE_COUNT_LIMIT = 12_000
SUBTITLE_BYTES_LIMIT = 2 * 1024**2
CONTEXT_PAIR_LIMIT = 2_000_000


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


def observe_workspace(source, result, config, checkpoint, *, streaming):
    observations = {}
    for name in config.get("modalities", []):
        checkpoint()
        if streaming:
            observations[name] = {"state": "unavailable"}
            continue
        try:
            if name == "audio":
                observations[name] = audio_summary(source, checkpoint)
            else:
                observations[name] = subtitle_summary(source, result, config.get("profile"), checkpoint)
        except (ValueError, av.FFmpegError, OSError) as error:
            observations[name] = {"state": "failed", "error": str(error)}
    return observations
