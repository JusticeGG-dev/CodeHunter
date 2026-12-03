"""Probe a bounded, authorized live HTTPS HLS source without writing media."""
import argparse
import hashlib
import json
import time

from .acquisition import HTTPSMedia, SourceError, TransportError
from .decoding import DecodeError, decoded_video
from .hls import HLSError, HLSVideo, PLAYLIST_LIMIT, configured_media_origin, read_playlist
from .live_tracks import MAX_MULTITRACK_SEGMENTS, read_live_tracks


class LiveHLSVideo(HLSVideo):
    def __init__(self, manifest, headers, checkpoint, *, max_segments, idle_limit, cursor=None, resumable=False,
                 media_origins=(), webvtt=False, rendition=False):
        if not 1 <= max_segments <= 600 or not 1 <= idle_limit <= 120:
            raise ValueError("El control admite de 1 a 600 segmentos y entre 1 y 120 segundos sin datos.")
        self.url = manifest.response.geturl()
        self.media_origins = frozenset(media_origins)
        self.rendition = rendition
        self.discontinuity_sequence = None
        super().__init__(manifest, headers, checkpoint, allow_live=True, media_origins=self.media_origins,
                         webvtt=webvtt, rendition=rendition, cursor=cursor)
        self.observe_discontinuity(self.playlist)
        self.resumable = resumable
        self.initialization_digest = None
        self.initialization_seconds = self.segment_seconds = 0.0
        self.playlist_seconds = self.wait_seconds = 0.0
        self.program_dates = []
        self.program_date_changed = False
        self.start_sequence = self.playlist.sequence if cursor is None else cursor
        self.verify_playlist(self.playlist)
        self.duration = None
        self.max_segments = max_segments
        self.idle_limit = idle_limit
        self.playlist_loads = 1
        self.playlist_retries = 0

    def verify_playlist(self, playlist):
        if self.resumable and (not playlist.independent or not playlist.initialization):
            raise HLSError("hls_resume_format", "La reanudación requiere MP4 fragmentado con segmentos independientes.")
        if self.start_sequence < playlist.sequence:
            raise HLSError("hls_live_gap", "La lista ya no contiene el segmento guardado en el cursor.")
        if playlist.closed and self.start_sequence > playlist.end_sequence:
            raise HLSError("hls_live_update", "El final anunciado está antes del cursor guardado.")

    def fetch(self, url, maximum, label, byte_range=None):
        started = time.monotonic()
        data = super().fetch(url, maximum, label, byte_range)
        elapsed = time.monotonic() - started
        if self.initialization and not self.initialized:
            self.initialization_digest = hashlib.sha256(data).hexdigest()
            self.initialization_seconds += elapsed
        else:
            self.segment_seconds += elapsed
        return data

    def remember_discontinuity(self, sequence):
        if self.discontinuity_sequence not in (None, sequence):
            raise HLSError("hls_discontinuity", "Cambió la frontera EXT-X-DISCONTINUITY anunciada.")
        self.discontinuity_sequence = sequence

    def observe_discontinuity(self, playlist):
        if playlist.has_discontinuity:
            self.remember_discontinuity(playlist.end_sequence)

    def at_discontinuity(self):
        return (self.discontinuity_sequence is not None and
                self.start_sequence + self.segments_read >= self.discontinuity_sequence)

    def complete(self):
        return (self.segments_read >= self.max_segments or self.at_discontinuity() or
                (self.playlist.closed and self.start_sequence + self.segments_read >= self.playlist.end_sequence))

    def refresh(self):
        with HTTPSMedia(self.url, self.headers, self.checkpoint, streaming=False,
                        allowed_origin=self.origin, max_bytes=PLAYLIST_LIMIT) as manifest:
            snapshot = read_playlist(manifest, allow_live=True, media_origins=self.media_origins,
                                     rendition=self.rendition, cursor=self.start_sequence)
        self.playlist_loads += 1
        previous = self.playlist
        if snapshot.epoch != previous.epoch:
            if snapshot.epoch < previous.epoch:
                return
            if (snapshot.epoch == previous.epoch + 1 and
                    snapshot.sequence == self.start_sequence + self.segments_read == previous.end_sequence):
                self.remember_discontinuity(snapshot.sequence)
                return
            raise HLSError("hls_discontinuity", "La lista saltó de época antes de completar el lote.")
        if snapshot.has_discontinuity and snapshot.sequence >= previous.sequence:
            if snapshot.end_sequence < previous.end_sequence:
                raise HLSError("hls_discontinuity", "Se anunció EXT-X-DISCONTINUITY dentro de un tramo previo.")
            self.observe_discontinuity(snapshot)
        if snapshot.sequence < previous.sequence or snapshot.end_sequence < previous.end_sequence:
            return  # The origin or CDN returned an older snapshot.
        if self.resumable and not snapshot.independent:
            raise HLSError("hls_resume_format", "La lista dejó de declarar segmentos independientes.")
        if (snapshot.initialization != previous.initialization or snapshot.initialization_range != previous.initialization_range or
                snapshot.origin != self.origin):
            raise HLSError("hls_live_update", "El directo cambió de inicialización u origen durante la lectura.")
        start = max(snapshot.sequence, previous.sequence)
        end = min(snapshot.end_sequence, previous.end_sequence)
        for sequence in range(start, end):
            old_index, new_index = sequence - previous.sequence, sequence - snapshot.sequence
            if (snapshot.part(new_index) != previous.part(old_index) or
                    snapshot.segment_durations[new_index] != previous.segment_durations[old_index]):
                raise HLSError("hls_live_update", "El directo cambió una referencia ya anunciada.")
            old_date, new_date = previous.program_date_times[old_index], snapshot.program_date_times[new_index]
            if old_date is not None and new_date is not None and old_date != new_date:
                self.program_date_changed = True
        self.playlist = snapshot

    def next_reference(self):
        deadline = time.monotonic() + self.idle_limit
        sequence = self.start_sequence + self.segments_read
        while not self.complete():
            offset = sequence - self.playlist.sequence
            if offset < 0:
                raise HLSError("hls_live_gap", "La lista avanzó antes de recibir un segmento. El control terminó con un hueco.")
            if offset < len(self.playlist.segments):
                self.program_dates.append(self.playlist.program_date_times[offset])
                return self.playlist.part(offset)
            interval = max(0.25, min(5.0, self.playlist.target / 2))
            waiting = time.monotonic()
            resume_at = min(deadline, waiting + interval)
            while (remaining := resume_at - time.monotonic()) > 0:
                self.checkpoint()
                time.sleep(min(0.05, remaining))
            self.wait_seconds += time.monotonic() - waiting
            self.checkpoint()
            if time.monotonic() >= deadline:
                raise HLSError("hls_live_idle", "El directo no anunció otro segmento dentro del plazo configurado.")
            started = time.monotonic()
            try:
                self.refresh()
            except TransportError:
                self.playlist_retries += 1
            finally:
                self.playlist_seconds += time.monotonic() - started
        return None


def probe(url, *, max_segments, idle_limit, checkpoint=lambda: None, cursor=None, resumable=False,
          opened=lambda sequence: None, multitrack=False, media_origins=()):
    if multitrack and not 1 <= max_segments <= MAX_MULTITRACK_SEGMENTS:
        raise ValueError(f"El modo multipista admite lotes de hasta {MAX_MULTITRACK_SEGMENTS} segmentos.")
    started = time.monotonic()
    headers = {"User-Agent": "CodeHunter HLS probe"}
    with HTTPSMedia(url, headers, checkpoint, streaming=False, max_bytes=PLAYLIST_LIMIT) as manifest:
        source = LiveHLSVideo(manifest, headers, checkpoint, max_segments=max_segments, idle_limit=idle_limit,
                              cursor=cursor, resumable=resumable or multitrack, media_origins=media_origins)
    source.playlist_seconds = time.monotonic() - started
    opened(source.start_sequence)
    if source.complete():
        return {"start_sequence": source.start_sequence, "segments": 0, "closed": True}
    extras = {}
    if multitrack:
        media = read_live_tracks(source)
        if media.video_index is None:
            raise DecodeError("La lista terminó sin proporcionar un segmento de vídeo.")
        track = media.tracks[media.video_index]
        count, first, last = track["units"], track["first"], track["last"]
        first_frame_seconds = media.first_frame_at - started
        extras["multitrack"] = media.result()
    else:
        count = 0
        first = last = first_frame_seconds = None
        with decoded_video(source, checkpoint) as video:
            for frame in video.frames:
                last = {"pts": frame.pts, "time_base": str(frame.time_base)}
                if first is None:
                    first = last
                    first_frame_seconds = time.monotonic() - started
                count += 1
    if not count:
        raise DecodeError("FFmpeg no pudo decodificar ningún fotograma del directo.")
    elapsed = time.monotonic() - started
    acquisition = source.initialization_seconds + source.segment_seconds + source.playlist_seconds
    tagged = [date for date in source.program_dates if date]
    programme_time = {"first_segment_utc": source.program_dates[0] or None,
                      "last_segment_utc": source.program_dates[-1] or None,
                      "tagged_segments": len(tagged), "invalid_tags": source.program_dates.count(""),
                      "strictly_increasing": all(left < right for left, right in zip(tagged, tagged[1:])) if len(tagged) > 1 else None,
                      "changed_in_playlist": source.program_date_changed}
    return {"decoded_frames": count, "first": first, "last": last, "first_frame_seconds": first_frame_seconds,
            "start_sequence": source.start_sequence, "segments": source.segments_read,
            "closed": source.playlist.closed and source.start_sequence + source.segments_read == source.playlist.end_sequence,
            "initialization_sha256": source.initialization_digest, "initialization_seconds": source.initialization_seconds,
            "segment_acquisition_seconds": source.segment_seconds, "playlist_seconds": source.playlist_seconds,
            "poll_wait_seconds": source.wait_seconds, "batch_wall_seconds": elapsed,
            "decode_and_overhead_seconds": max(0, elapsed - acquisition - source.wait_seconds),
            "program_date_time": programme_time,
            "playlist_loads": source.playlist_loads,
            "playlist_retries": source.playlist_retries, "segment_retries": source.retries, "media_bytes": source.bytes_read,
            **extras}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--authorized", action="store_true", required=True)
    parser.add_argument("--segments", type=int)
    parser.add_argument("--idle-seconds", type=int, default=30)
    parser.add_argument("--multitrack", action="store_true", help="Decodifica pistas de segmentos fMP4 independientes.")
    parser.add_argument("--media-origin", type=configured_media_origin, action="append", default=[])
    args = parser.parse_args()
    try:
        max_segments = args.segments if args.segments is not None else (3 if args.multitrack else 20)
        print(json.dumps(probe(args.url, max_segments=max_segments, idle_limit=args.idle_seconds,
                               multitrack=args.multitrack, media_origins=args.media_origin)))
    except HLSError as error:
        parser.error(f"{error.code}: {error}")
    except (SourceError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
