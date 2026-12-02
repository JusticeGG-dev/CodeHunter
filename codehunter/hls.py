"""Read an authorized HLS video on demand through CodeHunter's HTTPS transport."""
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from urllib.parse import urljoin, urlsplit

from .acquisition import MAX_SOURCE, Cancelled, HTTPSMedia, SourceError, TransportError, https_origin, https_url


PLAYLIST_LIMIT = 1024**2
INITIALIZATION_LIMIT = 4 * 1024**2
SEGMENT_LIMIT = 32 * 1024**2
MAX_SEGMENTS = 4096
MAX_TRACKS = 64
READ_SIZE = 64 * 1024
TS_PACKET_SIZE = 188
HLS_TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"}
PLAYLIST_TAGS = {"#EXT-X-VERSION", "#EXT-X-PLAYLIST-TYPE"}


class HLSError(SourceError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Playlist:
    segments: tuple[str, ...]
    duration: Fraction
    origin: tuple[str, int]
    initialization: str | None
    sequence: int
    target: int | None
    closed: bool
    independent: bool
    program_date_times: tuple[str | None, ...]

    @property
    def end_sequence(self):
        return self.sequence + len(self.segments)


def is_hls(media):
    return (media.content_type in HLS_TYPES or
            any(urlsplit(url).path.lower().endswith(".m3u8") for url in (media.url, media.response.geturl())))


def read_bounded(media, maximum):
    if media.total is not None and media.total > maximum:
        raise SourceError(f"La respuesta HTTPS supera el límite de {maximum // 1024**2} MiB.")
    data = bytearray()
    while chunk := media.read(min(READ_SIZE, maximum + 1 - len(data))):
        data.extend(chunk)
        if len(data) > maximum:
            raise SourceError(f"La respuesta HTTPS supera el límite de {maximum // 1024**2} MiB.")
    return data


def program_date_time(value):
    """Normalize an explicit, zoned HLS wall-clock tag, or mark it invalid."""
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
    if not re.fullmatch(pattern, value):
        return ""
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return ""


def parse_playlist(data, url, *, allow_live=False):
    """Accept unencrypted media playlists with a continuous timeline."""
    def invalid():
        return HLSError("hls_playlist", "La lista de reproducción HLS es inválida o supera sus límites.")

    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise invalid() from None
    if not lines or lines[0] != "#EXTM3U":
        raise invalid()
    segments = []
    program_dates = []
    duration = Fraction(0)
    pending = None
    program_date = None
    closed = False
    independent = False
    initialization = None
    origin = https_origin(url)
    sequence = target = None

    def reference(value):
        try:
            if not value or value != value.strip():
                raise ValueError
            child = https_url(urljoin(url, value))
            if https_origin(child) != origin:
                raise ValueError
            return child
        except ValueError:
            raise HLSError("hls_origin", "Los segmentos deben pertenecer al mismo origen HTTPS de la lista.") from None

    for line in lines[1:]:
        if not line:
            continue
        tag, _, value = line.partition(":")
        if tag == "#EXTINF":
            seconds = value.partition(",")[0]
            if pending is not None or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,9})?", seconds):
                raise invalid()
            pending = Fraction(seconds)
            if not pending or pending > 3600:
                raise invalid()
        elif line == "#EXT-X-ENDLIST":
            closed = True
        elif line == "#EXT-X-INDEPENDENT-SEGMENTS":
            independent = True
        elif tag == "#EXT-X-PROGRAM-DATE-TIME":
            program_date = program_date_time(value) if program_date is None else ""
        elif tag == "#EXT-X-MEDIA-SEQUENCE":
            if sequence is not None or segments or not re.fullmatch(r"[0-9]{1,20}", value):
                raise invalid()
            sequence = int(value)
        elif tag == "#EXT-X-TARGETDURATION":
            if target is not None or not re.fullmatch(r"[0-9]{1,4}", value) or not 1 <= int(value) <= 3600:
                raise invalid()
            target = int(value)
        elif tag == "#EXT-X-MAP":
            mapping = re.fullmatch(r'URI="([^"\r\n]+)"', value)
            if not mapping or initialization is not None or segments:
                raise HLSError("hls_unsupported", "HLS requiere una única inicialización MP4 sin rangos de bytes.")
            initialization = reference(mapping[1])
        elif tag in PLAYLIST_TAGS or (line.startswith("#") and not line.startswith("#EXT")):
            continue
        elif line.startswith("#"):
            raise HLSError("hls_unsupported", f"Esta lista usa una función HLS aún no compatible ({tag[:64]}).")
        else:
            if pending is None or len(segments) >= MAX_SEGMENTS:
                raise invalid()
            segments.append(reference(line))
            program_dates.append(program_date)
            duration += pending
            pending = None
            program_date = None
    if not closed and not allow_live:
        raise HLSError("hls_live", "La lista HLS sigue abierta. Esta opción admite vídeos HLS grabados y finalizados.")
    if pending is not None or not segments or (not closed and target is None):
        raise invalid()
    return Playlist(tuple(segments), duration, origin, initialization, sequence or 0, target, closed, independent,
                    tuple(program_dates))


def read_playlist(manifest, *, allow_live=False):
    try:
        effective_url = manifest.response.geturl()
        return parse_playlist(read_bounded(manifest, PLAYLIST_LIMIT), effective_url, allow_live=allow_live)
    except HLSError:
        raise
    except SourceError as error:
        if allow_live and isinstance(error, TransportError):
            raise
        raise HLSError("hls_playlist", str(error)) from error


def mp4_boxes(data):
    """Check that each top-level ISO BMFF box is completely present."""
    data = memoryview(data)
    position = 0
    while position + 8 <= len(data):
        size = int.from_bytes(data[position:position + 4])
        header = 8
        if size == 1:
            header = 16
            size = int.from_bytes(data[position + 8:position + header])
        if not header <= size <= len(data) - position:
            break
        yield bytes(data[position + 4:position + 8]), data[position + header:position + size]
        position += size
    if position != len(data):
        raise HLSError("hls_segment_format", "HLS contiene una caja MP4 incompleta o inválida.")


def fragment_times(fragment):
    for kind, track in mp4_boxes(fragment):
        if kind != b"traf":
            continue
        fields = {}
        for field, value in mp4_boxes(track):
            if field in {b"tfhd", b"tfdt"}:
                if field in fields:
                    raise HLSError("hls_segment_format", "El fragmento MP4 repite su encabezado temporal.")
                fields[field] = value
        header = fields.get(b"tfhd", b"")
        clock = fields.get(b"tfdt", b"")
        if len(header) < 8 or not clock or clock[0] not in (0, 1) or len(clock) != (12 if clock[0] else 8):
            raise HLSError("hls_segment_format", "El fragmento MP4 carece de una marca de decodificación válida.")
        yield int.from_bytes(header[4:8]), int.from_bytes(clock[4:])


class HLSVideo:
    """Expose a sequential stream, with one part in memory."""

    def __init__(self, manifest, headers, checkpoint, *, allow_live=False):
        self.playlist = read_playlist(manifest, allow_live=allow_live)
        self.segments = self.playlist.segments
        self.duration = self.playlist.duration
        self.origin = self.playlist.origin
        self.initialization = self.playlist.initialization
        self.headers = headers
        self.checkpoint = checkpoint
        self.format = "mov" if self.initialization else "mpegts"
        self.initialized = False
        self.track_times = {}
        self.buffer = b""
        self.offset = 0
        self.segments_read = 0
        self.bytes_read = 0
        self.retries = 0
        self.failure = None

    def seekable(self):
        return False

    def complete(self):
        return self.segments_read == len(self.segments)

    def next_url(self):
        return None if self.complete() else self.segments[self.segments_read]

    def read(self, size):
        if self.failure is not None:
            return b""
        try:
            self.checkpoint()
            if not size:
                return b""
            if self.offset == len(self.buffer):
                self.buffer = b""
                self.offset = 0
                self.buffer = self.take_part()
            end = len(self.buffer) if size < 0 else min(self.offset + size, len(self.buffer))
            chunk = bytes(self.buffer[self.offset:end])
            self.offset = end
            return chunk
        except (Cancelled, SourceError) as error:
            # PyAV may interpret a callback failure as EOF. The decoder checks
            # this error before committing evidence and reports it once.
            self.failure = error
            return b""

    def take_part(self):
        self.checkpoint()
        part = self.next_part()
        self.bytes_read += len(part)
        return part

    def next_part(self):
        if self.initialization and not self.initialized:
            data = self.fetch(self.initialization, INITIALIZATION_LIMIT, "la inicialización HLS")
            kinds = {kind for kind, _ in mp4_boxes(data) if kind in {b"ftyp", b"moov", b"moof", b"mdat"}}
            if not {b"ftyp", b"moov"} <= kinds or kinds & {b"moof", b"mdat"}:
                raise HLSError("hls_segment_format", "La inicialización HLS no contiene un encabezado MP4 compatible.")
            self.initialized = True
            return data
        index = self.segments_read
        url = self.next_url()
        if url is None:
            return b""
        data = self.fetch(url, SEGMENT_LIMIT, f"el segmento HLS {index + 1}")
        if self.format == "mov":
            kinds = set()
            for kind, content in mp4_boxes(data):
                if kind in {b"moof", b"mdat", b"moov"}:
                    kinds.add(kind)
                if kind == b"moof":
                    has_tracks = False
                    for track, stamp in fragment_times(content):
                        has_tracks = True
                        if not track or (track not in self.track_times and len(self.track_times) >= MAX_TRACKS):
                            raise HLSError("hls_segment_format", "El fragmento MP4 supera el límite de pistas válidas.")
                        if stamp <= self.track_times.get(track, -1):
                            raise HLSError("hls_timestamps", "HLS contiene fragmentos MP4 repetidos o fuera de orden.")
                        self.track_times[track] = stamp
                    if not has_tracks:
                        raise HLSError("hls_segment_format", "El fragmento MP4 no declara pistas con marcas temporales.")
            if not {b"moof", b"mdat"} <= kinds or b"moov" in kinds:
                raise HLSError("hls_segment_format", f"El segmento HLS {index + 1} no contiene un fragmento MP4.")
        elif not data or len(data) % TS_PACKET_SIZE or data[::TS_PACKET_SIZE].count(0x47) != len(data) // TS_PACKET_SIZE:
            raise HLSError("hls_segment_format", f"El segmento HLS {index + 1} no es MPEG-TS continuo.")
        self.segments_read += 1
        return data

    def fetch(self, url, maximum, label):
        for attempt in range(3):
            try:
                with HTTPSMedia(url, self.headers, self.checkpoint, streaming=False,
                                max_bytes=maximum, allowed_origin=self.origin) as media:
                    data = read_bounded(media, maximum)
            except TransportError as error:
                if attempt == 2:
                    raise HLSError("hls_segment", f"No se pudo leer {label}: {error}") from error
                self.retries += 1
                for _ in range(4 * (attempt + 1)):
                    self.checkpoint()
                    time.sleep(0.05)
                continue
            except SourceError as error:
                raise HLSError("hls_segment", f"No se pudo leer {label}: {error}") from error
            if self.bytes_read + len(data) > MAX_SOURCE:
                raise HLSError("hls_segment", "El vídeo HLS supera el límite de 8 GiB.")
            return data
