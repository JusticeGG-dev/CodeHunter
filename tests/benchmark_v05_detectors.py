"""Measure explicit local PP-OCRv6 detector weights and observed ONNX provider execution."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from time import perf_counter


HEADER = struct.Struct("<HH")
VENDORS = ("cpu", "apple", "nvidia", "amd", "intel", "directml")
CPU = "CPUExecutionProvider"


def worker(model, vendor, side, buffer_reuse, capture_input):
    import cv2
    import numpy as np
    import onnxruntime as ort
    from rapidocr.ch_ppocr_det.utils import DBPostProcess, DetPreProcess
    from codehunter.process_metrics import peak_rss_bytes
    from tests.benchmark_v05_provider import provider_for

    available = ort.get_available_providers()
    provider = CPU if vendor == "cpu" else provider_for(vendor, available)
    report = {"vendor": vendor, "provider": provider, "available": available, "onnx_runtime": ort.__version__}
    if provider is None:
        print(json.dumps({**report, "status": "unavailable"}), flush=True)
        return
    else:
        if provider == "CoreMLExecutionProvider":
            providers = [(provider, {"ModelFormat": "MLProgram", "MLComputeUnits": "CPUAndGPU"}), CPU]
        else:
            providers = [CPU] if provider == CPU else [provider, CPU]

    def session(prefix=None):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.inter_op_num_threads = 1
        if provider == "DmlExecutionProvider":
            opts.enable_mem_pattern = False
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        if prefix is not None:
            opts.enable_profiling = True
            opts.profile_file_prefix = str(prefix)
        return ort.InferenceSession(str(model), sess_options=opts, providers=providers)

    cv2.setNumThreads(1)
    began = perf_counter()
    model_session = session()
    report.update(status="started", setup_seconds=perf_counter() - began,
                  registered=model_session.get_providers())
    print(json.dumps(report), flush=True)
    name = model_session.get_inputs()[0].name
    preprocess = DetPreProcess(side, "max", [0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
    postprocess = DBPostProcess(thresh=0.2, box_thresh=0.4, max_candidates=3000, unclip_ratio=1.4)
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)[None, :, None, None]
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)[None, :, None, None]
    first = scratch = None
    totals = Counter()
    staged = sys.stdin.buffer

    while header := staged.read(HEADER.size):
        width, height = HEADER.unpack(header)
        pixels = staged.read(width * height * 3)
        if len(pixels) != width * height * 3:
            raise ValueError("Truncated RGB input.")
        start = perf_counter()
        bgr = np.frombuffer(pixels, np.uint8).reshape((height, width, 3))[:, :, ::-1].copy()
        if buffer_reuse:
            resized = preprocess.resize(bgr)
            if resized is None:
                raise ValueError("Cannot resize the detector input.")
            mapped = resized.transpose(2, 0, 1)[None]
            if scratch is None or scratch.shape != mapped.shape:
                scratch = np.empty(mapped.shape, np.float32)
                totals["buffer_allocations"] += 1
            np.multiply(mapped, np.float32(1 / 255), out=scratch, dtype=np.float32)
            np.subtract(scratch, mean, out=scratch)
            np.divide(scratch, std, out=scratch)
            data = scratch
        else:
            data = np.ascontiguousarray(preprocess(bgr))
        if first is None:
            first = data.copy()
        totals["preprocessing_seconds"] += perf_counter() - start
        start = perf_counter()
        masks, = model_session.run(None, {name: data})
        totals["onnx_call_seconds"] += perf_counter() - start
        start = perf_counter()
        boxes, _scores = postprocess(masks, (height, width))
        entries = [box.mean(axis=0).tolist() for box in boxes]
        totals["postprocessing_seconds"] += perf_counter() - start
        print(json.dumps(entries), flush=True)

    if first is None:
        raise ValueError("No originals were submitted to the detector.")
    if capture_input is not None:
        with capture_input.open("xb") as target:
            np.savez(target, **{name: first})
    with tempfile.TemporaryDirectory() as name_for_trace:
        observer = session(Path(name_for_trace) / "trace")
        observer.run(None, {name: first})
        trace = json.loads(Path(observer.end_profiling()).read_text())
    events = Counter(event["args"]["provider"] for event in trace
                     if event.get("cat") == "Node" and event.get("args", {}).get("provider"))
    print(json.dumps({"executed_profile_events": dict(events), "provider_observed": provider in events,
                      "peak_worker_rss_bytes_including_trace": peak_rss_bytes(), "timing": dict(totals)}), flush=True)


def measure(directory, model, vendor, side, buffer_reuse, capture_input):
    from codehunter.decoding import decoded_video, display_image
    from tests.benchmark_v05 import corpus, sha256

    source, truth = corpus(directory)
    desired = {}
    for case in truth["cases"]:
        for frame in range(case["frame"], case["frame"] + case["count"]):
            desired.setdefault(frame, []).append(case)
    command = [sys.executable, "-m", "tests.benchmark_v05_detectors", str(directory), str(model),
               "--vendor", vendor, "--side", str(side), "--worker"]
    if buffer_reuse:
        command.append("--reuse-buffer")
    if capture_input is not None:
        command.extend(("--capture-input", str(capture_input)))
    digest = hashlib.sha256()
    observed, frames_with_boxes = [], 0
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            startup = json.loads(child.stdout.readline())
            if startup["status"] == "unavailable":
                return startup
            start = perf_counter()
            with decoded_video(source, lambda: None) as video:
                for index, frame in enumerate(video.frames):
                    image = display_image(frame)
                    data = image.tobytes()
                    digest.update(data)
                    child.stdin.write(HEADER.pack(*image.size))
                    child.stdin.write(data)
                    child.stdin.flush()
                    boxes = json.loads(child.stdout.readline())
                    frames_with_boxes += bool(boxes)
                    for case in desired.get(index, ()):
                        x, y = case["x"], case["y"]
                        width, height = case.get("width", 290), case.get("height", 76)
                        found = any(x <= cx < x + width and y <= cy < y + height for cx, cy in boxes)
                        observed.append({"frame": index, "code": case["text"], "label": case["label"], "found": found})
            full_seconds = perf_counter() - start
            child.stdin.close()
            details = json.loads(child.stdout.readline())
            if child.wait(timeout=45):
                raise RuntimeError("The ONNX detector worker failed.")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    assert index + 1 == truth["frames"]
    return {**startup, **details, "status": "observed" if details["provider_observed"] else "not_observed",
            "scope": "text_detection_only_no_recognition", "max_side": side, "reuse_buffer": buffer_reuse,
            "model_sha256": sha256(model), "input_sha256": truth["input_sha256"], "decoded_rgb_sha256": digest.hexdigest(),
            "captured_input_sha256": sha256(capture_input) if capture_input is not None else None,
            "frames": truth["frames"], "frames_with_boxes": frames_with_boxes,
            "decode_transfer_and_box_seconds": full_seconds, "annotated_card_localization": observed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("weights", type=Path)
    parser.add_argument("--vendor", choices=VENDORS, default="cpu")
    parser.add_argument("--side", type=int, choices=(448, 736, 960), default=736)
    parser.add_argument("--reuse-buffer", action="store_true")
    parser.add_argument("--capture-input", type=Path, help="Save the first prepared tensor to a new local NPZ.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.weights, args.vendor, args.side, args.reuse_buffer, args.capture_input)
    else:
        print(json.dumps(measure(args.corpus, args.weights, args.vendor, args.side, args.reuse_buffer, args.capture_input), indent=2))
