"""Profile experimental ONNX providers using identical local tensors and a CPU reference."""
import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile
from time import perf_counter

PROVIDERS = {
    "apple": ("CoreMLExecutionProvider",),
    "nvidia": ("CUDAExecutionProvider",),
    "amd": ("MIGraphXExecutionProvider",),
    "intel": ("OpenVINOExecutionProvider",),
    "directml": ("DmlExecutionProvider",),
}
CPU = "CPUExecutionProvider"


def provider_for(vendor, available):
    return next((name for name in PROVIDERS[vendor] if name in available), None)


def measure(ort, model, feeds, provider, repeats, directory):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    if provider == "DmlExecutionProvider":
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    configuration = ((provider, {"ModelFormat": "MLProgram", "MLComputeUnits": "CPUAndGPU"})
                     if provider == "CoreMLExecutionProvider" else provider)
    providers = [CPU] if provider == CPU else [configuration, CPU]
    started = perf_counter()
    session = ort.InferenceSession(str(model), sess_options=options, providers=providers)
    setup_seconds = perf_counter() - started
    session.run(None, feeds)
    seconds = []
    for _ in range(repeats):
        started = perf_counter()
        values = session.run(None, feeds)
        seconds.append(perf_counter() - started)
    options.enable_profiling = True
    options.profile_file_prefix = str(directory / provider)
    observer = ort.InferenceSession(str(model), sess_options=options, providers=providers)
    observer.run(None, feeds)
    trace = json.loads(Path(observer.end_profiling()).read_text())
    events = Counter(event["args"]["provider"] for event in trace
                     if event.get("cat") == "Node" and event.get("args", {}).get("provider"))
    return {"setup_seconds": setup_seconds, "wall_seconds": seconds, "registered": session.get_providers(),
            "executed_profile_events": dict(events)}, values


def compare(vendor, model, inputs, repeats):
    import numpy as np
    import onnxruntime as ort
    from tests.benchmark_v05 import sha256

    available = ort.get_available_providers()
    provider = provider_for(vendor, available)
    report = {"scope": "isolated_local_model", "vendor": vendor, "runtime": ort.__version__,
              "available_providers": available, "requested_provider": provider}
    if provider is None:
        return {**report, "status": "unavailable"}
    if model is None or inputs is None:
        return {**report, "status": "available_unverified"}
    with np.load(inputs, allow_pickle=False) as contents:
        feeds = {name: contents[name] for name in contents.files}
    with tempfile.TemporaryDirectory() as name:
        cpu, expected = measure(ort, model, feeds, CPU, repeats, Path(name))
        candidate, actual = measure(ort, model, feeds, provider, repeats, Path(name))
    same_bits = all(a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()
                    for a, b in zip(expected, actual, strict=True))
    return {**report, "status": "observed" if candidate["executed_profile_events"].get(provider) else "cpu_fallback",
            "model_sha256": sha256(model), "inputs_sha256": sha256(inputs), "cpu": cpu, "candidate": candidate,
            "output_arrays_identical": same_bits}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vendor", choices=PROVIDERS)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--inputs", type=Path, help="Local NPZ using ONNX input names.")
    parser.add_argument("--repeats", type=int, default=3, choices=range(2, 9))
    args = parser.parse_args()
    if bool(args.model) != bool(args.inputs):
        parser.error("--model and --inputs are required together")
    print(json.dumps(compare(args.vendor, args.model, args.inputs, args.repeats), indent=2))
