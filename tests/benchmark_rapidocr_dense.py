"""Measure bundled RapidOCR CPU models on the same six annotated CodeHunter frames."""
import argparse
import hashlib
import json
import platform
import re
from importlib.metadata import version
from pathlib import Path
from time import perf_counter, process_time

import numpy as np
from rapidocr import RapidOCR

from codehunter.decoding import decoded_video, display_image
from codehunter.process_metrics import peak_rss_bytes


CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--threads", type=int, choices=(1, 2, 4), required=True)
    args = parser.parse_args()
    truth = json.loads((args.root / "truth.json").read_bytes())["appearances"]
    indices = {row["first_frame"] + row["frames"] // 2 for row in truth}
    started = perf_counter()
    engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": args.threads,
                             "EngineConfig.onnxruntime.inter_op_num_threads": 1, "Global.text_score": 0.0})
    init_seconds = perf_counter() - started
    rows = []
    with decoded_video(args.root / "dense-1080p60.mp4", lambda: None) as video:
        for index, frame in enumerate(video.frames):
            if index not in indices:
                continue
            rgb = np.asarray(display_image(frame))
            expected = {row["text"] for row in truth if row["first_frame"] <= index < row["first_frame"] + row["frames"]}
            image = rgb[:, :, ::-1].copy()
            started, cpu_started = perf_counter(), process_time()
            result = engine(image)
            elapsed, cpu = perf_counter() - started, process_time() - cpu_started
            observations = list(zip(result.txts or (), result.scores or (), strict=True))
            measured = {match[0] for line, _ in observations for match in CODE.finditer(line)}
            rows.append({
                "index": index, "pts": frame.pts, "time_base": str(frame.time_base),
                "rgb_sha256": hashlib.sha256(rgb.tobytes()).hexdigest(), "expected": sorted(expected),
                "recognized": sorted(expected & measured), "missed": sorted(expected - measured),
                "extra_codes": sorted(measured - expected),
                "inference_wall_seconds": elapsed, "inference_cpu_seconds": cpu,
                "observations": [{"text": text, "score": float(score)} for text, score in observations],
            })
            if len(rows) == len(indices):
                break
    if len(rows) != len(indices):
        raise ValueError("Missing annotated dense frames.")
    print(json.dumps({
        "platform": platform.platform(), "rapidocr": version("rapidocr"), "onnxruntime": version("onnxruntime"),
        "threads": args.threads, "initialization_wall_seconds": init_seconds, "peak_rss_bytes": peak_rss_bytes(),
        "frames": len(rows), "recognition_fps": len(rows) / sum(row["inference_wall_seconds"] for row in rows),
        "targets": sum(len(row["expected"]) for row in rows), "matches": sum(len(row["recognized"]) for row in rows),
        "extra": sum(len(row["extra_codes"]) for row in rows), "records": rows,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
