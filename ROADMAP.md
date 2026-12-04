# Public roadmap

The current pre-release is **v0.4.0 Alpha 2**. Milestones are planning groups. Their order and readiness depend on evidence and maintainer review.

The [development program](docs/development-program.md) defines the sequence, dependencies, and acceptance criteria for stabilization, performance, the workspace, remote sources, multimodal and live analysis, integrations, and distribution.

| Milestone | Goal | Evidence to close it |
| --- | --- | --- |
| Alpha onboarding | Make the first contribution and independent engine integration easy to reproduce. | Clear output schema, an adapter smoke-test recipe and instructions for reproducing the published evidence. |
| v0.5 · Performance Engine | Measure local hardware and OCR capabilities, compare full-frame engines on annotated corpora and expose reproducible benchmarks in Workspace. | Sustain higher throughput with equivalent accuracy, frame coverage and original evidence. See the [performance plan](docs/performance-v05.md). |
| Wave 4 · Remote Sources | HTTPS media playlists and byte ranges verified with local controls and Apple Developer samples. The live CLI handles complete segments on an explicitly configured CDN origin. | Reproduce the original URL incident and verify additional HLS variants against authorized media. |
| Wave 5 · Multimodal Intelligence | Local subtitle and optional voice observations in Workspace. Experimental object detection and whole-frame reference matching by CLI. | Evaluate speech against annotated recordings and visual references against a larger dataset. |
| Wave 6 · Live Intelligence | Persistent fMP4 monitoring, native track timestamps and local event delivery. Independent fMP4 audio and video and WebVTT cursors have a public recorded control. | Qualify separate renditions against an external live source. Verify absolute clock calibration and an official chat adapter on an authorized channel. |
| Wave 7 · Integration Layer | Local SDK and MCP access to jobs, events and evidence. Opt-in bounded MCP submissions. | Verify additional clients and channel-specific permissions for further integrations. |
| Wave 8 · Portability and Distribution | Installed wheel smoke tests and Workspace with real CPU PaddleOCR in Chrome on Ubuntu and Windows Server. | Verify additional sources, native target hardware and installer usability. Continue security and distribution checks. |

[Open milestones](https://github.com/JusticeGG-dev/CodeHunter/milestones) · [First contributions](https://github.com/JusticeGG-dev/CodeHunter/labels/good%20first%20issue) · [Help wanted](https://github.com/JusticeGG-dev/CodeHunter/labels/help%20wanted)

Use [Discussions](https://github.com/JusticeGG-dev/CodeHunter/discussions) for design questions and [Issues](https://github.com/JusticeGG-dev/CodeHunter/issues) for work with reproducible acceptance criteria. A roadmap item records intent. A maintainer decision starts implementation work.
