"""Decode the complete six-second dense reference into a bounded local RapidOCR pipe."""
import argparse
import hashlib
import json
import platform
import re
import struct
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from time import perf_counter, process_time

from codehunter.process_metrics import peak_rss_bytes


CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")
HEADER = struct.Struct("<Iqii")
WIDTH, HEIGHT = 1920, 1080
FRAME_BYTES = WIDTH * HEIGHT * 3


def worker():
    import numpy as np
    from rapidocr import RapidOCR

    source = sys.stdin.buffer
    initialized = perf_counter()
    engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 4,
                             "EngineConfig.onnxruntime.inter_op_num_threads": 1, "Global.text_score": 0.0})
    setup_seconds = perf_counter() - initialized
    rows = []
    while raw := source.read(HEADER.size):
        index, pts, numerator, denominator = HEADER.unpack(raw)
        pixels = source.read(FRAME_BYTES)
        if len(pixels) != FRAME_BYTES:
            raise ValueError(f"Truncated input for source frame {index}.")
        image = np.frombuffer(pixels, dtype=np.uint8).reshape((HEIGHT, WIDTH, 3))[:, :, ::-1].copy()
        started, cpu_started = perf_counter(), process_time()
        item = engine(image)
        seconds, cpu = perf_counter() - started, process_time() - cpu_started
        codes = sorted({match[0] for line in item.txts or () for match in CODE.finditer(line)})
        rows.append(dict(index=index, pts=pts, time_base=f"{numerator}/{denominator}",
                         codes=codes, rgb_sha256=hashlib.sha256(pixels).hexdigest(),
                         inference_seconds=seconds, inference_cpu_seconds=cpu))
        if (index + 1) % 60 == 0:
            print(f"Examined {index + 1} original frames.", file=sys.stderr, flush=True)
    print(json.dumps({"worker_peak_rss_bytes": peak_rss_bytes(), "engine_setup_seconds": setup_seconds, "records": rows}))


def analyze(source):
    from codehunter.decoding import decoded_video, display_image

    truth = json.loads((source / "truth.json").read_bytes())
    started, cpu_started = perf_counter(), process_time()
    cmd = [sys.executable, "-m", "tests.benchmark_rapidocr_exhaustivo", "--worker"]
    with tempfile.TemporaryFile() as logs, tempfile.TemporaryFile() as data:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=data, stderr=logs) as child:
            try:
                with decoded_video(source / "dense-1080p60.mp4", lambda: None) as video:
                    for index, frame in enumerate(video.frames):
                        if index >= truth["frames"] or (frame.width, frame.height) != (WIDTH, HEIGHT):
                            raise ValueError("Invalid dense fixture dimensions or frame count.")
                        child.stdin.write(HEADER.pack(index, frame.pts, frame.time_base.numerator,
                                                      frame.time_base.denominator))
                        child.stdin.write(display_image(frame).tobytes())
                child.stdin.close()
                if child.wait(timeout=45):
                    raise ValueError("The isolated OCR worker failed.")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                logs.seek(0)
                diagnostics = logs.read().decode("utf-8", errors="replace")
                sys.stderr.write(diagnostics)
            data.seek(0)
            report = json.load(data)
    elapsed, decoder_cpu = perf_counter() - started, process_time() - cpu_started
    rows = report["records"]
    assert len(rows) == truth["frames"]
    expected = truth["appearances"]
    report_path = Path(__file__).resolve().parents[1] / "docs/mediciones/wave-2-rapidocr-denso.json"
    previous = json.loads(report_path.read_bytes())
    reference = next(run for run in previous["rapidocr_runs"] if run["threads"] == 4)
    keys = ("pts", "time_base", "rgb_sha256")
    same_decoder_reference = all(
        tuple(rows[item["index"]][key] for key in keys) == tuple(item[key] for key in keys)
        for item in reference["records"]
    )
    frame_counts = {"true": 0, "missed": 0, "extra": 0}
    appearances_found = set()
    for row in rows:
        wanted = {appearance["text"]: number for number, appearance in enumerate(expected)
                  if appearance["first_frame"] <= row["index"] < appearance["first_frame"] + appearance["frames"]}
        found = set(row["codes"])
        matched = found & set(wanted)
        frame_counts["true"] += len(matched)
        frame_counts["missed"] += len(set(wanted) - found)
        frame_counts["extra"] += len(found - set(wanted))
        appearances_found.update(wanted[code] for code in matched)
    total_inference = sum(row["inference_seconds"] for row in rows)
    report.update({"mode": "exhaustive_360_frames_single_pass", "threads": 4,
                   "platform": platform.platform(), "rapidocr": version("rapidocr"),
                   "onnxruntime": version("onnxruntime"), "same_pts_and_rgb_as_six_frame_control": same_decoder_reference,
                   "wall_seconds_decode_pipe_ocr": elapsed, "decoder_process_cpu_seconds": decoder_cpu,
                   "recognition_fps": len(rows) / total_inference, "end_to_end_fps": len(rows) / elapsed,
                   "objective_c_duplicate_warnings": diagnostics.count("implemented in both"),
                   "decoder_peak_rss_bytes": peak_rss_bytes(), "frame_code_counts": frame_counts,
                   "appearances_recognized": len(appearances_found), "expected_appearances": len(expected)})
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("source", type=Path, help="Local annotated dense 1080p60 fixture.")
        analyze(parser.parse_args().source)
