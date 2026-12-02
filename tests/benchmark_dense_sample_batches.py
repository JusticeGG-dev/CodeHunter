"""Measure optional Paddle inference batching on six annotated dense source frames."""
import argparse
import hashlib
import json
import platform
import re
from itertools import batched
from pathlib import Path
from time import perf_counter, process_time

import numpy as np

from codehunter.decoding import decoded_video, display_image
from codehunter.process_metrics import peak_rss_bytes
from tests.benchmark import PATTERN
from tests.benchmark_paddle_batches import build_pipeline, observations



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2), required=True)
    args = parser.parse_args()
    truth = json.loads((args.root / "truth.json").read_text())["appearances"]
    indices = {row["first_frame"] + row["frames"] // 2 for row in truth}
    records = []
    with decoded_video(args.root / "dense-1080p60.mp4", lambda: None) as video:
        for index, frame in enumerate(video.frames):
            if index in indices:
                rgb = np.asarray(display_image(frame))
                expected = sorted(row["text"] for row in truth if row["first_frame"] <= index < row["first_frame"] + row["frames"])
                records.append({"index": index, "pts": frame.pts, "time_base": str(frame.time_base),
                                "rgb_sha256": hashlib.sha256(rgb.tobytes()).hexdigest(), "expected": expected,
                                "pixels": rgb[:, :, ::-1].copy()})
    assert len(records) == 6
    started = perf_counter()
    pipeline = build_pipeline(args.batch, False)
    setup = perf_counter() - started
    started, cpu = perf_counter(), process_time()
    first_delivery = None
    try:
        for group in batched(records, args.batch):
            inputs = [record.pop("pixels") for record in group]
            original = pipeline.predict(inputs[0] if args.batch == 1 else inputs)
            for record, prediction in zip(group, original, strict=True):
                lines = observations(prediction)
                matches = sorted({match.group() for line, _ in lines for match in re.finditer(PATTERN, line)})
                record.update(observed=matches, lines=lines)
            if first_delivery is None:
                first_delivery = perf_counter() - started
        seconds = perf_counter() - started
        cpu_seconds = process_time() - cpu
    finally:
        pipeline.close()
    print(json.dumps({"platform": platform.platform(), "batch_size": args.batch, "setup_seconds": setup,
                      "inference_seconds": seconds, "process_cpu_seconds": cpu_seconds, "first_delivery_seconds": first_delivery,
                      "fps": len(records) / seconds, "process_peak_rss_bytes": peak_rss_bytes(), "frames": records}, indent=2))


if __name__ == "__main__":
    main()
