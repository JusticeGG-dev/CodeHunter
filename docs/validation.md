# Alpha validation

The release measurements below come from a Mac17,3 with an Apple M5, 16 GiB RAM, macOS 27.0 (26A428), Python 3.12.13, PyAV 19.0.2 and FFmpeg 9.0.1. PaddleOCR 3.3.2 and PaddlePaddle 3.2.2 used cached mobile PP-OCRv5 models on CPU. [Original report in Spanish](validacion-v0.3.md) · [Raw measurements](mediciones/v0.3).

A hit requires the exact literal code and an evidence frame inside its annotated appearance. An unmatched expected appearance is a miss. An output with no matching annotation is a false positive. Sampling misses and OCR misses are reported separately where a sample grid is used.

## Version comparison

Vision precise scanned every frame without reuse in all three versions. Each figure below is the median of three fresh processes. The 36 runs in the full worker comparison matched the detections and PNG hashes of v0.2 for both fixtures. The v0.3 timer includes its deferred Vision load. [Individual results](mediciones/v0.3/comparacion.json).

| Fixture | Version and OCR workers | Time | FPS | Peak RAM | Hits | Misses | False positives | Evidence bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1080p flashes | v0.1, 1 | 15.37 s | 12.49 | 190 MiB | 25/25 | 0 | 0 | 2,692,178 |
| 1080p flashes | v0.2, 1 | 11.26 s | 17.05 | 194 MiB | 25/25 | 0 | 0 | 2,692,178 |
| 1080p flashes | v0.3, 1 | 11.73 s | 16.37 | 195 MiB | 25/25 | 0 | 0 | 2,692,178 |
| 1080p flashes | v0.3, 2 | 9.93 s | 19.34 | 231 MiB | 25/25 | 0 | 0 | 2,692,178 |
| Difficult 720p | v0.1, 1 | 2.36 s | 30.47 | 158 MiB | 7/12 | 5 | 0 | 687,649 |
| Difficult 720p | v0.2, 1 | 2.27 s | 31.76 | 157 MiB | 7/12 | 5 | 0 | 687,649 |
| Difficult 720p | v0.3, 1 | 3.14 s | 22.90 | 166 MiB | 7/12 | 5 | 0 | 687,649 |
| Difficult 720p | v0.3, 2 | 2.66 s | 27.10 | 177 MiB | 7/12 | 5 | 0 | 687,649 |

## Difficult text

Each of the following additional profiles scanned all 72 frames of the 720p fixture. [Per-engine results](mediciones/v0.3/motores.json).

| Profile | Hits | Misses | False positives | Time | Peak RAM |
| --- | ---: | ---: | ---: | ---: | ---: |
| Vision detail, 2 workers | 8/12 | 4 | 0 | 17.73 s | 186 MiB |
| PaddleOCR | 8/12 | 4 | 1 | 43.37 s | 872 MiB |
| Vision + PaddleOCR | 8/12 | 4 | 1 | 54.80 s | 920 MiB |
| Vision detail + PaddleOCR | 8/12 | 4 | 1 | 65.40 s | 920 MiB |

The four 9–12 px appearances blurred at 1.2 px were missed in this short fixture by every profile. A separate diagnostic across the 96 annotated blurred frames of the long fixtures raised exact hits from 9/24 to 14/24 appearances using Vision detail. The diagnostic used the annotated windows and does not measure whole-video false positives. [Blur diagnostic](mediciones/v0.3/desenfoque.json).

## Long inputs and streaming

Each long synthetic fixture contains 3,600 frames. [Long-fixture results](mediciones/v0.3/largos.json).

| Fixture and mode | Frames analyzed | Time | Peak RAM | Hits | Misses | False positives | Evidence bytes |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| Six minutes, static, exhaustive | 3,600 | 221.75 s | 156 MiB | 14/24 | 10 OCR | 4 | 812,538 |
| Six minutes, static, exact reuse | 3,600 | 17.37 s | 153 MiB | 14/24 | 10 OCR | 4 | 812,538 |
| Five minutes, motion, exhaustive | 3,600 | 231.95 s | 152 MiB | 16/24 | 8 OCR | 4 | 999,116 |
| Five minutes, motion, 2 FPS | 600 | 35.73 s | 138 MiB | 9/24 | 12 sampling and 3 OCR | 1 | 519,115 |
| Five minutes, motion, 2 FPS with detail | 600 | 184.84 s | 149 MiB | 9/24 | 12 sampling and 3 OCR | 2 | 519,115 |

Exact reuse on the static fixture applied to 3,437 frames and preserved all detection rows and PNG hashes. The same fixture over HTTPS matched local output and retained zero bytes of the source. Local, streaming and full download also matched on the 1080p fixture. Other parity tests covered sequential HTTPS, variable cadence and rotation, and the hybrid. One public CC0 sample matched in streaming and local playback of the same downloaded bytes. [Streaming, browser and suite records](mediciones/v0.3/streaming.json).

The original macOS validation passed 12 tests with PaddleOCR, plus a Chrome workflow for legacy v0.2 jobs, acquisition, review, exports, a clip and cancellation. The dataset uses synthetic fixtures and one public playback sample. OCR results remain content-sensitive, the hybrid can yield conflicting readings, and speedups from exact reuse depend on repeated pixels. End-to-end Linux and Windows validation remains open.

## Reproduce on the validated platform

```sh
python -m unittest -v
python -m tests.benchmark all /tmp/codehunter-base
python -m tests.benchmark all /tmp/codehunter-detail --stress --detail --workers 2
python -m tests.benchmark all /tmp/codehunter-hybrid --stress --engines hybrid
python -m tests.fixtures /tmp/codehunter-longs --long
python -m tests.blur_diagnostic /tmp/codehunter-longs
```

The hybrid benchmark needs the `paddle` extra. Set `CODEHUNTER_TEST_PADDLE=1` to opt into the hybrid HTTPS integration test. Use fresh output directories for each measurement. The [Spanish guide](README.es.md) includes the long-fixture benchmark command and acquisition details.
