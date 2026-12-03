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
PLAYLIST_TAGS = {"#EXT-X-VERSION", "#EXT-X-PLAYLIST-TYPE", "#EXT-X-BITRATE"}
LIVE_PARTIAL_TAGS = {"#EXT-X-SERVER-CONTROL", "#EXT-X-PART-INF", "#EXT-X-PART", "#EXT-X-PRELOAD-HINT", "#EXT-X-RENDITION-REPORT"}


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
    ranges: tuple[tuple[int, int] | None, ...]
    initialization_range: tuple[int, int] | None
    segment_durations: tuple[Fraction, ...]
    has_discontinuity: bool = False
    epoch: int = 0

    @property
    def end_sequence(self):
        return self.sequence + len(self.segments)

    def part(self, index):
        return self.segments[index], self.ranges[index]


def is_hls(media):
    return (media.content_type in HLS_TYPES or
            any(urlsplit(url).path.lower().endswith(".m3u8") for url in (media.url, media.response.geturl())))


def configured_media_origin(value):
    parts = urlsplit(https_url(value))
    if parts.path not in {"", "/"} or parts.query:
        raise ValueError("El origen de medios debe ser un origen HTTPS sin ruta ni consulta.")
    return https_origin(value)


def read_bounded(media, maximum):
    if media.payload_length is not None and media.payload_length > maximum:
        raise SourceError(f"La respuesta HTTPS supera el límite de {maximum // 1024**2} MiB.")
    data = bytearray()
    while chunk := media.read(min(READ_SIZE, maximum + 1 - len(data))):
        data.extend(chunk)
        if len(data) > maximum:
            raise SourceError(f"La respuesta HTTPS supera el límite de {maximum // 1024**2} MiB.")
    return data


def program_date_time(value):
    """Normalize an explicit, zoned HLS wall-clock tag, or mark it invalid."""
    pattern = (r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
               r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])")
    if not re.fullmatch(pattern, value):
        return ""
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return ""


def parse_playlist(data, url, *, allow_live=False, media_origins=(), rendition=False, cursor=None):
    """Parse an unencrypted playlist and expose only the epoch at a rendition cursor."""
    def invalid():
        return HLSError("hls_playlist", "La lista de reproducción HLS es inválida o supera sus límites.")

    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise invalid() from None
    if not lines or lines[0] != "#EXTM3U":
        raise invalid()
    segments = []
    ranges = []
    program_dates = []
    segment_durations = []
    duration = Fraction(0)
    pending = None
    pending_range = None
    program_date = None
    closed = independent = False
    epoch = 0
    epoch_declared = False
    epochs = []
    epoch_start = 0
    mapped = False
    initialization = None
    initialization_range = None
    origin = https_origin(url)
    permitted = {origin, *media_origins}
    sequence = target = None

    def reference(value):
        try:
            if not value or value != value.strip():
                raise ValueError
            child = https_url(urljoin(url, value))
            if https_origin(child) not in permitted:
                raise ValueError
            return child
        except ValueError:
            raise HLSError("hls_origin", "Los segmentos deben usar el origen HTTPS de la lista o un origen de medios autorizado.") from None

    def parse_range(value, implicit, maximum):
        match = re.fullmatch(r"([0-9]{1,8})(?:@([0-9]{1,19}))?", value)
        if not match:
            raise invalid()
        length = int(match[1])
        offset = int(match[2]) if match[2] is not None else implicit
        if not 0 < length <= maximum or offset is None or offset + length > 2**63 - 1:
            raise invalid()
        return offset, length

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
        elif rendition and tag == "#EXT-X-DISCONTINUITY-SEQUENCE":
            if epoch_declared or epoch_start or segments or epoch or not re.fullmatch(r"[0-9]{1,18}", value):
                raise invalid()
            epoch = int(value)
            epoch_declared = True
        elif rendition and line == "#EXT-X-DISCONTINUITY":
            if len(segments) == epoch_start or pending is not None or pending_range is not None:
                raise HLSError("hls_discontinuity", "La frontera EXT-X-DISCONTINUITY no tiene un segmento previo válido.")
            epoch += 1
            epoch_start = len(segments)
            mapped = False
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
            attributes = list(re.finditer(r'(URI|BYTERANGE)="([^"\r\n]+)"(?:,|$)', value))
            mapping = {attribute[1]: attribute[2] for attribute in attributes}
            if (mapped or len(segments) != epoch_start or "URI" not in mapping or len(attributes) != len(mapping) or
                    value.endswith(",") or "".join(attribute[0] for attribute in attributes) != value):
                raise HLSError("hls_unsupported", "HLS requiere una única inicialización MP4 con atributos compatibles.")
            initialization = reference(mapping["URI"])
            initialization_range = (parse_range(mapping["BYTERANGE"], None, INITIALIZATION_LIMIT)
                                    if "BYTERANGE" in mapping else None)
            mapped = True
        elif tag == "#EXT-X-BYTERANGE":
            if not value or pending_range is not None:
                raise invalid()
            pending_range = value
        elif allow_live and tag in LIVE_PARTIAL_TAGS:
            continue  # This reader requests only the complete EXTINF segments.
        elif tag in PLAYLIST_TAGS or (line.startswith("#") and not line.startswith("#EXT")):
            continue
        elif line.startswith("#"):
            raise HLSError("hls_unsupported", f"Esta lista usa una función HLS aún no compatible ({tag[:64]}).")
        else:
            if pending is None or len(segments) >= MAX_SEGMENTS:
                raise invalid()
            child = reference(line)
            previous = ranges[-1] if ranges and segments[-1] == child else None
            implicit = sum(previous) if previous is not None else None
            ranges.append(parse_range(pending_range, implicit, SEGMENT_LIMIT) if pending_range is not None else None)
            segments.append(child)
            program_dates.append(program_date)
            segment_durations.append(pending)
            epochs.append((epoch, initialization, initialization_range))
            duration += pending
            pending = None
            pending_range = None
            program_date = None
    if not closed and not allow_live:
        raise HLSError("hls_live", "La lista HLS sigue abierta. Esta opción admite vídeos HLS grabados y finalizados.")
    if pending is not None or pending_range is not None or not segments or (not closed and target is None):
        raise invalid()
    sequence = sequence or 0
    start, end = 0, len(segments)
    if rendition:
        index = 0 if cursor is None else min(max(0, cursor - sequence), end - 1)
        epoch, initialization, initialization_range = epochs[index]
        while start < index and epochs[start][0] != epoch:
            start += 1
        end = next((position for position in range(index + 1, end) if epochs[position][0] != epoch), end)
        duration = sum(segment_durations[start:end], Fraction(0))
    has_discontinuity = end < len(segments) or epoch_start == len(segments)
    return Playlist(tuple(segments[start:end]), duration, origin, initialization, sequence + start,
                    target, closed and not has_discontinuity, independent, tuple(program_dates[start:end]),
                    tuple(ranges[start:end]), initialization_range, tuple(segment_durations[start:end]),
                    has_discontinuity, epochs[start][0])


def read_playlist(manifest, *, allow_live=False, media_origins=(), rendition=False, cursor=None):
    try:
        effective_url = manifest.response.geturl()
        return parse_playlist(read_bounded(manifest, PLAYLIST_LIMIT), effective_url, allow_live=allow_live,
                              media_origins=media_origins, rendition=rendition, cursor=cursor)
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

    def __init__(self, manifest, headers, checkpoint, *, allow_live=False, media_origins=(), webvtt=False,
                 rendition=False, cursor=None):
        self.playlist = read_playlist(manifest, allow_live=allow_live, media_origins=media_origins,
                                      rendition=rendition, cursor=cursor)
        self.segments = self.playlist.segments
        self.duration = self.playlist.duration
        self.origin = self.playlist.origin
        self.initialization = self.playlist.initialization
        self.headers = headers
        self.checkpoint = checkpoint
        if webvtt and self.initialization:
            raise HLSError("hls_rendition_format", "Se requieren segmentos WebVTT con cabecera propia.")
        self.format = "webvtt" if webvtt else "mov" if self.initialization else "mpegts"
        self.initialized = False
        self.track_times = {}
        self.representations = {}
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

    def next_reference(self):
        return None if self.complete() else self.playlist.part(self.segments_read)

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
            data = self.fetch(self.initialization, INITIALIZATION_LIMIT, "la inicialización HLS", self.playlist.initialization_range)
            kinds = {kind for kind, _ in mp4_boxes(data) if kind in {b"ftyp", b"moov", b"moof", b"mdat"}}
            if not {b"ftyp", b"moov"} <= kinds or kinds & {b"moof", b"mdat"}:
                raise HLSError("hls_segment_format", "La inicialización HLS no contiene un encabezado MP4 compatible.")
            self.initialized = True
            return data
        index = self.segments_read
        part = self.next_reference()
        if part is None:
            return b""
        url, byte_range = part
        maximum = 64 * 1024 if self.format == "webvtt" else SEGMENT_LIMIT
        data = self.fetch(url, maximum, f"el segmento HLS {index + 1}", byte_range)
        if self.format == "webvtt" and not data:
            raise HLSError("hls_rendition_format", "El segmento WebVTT está vacío y carece de cabecera.")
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
        elif self.format == "mpegts" and (
                not data or len(data) % TS_PACKET_SIZE or data[::TS_PACKET_SIZE].count(0x47) != len(data) // TS_PACKET_SIZE):
            raise HLSError("hls_segment_format", f"El segmento HLS {index + 1} no es MPEG-TS continuo.")
        self.segments_read += 1
        return data

    def fetch(self, url, maximum, label, byte_range=None):
        for attempt in range(3):
            try:
                with HTTPSMedia(url, self.headers, self.checkpoint, streaming=False,
                                max_bytes=maximum, allowed_origin=https_origin(url), byte_range=byte_range,
                                representation=self.representations.get(url) if byte_range is not None else None) as media:
                    data = read_bounded(media, maximum)
                    if byte_range is not None:
                        self.representations[url] = (media.total, media.validators)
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
