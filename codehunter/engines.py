"""Frame engine contract, composition, and built-in OCR adapters."""
from collections import OrderedDict
import re
import sys
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.util import find_spec
from threading import Lock
from typing import Protocol

from PIL import Image

_VISION_SETUP = Lock()
_ASCII_CODE_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*(?![\w-])")


@dataclass(frozen=True)
class SourceHit:
    engine: str
    confidence: float
    line: str


@dataclass(frozen=True)
class Hit:
    confidence: float
    line: str
    priority: int = 0
    sources: tuple[SourceHit, ...] = ()


class FrameEngine(Protocol):
    """Analyze a read-only RGB frame and return matches keyed by detected text.

    Scores are in [0, 1]. A registered factory creates an independent instance
    for each worker. Engines must opt in to reuse on pixel-identical input.
    """

    def analyze(self, image: Image.Image) -> Mapping[str, Hit | tuple[float, str]]:
        ...


class EngineRegistry:
    """Registry of factories called with validated settings and a text matcher."""

    def __init__(self):
        self._factories = {}

    def register(self, name, factory, *, reusable=False, max_workers=4):
        if (not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or
                name == "hybrid" or name in self._factories):
            raise ValueError("Nombre de motor no válido o ya registrado.")
        if not callable(factory) or type(max_workers) is not int or not 1 <= max_workers <= 4:
            raise ValueError("La fábrica o el límite de trabajadores del motor no es válido.")
        self._factories[name] = (factory, reusable, max_workers)

    def limits(self, name):
        _, reusable, max_workers = self._factories[name]
        return {"exact_reuse_supported": reusable, "max_workers": max_workers}

    def validate(self, names, workers, reuse):
        for name in names:
            if name not in self._factories:
                raise ValueError(f"Motor desconocido: {name}.")
            _, reusable, max_workers = self._factories[name]
            if workers > max_workers:
                raise ValueError(f"{name} admite hasta {max_workers} trabajador(es) de OCR.")
            if reuse and not reusable:
                raise ValueError(f"{name} no admite reutilización de fotogramas idénticos.")

    def build(self, names, config, candidates):
        engines = [(name, self._factories[name][0](config, candidates)) for name in names]
        return engines[0][1] if len(engines) == 1 else CombinedEngine(engines)


class CombinedEngine:
    def __init__(self, engines):
        self.engines = engines

    def analyze(self, image):
        matches = {}
        for priority, (name, engine) in enumerate(self.engines):
            for value, raw_hit in engine.analyze(image).items():
                hit = raw_hit if isinstance(raw_hit, Hit) else Hit(*raw_hit)
                source = SourceHit(name, hit.confidence, hit.line)
                if value in matches:
                    previous = matches[value]
                    matches[value] = Hit(previous.confidence, previous.line, previous.priority,
                                         previous.sources + (source,))
                else:
                    matches[value] = Hit(hit.confidence, hit.line, priority, (source,))
        return matches


class TextEngine:
    def __init__(self, config, candidates, ocr):
        self.ocr = ocr
        self.candidates = candidates
        self.minimum_confidence = config["confidence"]

    def analyze(self, image):
        best = {}
        for line, confidence in self.ocr.recognize(image):
            if confidence < self.minimum_confidence:
                continue
            for value in self.candidates(line):
                if value not in best or confidence > best[value][0]:
                    best[value] = (confidence, line)
        return best


class VisionCodeEngine(TextEngine):
    def __init__(self, config, candidates, ocr_factory=None):
        # Intelligent Search keeps every line. Use the original code matcher
        # to decide whether a mixed-script read needs a Vision crop.
        reread_candidates = ascii_code_candidates if config["kind"] == "intelligent" else candidates

        def accepts(line):
            return next(reread_candidates(line), None) is not None

        ocr = (ocr_factory(config["level"]) if ocr_factory else
               VisionOCR(config["level"], accepts if config["kind"] != "text" else None,
                         detail=config.get("detail", False)))
        super().__init__(config, candidates, ocr)


class VisionOCR:
    def __init__(self, level, accepts=None, *, detail=False):
        # Resolve PyObjC's lazy wrappers before other workers can access them.
        with _VISION_SETUP:
            import objc
            import Quartz
            import Vision

            self.autorelease_pool = objc.autorelease_pool
            self.provider = Quartz.CGDataProviderCreateWithCFData
            self.create_image = Quartz.CGImageCreate
            self.alpha = Quartz.kCGImageAlphaNoneSkipLast
            self.intent = Quartz.kCGRenderingIntentDefault
            self.handler_class = Vision.VNImageRequestHandler
            self._pool_create = Quartz.CVPixelBufferPoolCreate
            self._pool_buffer = Quartz.CVPixelBufferPoolCreatePixelBuffer
            self._lock_buffer = Quartz.CVPixelBufferLockBaseAddress
            self._unlock_buffer = Quartz.CVPixelBufferUnlockBaseAddress
            self._bytes_per_row = Quartz.CVPixelBufferGetBytesPerRow
            self._base_address = Quartz.CVPixelBufferGetBaseAddress
            self._bgra_format = Quartz.kCVPixelFormatType_32BGRA
            self._bgra_key = Quartz.kCVPixelBufferPixelFormatTypeKey
            self._width_key = Quartz.kCVPixelBufferWidthKey
            self._height_key = Quartz.kCVPixelBufferHeightKey
            self._iosurface_key = Quartz.kCVPixelBufferIOSurfacePropertiesKey
            self._pixel_pools = OrderedDict()
            with self.autorelease_pool():
                recognition_level = (
                    Vision.VNRequestTextRecognitionLevelAccurate if level == "accurate"
                    else Vision.VNRequestTextRecognitionLevelFast
                )
                self.request = self.make_request(Vision, recognition_level)
                self.detail_request = self.make_request(Vision, recognition_level) if detail else None
                if self.detail_request is not None:
                    self.detail_request.setMinimumTextHeight_(0.008)
                self.color_space = Quartz.CGColorSpaceCreateDeviceRGB()
        self.accepts = accepts

    def _pixel_buffer(self, width, height):
        key = (width, height)
        pool = self._pixel_pools.get(key)
        if pool is None:
            attrs = {
                self._bgra_key: self._bgra_format,
                self._width_key: width,
                self._height_key: height,
                self._iosurface_key: {},
            }
            err, pool = self._pool_create(None, None, attrs, None)
            if err or pool is None:
                raise RuntimeError(f"Apple Vision CVPixelBufferPoolCreate: {err}")
            self._pixel_pools[key] = pool
            if len(self._pixel_pools) > 8:
                self._pixel_pools.popitem(last=False)
        else:
            self._pixel_pools.move_to_end(key)
        err, pixel_buffer = self._pool_buffer(None, pool, None)
        if err or pixel_buffer is None:
            raise RuntimeError(f"Apple Vision CVPixelBufferPoolCreatePixelBuffer: {err}")
        return pixel_buffer

    @staticmethod
    def make_request(vision, level):
        request = vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(level)
        request.setUsesLanguageCorrection_(False)
        return request

    def observations(self, image, request):
        with self.autorelease_pool():
            width, height = image.size
            pixel_buffer = self._pixel_buffer(width, height)
            raw = image.convert("RGBA").tobytes("raw", "BGRA")
            self._lock_buffer(pixel_buffer, 0)
            try:
                stride = self._bytes_per_row(pixel_buffer)
                buf = self._base_address(pixel_buffer).as_buffer(height * stride)
                row_bytes = width * 4
                if stride == row_bytes:
                    buf[:] = raw
                else:
                    for y in range(height):
                        buf[y * stride : y * stride + row_bytes] = raw[y * row_bytes : (y + 1) * row_bytes]
            finally:
                self._unlock_buffer(pixel_buffer, 0)
            handler = self.handler_class.alloc().initWithCVPixelBuffer_options_(pixel_buffer, None)
            ok, error = handler.performRequests_error_([request], None)
            if not ok:
                raise RuntimeError(f"Apple Vision: {error}")
            lines = []
            for observation in request.results() or ():
                candidates = observation.topCandidates_(1)
                if candidates:
                    top = candidates[0]
                    line = " ".join(str(top.string()).split())
                    if line:
                        lines.append((line, float(top.confidence()), observation.boundingBox()))
            return lines

    def recognize_view(self, image, request):
        for line, confidence, bounds in self.observations(image, request):
            yield line, confidence
            if self.accepts is None or line.isascii() or not mixed_code(line) or self.accepts(line):
                continue
            # Read the detected region again to resolve lookalikes without guessing.
            width, height = image.size
            x, y = bounds.origin.x, bounds.origin.y
            w, h = bounds.size.width, bounds.size.height
            margin = max(4, round(h * height / 2))
            box = (max(0, round(x * width) - margin),
                   max(0, round((1 - y - h) * height) - margin),
                   min(width, round((x + w) * width) + margin),
                   min(height, round((1 - y) * height) + margin))
            if box[0] < box[2] and box[1] < box[3]:
                for alternative, score, _ in self.observations(image.crop(box), request):
                    if self.accepts(alternative):
                        yield alternative, score

    def recognize(self, image) -> Iterable[tuple[str, float]]:
        yield from self.recognize_view(image, self.request)
        if self.detail_request is not None:
            for tile in detail_tiles(image):
                yield from self.recognize_view(tile, self.detail_request)


def detail_tiles(image):
    """Cover the frame with overlapping enlarged views for the detail pass."""
    width, height = image.size
    tile_width = max(1, round(width * 0.42))
    tile_height = max(1, round(height * 0.42))
    for y in dict.fromkeys((0, round((height - tile_height) / 2), height - tile_height)):
        for x in dict.fromkeys((0, round((width - tile_width) / 2), width - tile_width)):
            tile = image.crop((x, y, x + tile_width, y + tile_height))
            yield tile.resize((round(tile_width * 1.6), round(tile_height * 1.6)), Image.Resampling.LANCZOS)


class PaddleOCR:
    DETECTION_MODEL = "PP-OCRv5_mobile_det"
    RECOGNITION_MODEL = "en_PP-OCRv5_mobile_rec"

    def __init__(self, *, local_models=None):
        options = {}
        if local_models is not None:
            for role, model in (("detection", self.DETECTION_MODEL), ("recognition", self.RECOGNITION_MODEL)):
                directory = local_models / model
                if (not (directory / "inference.pdiparams").is_file() or
                        not any((directory / f"inference.{ext}").is_file() for ext in ("json", "pdmodel"))):
                    raise ValueError(f"Faltan archivos del modelo local {model}.")
                options[f"text_{role}_model_dir"] = str(directory)
        try:
            from paddleocr import PaddleOCR as Pipeline
        except ImportError as error:
            raise RuntimeError("PaddleOCR requiere las dependencias de requirements-paddle.txt.") from error
        try:
            self.pipeline = Pipeline(
                text_detection_model_name=self.DETECTION_MODEL,
                text_recognition_model_name=self.RECOGNITION_MODEL,
                use_doc_orientation_classify=False, use_doc_unwarping=False,
                use_textline_orientation=False, device="cpu", enable_mkldnn=False, cpu_threads=2, **options,
            )
        except Exception as error:
            raise RuntimeError(f"No se pudo iniciar PaddleOCR: {error}") from error

    def recognize(self, image):
        import numpy as np

        bgr = np.asarray(image)[:, :, ::-1].copy()
        for result in self.pipeline.predict(bgr):
            for text, score in zip(result["rec_texts"], result["rec_scores"], strict=True):
                line = " ".join(text.split())
                if line:
                    yield line, float(score)


def ocr_available(name):
    """Check import availability without initializing an engine or loading models."""
    if name == "vision":
        return sys.platform == "darwin" and all(find_spec(module) is not None for module in ("Vision", "Quartz", "objc"))
    if name == "paddle":
        return all(find_spec(module) is not None for module in ("paddle", "paddleocr"))
    return False


def recommended_ocr():
    return next((name for name in ("vision", "paddle") if ocr_available(name)), None)


def default_registry():
    registry = EngineRegistry()
    registry.register("vision", VisionCodeEngine, reusable=True)
    registry.register("paddle", lambda config, values: TextEngine(config, values, PaddleOCR()),
                      reusable=True, max_workers=1)
    return registry


def ascii_code_candidates(line):
    for match in _ASCII_CODE_TOKEN.finditer(line):
        token = match[0]
        if 4 <= len(token) <= 64 and (
            (any(c.isdigit() for c in token) and any(c.isalpha() for c in token))
            or "-" in token or "_" in token
        ):
            yield token


def mixed_code(line):
    for token in re.findall(r"[\w-]+", line):
        if re.search(r"[A-Za-z]", token) and re.search(r"[0-9]", token) and any(
            unicodedata.name(char, "").startswith(("CYRILLIC ", "GREEK ")) for char in token
        ):
            return True
    return False
