"""Measure contention between a Vision scan and a separate ONNX locator."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from tests.benchmark_v05 import write_json


def pair(directory, output, weights, vision_python, onnx_python, vendor, simultaneous):
    vision_output = output / "vision"
    commands = {
        "vision": [vision_python, "-m", "tests.benchmark_v05_regions", str(directory),
                   "--output", str(vision_output), "--mode", "precise"],
        "locator": [onnx_python, "-m", "tests.benchmark_v05_detectors", str(directory),
                    str(weights), "--vendor", vendor, "--side", "736"],
    }

    def invoke(kind):
        began = perf_counter()
        result = subprocess.run(commands[kind], check=True, stdout=subprocess.PIPE, text=True)
        if kind == "vision":
            data = json.loads((vision_output / "report.json").read_text())
        else:
            data = json.loads(result.stdout)
        return {"elapsed_process_wall_seconds": perf_counter() - began, "details": data}

    began = perf_counter()
    if simultaneous:
        with ThreadPoolExecutor(max_workers=2) as pool:
            measurements = dict(zip(commands, pool.map(invoke, commands), strict=True))
    else:
        measurements = {kind: invoke(kind) for kind in commands}
    return {"mixed_job_wall_seconds": perf_counter() - began, "simultaneous": simultaneous, **measurements}


def compare(directory, output, weights, vision_python, onnx_python, vendor):
    serial = pair(directory, output / "serial", weights, vision_python, onnx_python, vendor, False)
    parallel = pair(directory, output / "parallel", weights, vision_python, onnx_python, vendor, True)
    a, b = serial["vision"]["details"], parallel["vision"]["details"]
    c, d = serial["locator"]["details"], parallel["locator"]["details"]
    matched = c["status"] == d["status"] == "observed"
    result = {"scope": "mixed_job_elapsed_time_not_full_pipeline_fps", "serial": serial, "parallel": parallel,
              "native_pts_png_and_reads_match": all(a[k] == b[k] for k in ("observed", "pts_sha256", "png_sha256")),
              "locator_provider_observed_both": matched,
              "locator_boxes_on_annotated_cards_match": matched and (
                  c["annotated_card_localization"] == d["annotated_card_localization"]
                  and c["decoded_rgb_sha256"] == d["decoded_rgb_sha256"]),
              "vision_physical_device": "system_selected"}
    write_json(output / "comparison.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("weights", type=Path)
    parser.add_argument("--vision-python", default=sys.executable)
    parser.add_argument("--onnx-python", default=sys.executable)
    parser.add_argument("--vendor", default="apple", choices=("cpu", "apple", "nvidia", "amd", "intel", "directml"))
    args = parser.parse_args()
    compare(args.corpus, args.output, args.weights, args.vision_python, args.onnx_python, args.vendor)
