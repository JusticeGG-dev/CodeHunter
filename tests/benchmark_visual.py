"""Compare a local YOLOX model against a reproducible 12-frame control."""
import argparse
import hashlib
import io
import json
import platform
import statistics
import tempfile
from pathlib import Path
from time import perf_counter, process_time

import av
from PIL import Image

from codehunter.decoding import decoded_video, display_image
from codehunter.process_metrics import peak_rss_bytes
from codehunter.visual import YOLOXCPU, scan_objects


def make_video(path, astronaut, cat):
    sources = (Image.open(astronaut).convert("RGB"), Image.open(cat).convert("RGB"))
    with av.open(str(path), "w") as target:
        stream = target.add_stream("libx264", rate=6, options={"crf": "12"})
        stream.width, stream.height, stream.pix_fmt = 640, 480, "yuv420p"
        for index in range(12):
            canvas = Image.new("RGB", (640, 480), (110, 110, 110))
            if index < 8:
                photo = sources[index // 4].copy()
                photo.thumbnail((500 - (index % 4) * 28, 430 - (index % 4) * 20))
                canvas.paste(photo, (52 + 15 * (index % 4), 22 + 10 * (index % 4)))
            for packet in stream.encode(av.VideoFrame.from_image(canvas)):
                target.mux(packet)
        for packet in stream.encode():
            target.mux(packet)


def benchmark(model, astronaut, cat):
    import cv2

    started = perf_counter()
    engine = YOLOXCPU(model)
    load_seconds = perf_counter() - started
    labels = ["person"] * 4 + ["cat"] * 4 + [None] * 4
    runs = []
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        video = root / "objects.mp4"
        make_video(video, astronaut, cat)
        reference = []
        with decoded_video(video, lambda: None) as decoded:
            for frame in decoded.frames:
                original = io.BytesIO()
                display_image(frame).save(original, format="PNG")
                reference.append((frame.pts, str(frame.time_base), hashlib.sha256(original.getvalue()).hexdigest()))
        png_match = True
        for repeat in range(3):
            output = root / f"result-{repeat}"
            wall, cpu = perf_counter(), process_time()
            result = scan_objects(video, output, engine, max_frames=12)
            wall, cpu = perf_counter() - wall, process_time() - cpu
            detected = {row["frame"]: row for row in result["observations"]}
            true_positive = false_positive = 0
            for index, row in detected.items():
                evidence = hashlib.sha256((output / "frames" / row["image"]).read_bytes()).hexdigest()
                png_match &= (row["pts"], row["time_base"], evidence) == reference[index]
                correct = labels[index] in {item["label"] for item in row["objects"]}
                true_positive += correct
                false_positive += len(row["objects"]) - correct
            if not png_match or result["frames_analyzed"] != 12 or result["coverage_limited"]:
                raise AssertionError("El control perdió fotogramas, tiempo o evidencia.")
            runs.append({"wall_seconds": wall, "cpu_seconds": cpu, "fps": 12 / wall, "true_positive": true_positive,
                         "false_positive": false_positive, "false_negative": 8 - true_positive,
                         "boxes": [[row["frame"], row["objects"]] for row in result["observations"]]})
    return {"platform": platform.platform(), "opencv": cv2.__version__, "threshold": engine.threshold,
            "model_sha256": hashlib.sha256(model.read_bytes()).hexdigest(), "model_bytes": model.stat().st_size,
            "model_load_seconds": load_seconds, "median_fps": statistics.median(row["fps"] for row in runs),
            "peak_rss_bytes": peak_rss_bytes(), "png_pts_match": png_match, "labels": labels, "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("astronaut", type=Path)
    parser.add_argument("cat", type=Path)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.model, args.astronaut, args.cat), indent=2))


if __name__ == "__main__":
    main()
