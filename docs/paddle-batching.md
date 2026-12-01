# PaddleOCR batch experiment

This tool compares PaddleOCR's per-image pipeline with grouped inputs. It uses the two local mobile OCR models from CodeHunter's PaddleOCR path. Each experiment decodes every frame and runs in a fresh process. The default clip is the annotated difficult-text fixture in `tests/media`.

Use the repository's PaddleOCR dependencies and a local model cache. Run these commands from the checkout:

```sh
python -m tests.benchmark_paddle_batches --output /tmp/codehunter-paddle-1
python -m tests.benchmark_paddle_batches --batch-size 2 --output /tmp/codehunter-paddle-2
python -m tests.benchmark_paddle_batches --batch-size 4 --batch-detector --output /tmp/codehunter-paddle-detector-4
```

`--batch-size` groups images in the PaddleX pipeline. `--batch-detector` also sets the batch size of the text detector. Other model settings follow the current single-frame adapter. Use `--video` to repeat the comparison on the same authorized input with each variant.

The JSON summary separates model setup, elapsed time for decoding and inference, process CPU time, the latency of the first batch and peak process RSS. Match the input hash before comparing output. Equal hashes for `predictions.json` mean the frame-by-frame OCR lines and confidence scores matched. Equal hashes for `evidence.json` mean the recognized pattern matches, presentation timestamps, and original PNG hashes also matched after replay through the CodeHunter result writer. The replay is excluded from inference timing.

Changing the input or the device can change both throughput and precision. This research branch exposes the benchmark to compare workloads using the same single-frame reference. [PaddleOCR pipeline documentation](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html)

## Apple M5 CPU results

The difficult 720p fixture returned the same OCR lines, confidence scores, detections, timestamps, and PNG hashes in the single-image pipeline and grouped inputs of 2, 4 and 8. Its single-image result also matched CodeHunter's current PaddleOCR adapter. Two-image batches measured 3.14 and 2.93 FPS across two runs, while single-image runs measured 2.91 and 2.96 FPS. Batching the detector at four dropped throughput to 1.81 FPS and raised peak RSS to about 1,355 MiB, from about 840 MiB in the initial single-image run.

The two-image variant also preserved both hashes on the dense-text clip and a 48-frame 1080p excerpt. Elapsed time rose from 61.48 to 79.55 seconds on dense text and from 52.47 to 60.22 seconds on the 1080p excerpt. Latency to the first result rose in all three workloads. The production per-frame adapter remains the reference for this engine.
