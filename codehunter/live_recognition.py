"""Optional bounded recognition on original frames and audio from one uncommitted HLS batch."""
import re
import time
from fractions import Fraction

import av

from .decoding import display_image
from .engines import Hit
from .speech import MAX_CLOCK_DRIFT, MAX_WINDOW_MS, RATE, project_hypotheses, recognize_pcm


MAX_BATCH_ROWS = 4_096
MAX_BATCH_TEXT = 256 * 1024
MAX_VIDEO_PIXELS = 4096 * 2160


class LiveRecognition:
    def __init__(self, *, ocr=None, ocr_name=None, speech=None, language="auto", window_ms=5000, checkpoint):
        if not re.fullmatch(r"(?:[a-z]{2,3}|auto)", language):
            raise ValueError("Selecciona el código del idioma o auto.")
        if type(window_ms) is not int or not 1_000 <= window_ms <= MAX_WINDOW_MS:
            raise ValueError("Selecciona una ventana de voz de 1.000 a 30.000 ms.")
        self.ocr = ocr
        self.ocr_name = ocr_name
        self.speech = speech
        self.language = language
        self.window_samples = window_ms * RATE // 1000
        self.checkpoint = checkpoint
        self.resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE) if speech else None
        self.audio = bytearray()
        self.audio_start = None
        self.audio_next = None
        self.native_audio_next = None
        self.audio_samples = self.audio_windows = self.audio_gaps = 0
        self.video_frames = self.text_bytes = 0
        self.speech_seconds = self.ocr_seconds = 0.0
        self.text_rows = []
        self.speech_rows = []

    def store(self, rows, row, *texts):
        self.text_bytes += sum(len(text.encode("utf-8")) for text in texts)
        if self.text_bytes > MAX_BATCH_TEXT or len(self.text_rows) + len(self.speech_rows) >= MAX_BATCH_ROWS:
            raise ValueError("El lote supera el presupuesto de reconocimiento. Reduce los segmentos por lote.")
        rows.append(row)

    def observe(self, role, frame):
        if role == "video" and self.ocr is not None:
            self.read_video(frame)
        if role == "audio" and self.resampler is not None:
            self.read_audio(frame)

    def read_video(self, frame):
        if frame.width * frame.height > MAX_VIDEO_PIXELS:
            raise ValueError("El fotograma supera el límite de píxeles para OCR en directo.")
        started = time.monotonic()
        image = display_image(frame)
        self.checkpoint()
        for value, hit in self.ocr.analyze(image).items():
            self.checkpoint()
            confidence, line = (hit.confidence, hit.line) if isinstance(hit, Hit) else hit
            self.store(self.text_rows, {"text": value, "line": line, "confidence": confidence,
                                       "pts": frame.pts, "time_base": str(frame.time_base)}, value, line)
        self.video_frames += 1
        self.ocr_seconds += time.monotonic() - started

    def read_audio(self, frame):
        start = frame.pts * frame.time_base
        if self.native_audio_next is not None and abs(start - self.native_audio_next) > MAX_CLOCK_DRIFT:
            self.flush_audio()
            self.resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            self.audio_next = None
            self.audio_gaps += 1
        self.native_audio_next = start + Fraction(frame.samples, frame.sample_rate)
        for converted in self.resampler.resample(frame):
            self.push_audio(converted)

    def push_audio(self, frame):
        self.checkpoint()
        if frame.pts is None or not frame.time_base:
            raise ValueError("La voz en directo requiere PTS al remuestrear el audio.")
        start = frame.pts * frame.time_base
        if self.audio_next is not None and abs(start - self.audio_next) > MAX_CLOCK_DRIFT:
            self.recognize_audio()
            self.audio_gaps += 1
        self.audio_next = start + Fraction(frame.samples, RATE)
        data = memoryview(frame.planes[0])[:frame.samples * 2]
        offset = 0
        while offset < frame.samples:
            if not self.audio:
                self.audio_start = start + Fraction(offset, RATE)
            take = min(frame.samples - offset, self.window_samples - len(self.audio) // 2)
            self.audio.extend(data[2 * offset:2 * (offset + take)])
            self.audio_samples += take
            offset += take
            if len(self.audio) == self.window_samples * 2:
                self.recognize_audio()

    def recognize_audio(self):
        if not self.audio:
            return
        started = time.monotonic()
        self.checkpoint()
        hypotheses = recognize_pcm(self.audio, self.speech, language=self.language, checkpoint=self.checkpoint)
        self.audio_windows += 1
        for row in project_hypotheses(hypotheses, self.audio_start, len(self.audio) // 2, self.checkpoint):
            self.store(self.speech_rows, {"window": self.audio_windows,
                                         "window_pts_seconds": str(self.audio_start), **row}, row["text"])
        self.audio.clear()
        self.speech_seconds += time.monotonic() - started

    def flush_audio(self):
        if self.native_audio_next is not None:
            for frame in self.resampler.resample(None):
                self.push_audio(frame)
        self.recognize_audio()

    def finish(self):
        result = {}
        if self.ocr is not None:
            result["ocr"] = {"engine": self.ocr_name, "frames": self.video_frames, "observations": self.text_rows,
                             "wall_seconds": self.ocr_seconds}
        if self.speech is not None:
            self.flush_audio()
            result["speech"] = {"engine": self.speech.name, "samples": self.audio_samples, "sample_rate": RATE,
                                "windows": self.audio_windows, "clock_gaps": self.audio_gaps,
                                "wall_seconds": self.speech_seconds, "observations": self.speech_rows}
        return result
