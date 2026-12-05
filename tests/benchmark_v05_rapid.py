"""Run an exhaustive local CodeHunter scan with an isolated RapidOCR worker."""
import argparse
from collections import Counter
import hashlib
from importlib.metadata import distribution
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from time import perf_counter, process_time
from unittest.mock import patch


HEADER = struct.Struct("<HH")


def worker(mode):
    import numpy as np
    from rapidocr import RapidOCR
    from rapidocr.inference_engine.onnxruntime import main as session_module

    models = distribution("rapidocr").locate_file("rapidocr/models")
    det, rec = (models / f"PP-OCRv6_{role}_small.onnx" for role in ("det", "rec"))
    if not (det.is_file() and rec.is_file()):
        raise FileNotFoundError("Explicit local detector and recognizer weights are required.")
    with tempfile.TemporaryDirectory() as name:
        params = {
            "Global.use_cls": False, "Global.text_score": 0.0, "Global.log_level": "error",
            "Det.model_path": str(det), "Rec.model_path": str(rec),
            "EngineConfig.onnxruntime.intra_op_num_threads": 4,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "EngineConfig.onnxruntime.use_coreml": mode == "coreml",
            "EngineConfig.onnxruntime.coreml_ep_cfg.MLComputeUnits": "CPUAndGPU",
            "EngineConfig.onnxruntime.coreml_ep_cfg.ModelFormat": "MLProgram",
            "EngineConfig.onnxruntime.coreml_ep_cfg.ModelCacheDirectory": name,
        }
        engine = RapidOCR(params=params)
        source = sys.stdin.buffer
        first = None
        durations = []
        cpu_started = process_time()
        while header := source.read(HEADER.size):
            width, height = HEADER.unpack(header)
            data = source.read(width * height * 3)
            if len(data) != width * height * 3:
                raise ValueError("Detector input truncated.")
            image = np.frombuffer(data, np.uint8).reshape((height, width, 3))[:, :, ::-1].copy()
            if first is None:
                first = image
            began = perf_counter()
            result = engine(image)
            durations.append(perf_counter() - began)
            lines = [(str(line), float(score)) for line, score in zip(result.txts, result.scores, strict=True)] if result.txts is not None else []
            print(json.dumps(lines), flush=True)

        worker_cpu_seconds = process_time() - cpu_started
        sessions = []
        create = session_module.InferenceSession

        def profiled(path, sess_options, providers):
            sess_options.enable_profiling = True
            sess_options.profile_file_prefix = str(Path(name) / f"node-{len(sessions)}")
            session = create(path, sess_options=sess_options, providers=providers)
            sessions.append((Path(path).name, session))
            return session

        with patch.object(session_module, "InferenceSession", side_effect=profiled):
            RapidOCR(params=params)(first)
        placement = {}
        for role, session in sessions:
            trace = json.loads(Path(session.end_profiling()).read_text())
            placement[role] = dict(Counter(event["args"]["provider"] for event in trace
                                         if event.get("cat") == "Node" and event.get("args", {}).get("provider")))
        from codehunter.process_metrics import peak_rss_bytes

        print(json.dumps({"per_frame_seconds": durations, "process_cpu_seconds": worker_cpu_seconds,
                          "executed_profile_events": placement,
                          "peak_rss_bytes_including_profile": peak_rss_bytes()}), flush=True)


class OCRPipe:
    def __init__(self, process):
        self.process = process

    def recognize(self, image):
        self.process.stdin.write(HEADER.pack(*image.size))
        self.process.stdin.write(image.tobytes())
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())


def run(corpus, output, mode):
    from codehunter.core import scan
    from codehunter.engines import EngineRegistry, TextEngine

    truth = json.loads((corpus / "truth.json").read_text())
    source = corpus / "difficult.mp4"
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    assert source_hash == truth["input_sha256"]
    output.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen([sys.executable, "-m", "tests.benchmark_v05_rapid", "--worker", mode],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            registry = EngineRegistry()
            registry.register("rapidlocal", lambda config, values: TextEngine(config, values, OCRPipe(child)),
                              max_workers=1)
            config = {"mode": "all", "kind": "pattern", "pattern": r"\b[A-Z][0-9][A-Z]\b", "engines": "rapidlocal"}
            result = scan(source, output, config, registry=registry)
            child.stdin.close()
            detail = json.loads(child.stdout.readline())
            if child.wait(timeout=45):
                raise RuntimeError("RapidOCR provider profiling failed.")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    assert result["decoded"] == result["analyzed"] == result["ocr_frames"] == len(detail["per_frame_seconds"]) == truth["frames"]
    expected = {(row["text"], frame) for row in truth["cases"] if row["label"] == "COUPON"
                for frame in range(row["frame"], row["frame"] + row["count"])}
    found = {(row["text"], frame) for row in result["detections"]
             for frame in range(row["first_frame"], row["last_frame"] + 1)}
    report = {"input_sha256": source_hash, "provider_mode": mode, "frames": result["analyzed"],
              "metrics": result["metrics"], "worker": detail,
              "tp": len(found & expected), "fp": len(found - expected), "fn": len(expected - found),
              "observed": sorted(found), "detections": result["detections"],
              "png_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in (output / "frames").glob("*.png")}}
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        worker(sys.argv[2])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("corpus", type=Path)
        parser.add_argument("output", type=Path)
        parser.add_argument("mode", choices=("cpu", "coreml"))
        args = parser.parse_args()
        run(args.corpus, args.output, args.mode)
