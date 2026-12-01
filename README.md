# CodeHunter

**CodeHunter is a modular audiovisual perception engine for Python.** The first public release, **v0.3.0 Alpha**, implements the video-text path. It decodes local files or authorized HTTPS streams, sends original frames to one or more analysis engines, and records detections with timestamps and lossless frame evidence.

Use the Python core in your own process or run the local review app. The included engines are Apple Vision and optional PaddleOCR. Hybrid analysis runs both and keeps the union of their literal matches for review. The Alpha covers video text. Future audiovisual capabilities are tracked in the roadmap.

[Releases](https://github.com/JusticeGG-dev/CodeHunter/releases) · [Roadmap](ROADMAP.md) · [Engine SDK](docs/engine-sdk.md) · [Contributing](CONTRIBUTING.md) · [Español](docs/README.es.md)

## Platform and validation

End-to-end validation was performed on an **Apple M5** with macOS and Python 3.12. Compatibility on Linux and Windows is unverified at the product level. Any Linux CI smoke result applies only to the engine contract, using test doubles. The architecture guide identifies the platform boundaries and the checks needed before expanding support. [Architecture and portability](docs/architecture.md).

| Case | Measured result |
| --- | --- |
| 1080p flashes, Vision precise | 25/25 appearances. Two workers reached 19.34 FPS versus 17.05 in v0.2, with identical evidence and higher peak RAM. |
| Difficult 720p | Standard Vision found 7/12 with zero false positives. Vision detail found 8/12 with zero false positives. The hybrid found 8/12 and added one false positive. |
| Five minutes with motion | Exhaustive Vision found 16/24, with eight misses and four false positives. At 2 FPS, 12 appearances missed the sample grid. |
| Six-minute static fixture | Exact-pixel reuse cut analysis from 221.75 s to 17.37 s with identical detections and PNG hashes. HTTPS streaming produced the same evidence as the local scan. |

[English validation report](docs/validation.md) · [Original Spanish report](docs/validacion-v0.3.md) · [Raw measurements](docs/mediciones/v0.3)

## Quick start on Apple Silicon

With Python 3.12 and FFmpeg available, run from the checkout:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m codehunter.web
```

Open the loopback URL printed in the terminal. The app supports local upload, HTTPS streaming or full download, evidence review and JSON/CSV export. Full downloads and local files can also produce review clips. Install with `.venv/bin/python -m pip install '.[paddle]'` to add PaddleOCR. Its first use needs the official model files or a populated local cache.

To run without the web app:

```python
from codehunter.core import scan

result = scan("video.mp4", "analysis-01", {
    "mode": "all",
    "kind": "text",
    "engines": "vision",
})
print(result["metrics"], result["detections"])
```

Exhaustive mode with reuse disabled calls OCR for each decoded frame. Exact-pixel reuse is opt-in and keeps each frame's position and sample count. Lossless PNGs retain the full decoded frame in display orientation, including detections on exhaustive frames that lack a timestamp. Streaming retains evidence and metadata without saving a full source file. Use HTTPS sources you are authorized to analyze. Live streams, DRM-protected media, adaptive manifests and interactive logins are outside this Alpha.

## Wave 1 development preview

Intelligent Search adds reusable profiles, examples from text or images, grouped appearances and a separate relevance score. This branch is based on the public v0.3.0 Alpha. [Usage and classifier API](docs/intelligent-search.md) · [Reproducible benchmark](docs/validacion-wave-1.md)

## License

[MIT](LICENSE). The included evaluation MP4s are synthetic fixtures generated for CodeHunter. External tools and models are installed separately under their own licenses.
