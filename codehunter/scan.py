"""Orchestrate decoding, analysis and evidence for one video."""
import math
import re
import resource
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import local
from time import perf_counter

from .acquisition import HTTPSMedia
from .decoding import decoded_video, display_image
from .engines import EngineRegistry, FrameEngine, VisionCodeEngine, default_registry
from .results import Evidence, group_detections
from .search import Classifier, RulesClassifier, SearchProfile, example_pattern, tokens

MODES = ("2", "4", "10", "all")
TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*(?![\w-])")


def boolean(value):
    if isinstance(value, bool):
        return value
    if value in ("true", "false"):
        return value == "true"
    raise ValueError("La opción debe ser verdadera o falsa.")


def settings(values, *, registry: EngineRegistry | None = None):
    mode = values.get("mode", "all")
    kind = values.get("kind", "unknown")
    if mode not in MODES or kind not in ("unknown", "pattern", "text", "intelligent"):
        raise ValueError("Modo de muestreo o de búsqueda desconocido.")
    pattern = str(values.get("pattern", "")).strip()
    if kind == "pattern":
        if not pattern or len(pattern) > 250:
            raise ValueError("Escribe una expresión regular de 1 a 250 caracteres.")
        try:
            re.compile(pattern)
        except re.error as error:
            raise ValueError(f"Expresión regular inválida: {error}") from error
    confidence = float(values.get("confidence", 0.0))
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("La confianza mínima debe estar entre 0 y 1.")
    level = values.get("level", "accurate")
    if level not in ("accurate", "fast"):
        raise ValueError("Nivel de OCR desconocido.")

    engines = values.get("engines", "vision")
    if engines == "hybrid":
        engines = ["vision", "paddle"]
    elif isinstance(engines, str):
        engines = [engines]
    if (not isinstance(engines, (list, tuple)) or not engines or
            any(not isinstance(name, str) for name in engines) or len(set(engines)) != len(engines)):
        raise ValueError("Selecciona uno o más motores distintos.")
    workers = values.get("workers", "auto")
    if workers == "auto":
        workers = 1
    if isinstance(workers, str) and workers in ("1", "2", "3", "4"):
        workers = int(workers)
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError("El número de trabajadores de OCR debe ser de 1 a 4.")
    reuse = boolean(values.get("reuse_identical", False))
    detail = boolean(values.get("detail", False))
    if detail and "vision" not in engines:
        raise ValueError("La mejora de detalle requiere Apple Vision.")
    (registry or default_registry()).validate(engines, workers, reuse)
    config = dict(mode=mode, kind=kind, pattern=pattern if kind == "pattern" else "",
                  confidence=confidence, level=level, engines=list(engines), workers=workers,
                  reuse_identical=reuse, detail=detail)
    if kind == "intelligent":
        config["profile"] = SearchProfile.from_mapping(values.get("profile")).as_dict()
    return config


def candidate_text(line, kind, pattern):
    if kind == "intelligent":
        yield from tokens(line)
    elif kind == "text":
        yield line
    elif kind == "pattern":
        for match in pattern.finditer(line):
            if match[0].strip():
                yield match[0].strip()
    else:
        for match in TOKEN.finditer(line):
            token = match[0]
            if 4 <= len(token) <= 64 and (
                (any(c.isdigit() for c in token) and any(c.isalpha() for c in token))
                or "-" in token or "_" in token
            ):
                yield token


def scan(source, output, config, progress=lambda *args: None, ocr_factory=None, *,
         checkpoint=lambda: None, engine: FrameEngine | None = None,
         registry: EngineRegistry | None = None, classifier: Classifier | None = None):
    """Scan a path or seekable/sequential byte reader, without the web app."""
    started = perf_counter()
    registry = registry or default_registry()
    if engine is not None or ocr_factory is not None:
        if config.get("workers", "auto") == "auto":
            config = {**config, "workers": 1}
    config = settings(config, registry=registry)
    if engine is not None or ocr_factory is not None:
        if config["workers"] != 1 or config["reuse_identical"] or config["engines"] != ["vision"]:
            raise ValueError("Con una instancia de OCR directa, usa un trabajador y desactiva la reutilización.")
    literals = None
    if config["kind"] == "intelligent":
        profile = SearchProfile.from_mapping(config["profile"])
        literals = example_pattern(profile.examples)
        if classifier is None:
            classifier = RulesClassifier(profile)
    pattern = re.compile(config["pattern"]) if config["kind"] == "pattern" else None
    rate = None if config["mode"] == "all" else int(config["mode"])

    def values(line):
        if literals is not None:
            return tokens(line, literals)
        return candidate_text(line, config["kind"], pattern)

    def create_engine():
        if engine is not None:
            return engine
        if ocr_factory is not None:
            return VisionCodeEngine(config, values, ocr_factory)
        return registry.build(config["engines"], config, values)

    checkpoint()
    with Evidence(Path(output), classifier) as evidence:
        try:
            result = process(source, evidence, config, rate, create_engine, progress, checkpoint)
        finally:
            if isinstance(source, HTTPSMedia) and source.failure is not None:
                raise source.failure
        result["search"] = group_detections(evidence.rows, evidence.relevance, checkpoint=checkpoint)
        result["search"]["hit_frames"] = evidence.hit_frames
        elapsed = perf_counter() - started
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["metrics"] = dict(seconds=elapsed,
                                 frames_per_second=result["analyzed"] / elapsed,
                                 ocr_frames_per_second=result["ocr_frames"] / elapsed,
                                 process_peak_rss_bytes=rss if sys.platform == "darwin" else rss * 1024,
                                 evidence_bytes=evidence.size(),
                                 evidence_images=len(evidence.frame_refs))
        return result


def process(source, evidence, config, rate, create_engine, progress, checkpoint):
    workers = config["workers"]
    worker_state = local()

    def analyze(image):
        if not hasattr(worker_state, "engine"):
            worker_state.engine = create_engine()
        return worker_state.engine.analyze(image)

    pending = deque()
    previous_pixels = previous_work = None
    pool = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    decoded = analyzed = missing_pts = undated_analyzed = ocr_frames = corrupt_frames = last_ms = 0

    def finish(duration):
        nonlocal analyzed, last_ms, undated_analyzed
        checkpoint()
        count, image, position, work = pending.popleft()
        best = work.result() if pool else work
        checkpoint()
        if position[0] is None:
            evidence.active.clear()
            if image is not None:
                evidence.add(image, best, position)
                evidence.active.clear()
                undated_analyzed += 1
        else:
            last_ms = round((position[0] - position[1]) * 1000)
            evidence.add(image, best, position)
        if image is not None:
            analyzed += 1
        progress(count, analyzed, last_ms, duration, len(evidence.rows))

    try:
        with decoded_video(source, checkpoint) as video:
            origin = video.origin
            first_stamp = last_bucket = None
            for number, frame in enumerate(video.frames):
                decoded += 1
                corrupt_frames += frame.is_corrupt
                stamp = None
                if frame.pts is None or frame.time_base is None:
                    missing_pts += 1
                else:
                    stamp = frame.pts * frame.time_base
                    if origin is None:
                        origin = stamp
                    if first_stamp is None:
                        first_stamp = stamp
                    if rate is not None:
                        bucket = math.floor((stamp - first_stamp) * rate)
                        if last_bucket is not None and bucket <= last_bucket:
                            continue
                        last_bucket = bucket
                position = (stamp, origin, frame.pts, frame.time_base, number)
                image = work = None
                if stamp is not None or rate is None:
                    image = display_image(frame)
                    pixels = (image.size, image.tobytes()) if config["reuse_identical"] else None
                    if pixels is not None and pixels == previous_pixels:
                        work = previous_work
                    else:
                        work = pool.submit(analyze, image) if pool else analyze(image)
                        ocr_frames += 1
                    previous_pixels, previous_work = pixels, work
                pending.append((decoded, image, position, work))
                if len(pending) >= workers:
                    finish(video.duration_ms)
            while pending:
                finish(video.duration_ms)
        checkpoint()
    finally:
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)

    if not decoded:
        raise ValueError("FFmpeg no pudo decodificar ningún fotograma.")
    if rate is not None and missing_pts == decoded:
        raise ValueError("FFmpeg no proporcionó timestamps para muestrear el vídeo. Usa Todos los originales.")
    return dict(decoded=decoded, analyzed=analyzed, missing_pts=missing_pts, duration_ms=video.duration_ms,
                last_ms=last_ms, video_stream=video.stream_index,
                timeline_origin=str(origin) if origin is not None else None, detections=evidence.rows,
                engines=config["engines"], workers=workers, detail=config["detail"],
                ocr_frames=ocr_frames, reused_frames=analyzed - ocr_frames,
                skipped_frames=decoded - analyzed, undated_analyzed=undated_analyzed,
                corrupt_frames=corrupt_frames)
