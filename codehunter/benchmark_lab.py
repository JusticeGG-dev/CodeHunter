"""Read explicitly configured local benchmark summaries for Workspace."""
import json
import math
import re


MAX_REPORTS = 16
MAX_REPORT_BYTES = 64 * 1024
MAX_RUNS = 24
REQUIRED_NUMBERS = {
    "source_fps", "run_seconds", "end_to_end_fps", "original_frames", "analyzed",
}
OPTIONAL_NUMBERS = {
    "decode_fps", "decode_rgb_fps", "ocr_call_fps", "acquisition_fps", "cpu_seconds",
    "rss_bytes", "gpu_percent", "first_detection_seconds", "source_duration_seconds",
    "rgb_seconds", "evidence_seconds", "verification_frames", "empty_fast_verified", "repeat_count",
    "ocr_frames", "reused_frames",
}


def measured_number(value):
    return type(value) in (int, float) and 0 <= value <= 10**18 and math.isfinite(value)


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 120 and value.isprintable() and bool(value.strip())


def validate_run(run):
    if (not isinstance(run, dict) or not label(run.get("configuration"))
            or run.get("scope") not in ("single", "aggregate")):
        raise ValueError("Configuración o alcance de medición inválidos.")
    if not all(measured_number(run.get(field)) for field in REQUIRED_NUMBERS):
        raise ValueError("Faltan mediciones de duración, rendimiento o cobertura.")
    for field in OPTIONAL_NUMBERS:
        if run.get(field) is not None and not measured_number(run[field]):
            raise ValueError(f"Medición inválida en {field}.")
    originals, analyzed = run["original_frames"], run["analyzed"]
    if (type(originals) is not int or type(analyzed) is not int or not 0 <= analyzed <= originals
            or not originals or not run["run_seconds"] or not run["source_fps"]):
        raise ValueError("Duración o recuento de fotogramas inválidos.")
    if run.get("gpu_percent") is not None and run["gpu_percent"] > 100:
        raise ValueError("El uso de GPU debe expresarse entre 0 y 100.")
    sample_count = run.get("repeat_count")
    verified = run.get("verification_frames")
    empty = run.get("empty_fast_verified")
    for value, maximum in ((sample_count, 1000), (verified, analyzed), (empty, verified)):
        if value is not None and (type(value) is not int or maximum is None or value > maximum):
            raise ValueError("Recuentos de repetición o verificación inválidos.")
    if sample_count == 0:
        raise ValueError("El informe requiere al menos una repetición.")
    ocr_frames, reused_frames = run.get("ocr_frames"), run.get("reused_frames")
    if ocr_frames is not None or reused_frames is not None:
        if type(ocr_frames) is not int or type(reused_frames) is not int or ocr_frames + reused_frames != analyzed:
            raise ValueError("Los fotogramas con OCR y reutilizados deben sumar los analizados.")
    if "experimental" in run and type(run["experimental"]) is not bool:
        raise ValueError("Marca experimental inválida.")
    clean = {key: run[key] for key in ("configuration", "scope", "experimental") if key in run}
    clean.update({key: run[key] for key in sorted(REQUIRED_NUMBERS | OPTIONAL_NUMBERS) if key in run})
    if ocr_frames is not None:
        ocr_wall_fps = ocr_frames / run["run_seconds"]
        if not measured_number(ocr_wall_fps):
            raise ValueError("Rendimiento de OCR derivado inválido.")
        clean["ocr_wall_fps"] = ocr_wall_fps
    if (accuracy := run.get("accuracy")) is not None:
        if not isinstance(accuracy, dict):
            raise ValueError("Recuentos de precisión inválidos.")
        if not all(type(accuracy.get(key)) is int and measured_number(accuracy[key]) for key in ("tp", "fp", "fn")):
            raise ValueError("Recuentos de precisión inválidos.")
        tp, fp, fn = (accuracy[key] for key in ("tp", "fp", "fn"))
        clean["accuracy"] = {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
                             "recall": tp / (tp + fn) if tp + fn else None}
    return clean


def validate_report(data):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Versión de informe no admitida.")
    digest = data.get("input_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("El informe requiere el SHA-256 del corpus.")
    if not label(data.get("corpus")) or not label(data.get("platform")):
        raise ValueError("Identifica el corpus y el entorno de la medición.")
    runs = data.get("runs")
    if not isinstance(runs, list) or not 1 <= len(runs) <= MAX_RUNS:
        raise ValueError(f"El informe admite de 1 a {MAX_RUNS} mediciones.")
    return {"corpus": data["corpus"], "input_sha256": digest, "platform": data["platform"],
            "runs": [validate_run(run) for run in runs]}


def load_reports(paths):
    if len(paths) > MAX_REPORTS:
        raise ValueError(f"Workspace admite hasta {MAX_REPORTS} informes de rendimiento.")
    reports = []
    for path in paths:
        try:
            if not path.is_file():
                raise ValueError("Selecciona un archivo JSON local.")
            with path.open("rb") as source:
                payload = source.read(MAX_REPORT_BYTES + 1)
            if len(payload) > MAX_REPORT_BYTES:
                raise ValueError("El informe supera el límite de 64 KiB.")
            reports.append(validate_report(json.loads(payload.decode("utf-8"))))
        except (OSError, ValueError, RecursionError) as error:
            raise ValueError(f"Informe {path.name}: {error}") from error
    return reports
