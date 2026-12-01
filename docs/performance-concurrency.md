# Concurrent local scans

The benchmark runs the same two exhaustive Apple Vision jobs with one process active at a time, two processes with one OCR worker each, and two processes with two workers each. Each job has a fresh interpreter and an independent output directory. Original PTS, ordered detections, grouped results and PNG hashes must agree across all runs. The benchmark exits with status 1 if any contract differs.

```sh
python -m tests.benchmark_concurrent_scans --output ./concurrent-scan-benchmark --repeats 3
```

By default the benchmark uses the annotated 192-frame 1080p fixture in `tests/media`. Supply `--video` and `--truth` together for a longer annotated workload. The truth file uses the same schema as `tests/media/truth.json`. Use a fresh output directory for each campaign.

The report records batch wall time from launch to completion, aggregate analyzed FPS, process CPU time across the two scans, per-scan latency through the first frame and first stored detection, and the maximum observed sum of RSS from `ps` samples. The memory sum counts shared mapped pages in each process and sampling can miss brief peaks. Per-scan latency begins at the scan call. It excludes the startup of the interpreter and any waiting before the second process is launched. The report includes the launch offset, input hashes and load averages for each repetition.

These are separate local processes. A future web queue should verify its own memory, scheduling delay, cancellation and evidence parity before choosing a default limit. CPU time measures processor use. Measuring electrical energy requires a separate hardware-specific procedure.

## M5 baseline

The short fixture used Vision on an Apple M5 with 16 GiB. Three repetitions per configuration produced 18 scans. Each processed all 192 frames and produced the same 25 detections with identical PTS and PNG hashes.

| Concurrent jobs | Workers per job | Median pair time | Median aggregate FPS | Median sampled peak RSS | Median process CPU per pair |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 24.64 s | 15.59 | 197.0 MiB | 11.33 s |
| 2 | 1 | 13.08 s | 29.35 | 384.3 MiB | 11.10 s |
| 2 | 2 | 12.86 s | 29.87 | 447.2 MiB | 13.49 s |

With two jobs, using two workers each increased the sampled memory peak by 62.9 MiB for a 0.23 s change in median batch time on this fixture.

A separate repetition used the first 720 frames of the synthetic 12 FPS motion fixture produced by `tests.fixtures.make_long_fixture`. The two jobs finished in 72.54 s in series, 36.69 s with one worker each in parallel and 35.27 s with two workers each in parallel. The sampled peaks were 140.2, 278.1 and 307.3 MiB. All six jobs scanned all 720 frames and recognized the same two of the five annotated appearances. Original PTS and PNG hashes matched within the fixture.

The longer sample can be reproduced by generating the motion fixture, writing a lossless H.264 prefix of 720 frames with FFmpeg, setting `frames` to 720 in the truth JSON and keeping appearances whose final frame falls within the prefix. Pass the two prefix files to the benchmark through `--video` and `--truth`.
