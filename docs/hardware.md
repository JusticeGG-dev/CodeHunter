# Hardware inventory

Run `python -m codehunter.hardware` to capture a JSON report alongside benchmark results. Python callers can use `codehunter.hardware.inventory()`.

The report includes the system, architecture, logical CPU count, physical memory in bytes and process CPU count when the Python runtime or host affinity exposes it. Physical memory is the host total visible to the operating system. Process CPU count describes the visible CPUs and omits the CPU time quota. Unavailable fields use JSON `null`.

`compiled_decoder_devices` lists the device types built into the FFmpeg libraries loaded by PyAV. An external FFmpeg executable can report different types. `coreml_compute_devices` lists the Core ML compute devices exposed on macOS, when the platform exposes that API. A benchmark must initialize the relevant adapter and process the intended codec and engine workload to establish acceleration and evidence parity.

The inventory runs locally and leaves engine selection and scan settings to the caller. The Linux and Windows checks cover the inventory command. Full analysis, engine quality and other platform behavior have their own acceptance tests.

## Runtime checks and admission profiles

The inventory includes a CPU name and display adapters when the operating system can report them. Linux uses the PCI identities available under DRM sysfs. Windows and macOS report adapter names. Adapter presence is distinct from acceleration in a specific process.

The CLI reports whether the Python dependencies for Vision and PaddleOCR are visible, their worker limits, and exact-reuse support. These installation checks leave the engine unloaded. Run a small local recognition test explicitly:

```sh
python -m codehunter.hardware --probe vision
python -m codehunter.hardware --probe paddle --paddle-model-root /path/to/official_models
```

Each engine runs in a separate process with a timeout. PaddleOCR requires its two existing model folders and uses the CPU configuration. The probe does not download the models. Vision reports the devices advertised for the request where the API is available. The framework chooses the execution device for this probe. A verified result means the engine recognized the fixture. Throughput, device attribution and accuracy on real media require separate measurements.

Workspace has independent admission limits for concurrent jobs, total OCR workers, and combined reserved exact-cache bytes. OCR workers describe CodeHunter's workers. Native inference and FFmpeg can use their own threads. The cache limit covers the RGB key reservation. Process-wide RAM and accelerator memory are measured separately.

```sh
python -m codehunter.web --parallel-jobs 2 --resource-profile auto
python -m codehunter.web --parallel-jobs 2 --ocr-worker-budget 2 --ocr-cache-budget-mib 64
```

The `default` profile maintains the existing admission settings. `conservative` reserves one OCR worker and no non-consecutive exact cache. `auto` derives a conservative ceiling from visible CPUs and physical memory. Explicit limits take precedence over a profile. Workspace rejects a job that exceeds either ceiling by itself and queues jobs when active reservations exhaust the budget. Profiles and reservations preserve each job's OCR engine, coverage mode and evidence policy.

## Exhaustive worker comparison

Run `python -m tests.benchmark_matrix --output <empty-directory> --repeats 3 --include-reuse` from the checkout on macOS. The matrix runs the included 1080p and 720p fixtures in fresh processes, with one, two and four OCR workers. The optional fourth configuration enables exact-pixel reuse with one worker. The strict one-worker result is the reference for each fixture.

The output contains the input checksums, times, process CPU, peak RSS, first-frame and first-detection latency, and OCR versus analyzed frame counts. Every run compares ordered detections and timing metadata together with the original PNG hashes. The command writes each run and the comparison before exiting with an error when parity fails.

Add `--max-rss-mib 256` to report the configuration with the best median throughput for each fixture among configurations that preserve parity and stay within the memory budget in every measured run. The report uses `null` when no configuration qualifies. This is a recommendation for the measured fixture and host. Applying it to a scan is an explicit choice.

Run `python -m tests.benchmark_frame_rates --output <empty-directory>` on macOS to test 60, 120, 300 and 1,000 FPS source files. Each 640×360 synthetic clip lasts one second, changes on each frame and contains eight annotated one-frame flashes. The report lists input FPS, coverage, literal recall, resource use and measured OCR throughput separately. Use longer and more varied sources for sustained performance claims.

## Vision compute experiment

On macOS, run each profile in a fresh process against the same source:

```sh
python -m tests.benchmark_vision_devices --device default
python -m tests.benchmark_vision_devices --device cpu
python -m tests.benchmark_vision_devices --device gpu
python -m tests.benchmark_vision_devices --device neural
```

The default video is the annotated 1080p integration fixture. Pass `--video tests/media/stress-720p.mp4` for the smaller fixture. The command records which Vision compute devices the request supports and which assignments were requested. It measures scan throughput, process CPU time, peak RSS and time to the first analyzed frame and first hit. Compare the input and result-plus-evidence hashes within the same checkout and host to check exhaustive parity. Record repeated runs before using the timing to choose a device. [Apple Vision compute-device documentation](https://developer.apple.com/documentation/vision/vnrequest/setcomputedevice%3Aforcomputestage%3A)
