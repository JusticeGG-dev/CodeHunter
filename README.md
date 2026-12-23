# CodeHunter

**CodeHunter is a modular audiovisual perception engine for Python.** The first public release, **v0.3.0 Alpha**, implements the video-text path. It decodes local files or authorized HTTPS streams, sends original frames to one or more analysis engines, and records detections with timestamps and lossless frame evidence.

The current `main` branch provides a local Workspace with OCR, resumable job events, reusable search profiles, stored-video speech and subtitles, and a bounded live HLS monitor. Apple Vision and optional PaddleOCR can run independently. Hybrid OCR keeps the union of their literal matches for review.

[Releases](https://github.com/JusticeGG-dev/CodeHunter/releases) · [Roadmap](ROADMAP.md) · [Engine SDK](docs/engine-sdk.md) · [Contributing](CONTRIBUTING.md) · [Español](docs/README.es.md)

This checkout is **v0.4.0 Alpha 3** (Python package version `0.4.0a3`). [Releases](https://github.com/JusticeGG-dev/CodeHunter/releases) lists the published pre-releases. See the [changelog](CHANGELOG.md) and [installation and upgrade guide](docs/workspace-portable.md). Development measurements and reproduction instructions are in the [v0.5 performance plan](docs/performance-v05.md).

## Platform and validation

Apple Silicon exercises Apple Vision, PaddleOCR and the native video pipeline. The hosted Ubuntu 24.04 and Windows Server 2025 matrix opens a real PaddleOCR job in Chrome, checks keyboard marker navigation and compares original PTS and PNG evidence. See the [portable Workspace scope](docs/workspace-portable.md) for the routes covered by this check.

| Case | Measured result |
| --- | --- |
| 1080p flashes, Vision precise | 25/25 appearances. Two workers reached 19.34 FPS versus 17.05 in v0.2, with identical evidence and higher peak RAM. |
| Difficult 720p | Standard Vision found 7/12 with zero false positives. Vision detail found 8/12 with zero false positives. The hybrid found 8/12 and added one false positive. |
| Five minutes with motion | Exhaustive Vision found 16/24, with eight misses and four false positives. At 2 FPS, 12 appearances missed the sample grid. |
| Six-minute static fixture | Exact-pixel reuse cut analysis from 221.75 s to 17.37 s with identical detections and PNG hashes. HTTPS streaming produced the same evidence as the local scan. |

[English validation report](docs/validation.md) · [Original Spanish report](docs/validacion-v0.3.md) · [Raw measurements](docs/mediciones/v0.3)

## Quick start

With Python 3.12 and FFmpeg available, run from the checkout:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m codehunter.web
```

Open the loopback URL printed in the terminal. The app supports local upload, HTTPS streaming or full download, evidence review and JSON/CSV export. Full downloads and local files can also produce review clips. Install with `.venv/bin/python -m pip install '.[paddle]'` to add PaddleOCR. Its first use needs the official model files or a populated local cache.

On Linux, install `.[paddle]` and select **PaddleOCR** in Workspace. On Windows, use `.venv\Scripts\python.exe` for the same commands and select **PaddleOCR**. FFmpeg must be on `PATH` when starting Workspace.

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

Exhaustive mode with reuse disabled calls OCR for each decoded frame. Exact-pixel reuse is opt-in and keeps each frame's position and sample count. Lossless PNGs retain the full decoded frame in display orientation, including detections on exhaustive frames that lack a timestamp. Streaming retains evidence and metadata without saving a full source file. Use HTTPS sources you are authorized to analyze.

## Current development capabilities

- [Intelligent Search](docs/intelligent-search.md) ranks grouped OCR appearances using a description and examples, including text extracted from a reference image. [Multimodal Workspace](docs/multimodal-search.md) adds embedded subtitles and [optional local speech](docs/voz-local.md) for stored files.
- [HLS](docs/hls.md) reads authorized direct media playlists over HTTPS, including byte ranges. The live CLI can read complete segments from an explicitly configured CDN origin. The opt-in monitor resumes independent fMP4 and persists native track observations. The monitor also persists independent cursors for explicitly selected fMP4 video, audio and standalone WebVTT. A public recording verifies that path, and a public live sample checks relative UTC-to-video timing. External live validation of all three renditions, absolute clock calibration and official chat remain open.
- [SDK and MCP](docs/sdk-mcp.md) retrieve saved jobs, original evidence and monitor events. Operators can enable MCP submissions for explicitly listed source aliases.
- [Local object detection and whole-frame reference matching](docs/objetos-locales.md) are experimental CLI modes. The controls and benchmarks describe the tested models and fixtures. [Sustained OCR measurements](docs/validacion-wave-2.md) track precision, coverage and memory alongside throughput.

```sh
python -m codehunter.hls_monitor 'https://example.invalid/authorized-media.m3u8' ./monitor.sqlite3 --authorized --multitrack
python -m codehunter.web --monitor camera=./monitor.sqlite3
```

## License

[MIT](LICENSE). The included evaluation MP4s are synthetic fixtures generated for CodeHunter. External tools and models are installed separately under their own licenses.
