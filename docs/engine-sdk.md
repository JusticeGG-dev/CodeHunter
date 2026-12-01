# Build an external frame engine

Install CodeHunter as a Python package on the validated platform. In your own package, implement `FrameEngine.analyze(image)` and register a factory on a registry instance. The Python caller supplies that registry to `scan`. This extension path leaves the CodeHunter source tree independent of your engine.

```python
from codehunter.core import FrameEngine, default_registry, scan


def register_reader(registry, make_reader):
    """make_reader(level) creates an independent OCR backend for one worker."""
    class Adapter(FrameEngine):
        def __init__(self, config, candidates):
            self.reader = make_reader(config["level"])
            self.candidates = candidates
            self.minimum = config["confidence"]

        def analyze(self, image):
            matches = {}
            for line, confidence in self.reader.recognize(image):
                if confidence < self.minimum:
                    continue
                for value in self.candidates(line):
                    if value not in matches or confidence > matches[value][0]:
                        matches[value] = (confidence, line)
            return matches

    registry.register("my-reader", Adapter, max_workers=1)


def analyze_file(path, output, make_reader):
    registry = default_registry()
    register_reader(registry, make_reader)
    return scan(path, output, {
        "mode": "all",
        "kind": "text",
        "engines": ["vision", "my-reader"],
    }, registry=registry)
```

- Treat the PIL RGB image as read-only. Return a mapping from the detected value to `(confidence, original_ocr_line)`, with a finite score in `[0, 1]`. Return an empty mapping for an evaluated frame with no matches. Raise on backend failures so the scan reports the error.
- Each worker receives a separate engine instance. Set `max_workers` to the number you have verified for your backend. Declare `reusable=True` only if the result depends exclusively on the image pixels and the fixed configuration.
- The `candidates` callback applies the configured text matching policy. The core supplies the timestamp and chooses evidence from the original decoded frame.
- For a single engine use its registered name as `engines`. For multiple engines supply an ordered list. The first engine has priority for the same detected value. Other literal values and the provenance for shared matches remain available in the result.
- The Alpha's built-in web form selects the bundled engines. External engines are registered and selected by the Python caller. Test your adapter against a tiny annotated video and check timestamps, exact strings, evidence hashes and failure cleanup. The [core contract tests](../tests/test_core.py) show composition and original-frame assertions.

The API is Alpha. Describe the CodeHunter version you verified, distribute your engine in its own package and keep backend dependencies there.


## Ranking text observations

Classification consumes a text observation and its optional context. Engine
factories and the frame analysis contract remain available as before. An
application can pass a local classifier to `scan(..., classifier=...)` or use
the same scorer independently of decoding and OCR. [Intelligent Search API](intelligent-search.md)

## Scan measurements

`scan()` reports wall time and process CPU time separately. `metrics.seconds` is elapsed scan time. `metrics.scan_cpu_seconds` is CPU time consumed by the process during the scan, including its worker threads. Use a fresh process for benchmarks that need to attribute CPU time and peak RSS to one scan.

`metrics.process_peak_rss_bytes` reports the process-lifetime peak in bytes. Windows reads the peak working set and reports null if the counter is unavailable. The Windows local core uses a byte-range lock on `.frames.lock` beside `frames/`. Keep the lock file during cleanup. Wait for the process to release its handle before reusing the output directory.

`metrics.first_frame_seconds` measures wall time from scan entry until the first analyzed frame finishes. `metrics.first_detection_seconds` measures the time until a frame yields a stored detection. It is null for a scan without detections. In streaming mode these measurements include the source reads performed inside the scan. The elapsed time outside `scan()`, such as page resolution and complete download, is measured by the caller.

The local application accepts `--parallel-jobs 2` as an experimental opt-in. The queue admits two Vision jobs with one OCR worker each. Jobs with additional workers or a different engine run exclusively in arrival order. The default is one active job. Interrupted jobs are marked failed on the next launch, with the original phase and without partial results.

Application results include `metrics.queue_seconds`, the delay between enqueue and dispatch into a worker, and `metrics.cpu_scope` set to `process`. In parallel mode the measured CPU time can include other work in the same interpreter. Sample process CPU and RSS once across the whole batch when comparing admission settings.

## Reuse of exact frames

A positive `reuse_cache_mib` enables the optional same-scan cache for recurring RGB frames. It also enables exact reuse of adjacent analyzed frames. The cache matches dimensions and every RGB byte, keeps up to 128 entries, and evicts the least recently used entry when it reaches the configured RGB byte budget. The maximum setting is 256 MiB. The budget counts retained RGB keys. Process RSS also includes the engine, workers, decoding and evidence.

The cache requires engines registered with `reusable=True`. A cache hit reuses the engine response and still processes that frame's PTS, appearance span and PNG evidence. `analyzed` continues to count the frames covered by the scan. `ocr_frames` counts calls that run inference, and `reused_frames` counts the saved calls. Setting the cache to zero retains the caller's existing adjacent-reuse selection.

Reproduce the two behaviors with original synthetic media:

```sh
python -m tests.repeated_frame_fixture /tmp/codehunter-repeat-media
python -m tests.benchmark all /tmp/codehunter-repeat-adjacent --reuse-identical \
  --video /tmp/codehunter-repeat-media/repeated.mp4 --truth /tmp/codehunter-repeat-media/repeated-truth.json
python -m tests.benchmark all /tmp/codehunter-repeat-cache --reuse-cache-mib 4 \
  --video /tmp/codehunter-repeat-media/repeated.mp4 --truth /tmp/codehunter-repeat-media/repeated-truth.json
```
