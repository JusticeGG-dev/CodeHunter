"""Local browser interface and job lifecycle."""
import argparse
import csv
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from PIL import Image, ImageOps, UnidentifiedImageError

from . import __version__
from .acquisition import MAX_SOURCE, Cancelled, HTTPSMedia, download, https_origin, https_url, resolve_page
from .benchmark_lab import load_reports
from .core import default_registry, scan, settings
from .decoding import FORMATS, DecodeError
from .evidence_lock import lock_workspace
from .engines import recommended_ocr
from .hls import HLSError, HLSVideo, is_hls
from .hls_monitor import event_window, monitor_summary
from .resource_monitor import AnalysisPaused, ResourceLimits, ResourceMonitor
from .resources import ResourceBudget, resource_profile, suggested_budget
from .results import group_detections, read_json, write_json
from .search import tokens
from .speech import VoskCPU, WhisperCPP
from .visual import ImageReference, YOLOXCPU, scan_objects
from .workspace_media import observe_workspace, playback_caption_tracks, playback_captions

STATIC = Path(__file__).parent
MAX_JSON = 8192
MAX_REFERENCE_BYTES = 5 * 1024**2
MAX_REFERENCE_PIXELS = 8_000_000
SEARCH_COLUMNS = ("result_id", "relevance", "relevance_reasons")
BUSY = ("importing", "queued", "resolving", "downloading", "streaming", "analyzing")
JOB_PATH = re.compile(r"/jobs/([a-f0-9]{32})(?:/(.*))?")
REVIEWS = ("pending", "confirmed", "rejected")
COLUMNS = (
    "id", "text", "ocr_line", "confidence", "status", "corrected_text", "image", "samples",
    "timestamp_ms", "frame", "pts", "time_base", "first_timestamp_ms", "first_frame", "first_pts",
    "first_time_base", "last_timestamp_ms", "last_frame", "last_pts", "last_time_base",
)


def remote_decode_failure(error, media, source_type, streaming):
    if isinstance(media, HLSVideo):
        return {"error_code": "hls_video_decode", "error": str(error)}
    if media.content_type in {"text/html", "application/xhtml+xml"}:
        message = "La fuente devolvió contenido de tipo HTML que FFmpeg no pudo abrir como vídeo."
        if source_type == "direct":
            message += " Si el enlace abre una página de vídeo, selecciona «Página de vídeo compatible con yt-dlp»."
        return {"error_code": "remote_html_decode", "error": message}
    if streaming and not media.seekable():
        return {
            "error_code": "remote_sequential_decode",
            "error": f"{error} La fuente no ofrece rangos HTTP. Si es un archivo de vídeo, prueba «Descarga completa».",
        }
    return {"error_code": "remote_video_decode", "error": str(error)}


@dataclass
class RunningJob:
    cancelled: threading.Event
    exclusive: bool
    config: dict
    pause_reason: str | None = None


class Jobs:
    def __init__(self, root, parallel_jobs=1, *, speech_engine=None, speech_language="auto", object_model=None,
                 budget=ResourceBudget(), monitor=None, limits=None, profile="default"):
        self.root = root
        self.budget = budget
        self.monitor = monitor
        self.limits = limits
        self.profile = profile
        self.state_files = threading.Lock()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.lock_file = os.fdopen(lock_workspace(root / ".lock"), "r+b")
        except BlockingIOError:
            raise ValueError("Otra instancia de CodeHunter ya usa esta carpeta de datos.") from None
        try:
            for path in root.glob("*/job.json"):
                state = self.read_job(path.parent)
                if state["state"] in BUSY:
                    attempt = path.parent / "scan-attempt"
                    if (path.parent / "source").is_file() and (attempt.is_dir() or state.get("paused_evidence")):
                        if attempt.is_dir():
                            for name in ("frames", "visual"):
                                published = path.parent / name
                                if published.is_dir() and not (attempt / name).exists():
                                    published.replace(attempt / name)
                        (path.parent / "result.json").unlink(missing_ok=True)
                        self.archive_attempt(path.parent, state, "interrupted")
                        continue
                    self.discard_incomplete(path.parent)
                    self.update(path.parent, state, state="failed", failure_phase=state["state"],
                                error="El programa se cerró antes de terminar el análisis.")
            self.executor = ThreadPoolExecutor(max_workers=parallel_jobs)
        except BaseException:
            self.lock_file.close()
            raise
        self.parallel_jobs = parallel_jobs
        self.speech_engine = speech_engine
        self.speech_language = speech_language
        self.object_model = object_model
        self.lifecycle = threading.Lock()
        self.active = {}
        self.pending = {}
        self.stopping = False
        self.review_lock = threading.Lock()
        self.clip_lock = threading.Lock()
        if self.monitor is not None:
            try:
                self.monitor.start(self.resource_changed)
            except BaseException:
                self.executor.shutdown(wait=True)
                self.lock_file.close()
                raise

    def resource_reason(self):
        return self.limits.stop_reason(self.monitor.sample) if self.limits is not None else None

    def reduce_preparation(self):
        return self.limits.limited_headroom(self.monitor.sample) if self.limits is not None else False

    def resource_changed(self):
        with self.lifecycle:
            if self.stopping:
                return
            if reason := self.resource_reason():
                for running in self.active.values():
                    if running.pause_reason is None:
                        running.pause_reason = reason
            else:
                self.dispatch()

    def resource_status(self):
        sample = self.monitor.sample if self.monitor is not None else None
        return {
            "profile": self.profile, "limits": asdict(self.limits) if self.limits else None,
            "current": asdict(sample) if sample is not None else None,
            "tree_peak_rss_bytes": self.monitor.peak_tree_rss_bytes if self.monitor is not None else None,
            "admission_blocked": self.resource_reason(), "reduced_preparation": self.reduce_preparation(),
        }

    def create(self, name, config, state, acquisition=None, *, visual=None):
        if not self.budget.allows((config,)):
            raise ValueError(f"El trabajo supera el presupuesto de Workspace ({self.budget.workers} trabajadores OCR, "
                             f"{self.budget.cache_mib} MiB para la caché exacta).")
        directory = self.root / uuid.uuid4().hex
        directory.mkdir(mode=0o700)
        job = dict(id=directory.name, name=name, config=config, state=state, created=time.time())
        job["state_events"] = [{"event_id": 1, "state": state, "time": job["created"]}]
        if acquisition is not None:
            job["acquisition"] = acquisition
        if visual:
            job["visual"] = visual
        write_json(directory / "job.json", job)
        return directory, job

    def visual_options(self, fields, acquisition):
        mode = fields.get("visual_mode", "")
        if mode not in ("", "objects", "reference"):
            raise ValueError("Selecciona un modo visual válido.")
        if not mode:
            return None
        if acquisition == "stream":
            raise ValueError("El análisis visual experimental requiere un vídeo local o una descarga completa.")
        if mode == "objects":
            if self.object_model is None:
                raise ValueError("El servidor necesita un modelo local de objetos configurado.")
            return {"mode": mode}
        reference = fields.get("visual_reference")
        if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{32}/frames/[0-9]{1,10}\.png", reference):
            raise ValueError("Selecciona un fotograma de evidencia válido como referencia visual.")
        self.visual_reference_path(reference)
        return {"mode": mode, "reference": reference}

    def visual_reference_path(self, reference):
        job_id, relative_path = reference.split("/", 1)
        directory = self.root / job_id
        path = directory / relative_path
        if not path.resolve().is_relative_to(self.root.resolve()) or not path.is_file():
            raise FileNotFoundError
        if self.read_job(directory)["state"] != "done":
            raise ValueError("La referencia visual debe proceder de un trabajo terminado.")
        return path

    def read_job(self, directory):
        with self.state_files:
            return read_json(directory / "job.json")

    def update(self, directory, job, **changes):
        state = changes.get("state", job["state"])
        if state != job["state"]:
            events = job.get("state_events", [])
            event_id = events[-1]["event_id"] + 1 if events else 1
            changes["state_events"] = [*events, {"event_id": event_id, "state": state, "time": time.time()}]
        # Windows cannot replace job.json while an HTTP status reader has it open.
        with self.state_files:
            write_json(directory / "job.json", {**job, **changes})
        job.update(changes)

    @staticmethod
    def discard_incomplete(directory):
        (directory / "source.part").unlink(missing_ok=True)
        (directory / "result.json").unlink(missing_ok=True)
        (directory / "result.tmp").unlink(missing_ok=True)
        for path in (directory / "frames", directory / "visual", directory / "scan-attempt",
                     *directory.glob("codehunter-objects-*")):
            if path.is_dir():
                shutil.rmtree(path)

    def enqueue(self, directory, job, url=None, source_type="direct", *, allowed_origin=None):
        with self.lifecycle:
            if self.stopping:
                self.cancel_waiting(directory, job)
                return
            self.pending[job["id"]] = (directory, job, url, source_type, time.monotonic(), allowed_origin)
            self.dispatch()

    def dispatch(self):
        """Admit jobs in arrival order while holding the lifecycle lock."""
        while self.pending and not self.stopping and len(self.active) < self.parallel_jobs:
            if self.resource_reason() or (self.active and self.reduce_preparation()):
                break
            job_id = next(iter(self.pending))
            directory, job, url, source_type, queued_at, allowed_origin = self.pending[job_id]
            config = job["config"]
            exclusive = (config["engines"] != ["vision"] or config["workers"] != 1 or
                         "speech" in config.get("modalities", ()) or bool(job.get("visual")))
            if self.active and (exclusive or any(running.exclusive for running in self.active.values())):
                break
            if not self.budget.allows([config, *(running.config for running in self.active.values())]):
                break
            del self.pending[job_id]
            running = RunningJob(threading.Event(), exclusive, config)
            self.active[job_id] = running
            self.executor.submit(self.run, directory, job, running, url, source_type, queued_at,
                                 allowed_origin=allowed_origin)

    def status(self, directory):
        with self.lifecycle:
            job = self.read_job(directory)
            active = self.active.get(job["id"])
            if active and job["state"] in BUSY and active.cancelled.is_set():
                job["state"] = "cancelling"
            elif active and job["state"] in BUSY and active.pause_reason:
                job["state"] = "pausing"
            job["can_pause"] = (job["state"] in ("queued", "analyzing") and (directory / "source").is_file())
            return job

    def archive_attempt(self, directory, job, reason):
        archives = directory / "paused-evidence"
        attempt = directory / "scan-attempt"
        if attempt.is_dir():
            archives.mkdir(exist_ok=True, mode=0o700)
            attempt.replace(archives / uuid.uuid4().hex)
        retained = []
        for folder in sorted(archives.glob("*"), key=lambda path: path.stat().st_mtime_ns):
            manifest = folder / "partial.json"
            partial = read_json(manifest) if manifest.is_file() else {}
            evidence_images = (partial["evidence_images"] if "evidence_images" in partial
                               else sum(1 for _ in (folder / "frames").glob("*.png")))
            retained.append({"id": folder.name, "evidence_images": evidence_images,
                             "has_manifest": manifest.is_file()})
        job.pop("observing_tracks", None)
        job.pop("observing_visual", None)
        self.update(directory, job, state="paused", pause_reason=reason, paused_evidence=retained,
                    resumable=(directory / "source").is_file())

    def pause(self, directory):
        with self.lifecycle:
            job = self.read_job(directory)
            if not (directory / "source").is_file():
                raise ValueError("La pausa manual requiere un vídeo local conservado.")
            if job["id"] in self.pending:
                self.pending.pop(job["id"])
                self.archive_attempt(directory, job, "manual")
                self.dispatch()
                return "paused"
            active = self.active.get(job["id"])
            if active is not None and job["state"] in BUSY and not active.cancelled.is_set():
                active.pause_reason = active.pause_reason or "manual"
                return "pausing"
            return job["state"]

    def resume(self, directory):
        with self.lifecycle:
            job = self.read_job(directory)
            if job["state"] != "paused" or job["id"] in self.active:
                return job["state"]
            if self.stopping or not (directory / "source").is_file():
                raise ValueError("No hay un vídeo local para reanudar este trabajo.")
            if self.resource_reason():
                raise ValueError("Recupera margen de memoria antes de reanudar el trabajo.")
            if not self.budget.allows((job["config"],)):
                raise ValueError("El trabajo supera el presupuesto actual de Workspace.")
            self.update(directory, job, state="queued", pause_reason=None, decoded=0, analyzed=0, found=0,
                        position_ms=0)
            self.pending[job["id"]] = (directory, job, None, "direct", time.monotonic(), None)
            self.dispatch()
            return "queued"

    def cancel(self, directory):
        with self.lifecycle:
            job = self.read_job(directory)
            if self.pending.pop(job["id"], None) is not None:
                self.cancel_waiting(directory, job)
                self.dispatch()
                return "cancelled"
            active = self.active.get(job["id"])
            if job["state"] == "paused":
                self.update(directory, job, state="cancelled", resumable=False)
                return "cancelled"
            if active is None or job["state"] not in BUSY:
                return job["state"]
            active.cancelled.set()
            return "cancelling"

    def cancel_waiting(self, directory, job):
        (directory / "source").unlink(missing_ok=True)
        self.update(directory, job, state="cancelled")

    def shutdown(self):
        with self.lifecycle:
            self.stopping = True
            for running in self.active.values():
                if self.monitor is not None and not running.cancelled.is_set():
                    running.pause_reason = running.pause_reason or "shutdown"
                else:
                    running.cancelled.set()
            for directory, job, *_ in self.pending.values():
                if self.monitor is not None and (directory / "source").is_file():
                    self.archive_attempt(directory, job, "shutdown")
                else:
                    self.cancel_waiting(directory, job)
            self.pending.clear()
        self.executor.shutdown(wait=True)
        if self.monitor is not None:
            self.monitor.close()
        self.lock_file.close()

    def run(self, directory, job, running, url, source_type, queued_at, *, allowed_origin=None):
        source = directory / "source"
        partial = directory / "source.part"
        attempt = directory / "scan-attempt"
        media = None
        result = None
        streaming = job.get("acquisition") == "stream"

        def checkpoint():
            if running.cancelled.is_set():
                raise Cancelled
            if reason := running.pause_reason or self.resource_reason():
                raise AnalysisPaused(reason)

        scan_controls = {"checkpoint": checkpoint}
        if self.limits is not None:
            scan_controls["limit_preparation"] = self.reduce_preparation
        last_update = 0

        def progress(decoded, analyzed, position, duration, found):
            nonlocal last_update
            now = time.monotonic()
            if now - last_update >= 0.2:
                self.update(directory, job, decoded=decoded, analyzed=analyzed, position_ms=position,
                            duration_ms=duration, found=found)
                last_update = now

        def bytes_progress(copied, total):
            nonlocal last_update
            now = time.monotonic()
            if now - last_update >= 0.25 or copied == total:
                self.update(directory, job, downloaded=copied, download_total=total)
                last_update = now

        try:
            queue_seconds = time.monotonic() - queued_at
            checkpoint()
            attempt.mkdir(mode=0o700)
            if url:
                headers = {"User-Agent": f"CodeHunter/{__version__}"}
                if source_type == "page":
                    self.update(directory, job, state="resolving")
                    url, supplied = resolve_page(url, checkpoint)
                    headers.update(supplied)
                self.update(directory, job, state="streaming" if streaming else "downloading")
                with HTTPSMedia(url, headers, checkpoint, streaming=streaming, allowed_origin=allowed_origin) as response:
                    media = response
                    if is_hls(response):
                        if not streaming:
                            raise HLSError("hls_requires_stream", "Para una lista HLS, selecciona «Streaming · guardar solo evidencias».")
                        media = HLSVideo(response, headers, checkpoint)
                        result = scan(media, attempt, job["config"], progress, **scan_controls)
                        result["metrics"]["hls"] = {"segments": media.segments_read, "bytes": media.bytes_read,
                                                     "retries": media.retries}
                    elif streaming:
                        result = scan(media, attempt, job["config"], progress, **scan_controls)
                    else:
                        download(media, partial, bytes_progress)
                        checkpoint()
                        partial.replace(source)
            if not streaming:
                last_update = 0
                self.update(directory, job, state="analyzing")
                result = scan(source, attempt, job["config"], progress, **scan_controls)
            if job["config"].get("modalities"):
                self.update(directory, job, observing_tracks=True)
                result["multimodal"] = observe_workspace(source, result, job["config"], checkpoint, streaming=streaming,
                                                         speech_engine=self.speech_engine, speech_language=self.speech_language)
            if visual := job.get("visual"):
                self.update(directory, job, observing_visual=True)
                try:
                    engine = (YOLOXCPU(self.object_model) if visual["mode"] == "objects"
                              else ImageReference(self.visual_reference_path(visual["reference"])))
                    result["visual"] = {"state": "done", **scan_objects(source, attempt / "visual", engine,
                                                                       checkpoint=checkpoint)}
                except (ValueError, RuntimeError) as error:
                    result["visual"] = {"state": "failed", "error": str(error)}
                except OSError:
                    result["visual"] = {"state": "failed", "error": "No se pudo leer o guardar la evidencia visual."}
            result["metrics"]["retained_source_bytes"] = 0 if streaming else source.stat().st_size
            result["metrics"]["queue_seconds"] = queue_seconds
            result["metrics"]["cpu_scope"] = "process"
            with self.lifecycle:
                checkpoint()
                for name in ("frames", "visual"):
                    if (attempt / name).is_dir():
                        (attempt / name).replace(directory / name)
                write_json(directory / "result.json", result)
                job.pop("observing_tracks", None)
                job.pop("observing_visual", None)
                self.update(directory, job, state="done", decoded=result["decoded"], analyzed=result["analyzed"],
                            position_ms=result["last_ms"], duration_ms=result["duration_ms"],
                            found=len(result["detections"]))
                shutil.rmtree(attempt, ignore_errors=True)
        except AnalysisPaused as error:
            with self.lifecycle:
                if result is not None:
                    write_json(attempt / "partial.json", {
                        "detections": result["detections"],
                        "evidence_images": sum(1 for _ in (attempt / "frames").glob("*.png")),
                    })
                partial.unlink(missing_ok=True)
                self.archive_attempt(directory, job, str(error))
        except Exception as error:
            with self.lifecycle:
                cancelled = running.cancelled.is_set() or isinstance(error, Cancelled)
                job.pop("observing_tracks", None)
                job.pop("observing_visual", None)
                try:
                    self.discard_incomplete(directory)
                    if cancelled:
                        source.unlink(missing_ok=True)
                finally:
                    if cancelled:
                        self.update(directory, job, state="cancelled")
                    else:
                        details = {"error": str(error) or type(error).__name__}
                        if isinstance(error, HLSError):
                            details["error_code"] = error.code
                        elif media is not None and isinstance(error, DecodeError):
                            details.update(remote_decode_failure(error, media, source_type, streaming))
                        self.update(directory, job, state="failed", failure_phase=job["state"], **details)
        finally:
            with self.lifecycle:
                del self.active[job["id"]]
                self.dispatch()

    @staticmethod
    def result(directory):
        result = read_json(directory / "result.json")
        review_path = directory / "review.json"
        reviews = read_json(review_path) if review_path.is_file() else {}
        if "search" not in result:
            result["search"] = group_detections(result["detections"])
        for row in result["detections"]:
            row.update(reviews.get(str(row["id"]), {"status": "pending", "corrected_text": ""}))
        return result

    def review(self, directory, detection_id, body):
        if body.get("status") not in REVIEWS or not isinstance(body.get("corrected_text"), str):
            raise ValueError("Revisión inválida.")
        correction = body["corrected_text"].strip()
        if len(correction) > 500:
            raise ValueError("La transcripción admite hasta 500 caracteres.")
        with self.review_lock:
            result = read_json(directory / "result.json")
            if not 1 <= detection_id <= len(result["detections"]):
                raise FileNotFoundError
            path = directory / "review.json"
            reviews = read_json(path) if path.is_file() else {}
            reviews[str(detection_id)] = dict(status=body["status"], corrected_text=correction)
            write_json(path, reviews)

    def clip(self, directory, detection_id):
        if not (directory / "source").is_file():
            raise ValueError("La revisión con fragmentos requiere un análisis con descarga completa.")
        result = read_json(directory / "result.json")
        rows = result["detections"]
        if not 1 <= detection_id <= len(rows):
            raise FileNotFoundError
        row = rows[detection_id - 1]
        if row["timestamp_ms"] is None:
            raise ValueError("El fotograma de esta detección no tiene marca temporal para preparar un fragmento.")
        clip = directory / f"clip-{row['frame']}.mp4"
        with self.clip_lock:
            if not clip.is_file():
                partial = clip.with_name(f"{clip.stem}.part.mp4")
                start = max(0, (row["timestamp_ms"] - 1250) / 1000)
                try:
                    command = [
                        "ffmpeg", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file",
                        "-format_whitelist", FORMATS, "-ss", f"{start:.3f}", "-i", str(directory / "source"),
                        "-t", "2.5", "-map", f"0:{result['video_stream']}", "-map", "0:a:0?",
                        "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2",
                        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
                        "-fps_mode", "vfr", "-c:a", "aac", "-movflags", "+faststart", str(partial),
                    ]
                    subprocess.run(command, check=True, capture_output=True, timeout=90)
                    if partial.stat().st_size < 512:
                        raise ValueError("FFmpeg no encontró vídeo cerca de la marca.")
                    partial.replace(clip)
                except (subprocess.SubprocessError, OSError) as error:
                    raise ValueError("FFmpeg no pudo preparar el fragmento de vídeo.") from error
                finally:
                    partial.unlink(missing_ok=True)
        return clip


class Handler(BaseHTTPRequestHandler):
    live_wait_slots = threading.BoundedSemaphore(8)
    def access(self, mutation=False):
        origin = self.server.origin
        if (self.headers.get("Host") != origin.removeprefix("http://")
                or self.headers.get("Origin") not in (None, origin)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.json({"error": "Origen inválido."}, 403)
            return False
        if mutation and not secrets.compare_digest(self.headers.get("X-CodeHunter-Token", ""), self.server.token):
            self.json({"error": "Recarga CodeHunter para iniciar una nueva sesión."}, 403)
            return False
        return True

    @property
    def jobs(self):
        return self.server.jobs

    def send_payload(self, data, mime, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def json(self, data, status=200):
        self.send_payload(json.dumps(data, ensure_ascii=False).encode(), "application/json", status)

    def file(self, path, mime):
        with path.open("rb") as data:
            length = path.stat().st_size
            start, end = 0, length - 1
            requested = self.headers.get("Range")
            if requested:
                match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", requested)
                if match and (match[1] or match[2]):
                    if match[1]:
                        start = int(match[1])
                        if match[2]:
                            end = min(end, int(match[2]))
                    else:
                        start = max(0, length - int(match[2]))
                else:
                    start = length
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{length}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", mime)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
            self.end_headers()
            data.seek(start)
            remaining = end - start + 1
            while remaining and (chunk := data.read(min(remaining, 1024**2))):
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_GET(self):
        if not self.access():
            return
        try:
            request = urlsplit(self.path)
            self.get_route(request.path, request.query)
        except FileNotFoundError:
            self.json({"error": "Resultado o archivo inexistente."}, 404)
        except ValueError as error:
            self.json({"error": str(error)}, 422)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def get_route(self, route, query=""):
        if route in ("/", "/ui.js", "/style.css"):
            file = STATIC / {"/": "index.html", "/ui.js": "ui.js", "/style.css": "style.css"}[route]
            self.send_payload(file.read_bytes(), mimetypes.guess_type(file)[0] + "; charset=utf-8")
            return
        if route == "/session":
            session = {"token": self.server.token, "parallel_jobs": self.jobs.parallel_jobs,
                       "recommended_ocr": recommended_ocr(),
                       "visual_objects": self.jobs.object_model is not None,
                       "version": __version__, "mcp_available": find_spec("mcp") is not None,
                       "monitor_count": len(getattr(self.server, "monitors", {})),
                       "resource_budget": asdict(self.jobs.budget)}
            if self.jobs.speech_engine is not None:
                session["speech_engine"] = self.jobs.speech_engine.name
            self.json(session)
            return
        if route == "/benchmarks":
            self.json(getattr(self.server, "benchmark_reports", []))
            return
        if route == "/resources":
            self.json(self.jobs.resource_status())
            return
        if route == "/jobs":
            states = [self.jobs.status(path.parent) for path in self.jobs.root.glob("*/job.json")]
            self.json(sorted(states, key=lambda item: item["created"], reverse=True))
            return
        if route == "/live" or route.startswith("/live/"):
            self.live_route(route, query)
            return
        match = JOB_PATH.fullmatch(route)
        if match is None:
            raise FileNotFoundError
        directory, action = self.jobs.root / match[1], match[2]
        state = self.jobs.status(directory)
        if not action:
            self.json(state)
        elif action == "events":
            after = event_cursor(query)
            events = [event for event in state.get("state_events", ()) if event["event_id"] > after]
            self.json({"events": events, "next_after": events[-1]["event_id"] if events else after,
                       "current_state": state["state"]})
        elif retained := re.fullmatch(
            r"paused-evidence/([a-f0-9]{32})/(partial\.json|visual/objects\.json|(?:visual/)?frames/[0-9]{1,10}\.png)",
            action,
        ):
            artifact = directory / "paused-evidence" / retained[1] / retained[2]
            self.file(artifact, "image/png" if artifact.suffix == ".png" else "application/json")
        elif state["state"] != "done":
            raise FileNotFoundError
        elif action in ("results", "export.json", "export.csv"):
            result = self.jobs.result(directory)
            if action == "results":
                tracks = playback_caption_tracks(result.get("multimodal", {}))
                if tracks:
                    result["playback_caption_tracks"] = [
                        {"stream_index": index, "language": track["language"]} for index, track in tracks.items()
                    ]
                self.json(result)
            elif action == "export.json":
                data = dict(video=state["name"], config=state["config"], **result)
                self.send_payload((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
                                  "application/json", filename="codehunter.json")
            else:
                csv_output = io.StringIO()
                ranked = state["config"].get("kind") == "intelligent"
                columns = COLUMNS + SEARCH_COLUMNS if ranked else COLUMNS
                groups = {item: group for group in result["search"]["results"]
                          for item in group["appearance_ids"]} if ranked else {}
                writer = csv.DictWriter(csv_output, columns)
                writer.writeheader()
                for row in result["detections"]:
                    cells = {key: csv_cell(row[key]) for key in COLUMNS}
                    if ranked:
                        group = groups[row["id"]]
                        cells.update(result_id=group["id"], relevance=group["relevance"],
                                     relevance_reasons=csv_cell(" ".join(group["reasons"])))
                    writer.writerow(cells)
                self.send_payload(csv_output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                                  filename="codehunter.csv")
        elif re.fullmatch(r"(?:visual/)?frames/\d+\.png", action):
            self.file(directory / action, "image/png")
        elif captions := re.fullmatch(r"captions/(\d{1,10})\.vtt", action):
            result = self.jobs.result(directory)
            tracks = playback_caption_tracks(result.get("multimodal", {}))
            text = playback_captions(tracks, int(captions[1]))
            self.send_payload(text.encode("utf-8"), "text/vtt; charset=utf-8")
        elif action == "video":
            source = directory / "source"
            with source.open("rb") as media:
                # The browser route serves stored ISO base media with a fixed media type.
                if media.read(12)[4:8] != b"ftyp":
                    raise FileNotFoundError
            self.file(source, "video/mp4")
        elif clip := re.fullmatch(r"clip/(\d{1,10})", action):
            self.file(self.jobs.clip(directory, int(clip[1])), "video/mp4")
        else:
            raise FileNotFoundError

    def live_route(self, route, query):
        monitors = getattr(self.server, "monitors", {})
        if route == "/live":
            sources = []
            for name, path in monitors.items():
                try:
                    status = monitor_summary(path)
                except FileNotFoundError:
                    status = {"state": "waiting", "next_sequence": None, "last_event": None}
                except (sqlite3.Error, ValueError):
                    status = {"state": "unavailable", "next_sequence": None, "last_event": None}
                sources.append({"id": name, **status})
            self.json(sources)
            return
        match = re.fullmatch(r"/live/([A-Za-z0-9][A-Za-z0-9_-]{0,39})/events", route)
        if match is None or match[1] not in monitors:
            raise FileNotFoundError
        values = parse_qs(query, keep_blank_values=True)
        after = event_number(values, "after", 0, 0, 10**14 - 1)
        limit = event_number(values, "limit", 32, 1, 64)
        wait_ms = event_number(values, "wait_ms", 0, 0, 10_000)
        if wait_ms and not self.live_wait_slots.acquire(blocking=False):
            self.json({"error": "Hay demasiadas consultas de eventos en espera."}, 429)
            return
        try:
            self.read_live_window(monitors[match[1]], after, limit, wait_ms)
        finally:
            if wait_ms:
                self.live_wait_slots.release()

    def read_live_window(self, path, after, limit, wait_ms):
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            try:
                events, closed = event_window(path, after=after, limit=limit)
            except FileNotFoundError:
                events, closed = [], False
            except (sqlite3.Error, ValueError):
                self.json({"error": "El registro local del directo no está disponible."}, 503)
                return
            remaining = deadline - time.monotonic()
            if events or closed or remaining <= 0:
                payload = {"events": events, "next_after": events[-1]["event_id"] if events else after}
                if events and events[0]["event_id"] > after + 1:
                    payload["history_gap"] = True
                if wait_ms:
                    payload["closed"] = closed
                self.json(payload)
                return
            time.sleep(min(0.1, remaining))

    def body_size(self, maximum):
        value = self.headers.get("Content-Length", "")
        if not value.isdecimal() or len(value) > 12 or not 0 < int(value) <= maximum:
            raise ValueError("Tamaño de importación inválido o superior al máximo permitido.")
        return int(value)

    def json_body(self):
        value = json.loads(self.rfile.read(self.body_size(MAX_JSON)))
        if not isinstance(value, dict):
            raise ValueError("Petición inválida.")
        return value

    def do_POST(self):
        if not self.access(mutation=True):
            return
        try:
            request = urlsplit(self.path)
            if request.path == "/jobs/file":
                self.upload(request)
            elif request.path == "/search/reference":
                self.reference(request)
            elif request.path in ("/jobs/url", "/jobs/url/same-origin"):
                body = self.json_body()
                if body.get("authorized") is not True:
                    raise ValueError("Confirma que tienes permiso para acceder al vídeo y analizarlo.")
                url = https_url(str(body.get("url", "")).strip())
                info = urlsplit(url)
                name = unquote(info.path.rsplit("/", 1)[-1]) or info.hostname
                acquisition = body.get("acquisition", "download")
                source_type = body.get("source_type", "direct")
                if acquisition not in ("stream", "download") or source_type not in ("direct", "page"):
                    raise ValueError("Tipo de enlace o modo de adquisición inválido.")
                allowed_origin = None
                if request.path == "/jobs/url/same-origin":
                    if source_type != "direct":
                        raise ValueError("El acceso limitado al origen requiere un enlace directo.")
                    allowed_origin = https_origin(url)
                if source_type == "page" or info.query:
                    name = info.hostname
                visual = self.jobs.visual_options(body, acquisition)
                directory, job = self.jobs.create(name[:240], settings(body), "queued", acquisition, visual=visual)
                self.jobs.enqueue(directory, job, url, source_type, allowed_origin=allowed_origin)
                self.json({"id": job["id"]}, 202)
            elif (match := JOB_PATH.fullmatch(request.path)) and match[2] in ("cancel", "pause", "resume"):
                actions = {"cancel": self.jobs.cancel, "pause": self.jobs.pause, "resume": self.jobs.resume}
                self.json({"state": actions[match[2]](self.jobs.root / match[1])})
            elif (match := JOB_PATH.fullmatch(request.path)) and match[2] and (
                review := re.fullmatch(r"review/(\d{1,10})", match[2])
            ):
                self.jobs.review(self.jobs.root / match[1], int(review[1]), self.json_body())
                self.json({"saved": True})
            else:
                raise FileNotFoundError
        except FileNotFoundError:
            self.json({"error": "Resultado inexistente."}, 404)
        except (ValueError, OverflowError, TypeError) as error:
            self.json({"error": str(error)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def reference(self, request):
        size = self.body_size(MAX_REFERENCE_BYTES)
        fields = parse_qs(request.query)
        registry = default_registry()
        config = settings({"kind": "text", "engines": fields.get("engines", ["vision"])[-1]},
                          registry=registry)
        data = self.rfile.read(size)
        try:
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as source:
                if source.width * source.height > MAX_REFERENCE_PIXELS or getattr(source, "n_frames", 1) != 1:
                    raise ValueError("Usa una imagen estática de hasta 8 megapíxeles.")
                image = ImageOps.exif_transpose(source).convert("RGB")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise ValueError("Usa una imagen PNG o JPEG válida.") from error
        try:
            engine = registry.build(config["engines"], config, tokens)
            detected = engine.analyze(image)
        except RuntimeError as error:
            raise ValueError(str(error)) from error
        examples = [text for text in detected if len(text) <= 80]
        self.json({"examples": examples[:24]})

    def upload(self, request):
        size = self.body_size(MAX_SOURCE)
        fields = {key: values[-1] for key, values in parse_qs(request.query).items()}
        if "X-CodeHunter-Search-Profile" in self.headers:
            fields["profile"] = json.loads(unquote(self.headers["X-CodeHunter-Search-Profile"]))
        name = Path(fields.get("name", "Vídeo local")).name[:240]
        visual = self.jobs.visual_options(fields, None)
        directory, job = self.jobs.create(name, settings(fields), "importing", visual=visual)
        partial = directory / "source.part"
        try:
            with partial.open("wb") as dest:
                while size:
                    chunk = self.rfile.read(min(size, 1024**2))
                    if not chunk:
                        raise ValueError("La importación se interrumpió.")
                    dest.write(chunk)
                    size -= len(chunk)
            partial.replace(directory / "source")
            self.jobs.update(directory, job, state="queued")
            self.jobs.enqueue(directory, job)
        except Exception as error:
            partial.unlink(missing_ok=True)
            self.jobs.update(directory, job, state="failed", error=str(error))
            if isinstance(error, OSError) and not isinstance(error, ConnectionError):
                self.json({"error": "No se pudo guardar el vídeo en disco."}, 507)
                return
            raise
        self.json({"id": job["id"]}, 202)


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def event_cursor(query):
    return event_number(parse_qs(query, keep_blank_values=True), "after", 0, 0, 10**14 - 1)


def event_number(values, key, default, low, high):
    raw, *repeated = values.get(key, (str(default),))
    if repeated or not re.fullmatch(r"[0-9]{1,14}", raw) or not low <= int(raw) <= high:
        raise ValueError(f"El parámetro {key} debe estar entre {low} y {high}.")
    return int(raw)


def main():
    parser = argparse.ArgumentParser(description="Workspace local de CodeHunter")
    parser.add_argument("--port", type=int, default=8879)
    parser.add_argument("--data", type=Path, default=Path(".codehunter"))
    parser.add_argument("--parallel-jobs", type=int, choices=(1, 2), default=1,
                        help="Límite experimental de trabajos Vision con un trabajador cada uno.")
    parser.add_argument("--resource-profile", choices=("eco", "balanced", "performance", "custom",
                                                        "default", "conservative", "auto"), default="default",
                        help="Límites de admisión de Workspace. No cambia la configuración OCR de los trabajos.")
    parser.add_argument("--ocr-worker-budget", type=int, help="Máximo total de trabajadores OCR (1–4).")
    parser.add_argument("--ocr-cache-budget-mib", type=int, help="Reserva total para caché exacta (0–512 MiB).")
    parser.add_argument("--max-resident-mib", type=int, help="Límite RSS de Workspace y sus procesos hijos.")
    parser.add_argument("--min-available-mib", type=int, help="Memoria física disponible que debe conservar el sistema.")
    parser.add_argument("--max-swap-growth-mib", type=int, help="Aumento de intercambio permitido desde el arranque.")
    parser.add_argument("--benchmark-report", action="append", default=[], type=Path, metavar="JSON",
                        help="Mostrar en Laboratorio un informe local generado fuera de Workspace.")
    parser.add_argument("--object-model", type=Path, help="Modelo ONNX local de YOLOX para la opción experimental.")
    parser.add_argument("--speech-engine", choices=("whisper.cpp", "vosk"))
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--speech-binary", type=Path)
    parser.add_argument("--speech-language", default="auto")
    parser.add_argument("--speech-accelerator", action="store_true")
    parser.add_argument("--monitor", action="append", default=[], metavar="ID=SQLITE",
                        help="Mostrar un registro local del monitor HLS en Directos.")
    args = parser.parse_args()
    from .hardware import physical_memory, process_cpu_count

    physical = physical_memory(platform.system())
    profile = {"auto": "balanced", "conservative": "eco"}.get(args.resource_profile, args.resource_profile)
    base_budget, base_limits = resource_profile(profile, physical)
    if args.resource_profile == "auto":
        base_budget = suggested_budget(process_cpu_count() or os.cpu_count(), physical)
    try:
        budget = ResourceBudget(args.ocr_worker_budget if args.ocr_worker_budget is not None else base_budget.workers,
                                args.ocr_cache_budget_mib if args.ocr_cache_budget_mib is not None else base_budget.cache_mib)
        overrides = {"max_rss_mib": args.max_resident_mib, "min_available_mib": args.min_available_mib,
                     "max_swap_growth_mib": args.max_swap_growth_mib}
        limits = ResourceLimits(**{k: overrides[k] if overrides.get(k) is not None else value
                                   for k, value in asdict(base_limits).items()})
        if args.ocr_worker_budget is not None or args.ocr_cache_budget_mib is not None or any(
                item is not None for item in overrides.values()):
            profile = "custom"
    except ValueError as error:
        parser.error(str(error))
    if shutil.which("ffmpeg") is None:
        parser.error("FFmpeg no está en PATH. Instala FFmpeg para tu sistema.")
    if args.object_model is not None and not args.object_model.is_file():
        parser.error("Selecciona un archivo ONNX local de YOLOX.")
    speech_engine = None
    if args.speech_engine is not None:
        if args.speech_model is None or (args.speech_engine == "whisper.cpp" and args.speech_binary is None):
            parser.error("Configura --speech-model y, para whisper.cpp, --speech-binary.")
        if not re.fullmatch(r"(?:[a-z]{2,3}|auto)", args.speech_language):
            parser.error("Configura --speech-language con un código de idioma o auto.")
        try:
            speech_engine = (WhisperCPP(args.speech_binary, args.speech_model, accelerator=args.speech_accelerator)
                             if args.speech_engine == "whisper.cpp" else VoskCPU(args.speech_model))
        except (ValueError, OSError) as error:
            parser.error(str(error))
    monitors = {}
    if len(args.monitor) > 16:
        parser.error("Workspace admite hasta 16 registros locales de directos.")
    for spec in args.monitor:
        identifier, _, path = spec.partition("=")
        if not path or identifier in monitors or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", identifier):
            parser.error("Configura cada monitor con un ID único y una ruta SQLite, por ejemplo camara=directo.sqlite3.")
        monitors[identifier] = Path(path).resolve()
    try:
        benchmark_reports = load_reports(args.benchmark_report)
    except ValueError as error:
        parser.error(str(error))
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as error:
        parser.error(f"No se pudo abrir el puerto local ({error}). Puedes usar --port 0.")
    with server:
        server.monitors = monitors
        server.benchmark_reports = benchmark_reports
        try:
            server.jobs = Jobs(args.data.resolve(), parallel_jobs=args.parallel_jobs,
                               speech_engine=speech_engine, speech_language=args.speech_language, budget=budget,
                               object_model=args.object_model.resolve() if args.object_model is not None else None,
                               monitor=ResourceMonitor(), limits=limits, profile=profile)
        except ValueError as error:
            parser.error(str(error))
        server.origin = f"http://127.0.0.1:{server.server_port}"
        server.token = secrets.token_urlsafe(32)
        print(f"CodeHunter · {server.origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.shutdown()


if __name__ == "__main__":
    main()
