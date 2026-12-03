# Wave 1 · Intelligent Search

The local app can rank all recognized candidates against a reusable search profile. Choose **Búsqueda inteligente** in **Buscar**, then enter a description, examples, or both. For example, enter `Reward code` and add a representative code such as `X2K7-B3L8`. The ranker looks for words in the candidate or its OCR line and uses the example's literal text and structure.

- Add one example per line. You can also select a cropped PNG or JPEG containing the relevant text. CodeHunter reads it with the selected OCR engine and offers transcriptions to add and edit. The image is processed in memory. The profile stores the selected text and the comparison uses those transcriptions.
- Add optional phrases under **Frases que bajan la prioridad** when a preview, simulation or archived item resembles your target. CodeHunter lowers relevance for matching OCR lines and keeps the original appearances and evidence available. Exact positive examples keep their priority.
- Name the profile and select **Guardar perfil** to reuse it in the same browser and on the same local app origin. A different port or browser has its own profiles. The settings used for an analysis also appear in its JSON export.
- Leave **Todos los originales** selected and exact-pixel reuse off when you need an OCR pass on every frame, including a one-frame flash. **Mejorar texto pequeño y de bajo contraste con Vision** enables a slower detail pass. The confidence input is an explicit minimum OCR score and defaults to 0%.
- The list starts in relevance order. **Primera aparición** restores chronological order. Zero-relevance candidates remain available. Text or review-state filters affect the visible list and can be cleared.
- Open a result and select an appearance to inspect its frame, timestamp, OCR confidence, and review status. Reviews and corrections are saved per appearance. A correction does not change the original OCR grouping.

**OCR confidence** is the engine's estimate of how well it read the evidence text. **Search relevance** is a rules-based match score for the profile. Both use a percentage scale in the app. A high score can still accompany an incorrect transcription or an unrelated code. The details show which rules contributed to the relevance.

## Result structure

`detections` retains the Alpha's appearance rows and stable IDs. An appearance is a run of the same candidate in consecutive **analyzed** frames. A missed read or an undated frame splits runs, and sampled jobs can span unobserved frames. Separate instances of identical text in the same frame are represented by one observation. Each appearance retains its original representative PNG and PTS. Differently transcribed strings, including case variants, remain separately reviewable.

`search` adds these fields to the scan result:

| Field | Meaning |
| --- | --- |
| `unique_count` | Number of distinct candidate strings. |
| `appearance_count` | Number of appearance rows in `detections`. |
| `hit_frames` | Number of distinct analyzed frames with at least one match. A frame shared by multiple candidates counts once. |
| `results` | Groups with `id`, `text`, `appearance_ids`, `frames`, `relevance`, and `reasons`. `frames` counts observations of that result across all linked appearances. |

Intelligent Search extracts complete OCR lines, code-like segments, and configured examples found within a line. Full lines and embedded segments remain independently reviewable. The ranker uses the best scored observation per result. Relevance ties follow first appearance. In other search modes `relevance` is null, with chronological groups. Saved Alpha jobs are grouped when read. The exact distinct hit-frame count is available for new analyses. Intelligent Search CSV adds `result_id`, `relevance`, and `relevance_reasons` to each appearance row. JSON contains both levels of detail.

## Python API and reuse

```python
from codehunter.core import scan

result = scan("video.mp4", "evidence", {
    "mode": "all",
    "kind": "intelligent",
    "profile": {
        "description": "Reward code",
        "examples": ["X2K7-B3L8", "J4P9-R5N2"],
    },
})

for group in result["search"]["results"][:10]:
    print(group["text"], group["relevance"], group["appearance_ids"])
```

`codehunter.search` uses only the Python standard library. The `Classifier` protocol accepts `Candidate(text, context)` and returns `Relevance(score, reasons)` with a finite score from 0 to 1. `scan(..., classifier=...)` accepts a substitute. Keep the scorer deterministic within a scan. Identical inputs may reuse cached scores. A consumer can also score text from subtitles, transcripts, or other engines without a web server, OCR provider, or video file. Karen and MCP clients can use the same contract when integrated.

The built-in rules use literal examples, the lengths and character classes of separated code segments, and word overlap with the description. Free-text descriptions work best with distinctive terms likely to appear on screen. The current scorer uses word matching and shape rules. Visual references contribute through the text read by OCR. A small locally trained model was evaluated separately. [Benchmark and limitations](validacion-wave-1.md)

## Evaluation with difficult negatives

```sh
python -m tests.search_hard_negatives
```

The hand-labeled text corpus has 18 OCR observations across three profiles in English, Spanish and French. The negative examples share the formats or query words of the target codes and alerts. With the optional context configured, the total targets found in the first three positions per query rose from 2 of 9 to 9 of 9. All 18 appearance IDs were present in both runs. The benchmark supplies the OCR lines directly and measures ranking on this corpus. The separate scan test verifies that the profile changes ordering while preserving every tested appearance, OCR frame count and original PNG. [Raw ranking data](mediciones/wave-5-negativos-dificiles.json)
