"""Compare PaddleOCR batch policies against exhaustive single-frame inference."""
import argparse
import hashlib
import json
import platform
import resource
import sys
from importlib.metadata import version
from itertools import batched
from pathlib import Path
from time import perf_counter, process_time

from codehunter.decoding import decoded_video, display_image
from codehunter.engines import EngineRegistry, TextEngine
from codehunter.scan import scan
from tests.benchmark import PATTERN


DEFAULT_VIDEO = Path(__file__).parent / "media" / "stress-720p.mp4"


def build_pipeline(batch_size, batch_detector):
    from paddleocr import PaddleOCR
    from paddlex.inference import load_pipeline_config

    config = load_pipeline_config("OCR")
    config["batch_size"] = batch_size
    if batch_detector:
        config["SubModules"]["TextDetection"]["batch_size"] = batch_size
    return PaddleOCR(
        paddlex_config=config, text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="en_PP-OCRv5_mobile_rec", use_doc_orientation_classify=False,
        use_doc_unwarping=False, use_textline_orientation=False, device="cpu",
        enable_mkldnn=False, cpu_threads=2,
    )


def observations(result):
    lines = []
    for text, score in zip(result["rec_texts"], result["rec_scores"], strict=True):
        if line := " ".join(text.split()):
            lines.append((line, float(score)))
    return lines


def measure_inference(source, batch_size, batch_detector):
    import numpy as np

    setup_started = perf_counter()
    pipeline = build_pipeline(batch_size, batch_detector)
    setup_seconds = perf_counter() - setup_started
    started, cpu_started = perf_counter(), process_time()
    predictions = []
    calls = 0
    first_group_seconds = None
    try:
        with decoded_video(source, lambda: None) as video:
            for group in batched(video.frames, batch_size):
                inputs = [np.asarray(display_image(frame))[:, :, ::-1].copy() for frame in group]
                outputs = pipeline.predict(inputs[0] if batch_size == 1 else inputs)
                if len(outputs) != len(inputs):
                    raise RuntimeError("The pipeline returned a different number of images")
                predictions.extend(observations(result) for result in outputs)
                calls += 1
                if first_group_seconds is None:
                    first_group_seconds = perf_counter() - started
        elapsed = perf_counter() - started
        cpu = process_time() - cpu_started
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    finally:
        pipeline.close()
    return predictions, {
        "setup_seconds": setup_seconds, "decode_and_inference_seconds": elapsed, "process_cpu_seconds": cpu,
        "first_group_seconds": first_group_seconds, "pipeline_calls": calls,
        "inference_fps": len(predictions) / elapsed,
        "process_peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
    }


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def replay(source, output, predictions):
    class RecordedOCR:
        def __init__(self):
            self.remaining = iter(predictions)

        def recognize(self, _image):
            return next(self.remaining)

    registry = EngineRegistry()
    registry.register("paddle", lambda config, values: TextEngine(config, values, RecordedOCR()),
                      reusable=True, max_workers=1)
    result = scan(source, output, {"engines": "paddle", "kind": "pattern", "pattern": PATTERN}, registry=registry)
    if (result["decoded"], result["analyzed"], result["ocr_frames"]) != (len(predictions),) * 3:
        raise RuntimeError("The evidence replay did not use all predictions")
    result.pop("metrics")
    png = {path.name: sha256(path) for path in (output / "frames").glob("*.png")}
    if png.keys() != {item["image"] for item in result["detections"]}:
        raise RuntimeError("The result references a different set of evidence files")
    return {"result": result, "png_sha256": png}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", type=Path, default=DEFAULT_VIDEO)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--batch-detector", action="store_true")
    args = parser.parse_args()
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("Use an empty directory for a fresh measurement.")
    args.output.mkdir(parents=True, exist_ok=True)

    predictions, metrics = measure_inference(args.video, args.batch_size, args.batch_detector)
    evidence = replay(args.video, args.output, predictions)
    for name, value in (("predictions.json", predictions), ("evidence.json", evidence)):
        (args.output / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "video": args.video.name, "input_sha256": sha256(args.video), "image_batch_size": args.batch_size,
        "batch_detector": args.batch_detector, "frames": len(predictions),
        "detections": len(evidence["result"]["detections"]),
        "platform": platform.platform(), "python": platform.python_version(),
        "dependencies": {name: version(name) for name in ("paddlepaddle", "paddleocr", "paddlex", "av")},
        "predictions_sha256": sha256(args.output / "predictions.json"),
        "evidence_sha256": sha256(args.output / "evidence.json"), **metrics,
    }))


if __name__ == "__main__":
    main()
