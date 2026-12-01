"""Compare decode, RGB conversion and Vision wall time on a short fixture prefix."""
import json
import platform
import re
from time import perf_counter

from codehunter.decoding import decoded_video, display_image
from codehunter.engines import VisionCodeEngine
from tests.test_codehunter import VIDEO


def main():
    frames = 12
    pattern = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")
    engine = VisionCodeEngine(
        {"kind": "pattern", "level": "accurate", "confidence": 0.0},
        lambda line: (match.group() for match in pattern.finditer(line)),
    )
    decode = convert = vision = 0.0
    with decoded_video(VIDEO, lambda: None) as video:
        for _ in range(frames):
            started = perf_counter()
            frame = next(video.frames)
            decoded = perf_counter()
            image = display_image(frame)
            converted = perf_counter()
            engine.analyze(image)
            decode += decoded - started
            convert += converted - decoded
            vision += perf_counter() - converted
    print(json.dumps({"macos": platform.mac_ver()[0], "arch": platform.machine(),
                      "fixture": VIDEO.name, "frames": frames, "decode_seconds": round(decode, 3),
                      "rgb_seconds": round(convert, 3), "vision_engine_seconds": round(vision, 3)}))


if __name__ == "__main__":
    main()
