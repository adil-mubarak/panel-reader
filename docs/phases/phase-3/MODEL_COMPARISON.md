# Phase 3 Model Comparison: B0, B1, C1, C2 for Western `comic`

**Status:** results recorded. C1 is the only candidate selected under the pre-registered rule. This is a **recommendation under provisional thresholds** (owner decision 8), not a release approval. All numbers are from the frozen DCM772 v2 test set, clear stratum, unless stated.

[Documentation index](../../README.md) · [Evaluation report](./MODEL_EVALUATION_REPORT.md) · [Pre-registration](./CANDIDATE_DECISION_PREREGISTRATION.md) · [Owner decisions](./OWNER_DECISIONS.md) · [Release manifest](./MODEL_RELEASE_MANIFEST.md) · [Completion report](./PHASE_3_COMPLETION_REPORT.md)

## 1. The four models

| | Model | Role | Trained on | Licence | ONNX size |
|---|---|---|---|---|---|
| B0 | `structural/v1` (Go, no ML) | Floor baseline; the current `comic` behaviour | none | project code | none |
| B1 | `forkger/manga-panel-rfdetr@0f3e11d` (RF-DETR, 576) | Comparator; the shipped Manga model, used out of domain | Manga109-s (per its model card; not audited) | Apache-2.0 | 120,592,688 B |
| C1 | YOLO11s-seg, 1024 (`panel-reader/comic-panel-yolo11s-seg`) | Candidate | DCM772 v2 train + valid (554 pages) | AGPL-3.0 (Ultralytics); DCM772 annotations have no stated licence | 40,774,824 B |
| C2 | RF-DETR Medium, 576 | Candidate | DCM772 v2 train + valid | Apache-2.0 code; DCM772 annotations as above | 126,772,589 B |

C1 and C2 were trained on Kaggle (owner decision 23) from COCO-pretrained weights, with a leak check against the test books (`passed`) and dataset archive sha256 `4e669ace…f8698`. C1 ran 150 epochs; its best checkpoint on valid is epoch 110. C2 early-stopped at epoch 31 (decision 28).

## 2. Test result and decision trace

### 2.1 Comparison table (clear stratum: 191 pages, 1,067 boxes, 25 non-panel pages)

| | B0 | B1 | C1 | C2 |
|---|---|---|---|---|
| Precision | 0.471 | 0.949 | 0.986 | 0.984 |
| Recall | 0.177 | 0.992 | 0.977 | 0.984 |
| **F1 [95% CI]** | 0.257 [0.189, 0.328] | 0.970 [0.957, 0.980] | 0.981 [0.972, 0.989] | 0.984 [0.977, 0.990] |
| Mean matched IoU | 0.856 | 0.963 | 0.982 | 0.978 |
| No-edit page rate | 0.105 | 0.764 | 0.869 | 0.848 |
| Non-panel predictions per page | 3.24 | 1.40 | 0.00 | 0.28 |
| FP per page | 1.11 | 0.30 | 0.079 | 0.089 |
| Missed panels (FN) / pages with one | 878 / 140 | 9 / 7 | 25 / 19 | 17 / 13 |
| mAP50 / mAP50:95 | n/m* | 0.979 / 0.949 | 0.970 / 0.964 | 0.980 / 0.965 |

\* B0 has a constant score, so its mAP is not meaningful (evaluation report §2).

Operating points: B1 threshold 0.4 (as shipped), C1 score > 0.60, C2 score ≥ 0.63. C1 and C2 thresholds were chosen on the valid split only (pre-registration §2.3). Honest reading: C1 misses more panels than B1 (25 against 9 FN; 19 pages against 7) but adds far fewer false positives (15 against 57) and none on the non-panel pages.

### 2.2 Clause-by-clause trace (pre-registration §4)

Comparator for clauses 2 and 4 is **B1 as shipped** (§1 of the pre-registration). B0 is recorded and does not bear on the decision.

| Clause | Requirement | C1 | C2 |
|---|---|---|---|
| 1. Quality floors | P ≥ 0.90; R ≥ 0.90; F1 CI lower bound ≥ 0.85; mean IoU ≥ 0.85; no-edit ≥ 0.70; non-panel ≤ 1.0 per page | **Met.** P 0.986, R 0.977, lower bound 0.972, IoU 0.982, no-edit 0.869, non-panel 0.00 | **Met.** P 0.984, R 0.984, lower bound 0.977, IoU 0.978, no-edit 0.848, non-panel 0.28 |
| 1. Licence | Acceptable for private use (decision 2); revisit before sharing | **Met for private use.** AGPL-3.0 plus unlicensed DCM772 annotations | **Met for private use.** Apache-2.0 code plus DCM772 annotations |
| 2. Non-inferior to B1 | ΔF1 CI lower bound ≥ −0.01 | **Met.** ΔF1 +0.0114, CI [−0.00001, +0.0237] | **Met.** ΔF1 +0.0143, CI [+0.0052, +0.0246] |
| 3. A measured reason to switch | At least one of Quality, Size, Latency, Memory (Polygon: not available; Coverage: not a reason) | **Met, by Size and Memory only** (§2.3) | **Not met.** No reason holds |
| 4. No group regression vs B1 | No group (all five qualify) drops by more than 0.05 F1 | **Met.** Worst group change −0.0084 (Dynamic Comics 01) | **Met.** Worst group change −0.0006 (Alic1136) |
| 5. Procedure fixed | Pre-registration and lock records hashed before the test read | **Met** (sidecar and lock record verified before the read; see the timing limit in §4) | **Met**, same |
| **Result** | | **Selected** | **Not selected** |

B1 itself does not meet the non-panel floor (1.40 per page against a maximum of 1.0).

### 2.3 Reasons to switch (clause 3)

| Reason | Threshold | B1 | C1 | C2 |
|---|---|---|---|---|
| Quality | ΔF1 ≥ +0.02 and CI lower bound > 0 | n/a | **No.** +0.0114, lower bound −0.00001 | **No.** +0.0143 |
| **Size** | ≤ 84,414,881 B (0.70 × 120,592,688), and the other two operational metrics not worse than +10% | 120,592,688 B | **Yes.** 40,774,824 B (0.338×). Latency +6.6% p50 and +3.9% p95, memory better, so the 10% condition holds | **No.** 126,772,589 B (1.051×) |
| **Latency** | Warm model-forward p50 ≤ 0.70 × B1's, and p95 no worse than B1's | p50 4,122 ms, p95 4,547 ms | **No.** p50 4,394 ms (1.066×), p95 4,725 ms (1.039×) | **No.** p50 4,117 ms (0.999×), p95 4,454 ms (0.980×) |
| **Memory** | Peak RSS delta on the first run ≤ 0.70 × B1's | 1,054 MiB (median of 3 single-model launches) | **Yes.** 582 MiB (0.552×) | **No.** 1,102 MiB (1.046×) |
| Polygon | n/a | | Not available (box-only test labels) | Not available |
| Coverage | n/a | | Not a reason (pre-registration §1) | Not a reason |

**C1 was selected for its size and its memory use. Latency did not pass as a reason for either candidate:** C1 is about 7% slower than B1 on the model forward pass, and C2 is no faster than B1. C1's F1 advantage over B1 (+0.011) is not statistically established, so the quality reason does not hold. The practical case for C1 is a download about one third the size, about half the first-run memory, and no false predictions on the 25 non-panel pages, at a small cost in recall.

Method (pre-registration §4.1): ONNX Runtime Web 1.31.1, WASM provider, Chromium 155 headless, the Phase 2 host (i7-8650U, 16 GB). B1, C1 and C2 each ran in a dedicated worker. Three launches with rotated load order; 5 warm-ups and 30 timed runs per model per launch (90 timed runs per model); fixed input tensors at each model's native size from 30 **valid** pages (no test image). Memory is the first-run peak process-tree RSS over a clean Chromium baseline. Because co-resident models confound memory, the memory verdict rests on the first-loaded model of each protocol launch plus nine supplementary single-model launches (B1 1,063/1,054/1,046 MiB; C1 582/585/581; C2 1,109/1,102/1,088). The supplementary launches are outside the written protocol, and that is disclosed here for the lead and owner to accept or not.

Limits: the timing covers the model forward pass only (not letterbox, NMS, decode or the app worker), one noisy host, and no other browser, OS or device. It supports selection only; release needs the end-to-end gate 4 measurement in the [completion report](./PHASE_3_COMPLETION_REPORT.md).

### 2.4 Choosing between candidates (§4.2)

Not applicable: only one candidate was selected. The C1-versus-C2 comparison (ΔF1 −0.0029, CI [−0.0103, +0.0041]) is diagnostic only. Had both been selected, the tie-break would have favoured C2 for its licence, but C2 did not qualify.

## 3. Release scope of C1 (owner decisions 30 and 31)

| Item | Decision |
|---|---|
| Content type | **`comic` only** (left-to-right). C1 was not evaluated on Manga |
| Manga | **Stays on B1** |
| Rollback for `comic` | **Server detection only.** B1 is not added for `comic` (decision 31, Q2) |
| Geometry | Box-only. Polygons from the mask head are later work; the mask-path parity gate is not applicable (decision 31, Q1) |
| Hosting | **Localhost only**, personal use. No hosting or sharing of `frontend/dist` with C1 beyond localhost until an AGPL-3.0 and DCM772 licence review is done (decision 31, Q6) |
| Licence review | Required before any sharing. The Phase 2 review waiver does not cover C1 |
| Enforcement | Not enforced technically. `npm run build` copies an installed C1 file into `frontend/dist/models/` and only prints a warning (see the [release manifest](./MODEL_RELEASE_MANIFEST.md)) |
| Release approval | **Not granted.** It is the owner's decision |

## 4. Limits of this comparison

- **5 Golden-Age test books** (191 primary pages). The non-panel result rests on 25 pages. The three ambiguous pages are not decision-bearing.
- **Box ground truth only.** Polygon quality and reading order are not measured here.
- **Provisional thresholds** (decision 8): the floors and the rule were applied as pre-registered, and they are not adopted release criteria.
- **No multiplicity correction** for the two candidate-versus-B1 comparisons (pre-registration §3).
- **Pre-registration timing.** The sidecar hash proves integrity, not time. The pre-registration was not committed before the test read, so file times are the only timing evidence. They are consistent with the intended order: pre-registration 2026-12-06 13:45 (+0530), lock records 17:33, candidate test reads 19:32 to 19:41, and the B1 predictions file 12:21, before the freeze. They can be altered, so they are weak evidence.
- **Test-read log.** `test-reads.log` holds only the two candidate reads (C1 and C2, 14:02:32Z). The B0 and B1 reads before the freeze, which pre-registration §7.3 says are entered first, are not in the file. They are documented in the pre-registration §0 and the evaluation report §3, not in the log.
- **Single test read per candidate** and no threshold, NMS or seed change after a result was seen. No B1′ read (B1 at a re-tuned threshold, pre-registration §2.4) is logged, so B1's non-panel behaviour at another threshold is unmeasured.
- **Latency and memory** are model-forward-only, single host, noisy (see §2.3).
- **B1's training data** was not audited against DCM772.
