"""Resolve authorized links and expose their bytes without a media cache."""
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

MAX_SOURCE = 8 * 1024**3
SOCKET_TIMEOUT = 10
CONTENT_RANGE = re.compile(r"bytes ([0-9]{1,20})-([0-9]{1,20})/([0-9]{1,20})")
PUBLIC_HEADERS = {"user-agent", "referer", "origin", "accept", "accept-language"}


class Cancelled(Exception):
    pass


class SourceError(ValueError):
    pass


class TransportError(SourceError):
    """A response may be retried before any of its bytes reach the decoder."""


def https_url(value):
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise SourceError("La URL contiene caracteres no válidos.")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
        raise SourceError("Usa una URL HTTPS sin credenciales ni fragmento.")
    if url.port == 0:
        raise SourceError("El puerto HTTPS no es válido.")
    return value


class HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_origin=None):
        self.allowed_origin = allowed_origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = https_url(newurl)
        if self.allowed_origin is not None and https_origin(url) != self.allowed_origin:
            raise SourceError("La redirección del segmento sale del origen HTTPS de la lista HLS.")
        return super().redirect_request(req, fp, code, msg, headers, url)


def https_origin(url):
    parts = urlsplit(https_url(url))
    return parts.hostname, parts.port or 443


def resolve_page(url, checkpoint):
    """Choose the same single progressive video in both acquisition modes."""
    # Use the Python trust store in both yt-dlp and HTTPSMedia.
    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cache-dir",
        "--compat-options", "no-certifi",
        "--no-plugin-dirs", "--no-playlist", "--flat-playlist", "--playlist-items", "1",
        "--socket-timeout", str(SOCKET_TIMEOUT), "--retries", "0", "--extractor-retries", "0",
        "--format", "bestvideo*[protocol=https]",
        "--dump-single-json", "--simulate", "--", url,
    ]
    deadline = time.monotonic() + 60
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as process:
        try:
            while True:
                checkpoint()
                if time.monotonic() > deadline:
                    raise SourceError("yt-dlp no pudo resolver la página en 60 segundos.")
                try:
                    stdout, stderr = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
    checkpoint()
    if process.returncode:
        diagnostic = stderr.lower()
        if b"no module named yt_dlp" in diagnostic:
            raise SourceError("Instala yt-dlp con las dependencias de CodeHunter.")
        if b"drm" in diagnostic:
            raise SourceError("yt-dlp informó de protección DRM.")
        raise SourceError("yt-dlp no pudo abrir la página o encontrar un vídeo HTTPS compatible.")
    try:
        info = json.loads(stdout)
        if info.get("entries") is not None or info.get("is_live") or info.get("live_status") in {
            "is_live", "is_upcoming", "post_live",
        }:
            raise SourceError("Selecciona un único vídeo bajo demanda.")
        if info.get("has_drm") not in (None, False):
            raise SourceError("La representación seleccionada tiene DRM.")
        if info.get("protocol") != "https":
            raise SourceError("La página no ofrece un archivo de vídeo HTTPS compatible.")
        headers = {
            name: value for name, value in (info.get("http_headers") or {}).items()
            if name.lower() in PUBLIC_HEADERS
        }
        return https_url(info["url"]), headers
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
        raise SourceError("yt-dlp no devolvió una fuente de vídeo compatible.") from None


class HTTPSMedia:
    """Bounded file-like HTTPS input for FFmpeg, with optional byte seeking."""

    def __init__(self, url, headers, checkpoint, *, streaming, max_bytes=MAX_SOURCE, allowed_origin=None,
                 byte_range=None, representation=None):
        self.url = https_url(url)
        self.headers = dict(headers, **{"Accept-Encoding": "identity"})
        self.checkpoint = checkpoint
        self.opener = urllib.request.build_opener(HTTPSRedirects(allowed_origin))
        self.max_bytes = max_bytes
        self.response = None
        self.content_type = None
        self.byte_range = byte_range
        expected_total, validators = representation if representation is not None else (None, {})
        self.total = expected_total
        self.end = None
        self.position = self.cursor = byte_range[0] if byte_range is not None else 0
        self.ranges = False
        self.validators = dict(validators)
        self.failure = None
        if byte_range is not None and not 0 < byte_range[1] <= max_bytes:
            raise SourceError(self.size_error())
        self._open(self.position, streaming or byte_range is not None)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.response is not None:
            self.response.close()
            self.response = None

    def _open(self, offset, request_range):
        self.checkpoint()
        self.close()
        headers = self.headers.copy()
        if request_range:
            last = "" if self.byte_range is None else str(offset + self.byte_range[1] - 1)
            headers["Range"] = f"bytes={offset}-{last}"
            if validator := self.validators.get("ETag", self.validators.get("Last-Modified")):
                if not validator.startswith("W/"):
                    headers["If-Range"] = validator
        request = urllib.request.Request(self.url, headers=headers)
        try:
            self.response = self.opener.open(request, timeout=SOCKET_TIMEOUT)
        except urllib.error.HTTPError as error:
            error.close()
            kind = TransportError if error.code in {408, 429, 500, 502, 503, 504} else SourceError
            raise kind(f"La fuente HTTPS respondió con HTTP {error.code}.") from None
        except (OSError, http.client.HTTPException):
            raise TransportError("No se pudo conectar a la fuente HTTPS o validar su certificado.") from None
        try:
            self._validate_response(offset, request_range)
        except Exception:
            self.close()
            raise

    def _validate_response(self, offset, request_range):
        response = self.response
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise SourceError("La fuente usa una codificación HTTP incompatible con el vídeo.")
        length = response.headers.get("Content-Length")
        if length is not None and not re.fullmatch(r"[0-9]{1,20}", length):
            raise SourceError("La fuente devolvió un tamaño de vídeo inválido.")
        length = int(length) if length is not None else None
        if response.status == 206 and request_range:
            match = CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
            if not match:
                raise SourceError("La fuente devolvió un rango HTTPS inválido.")
            start, end, total = map(int, match.groups())
            if start != offset or not start <= end < total or length not in (None, end - start + 1):
                raise SourceError("La fuente devolvió un rango HTTPS incoherente.")
            if self.byte_range is not None and end - start + 1 != self.byte_range[1]:
                raise SourceError("La fuente devolvió un tamaño de rango HLS distinto del solicitado.")
            self.end = end + 1
            self.ranges = True
        elif response.status == 200 and not self.ranges and self.byte_range is None:
            if request_range and length is None and not response.chunked:
                raise SourceError("El servidor no indica dónde termina el vídeo. Usa descarga completa.")
            self.end = total = None if response.chunked else length
        else:
            raise SourceError("La fuente dejó de ofrecer el mismo vídeo o de aceptar saltos por bytes.")
        if self.total is not None and self.total != total:
            raise SourceError("El tamaño del vídeo cambió durante la lectura.")
        for name in ("ETag", "Last-Modified"):
            value = response.headers.get(name)
            if name in self.validators and self.validators[name] != value:
                raise SourceError("La fuente cambió durante la lectura.")
            if value is not None:
                self.validators[name] = value
        if self.byte_range is None and total is not None and not 0 <= total <= self.max_bytes:
            raise SourceError(self.size_error())
        if response.headers.get("Content-Type"):
            self.content_type = response.headers.get_content_type()
        self.total = total
        self.cursor = offset

    def seekable(self):
        return self.ranges and self.byte_range is None

    @property
    def payload_length(self):
        return self.total if self.byte_range is None else self.byte_range[1]

    def size_error(self):
        if self.max_bytes == MAX_SOURCE:
            return "El vídeo supera el límite de 8 GiB."
        return f"La respuesta HTTPS supera el límite de {self.max_bytes // 1024**2} MiB."

    def tell(self):
        return self.position

    def seek(self, offset, whence=os.SEEK_SET):
        self.checkpoint()
        if not self.seekable():
            raise OSError("La fuente HTTPS no admite saltos por bytes.")
        base = {os.SEEK_SET: 0, os.SEEK_CUR: self.position, os.SEEK_END: self.total}[whence]
        position = base + offset
        if position < 0:
            raise OSError("Posición de vídeo inválida.")
        self.position = position
        return position

    def read(self, size):
        if self.failure is not None:
            raise self.failure
        try:
            return self._read(size)
        except (Cancelled, SourceError) as error:
            self.failure = error
            raise

    def _read(self, size):
        self.checkpoint()
        if (self.total is not None and self.position >= self.total or
                self.byte_range is not None and self.cursor == self.end):
            return b""
        if self.position != self.cursor or self.cursor == self.end:
            self._open(self.position, request_range=True)
        if self.end is not None:
            size = min(size, self.end - self.cursor)
        try:
            chunk = self.response.read1(size)
        except (OSError, http.client.HTTPException) as error:
            self.checkpoint()
            raise TransportError("La conexión se interrumpió mientras se leía el vídeo.") from error
        self.checkpoint()
        if not chunk and self.end is not None and self.cursor < self.end:
            raise TransportError("La fuente HTTPS entregó el vídeo incompleto.")
        self.position += len(chunk)
        self.cursor += len(chunk)
        origin = self.byte_range[0] if self.byte_range is not None else 0
        if self.position - origin > self.max_bytes:
            raise SourceError(self.size_error())
        return chunk


def download(media, partial, progress):
    started = time.monotonic()
    with partial.open("wb") as destination:
        while chunk := media.read(1024**2):
            if time.monotonic() - started > 1800:
                raise SourceError("La descarga superó los 30 minutos.")
            destination.write(chunk)
            progress(media.tell(), media.total)
