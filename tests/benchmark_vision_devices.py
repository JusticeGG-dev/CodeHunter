"""Measure a full exhaustive Vision scan under an explicit compute-device request."""
import argparse
import hashlib
import json
import re
import tempfile
from pathlib import Path
from time import perf_counter, process_time

from codehunter.hardware import inventory


DEFAULT_VIDEO = Path(__file__).parent / "media" / "flashes-1080p.mp4"
DEVICES = {
    "cpu": "MLCPUComputeDevice",
    "gpu": "MLGPUComputeDevice",
    "neural": "MLNeuralEngineComputeDevice",
}


def scan_with_device(path, output, choice):
    from codehunter.core import scan, settings
    from codehunter.engines import VisionCodeEngine
    from codehunter.scan import candidate_text
    from tests.benchmark import PATTERN

    config = settings({"kind": "pattern", "pattern": PATTERN, "workers": 1})
    pattern = re.compile(PATTERN)
    engine = VisionCodeEngine(config, lambda line: candidate_text(line, "pattern", pattern))
    request = engine.ocr.request
    available, error = request.supportedComputeStageDevicesAndReturnError_(None)
    if available is None:
        raise RuntimeError(f"Vision compute-device discovery failed: {error}")
    assignments = {}
    if choice != "default":
        for stage, devices in available.items():
            device = next((item for item in devices if str(item.className()) == DEVICES[choice]), None)
            if device is None:
                raise ValueError(f"{choice} is unavailable for Vision stage {stage}")
            request.setComputeDevice_forComputeStage_(device, stage)
            assignments[str(stage)] = str(request.computeDeviceForComputeStage_(stage).className())

    start = perf_counter()
    cpu_start = process_time()
    latency = {}

    def progress(_decoded, analyzed, _position, _duration, found):
        if analyzed == 1:
            latency["first_analyzed_seconds"] = perf_counter() - start
        if found and "first_hit_seconds" not in latency:
            latency["first_hit_seconds"] = perf_counter() - start

    result = scan(path, output, config, progress, engine=engine)
    scan_cpu_seconds = process_time() - cpu_start
    metrics = result.pop("metrics")
    images = {image.name: hashlib.sha256(image.read_bytes()).hexdigest()
              for image in (output / "frames").glob("*.png")}
    if result["decoded"] != result["analyzed"] or result["ocr_frames"] != result["analyzed"]:
        raise RuntimeError("The benchmark requires one OCR pass per decoded frame")
    if images.keys() != {item["image"] for item in result["detections"]}:
        raise RuntimeError("The result references a different set of evidence files")
    content = json.dumps({"result": result, "png_sha256": images}, sort_keys=True).encode()
    return {
        "device": choice,
        "configured_vision_devices": assignments,
        "supported_vision_devices": {str(stage): [str(item.className()) for item in devices]
                                     for stage, devices in available.items()},
        "decoded": result["decoded"],
        "analyzed": result["analyzed"],
        "detections": len(result["detections"]),
        "metrics": metrics,
        "scan_cpu_seconds": scan_cpu_seconds,
        "latency": latency,
        "result_and_png_sha256": hashlib.sha256(content).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("default", *DEVICES), default="default")
    parser.add_argument("--video", type=Path, default=DEFAULT_VIDEO)
    args = parser.parse_args()
    host = inventory()
    if host["system"] != "Darwin":
        parser.error("This benchmark requires Apple Vision on macOS.")
    with tempfile.TemporaryDirectory() as output:
        result = scan_with_device(args.video, Path(output), args.device)
    with args.video.open("rb") as source:
        result.update(host=host, video=args.video.name,
                      input_sha256=hashlib.file_digest(source, "sha256").hexdigest())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
