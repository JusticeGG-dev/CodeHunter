"""Profile Apple Vision through PyObjC, a native library and a bounded process pipe."""
import argparse
from collections import Counter
from contextlib import ExitStack
import ctypes
import json
from pathlib import Path
import resource
import struct
import subprocess
from time import perf_counter

from codehunter.core import scan
from codehunter.engines import EngineRegistry, TextEngine, VisionOCR
from tests.benchmark_v05 import corpus, hits, scores, write_json
from tests.benchmark_v05_adaptive import check_originals, expected_pairs
from tests.benchmark_v05_dynamic import PATTERN

HEADER = struct.Struct("<ii")
NATIVE = Path(__file__).with_name("native")


def load_library(path):
    dll = ctypes.CDLL(path)
    dll.ch_vision_create.argtypes = []
    dll.ch_vision_create.restype = ctypes.c_void_p
    dll.ch_vision_destroy.argtypes = [ctypes.c_void_p]
    dll.ch_vision_destroy.restype = None
    dll.ch_vision_respond.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32, ctypes.c_int32]
    dll.ch_vision_respond.restype = ctypes.c_void_p
    dll.ch_vision_free.argtypes = [ctypes.c_void_p]
    dll.ch_vision_free.restype = None
    return dll


def stop_child(child):
    child.stdin.close()
    try:
        if child.wait(timeout=10):
            raise RuntimeError(f"Native Vision worker exited with {child.returncode}.")
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        raise
    finally:
        child.stdout.close()


class NativeOCR(VisionOCR):
    def __init__(self, mode, native, cleanup, accepts):
        super().__init__("accurate", accepts)
        import Quartz

        self.bounds = Quartz.CGRectMake
        self.timing = Counter()
        if mode == "library":
            handle = native.ch_vision_create()
            cleanup.callback(native.ch_vision_destroy, handle)

            def read(pixels, width, height):
                result = native.ch_vision_respond(handle, pixels, width, height)
                if not result:
                    raise RuntimeError("The native Vision library did not return a result.")
                try:
                    return ctypes.string_at(result)
                finally:
                    native.ch_vision_free(result)
        else:
            child = subprocess.Popen([native], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            cleanup.callback(stop_child, child)

            def read(pixels, width, height):
                child.stdin.write(HEADER.pack(width, height))
                child.stdin.write(pixels)
                child.stdin.flush()
                response = child.stdout.readline()
                if not response:
                    raise RuntimeError("The native Vision worker disconnected.")
                return response

        self.read = read

    def observations(self, image, request):
        began = perf_counter()
        pixels = image.tobytes()
        self.timing["pack_seconds"] += perf_counter() - began
        began = perf_counter()
        response = self.read(pixels, *image.size)
        self.timing["round_trip_seconds"] += perf_counter() - began
        began = perf_counter()
        reply = json.loads(response)
        self.timing.update(reply["stageSeconds"])
        result = [(row["line"], row["confidence"], self.bounds(*row["bounds"]))
                  for row in reply["observations"]]
        self.timing["parse_seconds"] += perf_counter() - began
        self.timing["requests"] += 1
        return result


class ProfiledPyObjC(VisionOCR):
    def __init__(self, packing, accepts):
        super().__init__("accurate", accepts)
        import Quartz

        self.packing = packing
        self.rgb_alpha = Quartz.kCGImageAlphaNone
        self.timing = Counter()

    def observations(self, image, request):
        with self.autorelease_pool():
            began = perf_counter()
            width, height = image.size
            if self.packing == "rgba":
                pixels, channels, alpha = image.convert("RGBA").tobytes(), 4, self.alpha
            else:
                pixels, channels, alpha = image.tobytes(), 3, self.rgb_alpha
            self.timing["pack_seconds"] += perf_counter() - began
            began = perf_counter()
            provider = self.provider(pixels)
            cgimage = self.create_image(width, height, 8, channels * 8, width * channels, self.color_space,
                                        alpha, provider, None, False, self.intent)
            handler = self.handler_class.alloc().initWithCGImage_options_(cgimage, None)
            self.timing["graph_seconds"] += perf_counter() - began
            began = perf_counter()
            ok, error = handler.performRequests_error_([request], None)
            self.timing["perform_seconds"] += perf_counter() - began
            if not ok:
                raise RuntimeError(f"Vision: {error}")
            began = perf_counter()
            found = []
            for item in request.results() or ():
                choices = item.topCandidates_(1)
                if choices:
                    best = choices[0]
                    line = " ".join(str(best.string()).split())
                    if line:
                        found.append((line, float(best.confidence()), item.boundingBox()))
            self.timing["collect_seconds"] += perf_counter() - began
            self.timing["requests"] += 1
            return found


def compile_native(target):
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["swiftc", "-O", "-emit-library", str(NATIVE / "vision_bridge.swift"),
                    "-o", str(target / "libvision.dylib")], check=True)
    subprocess.run(["swiftc", "-O", str(NATIVE / "vision_bridge.swift"), str(NATIVE / "vision_pipe.swift"),
                    "-o", str(target / "vision-pipe")], check=True)


def measure(directory, output, mode, native_path, workers):
    source, truth = corpus(directory)
    registry = EngineRegistry()
    components = []
    native = load_library(native_path / "libvision.dylib") if mode == "library" else native_path / "vision-pipe"

    with ExitStack() as cleanup:
        def build(config, candidates):
            def accepts(line):
                return next(candidates(line), None) is not None
            if mode in ("rgba", "rgb24"):
                engine = ProfiledPyObjC(mode, accepts)
            else:
                engine = NativeOCR(mode, native, cleanup, accepts)
            components.append(engine)
            return TextEngine(config, candidates, engine)

        registry.register("bridge", build)
        result = scan(source, output, {"mode": "all", "kind": "pattern", "pattern": PATTERN,
                                       "engines": "bridge", "workers": workers}, registry=registry)
    totals = Counter()
    for engine in components:
        totals.update(engine.timing)
    assert result["analyzed"] == result["decoded"] == result["ocr_frames"] == truth["frames"]
    pts, png = check_originals(source, output, truth, result["detections"])
    points = hits(result)
    write_json(output / "report.json", {
        "input_sha256": truth["input_sha256"], "mode": mode, "workers": workers, "metrics": result["metrics"],
        "stage_worker_seconds": dict(totals), "child_peak_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        "accuracy": scores(points, expected_pairs(truth)), "detections": result["detections"],
        "observed": sorted(points), "pts_sha256": pts, "png_sha256": png,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--mode", choices=("rgba", "rgb24", "library", "pipe"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.build:
        compile_native(args.native)
    elif args.corpus is not None and args.mode is not None and args.output is not None:
        measure(args.corpus, args.output, args.mode, args.native, args.workers)
    else:
        parser.error("Provide --build or --corpus, --mode and --output.")
