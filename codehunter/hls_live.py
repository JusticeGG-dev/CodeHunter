"""Probe a bounded, authorized live HTTPS HLS source without writing media."""
import argparse
import json
import time

from .acquisition import HTTPSMedia, SourceError, TransportError
from .decoding import DecodeError, decoded_video
from .hls import HLSError, HLSVideo, PLAYLIST_LIMIT, read_playlist


class LiveHLSVideo(HLSVideo):
    def __init__(self, manifest, headers, checkpoint, *, max_segments, idle_limit):
        if not 1 <= max_segments <= 600 or not 1 <= idle_limit <= 120:
            raise ValueError("El control admite de 1 a 600 segmentos y entre 1 y 120 segundos sin datos.")
        self.url = manifest.response.geturl()
        super().__init__(manifest, headers, checkpoint, allow_live=True)
        self.start_sequence = self.playlist.sequence
        self.duration = None
        self.max_segments = max_segments
        self.idle_limit = idle_limit
        self.playlist_loads = 1
        self.playlist_retries = 0

    def complete(self):
        return (self.segments_read >= self.max_segments or
                (self.playlist.closed and self.start_sequence + self.segments_read >= self.playlist.end_sequence))

    def refresh(self):
        with HTTPSMedia(self.url, self.headers, self.checkpoint, streaming=False,
                        allowed_origin=self.origin, max_bytes=PLAYLIST_LIMIT) as manifest:
            snapshot = read_playlist(manifest, allow_live=True)
        self.playlist_loads += 1
        previous = self.playlist
        if snapshot.sequence < previous.sequence or snapshot.end_sequence < previous.end_sequence:
            return  # The origin or CDN returned an older snapshot.
        if snapshot.initialization != previous.initialization or snapshot.origin != self.origin:
            raise HLSError("hls_live_update", "El directo cambió de inicialización u origen durante la lectura.")
        start = max(snapshot.sequence, previous.sequence)
        end = min(snapshot.end_sequence, previous.end_sequence)
        for sequence in range(start, end):
            if snapshot.segments[sequence - snapshot.sequence] != previous.segments[sequence - previous.sequence]:
                raise HLSError("hls_live_update", "El directo cambió una referencia ya anunciada.")
        self.playlist = snapshot

    def next_url(self):
        deadline = time.monotonic() + self.idle_limit
        sequence = self.start_sequence + self.segments_read
        while not self.complete():
            offset = sequence - self.playlist.sequence
            if offset < 0:
                raise HLSError("hls_live_gap", "La lista avanzó antes de recibir un segmento. El control terminó con un hueco.")
            if offset < len(self.playlist.segments):
                return self.playlist.segments[offset]
            interval = max(0.25, min(5.0, self.playlist.target / 2))
            resume_at = min(deadline, time.monotonic() + interval)
            while (remaining := resume_at - time.monotonic()) > 0:
                self.checkpoint()
                time.sleep(min(0.05, remaining))
            self.checkpoint()
            if time.monotonic() >= deadline:
                raise HLSError("hls_live_idle", "El directo no anunció otro segmento dentro del plazo configurado.")
            try:
                self.refresh()
            except TransportError:
                self.playlist_retries += 1
        return None


def probe(url, *, max_segments, idle_limit, checkpoint=lambda: None):
    started = time.monotonic()
    headers = {"User-Agent": "CodeHunter HLS probe"}
    with HTTPSMedia(url, headers, checkpoint, streaming=False, max_bytes=PLAYLIST_LIMIT) as manifest:
        source = LiveHLSVideo(manifest, headers, checkpoint, max_segments=max_segments, idle_limit=idle_limit)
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
    return {"decoded_frames": count, "first": first, "last": last, "first_frame_seconds": first_frame_seconds,
            "segments": source.segments_read, "playlist_loads": source.playlist_loads,
            "playlist_retries": source.playlist_retries, "segment_retries": source.retries, "media_bytes": source.bytes_read}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--authorized", action="store_true", required=True)
    parser.add_argument("--segments", type=int, default=20)
    parser.add_argument("--idle-seconds", type=int, default=30)
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.url, max_segments=args.segments, idle_limit=args.idle_seconds)))
    except HLSError as error:
        parser.error(f"{error.code}: {error}")
    except (SourceError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
