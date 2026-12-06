"""Detect objects or search for similar whole frames in local video."""
import argparse
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from .decoding import decoded_video, display_image
from .resource_monitor import AnalysisPaused
from .results import write_json


COCO = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light",
    "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard",
    "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
    "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard",
    "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase",
    "scissors", "teddy bear", "hair drier", "toothbrush",
)
MODEL_SIZE = 640
MAX_FRAMES = 300
MAX_EVIDENCE_BYTES = 512 * 1024**2


@dataclass(frozen=True)
class ObjectDetection:
    label: str
    score: float
    box: tuple[float, float, float, float]


class VisualEngine(Protocol):
    name: str

    def detect(self, image: Image.Image) -> list[ObjectDetection]: ...


class ImageReference:
    """Rank similarly composed whole frames using a bounded offline fingerprint."""

    name = "image-reference"

    def __init__(self, path, *, threshold=0.90):
        if not 0 < threshold <= 1:
            raise ValueError("El umbral de similitud debe estar entre 0 y 1.")
        with Image.open(path) as image:
            if image.width * image.height > 16_000_000:
                raise ValueError("La imagen de referencia supera los 16 megapíxeles.")
            self.reference = self.fingerprint(ImageOps.exif_transpose(image))
        self.threshold = threshold

    @staticmethod
    def fingerprint(image):
        colors = image.convert("RGB").resize((24, 24), Image.Resampling.LANCZOS)
        edges = colors.convert("L").filter(ImageFilter.FIND_EDGES).crop((1, 1, 23, 23))
        return colors, edges

    def detect(self, image):
        distances = []
        for candidate, reference in zip(self.fingerprint(image), self.reference, strict=True):
            channels = ImageStat.Stat(ImageChops.difference(candidate, reference)).mean
            distances.append(sum(channels) / (len(channels) * 255))
        color, edges = distances
        score = 1 - (0.65 * color + 0.35 * edges)
        return [ObjectDetection("image reference", score, (0.0, 0.0, 1.0, 1.0))] if score >= self.threshold else []


class YOLOXCPU:
    name = "opencv-yolox-cpu"

    def __init__(self, path, *, threshold=0.35):
        if not 0 < threshold <= 1:
            raise ValueError("El umbral de detección debe estar entre 0 y 1.")
        try:
            import cv2
            import numpy as np
        except ImportError:
            raise ValueError("Instala OpenCV y NumPy para usar este motor local.") from None
        self.cv, self.np = cv2, np
        self.threshold = threshold
        try:
            self.net = cv2.dnn.readNetFromONNX(str(Path(path).resolve(strict=True)))
        except cv2.error as error:
            raise ValueError("OpenCV no pudo cargar el modelo ONNX local.") from error
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        grid, strides = [], []
        for stride in (8, 16, 32):
            index = np.arange(MODEL_SIZE // stride)
            x, y = np.meshgrid(index, index)
            grid.append(np.column_stack((x.ravel(), y.ravel())))
            strides.append(np.full(x.size, stride))
        self.grid = np.concatenate(grid)
        self.strides = np.concatenate(strides)[:, None]

    def detect(self, image):
        cv, np = self.cv, self.np
        width, height = image.size
        scale = MODEL_SIZE / max(width, height)
        columns, rows = max(1, round(width * scale)), max(1, round(height * scale))
        rgb = np.asarray(image.convert("RGB"))
        padded = np.full((MODEL_SIZE, MODEL_SIZE, 3), 114, dtype=np.uint8)
        padded[:rows, :columns] = cv.resize(rgb[:, :, ::-1], (columns, rows))
        self.net.setInput(cv.dnn.blobFromImage(padded))
        try:
            output = self.net.forward()
        except cv.error as error:
            raise ValueError("El modelo local no pudo analizar el fotograma.") from error
        if output.shape != (1, len(self.grid), 5 + len(COCO)):
            raise ValueError("El modelo local no tiene la salida esperada de YOLOX 640 para COCO.")
        values = output[0]
        labels = values[:, 5:].argmax(axis=1)
        scores = values[:, 4] * values[np.arange(len(values)), labels + 5]
        keep = np.isfinite(values[:, :4]).all(axis=1) & (scores >= self.threshold) & (scores <= 1)
        values, labels, scores = values[keep], labels[keep], scores[keep]
        strides = self.strides[keep]
        center = (values[:, :2] + self.grid[keep]) * strides
        size = np.exp(np.clip(values[:, 2:4], -20, 20)) * strides
        if not len(values):
            return []
        edges = np.clip(np.concatenate((center - size / 2, center + size / 2), axis=1),
                        0, (columns, rows, columns, rows))
        boxes = np.column_stack((edges[:, :2], edges[:, 2:] - edges[:, :2]))
        visible = (boxes[:, 2:] > 0).all(axis=1)
        boxes, labels, scores = boxes[visible], labels[visible], scores[visible]
        if not len(boxes):
            return []
        indices = cv.dnn.NMSBoxesBatched(boxes.tolist(), scores.tolist(), labels.tolist(), self.threshold, 0.5)
        normalized = boxes / (columns, rows, columns, rows)
        return [ObjectDetection(COCO[labels[index]], float(scores[index]), tuple(map(float, normalized[index])))
                for index in indices]


def scan_objects(source, output, engine: VisualEngine, *, max_frames=MAX_FRAMES, checkpoint=lambda: None):
    """Store detected frames with original PTS and a separate object manifest."""
    if type(max_frames) is not int or not 1 <= max_frames <= MAX_FRAMES:
        raise ValueError(f"Selecciona entre 1 y {MAX_FRAMES} fotogramas.")
    output = Path(output)
    if output.exists():
        raise ValueError("Selecciona un directorio de resultados nuevo.")
    analyzed, limited, evidence_bytes = 0, False, 0
    observations = []
    with tempfile.TemporaryDirectory(prefix="codehunter-objects-", dir=output.parent) as temporary:
        staged = Path(temporary) / "result"
        (staged / "frames").mkdir(parents=True)
        pause = None
        try:
            with decoded_video(source, checkpoint) as video:
                for frame in video.frames:
                    if analyzed == max_frames:
                        limited = True
                        break
                    image = display_image(frame)
                    detections = engine.detect(image)
                    checkpoint()
                    if detections:
                        file = f"{analyzed}.png"
                        evidence = staged / "frames" / file
                        image.save(evidence)
                        evidence_bytes += evidence.stat().st_size
                        if evidence_bytes > MAX_EVIDENCE_BYTES:
                            raise ValueError("La prueba de objetos supera el límite de evidencias.")
                        timestamp = (frame.pts * frame.time_base - video.origin
                                     if frame.pts is not None and frame.time_base and video.origin is not None else None)
                        observations.append({"frame": analyzed, "image": file, "pts": frame.pts,
                                             "time_base": str(frame.time_base) if frame.time_base else None,
                                             "timestamp_ms": round(timestamp * 1000) if timestamp is not None else None,
                                             "objects": [{"label": item.label, "score": item.score, "box": item.box}
                                                         for item in detections]})
                    analyzed += 1
            checkpoint()
        except AnalysisPaused as error:
            pause = error
        if not analyzed and pause is None:
            raise ValueError("El origen no devolvió fotogramas de vídeo.")
        report = {"engine": engine.name, "frames_analyzed": analyzed, "coverage_limited": limited,
                  "evidence_bytes": evidence_bytes, "observations": observations}
        write_json(staged / "objects.json", report)
        staged.rename(output)
        if pause is not None:
            raise pause
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--model", type=Path)
    source.add_argument("--reference", type=Path)
    parser.add_argument("--frames", type=int, default=MAX_FRAMES)
    parser.add_argument("--threshold", type=float)
    args = parser.parse_args()
    try:
        options = {"threshold": args.threshold} if args.threshold is not None else {}
        engine = ImageReference(args.reference, **options) if args.reference else YOLOXCPU(args.model, **options)
        report = scan_objects(args.video, args.output, engine, max_frames=args.frames)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({key: report[key] for key in ("engine", "frames_analyzed", "coverage_limited")}))


if __name__ == "__main__":
    main()
