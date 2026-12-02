# Architecture and portability

CodeHunter separates media acquisition, frame delivery, perception and evidence so that other applications can call the same core as the web client. The Alpha implements the visual text slice of an audiovisual engine.

| Boundary | Alpha implementation | Path to portability |
| --- | --- | --- |
| Acquisition | A local path or binary reader. The web adapter adds authorized HTTPS I/O and yt-dlp resolution. | Keep the reader boundary. Test HTTPS behavior and isolate POSIX subprocess cancellation before enabling page resolution on Windows. |
| Frame delivery | FFmpeg through PyAV supplies presentation order, PTS, time base and orientation. | Verify codec, orientation, PTS and FFmpeg CLI parity on each target. |
| Analysis | `FrameEngine` works on read-only RGB frames. `EngineRegistry` accepts external factories. | Keep Apple Vision's lazy, Darwin-specific binding behind its engine. Evaluate a platform-appropriate engine through the same contract. |
| Coordination and evidence | The scan owns order, sampling, exact reuse and original PNGs. | Replace or adapt POSIX evidence locking and resource metrics for Windows while preserving contention, cleanup and timestamp semantics. |
| Web client | A loopback Python server wraps the same scan and owns job persistence, review, export and clips. | Treat job locking, subprocess termination and the web routes as separate verification gates. |

The package declares PyObjC only on Darwin. The development matrix exercises native file locking and RSS metrics on Linux and Windows. Hosted Ubuntu and Windows Server also run the installed Workspace with real CPU PaddleOCR and Chrome. Apple Silicon provides Apple Vision validation. The portability report specifies the tested routes and the remaining Windows page-resolution, GPU and installer checks. [Workspace portability](workspace-portable.md)

The Python engine API is the extension point for Alpha. Future audio or combined audio/video work needs an explicit timestamped sample contract and reproducible synchronization evidence. Follow the [public roadmap](../ROADMAP.md) for design status.
