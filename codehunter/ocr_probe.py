"""Run an opt-in, local OCR capability probe in an isolated process."""
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont

from .engines import PaddleOCR, VisionOCR, ocr_available


def run_probe(name, local_models):
    if not ocr_available(name):
        return {"probe": "unavailable"}
    command = [sys.executable, "-m", "codehunter.ocr_probe", name]
    if name == "paddle":
        command.append(str(local_models))
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
                                env={**os.environ, "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True"})
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return {"probe": "timeout"}
    except (OSError, ValueError, subprocess.CalledProcessError):
        return {"probe": "failed", "error": "worker_failed"}


def probe(name, local_models):
    image = Image.new("RGB", (580, 110), "white")
    ImageDraw.Draw(image).text((22, 22), "CODEHUNTER 5728", font=ImageFont.load_default(size=48), fill="black")
    try:
        started = perf_counter()
        if name == "paddle" and local_models is None:
            raise ValueError("PaddleOCR requires explicit local models for this probe.")
        engine = VisionOCR("accurate") if name == "vision" else PaddleOCR(local_models=local_models)
        initialized = perf_counter()
        lines = list(engine.recognize(image))
        checked = perf_counter()
        report = {"probe": "verified" if any("CODEHUNTER 5728" in line.upper() for line, _ in lines) else "fixture_missed",
                  "initialization_seconds": initialized - started, "recognition_seconds": checked - initialized,
                  "execution_path": "vision_system_selected" if name == "vision" else "paddle_cpu"}
        if name == "vision":
            query = getattr(engine.request, "supportedComputeStageDevicesAndReturnError_", None)
            devices, _ = query(None) if query else (None, None)
            report["advertised_stage_devices"] = {
                str(stage): sorted({str(item.className()) for item in candidates}) for stage, candidates in devices.items()
            } if devices is not None else None
        return report
    except Exception as error:
        return {"probe": "failed", "error": type(error).__name__}


if __name__ == "__main__":
    engine_name = sys.argv[1]
    models = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    with redirect_stdout(sys.stderr):
        result = probe(engine_name, models)
    print(json.dumps(result))
