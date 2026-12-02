"""Transcribe a bounded window of local audio with an optional offline engine."""
import argparse
import json
import re
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, isfinite
from pathlib import Path
from time import monotonic
from typing import Protocol

import av

from .audio import decode_audio


RATE = 16_000
MAX_WINDOW_MS = 30_000
MAX_ENGINE_OUTPUT = 512 * 1024
MAX_CLOCK_DRIFT = Fraction(2, 1000)


@dataclass(frozen=True)
class SpeechSegment:
    text: str
    start_ms: int
    end_ms: int


class SpeechEngine(Protocol):
    name: str

    def transcribe(self, audio: Path, *, language: str, checkpoint) -> list[SpeechSegment]: ...


class WhisperCPP:
    name = "whisper.cpp"

    def __init__(self, binary, model, *, threads=2, accelerator=False):
        self.binary = Path(binary).resolve(strict=True)
        self.model = Path(model).resolve(strict=True)
        if not self.binary.is_file() or not self.model.is_file() or not 1 <= threads <= 8:
            raise ValueError("Selecciona un ejecutable, un modelo local y entre 1 y 8 hilos.")
        self.threads = threads
        self.accelerator = accelerator

    def transcribe(self, audio, *, language, checkpoint):
        output = audio.with_name("transcript")
        command = [str(self.binary), "-m", str(self.model), "-f", str(audio), "-l", language,
                   "-t", str(self.threads), "-oj", "-of", str(output)]
        if not self.accelerator:
            command.append("-ng")
        deadline = monotonic() + 120
        checkpoint()
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                while True:
                    checkpoint()
                    if monotonic() >= deadline:
                        raise ValueError("El reconocimiento de voz superó los 120 segundos.")
                    try:
                        if process.wait(timeout=0.1):
                            raise ValueError("whisper.cpp no pudo completar la transcripción local.")
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        checkpoint()
        with output.with_suffix(".json").open("rb") as report:
            raw = report.read(MAX_ENGINE_OUTPUT + 1)
        if len(raw) > MAX_ENGINE_OUTPUT:
            raise ValueError("El resultado del motor supera 512 KiB.")
        return whisper_segments(raw)


class VoskCPU:
    name = "vosk"

    def __init__(self, model):
        self.model = Path(model).resolve(strict=True)
        if not self.model.is_dir():
            raise ValueError("Selecciona la carpeta de un modelo Vosk instalado en el equipo.")

    def transcribe(self, audio, *, language, checkpoint):
        try:
            from vosk import KaldiRecognizer, Model
        except ImportError:
            raise ValueError("Instala el paquete opcional vosk para usar este motor.") from None

        checkpoint()
        try:
            recognizer = KaldiRecognizer(Model(str(self.model)), RATE)
        except Exception as error:
            raise ValueError("No se pudo cargar el modelo Vosk local.") from error
        recognizer.SetWords(True)
        segments = []
        with wave.open(str(audio), "rb") as wav:
            while chunk := wav.readframes(3200):
                checkpoint()
                if recognizer.AcceptWaveform(chunk):
                    segments.extend(vosk_segments(recognizer.Result()))
        checkpoint()
        segments.extend(vosk_segments(recognizer.FinalResult()))
        return segments


def vosk_segments(raw):
    try:
        report = json.loads(raw)
        text = report["text"].strip()
        if not text:
            return []
        words = report["result"]
        start, end = words[0]["start"], words[-1]["end"]
        if not all(type(value) in (float, int) and isfinite(value) for value in (start, end)) or not 0 <= start < end:
            raise ValueError
        return [SpeechSegment(text, round(start * 1000), round(end * 1000))]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
        raise ValueError("Vosk devolvió un resultado con marcas temporales inválidas.") from None


def whisper_segments(raw):
    try:
        items = json.loads(raw)["transcription"]
        if not isinstance(items, list):
            raise TypeError
        segments = []
        for item in items:
            text = item["text"].strip()
            start, end = item["offsets"]["from"], item["offsets"]["to"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end:
                raise ValueError
            if text:
                segments.append(SpeechSegment(text, start, end))
        return segments
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("whisper.cpp devolvió un resultado con marcas temporales inválidas.") from None


def write_audio_window(source, output, start, stop, checkpoint):
    """Write mono PCM and return the time of its first sample and its sample count."""
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    anchor = origin = None
    count = 0
    received_frames = False

    def append(frame, wav):
        nonlocal anchor, count
        if frame.pts is None or not frame.time_base:
            raise ValueError("La pista de audio no conserva suficientes marcas temporales.")
        position = frame.pts * frame.time_base - origin
        begin = 0
        if anchor is None:
            begin = max(0, ceil((start - position) * RATE))
            if begin >= frame.samples or position >= stop:
                return
            anchor = position + Fraction(begin, RATE)
        remaining = ceil((stop - anchor) * RATE) - count
        if remaining <= 0:
            return
        observed_start = position + Fraction(begin, RATE)
        if abs(observed_start - (anchor + Fraction(count, RATE))) > MAX_CLOCK_DRIFT:
            raise ValueError("La ventana de audio contiene una discontinuidad temporal.")
        end = min(frame.samples, begin + remaining)
        wav.writeframesraw(bytes(frame.planes[0])[begin * 2:end * 2])
        count += end - begin

    with wave.open(str(output), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for block in decode_audio(source, checkpoint=checkpoint):
            origin = block.timeline_origin
            begins, ends = block.presentation_interval()
            if origin is None or begins is None or ends is None:
                raise ValueError("La pista de audio no conserva suficientes marcas temporales.")
            if ends - origin < start - Fraction(1, 10):
                continue
            if begins - origin >= stop:
                break
            received_frames = True
            for frame in resampler.resample(block.frame):
                checkpoint()
                append(frame, wav)
        if received_frames:
            for frame in resampler.resample(None):
                checkpoint()
                append(frame, wav)
    if not count:
        raise ValueError("La ventana solicitada no contiene audio con marcas temporales.")
    return anchor, count


def transcribe_window(source, engine: SpeechEngine, *, start_ms=0, duration_ms=MAX_WINDOW_MS,
                      language="auto", checkpoint=lambda: None):
    if type(start_ms) is not int or start_ms < 0 or type(duration_ms) is not int or not 0 < duration_ms <= MAX_WINDOW_MS:
        raise ValueError("Selecciona una ventana de audio de hasta 30 segundos.")
    if not re.fullmatch(r"(?:[a-z]{2,3}|auto)", language):
        raise ValueError("Selecciona el código del idioma o auto.")
    start = Fraction(start_ms, 1000)
    stop = start + Fraction(duration_ms, 1000)
    with tempfile.TemporaryDirectory(prefix="codehunter-speech-") as temporary:
        audio = Path(temporary) / "window.wav"
        anchor, count = write_audio_window(source, audio, start, stop, checkpoint)
        hypotheses = engine.transcribe(audio, language=language, checkpoint=checkpoint)
    available_ms = Fraction(count * 1000, RATE)
    segments = []
    for hypothesis in hypotheses:
        checkpoint()
        if not 0 <= hypothesis.start_ms < hypothesis.end_ms:
            raise ValueError("El motor de voz devolvió un intervalo inválido.")
        outside = hypothesis.start_ms >= available_ms
        end = min(hypothesis.end_ms, available_ms)
        segments.append({"text": hypothesis.text, "engine_start_ms": hypothesis.start_ms,
                         "engine_end_ms": hypothesis.end_ms,
                         "start_ms": None if outside else round(anchor * 1000 + hypothesis.start_ms),
                         "end_ms": None if outside else round(anchor * 1000 + end),
                         "timing": "outside_audio" if outside else "clamped" if end != hypothesis.end_ms else "estimated"})
    return {"engine": engine.name, "first_sample_seconds": str(anchor), "samples": count,
            "sample_rate": RATE, "segments": segments}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--engine", choices=("whisper.cpp", "vosk"), default="whisper.cpp")
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--language", default="auto")
    parser.add_argument("--start-ms", type=int, default=0)
    parser.add_argument("--duration-ms", type=int, default=MAX_WINDOW_MS)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--accelerator", action="store_true")
    args = parser.parse_args()
    try:
        if args.engine == "whisper.cpp" and args.binary is None:
            parser.error("--binary es obligatorio para whisper.cpp.")
        if args.engine == "vosk" and (args.binary is not None or args.accelerator):
            parser.error("--binary y --accelerator solo se aplican a whisper.cpp.")
        engine = (WhisperCPP(args.binary, args.model, threads=args.threads, accelerator=args.accelerator)
                  if args.engine == "whisper.cpp" else VoskCPU(args.model))
        result = transcribe_window(args.video, engine, start_ms=args.start_ms, duration_ms=args.duration_ms,
                                   language=args.language)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, av.FFmpegError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
