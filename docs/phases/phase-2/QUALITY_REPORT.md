# Phase 2 Manga Quality Report (Gate 3)

**Status:** Measured on one openly licensed Manga title. All measured blocking metrics are above the proposed minimums, but the evaluation set does not meet the proposed diversity requirements, and reading-order accuracy was not measured. Gate 3 is **partially met**. The thresholds are the architect's **proposed** criteria; the project owner has not yet accepted them as release criteria.

[Documentation index](../../README.md) · [Phase 2 completion](./PHASE_2_COMPLETION_REPORT.md)

## What was evaluated

- **Model:** `forkger/manga-panel-rfdetr` at revision `0f3e11d`, ONNX SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`, run at the deployed threshold of 0.40.
- **Runtime:** the Python reference `ai-service/scripts/manga_panel_reference.py` (ONNX Runtime CPU, Pillow 13.0.0). Gate 2 showed this matches the browser worker (277/277 candidates, minimum IoU 0.99994), so its scores stand for the browser path.
- **Baseline:** the structural server detector. These are the import-time `detected` frames of the same pages, imported with no AI service configured. The hosted Roboflow hybrid default was not evaluated, because it needs a hosted provider key and would upload the pages.

## Evaluation set

- **Title:** *Give My Regards to Black Jack* (ブラックジャックによろしく) by Shuho Sato. It is distributed under the author's free secondary-use terms.
- **Pages:** Japanese volumes 1 and 7, RTL, 103 pages drawn from 430 (Vol 1: 48, Vol 7: 55). The selection covers regular grids, borderless/bleed pages, irregular layouts, spreads, and non-panel pages.
- **Training-set overlap:** the title is not in Manga109, the model's training source; this was checked against the official Manga109 title list.
- **Storage:** the pages and labels are local evaluation data outside the repository and are not committed.

**Ground truth.** The labels are AI-produced: two blind, independent passes by separate agents, drawn from scratch without viewing any detector output. Every disagreement was adjudicated by the lead orchestrator from overlays, before any model output was produced for these pages. **No human audited them.**

| Item | Result |
|---|---|
| Pages double-labeled | 79 (every clear page plus 8 ambiguous) |
| Panel-count agreement before adjudication | 69/79 pages (87%); the proposed target is ≥ 95% |
| Matched-box mean IoU between labelers | 0.96 (proposed target ≥ 0.90) |
| Adjudication | Labeler 2 was correct on all 12 decidable disagreements. The final labels use labeler 2's boxes on all double-labeled pages. Two ECG-line-only pages were reclassified as ambiguous. |
| Primary scoring set | 71 clear pages, 250 panels |

**Protocol, fixed before any model run on these pages:**
- Vol 7 clear pages (37) were used only to choose the resize variant.
- Gate 3 is reported on Vol 1 clear pages (34).
- The ambiguous pages are reported as a separate stratum.
- Matching is one-to-one at IoU ≥ 0.5, with predictions taken in descending confidence (COCO-style).
- Confidence intervals are page-level bootstraps: 10,000 resamples, seed 20261205.

## Resize selection (pre-registered A/B on Vol 7 clear)

| Variant | F1@0.5 |
|---|---|
| Pillow BILINEAR, antialiased (the deployed contract) | 0.969 |
| Non-antialiased half-pixel bilinear | 0.957 |
| Difference (non-AA − AA) | −0.012, 95% CI [−0.034, +0.009] |

Under the pre-registered rule, the switch needed a gain of at least +0.02 with a CI above zero. That did not happen, so **the antialiased resize is kept**. No code change follows from this test.

## Results: Vol 1 clear pages (reporting split)

| Metric | Browser RF-DETR | Structural server detector | Proposed minimum | Result |
|---|---|---|---|---|
| Pages / GT panels | 34 / 123 | 34 / 123 | — | — |
| Precision@0.5 | **0.969** (123/127) | 0.489 | ≥ 0.90 | above |
| Recall@0.5 | **1.000** (123/123) | 0.374 | ≥ 0.90 | above |
| F1@0.5 | **0.984** | 0.424 | — | — |
| F1 bootstrap 95% CI | [0.963, 0.997] | [0.315, 0.536] | lower bound ≥ 0.85 | above |
| Mean IoU of matched pairs | **0.975** | 0.755 | ≥ 0.85 | above |
| No-edit-needed pages (count equal, all pairs IoU ≥ 0.75) | **0.882** | 0.265 | ≥ 0.70 | above |
| Predicted boxes per non-panel page | 1.0 | 7.3 | ≤ 1.0 average | at the limit |
| Reading-order accuracy | not measured | not measured | ≥ 0.90 | **not measured**: the ground truth has no reading-order labels |

## Diagnostics (not used for the decision)

| Split | Pages | Browser F1 [95% CI] | Browser mean IoU | Structural F1 |
|---|---|---|---|---|
| All clear pages, Vol 1 + Vol 7 (includes the selection split) | 71 | 0.976 [0.958, 0.990] | 0.977 | 0.435 |
| Ambiguous stratum (single-labeled except 8 pages) | 32 | 0.941 (P 0.928, R 0.954) | 0.906 | 0.261 |

mAP and per-subset breakdowns (grid, bleed, irregular, spread) were not computed.

## Limits of this evidence

- **One title, one artist.** The proposed minimum evaluation set is at least 100 pages from at least 5 titles and 3 artists or publishers, with no more than 25 pages per title. This set does not meet it. The results show the model works well on this artist's style, not on Manga in general.
- **AI-produced labels.** The ground truth is AI-labeled and AI-adjudicated, with no human audit. Inter-labeler count agreement (87%) was below the proposed 95%. The disagreements were systematic labeler-1 misses of thin borders, resolved in favour of labeler 2.
- **Reading order was not evaluated.**
- **Narrow baseline.** The baseline is the structural detector only, not the hosted Roboflow hybrid that is the default when a provider is configured.
- **Small non-panel sample.** The non-panel false-positive figure comes from only 3 pages in the Vol 1 clear split: the cover, the title page and the back page. On all 6 non-panel pages in the set, the model returns exactly one box with confidence 0.99, rather than zero frames. Whether that is acceptable (a single frame covering the page) is a product decision.

## Reproduction

Local evaluation data is not committed. The scoring script (`gate3_eval.py`), the pre-registration with its amendments, and the adjudication log are kept with the local evaluation set. The pre-registration was amended twice before scoring; both amendments are timestamped and hash-recorded:
- Amendment 1: the primary set is clear pages only.
- Amendment 2: the final adjudicated labels.
