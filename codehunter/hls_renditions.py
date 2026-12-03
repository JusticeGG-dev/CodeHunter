"""Read separate fMP4 video and audio, and standalone WebVTT, on a shared timeline."""
import hashlib
import io
import re
from datetime import datetime
from fractions import Fraction

import av

from .acquisition import HTTPSMedia, https_origin
from .decoding import INPUT_OPTIONS, DecodeError
from .hls import HLSError, PLAYLIST_LIMIT
from .hls_live import LiveHLSVideo
from .live_tracks import MAX_CUES, MAX_MULTITRACK_SEGMENTS, MAX_TEXT_BYTES, presentation


ROLES = ("video", "audio", "subtitles")
TRACK_IDS = dict(zip(ROLES, range(len(ROLES)), strict=True))
MAX_AUX_SEGMENTS = 32
ALIGNMENT = Fraction(1, 4)
MPEG_WRAP = 2**33
MPEG_RATE = 90_000
WEBVTT_OPTIONS = {"format_whitelist": "webvtt", "protocol_whitelist": "file"}
CLOCK_FIELDS = re.compile(r"(LOCAL|MPEGTS):([^,]+)")
LOCAL_TIME = re.compile(r"(?:([0-9]{2,9}):)?([0-5][0-9]):([0-5][0-9])\.([0-9]{3})")


def timeline_error(message):
    return HLSError("hls_rendition_clock", message)


def wall_delta(value, anchor):
    delta = datetime.fromisoformat(value) - datetime.fromisoformat(anchor)
    return Fraction(delta.days * 86_400 + delta.seconds) + Fraction(delta.microseconds, 1_000_000)


def timestamp_map(header):
    entries = [line.partition("=")[2] for line in header[1:] if line.startswith("X-TIMESTAMP-MAP=")]
    fields = [CLOCK_FIELDS.fullmatch(field) for field in entries[0].split(",")] if len(entries) == 1 else []
    if len(fields) != 2 or not all(fields) or fields[0][1] == fields[1][1]:
        raise timeline_error("WebVTT requiere un X-TIMESTAMP-MAP LOCAL/MPEGTS válido.")
    parsed = {field[1]: field[2] for field in fields}
    local = LOCAL_TIME.fullmatch(parsed["LOCAL"])
    mpegts = parsed["MPEGTS"]
    if not local or not re.fullmatch(r"[0-9]{1,10}", mpegts) or int(mpegts) >= MPEG_WRAP:
        raise timeline_error("WebVTT contiene una marca de reloj inválida.")
    hours, minutes, seconds, millis = (int(value or 0) for value in local.groups())
    local_seconds = Fraction(hours * 3_600 + minutes * 60 + seconds) + Fraction(millis, 1_000)
    return local_seconds, int(mpegts)


def read_cues(data, start, end, checkpoint):
    text = data.decode("utf-8-sig")
    header = re.split(r"\r?\n\r?\n", text, maxsplit=1)[0].splitlines()
    if not header or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0]):
        raise timeline_error("El segmento de subtítulos no contiene una cabecera WebVTT.")
    local, ticks = timestamp_map(header)
    cues = []
    with av.open(io.BytesIO(data), format="webvtt", options=WEBVTT_OPTIONS) as container:
        for packet in container.demux(subtitles=0):
            checkpoint()
            if not packet.size:
                continue
            if packet.pts is None or not packet.time_base or (packet.duration or 0) <= 0:
                raise timeline_error("Un subtítulo WebVTT carece de intervalo válido.")
            local_begin = packet.pts * packet.time_base
            local_end = local_begin + packet.duration * packet.time_base
            # The LOCAL anchor itself can be far from this segment.
            epochs = round(((start - local_begin + local) * MPEG_RATE - ticks) / MPEG_WRAP)
            offset = Fraction(ticks + epochs * MPEG_WRAP, MPEG_RATE) - local
            begin, finish = offset + local_begin, offset + local_end
            if finish <= start - ALIGNMENT or begin >= end + ALIGNMENT:
                raise timeline_error("Un subtítulo WebVTT está fuera del intervalo de la rendición.")
            cues.append({"modality": "subtitle", "stream_index": TRACK_IDS["subtitles"],
                         "text": bytes(packet).decode("utf-8"), "pts": packet.pts, "time_base": str(packet.time_base),
                         "duration": packet.duration, "start_pts_seconds": str(begin), "end_pts_seconds": str(finish),
                         "timestamp_map": {"local_seconds": str(local), "mpegts": ticks, "wrap_epoch": epochs}})
            if len(cues) > MAX_CUES:
                raise HLSError("hls_track_limit", "El segmento WebVTT supera el límite de subtítulos.")
    return cues


def open_renditions(urls, saved, *, batch_segments, idle_limit, media_origins, checkpoint):
    if not 1 <= batch_segments <= MAX_MULTITRACK_SEGMENTS:
        raise ValueError(f"El modo de rendiciones admite lotes de hasta {MAX_MULTITRACK_SEGMENTS} segmentos.")
    readers = {}
    headers = {"User-Agent": "CodeHunter HLS renditions"}
    for role, url in urls.items():
        with HTTPSMedia(url, headers, checkpoint, streaming=False, allowed_origin=https_origin(url),
                        max_bytes=PLAYLIST_LIMIT) as manifest:
            readers[role] = LiveHLSVideo(manifest, headers, checkpoint,
                max_segments=batch_segments if role == "video" else MAX_AUX_SEGMENTS,
                idle_limit=idle_limit, cursor=saved[role]["next_sequence"] if saved else None,
                media_origins=media_origins, resumable=role != "subtitles", webvtt=role == "subtitles",
                rendition=True)
    return readers


def prepare_epoch(readers, positions, timing):
    """Allow a new decoder clock only when all cursor boundaries are evidenced."""
    video = readers["video"]
    epoch = video.playlist.epoch
    previous_epoch = timing.get("epoch", 0)

    def discontinuity():
        return HLSError("hls_discontinuity", "La frontera EXT-X-DISCONTINUITY requiere sincronización de las tres rendiciones.")

    def pending(reader):
        return not reader.playlist.closed and reader.playlist.end_sequence == reader.start_sequence

    waiting = "La lista aún no publicó el primer segmento de la nueva época."

    if epoch == previous_epoch:
        for role, reader in readers.items():
            boundary = positions[role].get("discontinuity_sequence")
            if boundary is not None and reader.playlist.epoch == epoch:
                reader.remember_discontinuity(boundary)
        if video.at_discontinuity() and video.playlist.has_discontinuity and pending(video):
            raise HLSError("hls_epoch_pending", waiting)
        if video.at_discontinuity() or (video.discontinuity_sequence is None and any(
                reader.playlist.epoch != epoch or reader.discontinuity_sequence is not None
                for role, reader in readers.items() if role != "video")):
            raise discontinuity()
        return None

    if (epoch != previous_epoch + 1 or not timing.get("wall_anchor") or
            positions["subtitles"].get("pending_cues")):
        raise discontinuity()
    previous_end = Fraction(positions["video"]["until"])
    native_anchor = Fraction(timing["native_anchor"])
    wall_anchor = timing["wall_anchor"]
    boundary_date = video.playlist.program_date_times[0]
    for role, reader in readers.items():
        state = positions[role]
        snapshot = reader.playlist
        if snapshot.epoch == previous_epoch and pending(reader):
            raise HLSError("hls_epoch_pending", waiting)
        date = snapshot.program_date_times[0]
        if (snapshot.epoch != epoch or snapshot.sequence != reader.start_sequence or not date or
                reader.start_sequence != state.get("discontinuity_sequence", reader.start_sequence) or
                abs(wall_delta(date, wall_anchor) + native_anchor - previous_end) > ALIGNMENT or
                "until" not in state or abs(Fraction(state["until"]) - previous_end) > ALIGNMENT):
            raise discontinuity()
    for role, reader in readers.items():
        positions[role] = {"next_sequence": reader.start_sequence}
    timing.clear()
    timing.update(open=True, epoch=epoch)
    return {"from": previous_epoch, "to": epoch, "utc": boundary_date}


def ahead(reader):
    return reader.start_sequence + reader.segments_read


def ended(reader):
    return (not reader.at_discontinuity() and reader.playlist.closed
            and ahead(reader) == reader.playlist.end_sequence)


def segment(reader):
    data = reader.take_part()
    if not data:
        if not ended(reader) and not reader.at_discontinuity():
            raise HLSError("hls_rendition_limit", "La rendición está vacía o excede el límite de segmentos por lote.")
        return None
    index = ahead(reader) - 1 - reader.playlist.sequence
    if reader.program_date_changed:
        raise timeline_error("La fuente cambió una marca UTC anunciada durante la lectura.")
    return data, reader.playlist.segment_durations[index], reader.program_dates[-1]


def verified_init(reader, previous):
    init = reader.take_part()
    digest = hashlib.sha256(init).hexdigest()
    if previous.get("initialization_sha256", digest) != digest:
        raise HLSError("hls_resume_timestamps", "Cambió la inicialización de una rendición guardada.")
    previous["initialization_sha256"] = digest
    return init


def native_track(role, init, data, saved, checkpoint, recognition):
    buffer = io.BytesIO()
    buffer.write(init)
    buffer.write(data)
    buffer.seek(0)
    track = {"stream_index": TRACK_IDS[role], "type": role, "first": None, "last": None, "units": 0, "decoded": True}
    previous = saved.get("last")
    with av.open(buffer, options=INPUT_OPTIONS, format="mov") as container:
        streams = getattr(container.streams, role)
        if len(streams) != 1:
            raise DecodeError("Cada rendición requiere una sola pista del tipo seleccionado.")
        stream = streams[0]
        if role == "video" and stream.disposition & stream.disposition.attached_pic:
            raise DecodeError("La rendición de vídeo contiene una imagen adjunta.")
        stream.codec_context.thread_count = 2 if role == "video" else 1
        track["codec"] = stream.codec_context.name
        for packet in container.demux(stream):
            checkpoint()
            for frame in packet.decode():
                checkpoint()
                if frame.is_corrupt or frame.pts is None or not frame.time_base:
                    raise DecodeError("La rendición contiene una unidad corrupta o sin PTS.")
                mark = {"pts": frame.pts, "time_base": str(frame.time_base)}
                if previous is not None and presentation(mark) <= presentation(previous):
                    raise timeline_error("Una rendición repitió o retrocedió los PTS.")
                if track["first"] is None:
                    track["first"] = mark
                track["units"] += 1
                track["last"] = previous = mark
                if recognition is not None:
                    recognition.observe(role, frame)
                if role == "audio":
                    track["samples_per_channel"] = track.get("samples_per_channel", 0) + frame.samples
                    track["end_pts_seconds"] = str(presentation(mark) + Fraction(frame.samples, frame.sample_rate))
    if track["first"] is None:
        raise DecodeError("El segmento no produjo unidades en la rendición seleccionada.")
    saved["last"] = previous
    return track


def combine_track(total, track):
    if total is None:
        return track
    total["last"] = track["last"]
    total["units"] += track["units"]
    if "samples_per_channel" in track:
        total["samples_per_channel"] += track["samples_per_channel"]
        total["end_pts_seconds"] = track["end_pts_seconds"]
    return total


def clock_start(state, timings, first_native, date, role):
    expected = state.get("until")
    anchor = timings.get("wall_anchor")
    if anchor is None and timings["open"]:
        if role != "video" or not date:
            raise timeline_error("El primer segmento de vídeo en directo requiere una etiqueta UTC válida.")
        timings["wall_anchor"] = date
        anchor = date
    if "native_anchor" not in timings:
        timings["native_anchor"] = str(first_native)
    origin = Fraction(timings["native_anchor"])
    tagged = origin + wall_delta(date, anchor) if date and anchor else None
    if date == "" or (expected is None and timings["open"] and tagged is None):
        raise timeline_error("La rendición necesita una referencia UTC explícita y válida.")
    if expected is not None:
        start = Fraction(expected)
        if tagged is not None and abs(tagged - start) > ALIGNMENT:
            raise timeline_error("La hora declarada se separó de la duración de la rendición.")
    else:
        start = tagged if tagged is not None else origin
        if start > origin + ALIGNMENT:
            raise timeline_error("El inicio en directo de una rendición dejó un hueco al abrir la fuente.")
    if first_native is not None and abs(first_native - start) > ALIGNMENT:
        raise timeline_error("Los PTS de la rendición no coinciden con la línea temporal común.")
    return start


def new_cues(state, rows, end, budget):
    active = state.get("active_cues", {})
    accepted = []
    for cue in rows:
        key = hashlib.sha256(cue_identity(cue).encode()).hexdigest()
        if key in active:
            continue
        budget[0] += 1
        budget[1] += len(cue["text"].encode())
        if budget[0] > MAX_CUES or budget[1] > MAX_TEXT_BYTES:
            raise HLSError("hls_track_limit", "El lote superó el presupuesto de subtítulos.")
        active[key] = cue["end_pts_seconds"]
        accepted.append(cue)
    state["active_cues"] = {key: value for key, value in active.items() if Fraction(value) > end - ALIGNMENT}
    if len(state["active_cues"]) > MAX_CUES:
        raise HLSError("hls_track_limit", "Hay demasiados subtítulos solapados activos.")
    return accepted


def cue_identity(cue):
    return "\0".join(cue[key] for key in ("start_pts_seconds", "end_pts_seconds", "text"))


def verify_closed_renditions(readers):
    if any(not ended(reader) for reader in readers.values()):
        raise timeline_error("El vídeo terminó antes de confirmar el final de todas las rendiciones.")


def read_rendition_batch(readers, positions, timing, checkpoint, recognition=None):
    video = readers["video"]
    if ended(video):
        return verify_closed_renditions(readers)
    reported = {}
    captions = []
    budget = [0, 0]
    try:
        for role, reader in readers.items():
            state = positions[role]
            initialization = None
            while not ended(reader):
                if role != "video" and "until" in state and Fraction(state["until"]) >= cutoff - ALIGNMENT:
                    if not ended(video):
                        break
                    if Fraction(state["until"]) > cutoff + ALIGNMENT:
                        raise timeline_error("Una rendición termina más tarde que el vídeo.")
                if reader.playlist.epoch != timing.get("epoch", 0):
                    raise HLSError("hls_discontinuity", "Una rendición cambió de época antes de cubrir el lote de vídeo.")
                if reader.complete():
                    if role == "video" or reader.at_discontinuity():
                        break
                    raise HLSError("hls_rendition_limit", "La rendición superó el límite de segmentos por lote.")
                if role != "subtitles" and initialization is None:
                    initialization = verified_init(reader, state)
                part = segment(reader)
                if part is None:
                    break
                data, duration, date = part
                track = (native_track(role, initialization, data, state, checkpoint, recognition)
                         if role != "subtitles" else None)
                first = presentation(track["first"]) if track else None
                start = clock_start(state, timing, first, date, role)
                end = start + duration
                if role != "video" and ended(video) and end > cutoff + ALIGNMENT:
                    raise timeline_error("Una rendición termina más tarde que el vídeo.")
                if track:
                    if presentation(track["last"]) > end + ALIGNMENT:
                        raise timeline_error("Los PTS del segmento exceden el intervalo declarado.")
                    if role == "audio":
                        audio_end = Fraction(track["end_pts_seconds"])
                        if abs(audio_end - end) > ALIGNMENT:
                            raise timeline_error("La duración de las muestras de audio se separó de la lista.")
                        state.setdefault("overlap", []).append((str(first), str(audio_end)))
                    reported[role] = combine_track(reported.get(role), track)
                else:
                    captions.extend(new_cues(state, read_cues(data, start, end, checkpoint), end, budget))
                state.update(next_sequence=ahead(reader), until=str(end))
            if reader.playlist.epoch == timing.get("epoch", 0) and reader.discontinuity_sequence is not None:
                state["discontinuity_sequence"] = reader.discontinuity_sequence
            if role == "video":
                if role not in reported:
                    return verify_closed_renditions(readers)
                cutoff = Fraction(state["until"])
            elif "until" not in state or Fraction(state["until"]) < cutoff - ALIGNMENT:
                raise timeline_error("La rendición terminó antes de cubrir el lote de vídeo.")
    except (av.FFmpegError, UnicodeError) as error:
        raise DecodeError("No se pudo decodificar una rendición HLS.") from error

    video_track = reported["video"]
    audio_state = positions["audio"]
    audio_spans = [(Fraction(start), Fraction(end)) for start, end in audio_state["overlap"]]
    audio_state["overlap"] = [(str(start), str(end)) for start, end in audio_spans if end >= cutoff - ALIGNMENT]
    if len(audio_state["overlap"]) > MAX_AUX_SEGMENTS:
        raise HLSError("hls_rendition_limit", "El lote conserva demasiados intervalos de audio.")
    subtitles_state = positions["subtitles"]
    ready = []
    future = []
    for cue in subtitles_state.get("pending_cues", []) + captions:
        start, end = (Fraction(cue[key]) for key in ("start_pts_seconds", "end_pts_seconds"))
        if start >= cutoff and not ended(video):
            future.append(cue)
            continue
        overlap = []
        if presentation(video_track["first"]) < end and start <= presentation(video_track["last"]):
            overlap.append(TRACK_IDS["video"])
        if any(left < end and start < right for left, right in audio_spans):
            overlap.append(TRACK_IDS["audio"])
        cue["overlapping_track_ranges"] = overlap
        ready.append(cue)
    for group in (ready, future):
        if len(group) > MAX_CUES or sum(len(cue["text"].encode()) for cue in group) > MAX_TEXT_BYTES:
            raise HLSError("hls_track_limit", "Los subtítulos simultáneos superan el presupuesto del lote.")
    subtitles_state["pending_cues"] = future
    analyses = {"recognition": recognition.finish()} if recognition is not None else {}
    return {"segments": video.segments_read, "decoded_frames": video_track["units"],
            "first": video_track["first"], "last": video_track["last"],
            "start_sequence": video.start_sequence, "next_sequence": ahead(video),
            "epoch": timing.get("epoch", 0),
            "program_date_time": {"first_segment_utc": video.program_dates[0] or None,
                                  "last_segment_utc": video.program_dates[-1] or None},
            "rendition_cursors": {role: row["next_sequence"] for role, row in positions.items()},
            "multitrack": {"tracks": list(reported.values()), "subtitles": ready, "clock_candidates": []},
            "closed": ended(video), "media_bytes": sum(reader.bytes_read for reader in readers.values()), **analyses}
