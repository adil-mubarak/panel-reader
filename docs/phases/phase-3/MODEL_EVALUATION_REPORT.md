# Phase 3 Model Evaluation Report (Western comics, DCM772 v2 test)

**Status:** method, baselines B0 and B1, and the Phase 3 candidates C1 and C2 on the frozen test set (§4). **C1 is the only candidate selected under the pre-registered rule.** The thresholds in the rule (§4.2–§4.3 of the methodology) are still proposed, not adopted release criteria (owner decision 8), and release is not approved. See [PHASE_3_COMPLETION_REPORT.md](./PHASE_3_COMPLETION_REPORT.md).

[Documentation index](../../README.md) · [Evaluation methodology](./EVALUATION_METHODOLOGY_PROPOSAL.md) · [Owner decisions](./OWNER_DECISIONS.md) · [Dataset split spec](./DATASET_SPLIT_SPEC.md) · [Dataset quality report](./DATASET_QUALITY_REPORT.md)

## 1. Test set

| Item | Value |
|---|---|
| Test set | `DCM772-test` v2, frozen before any model ran (owner decision 18). Labels passed the owner audit, 38/38 (decision 21) |
| Files (outside the repository) | `~/panel-reader-eval/datasets/dcm772/splits/v2/holdout.json`, sha256 `53aeee3f…4c48c`. Ground truth: `split-manifest.json` in the same folder, sha256 `8dfd55e1…450f1` |
| Canonical test ground truth | sha256 `a3463ba6…db91`: a hash over the sorted per-page stratum, group, size and boxes, so a regenerated manifest with identical test labels can be recognized |
| Groups (books) | Adventures Into Darkness, Alic1136, Atomic Attack 05, Buster Brown 001, Dynamic Comics 01 |
| Scored pages | 194 kept pages: **191 `clear` (primary)** and 3 `ambiguous` (decision 19: reported, not decision-bearing). 25 of the clear pages are non-panel pages with no panel boxes |
| Panels | 1,085 boxes (clear 1,067; ambiguous 18). Axis-aligned, human-annotated (DCM772) |
| Not scored | 19 further images of the test books: pages excluded by the page review (decision 20) and images without ground truth. They stay in the training blocklist, and the harness accepts predictions for them and ignores them |

Two properties of this test set limit what it can measure:
- **Reading order cannot be measured.** DCM772 stores boxes in annotation order, not reading order, so reading-order accuracy (§4.1) is **not measured**.
- **Polygon IoU cannot be measured.** The ground truth is box-only. The harness computes polygon IoU only for matched pairs where both sides are polygons, so on this set it reports `polygon_pairs = 0`. A polygon claim (§4.2) needs a polygon-labelled subset first.

## 2. Scoring method

**Tool:** `ai-service/scripts/evaluate_detections.py` (version 1), with unit tests in `ai-service/tests/test_evaluate_detections.py`. Every detector is scored by the same script against the same files. The output JSON records the SHA-256 of the script, the holdout, the ground-truth manifest, the canonical test ground truth and each predictions file, plus the full protocol.

**Predictions format.** JSONL. Line 1 is a header (`kind: panel-detections`, `schemaVersion: 1`, `detector.id`, and an explicit `coordinateSpace`, either `normalized_page` or `pixels`; the coordinate space is never assumed). Each further line holds one page, identified by its page SHA-256 or image stem, with `detections: [{box | polygon, score}]`.

All geometry is converted to normalized page coordinates (origin top-left) before scoring. IoU does not change under per-axis scaling, so the result is the same as scoring in pixels; a unit test checks this.

**Input validation is strict.** The harness:
- checks that the holdout matches its `.sha256` sidecar;
- checks that the manifest records the holdout's hash;
- requires the manifest's test pages to equal the strata exactly;
- requires every ground-truth box to lie inside its page;
- rejects unknown or duplicate pages, scores outside [0, 1] (booleans included), boxes outside the page by more than 1% or inverted, self-intersecting or zero-area polygons, and unknown keys.

A predictions file that does not cover every scored page is **refused** unless `--allow-partial` is passed. Missing pages then count as pages with no detections, and the output is marked partial.

| Metric | Definition |
|---|---|
| Precision, recall, F1 @ IoU 0.5 | One-to-one greedy matching. Predictions are taken in descending score order (stable sort); each takes its best still-unmatched ground-truth box (the first one on ties) and is a true positive if IoU ≥ 0.5. **Ported unchanged from the Phase 2 gate 3 scorer** (see §2.1) |
| F1 95% CI | Page bootstrap: 10,000 resamples with replacement, `random.Random(seed)`, seed **20261205** (the Phase 2 gate 3 seed). Percentile interval `[v[⌊0.025n⌋], v[⌊0.975n⌋−1]]`. Computed only for sets of at least 10 pages |
| mAP50, mAP50:95 | **COCO-style AP with 101-point interpolated precision.** Single class, area "all", maxDets 100, IoU 0.50:0.05:0.95. Ported from pycocotools `COCOeval` (`evaluateImg` and `accumulate`, including its tie-breaking and its `tp/(tp+fp+eps)` precision). **Not cross-checked against pycocotools**, because it is not installed on this host, and per the task it was not downloaded. The harness cross-checks automatically (`--cross-check-pycocotools`) where it is already installed |
| Mean matched IoU | Mean IoU of the 0.5 matches |
| No-edit page rate | Share of pages with equal counts, every box matched, and every matched IoU ≥ 0.75. A non-panel page with no predictions counts as no-edit |
| False positives per page | FP / pages |
| Missed-panel rate | FN / ground-truth boxes (= 1 − recall); also the number of pages with at least one missed panel |
| Non-panel false positives | On pages with no panel ground truth: predicted boxes per page, and the share of those pages with any prediction |
| Polygon IoU | Exact intersection of simple polygons (ear-clipping triangulation with convex clipping), over matched pairs where both sides are polygons |
| Paired ΔF1 (`compare`) | Candidate − baseline, using the same resampled page indices for both files (gate 3 `boot_diff`). The output includes the §4.3 F1 checks: non-inferiority (CI lower bound ≥ −0.01), an F1 reason to switch (ΔF1 ≥ 0.02 with the CI lower bound > 0), and group regression (any group with at least 10 pages dropping by more than 0.05 F1). Hard gates, polygon, operational and coverage clauses are outside this tool |

Results are reported per stratum (`clear` = primary, `ambiguous`), over all kept pages (diagnostic), and per test group within the primary stratum.

**mAP and constant scores.** mAP is threshold-free only when scores rank detections. When every prediction carries the same score, as with B0, the AP depends on page order (sorted SHA-256). The harness then warns that the mAP is not meaningful.

### 2.1 Verification of the harness

| Check | Result |
|---|---|
| Port consistency with Phase 2 gate 3 (`work/p3w6/tools/gate3_consistency.py`). Gate 3's own `iou`, `match`, `agg`, `boot_f1` and `boot_diff` were run against the harness on 120 randomized pages with score ties | Identical per-page TP/FP/FN, identical aggregates (max abs diff 0.0), and bit-identical F1 CI and paired ΔF1 CI |
| Oracle (ground truth fed back as predictions) on the real v2 test set | P = R = F1 = mAP50 = mAP50:95 = no-edit = 1.0. Counts 194 pages / 1,085 boxes / 25 non-panel pages match the split manifest |
| Partial file (5 pages removed) | Refused with exit 2 |
| Unit tests: `cd ai-service && /tmp/panel-reader-phase1-venv/bin/python -m unittest discover -s tests` | 153 tests OK, 1 skipped (the pycocotools cross-check, which runs only if pycocotools is installed). 20 of the tests are new: hand-computed P/R/F1, a hand-computed 101-point AP, per-IoU AP, greedy order, no-edit at 0.75, pixel versus normalized agreement, strata and groups, bootstrap determinism, paired ΔF1 and group regression, exact polygon IoU (including a non-convex case), and the validation refusals |

## 3. Baseline B0: structural detector (`structural/v1`)

**How it was produced.**
- The server was built from the current tree at commit `9301eb2`: `go build ./cmd/server`, binary sha256 `63cf8628…52ae1`.
- It ran with a separate, throwaway library (`~/panel-reader-eval/work/p3w6/b0/library`) on `127.0.0.1:18095`, with `PANEL_READER_AI_URL` unset, so only structural detection runs. The server was stopped afterwards.
- The 5 test books were imported as `comic` (LTR) through `POST /api/v1/comics`: one CBZ per book, containing the 194 kept pages as stored files.
- Every stored page was hashed and matched to its ground-truth page: 194/194, with 0 mismatches against the CBZ index map.
- The import-time frames were read through `GET …/frames`: 406 frames, all `source=detected`, `structural/v1`, rectangles, and enabled.

**What counts as a B0 prediction.** Following Phase 2 gate 3, B0 is every enabled detected frame, i.e. what the reader shows. That means 259 `panel` frames and 147 `full_page` frames. Structural frames have confidence 0, so every score is fixed at 1.0 and the original value is kept in `meta`. A diagnostic variant scores the `panel` frames only.

Predictions files (sha256):
- `b0_all_frames.jsonl`: `a7f67a39…902549`
- `b0_panel_frames_only.jsonl`: `43fc7a14…89a0`

Harness sha256: `e5505731…5129db`. Seed 20261205; 10,000 resamples.

### 3.1 Results: B0 primary (all frames)

| Set | Pages | GT | Pred | Precision | Recall | **F1 [95% CI]** | Mean IoU | No-edit | FP/page | Missed rate | Non-panel pred/page | mAP50 / 50:95* |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **clear (primary)** | 191 | 1,067 | 401 | 0.471 | 0.177 | **0.257 [0.189, 0.328]** | 0.856 | 0.105 | 1.11 | 0.823 | 3.24 (25/25 pages) | 0.097 / 0.066 |
| ambiguous | 3 | 18 | 5 | 0.600 | 0.167 | 0.261 (no CI, under 10 pages) | 0.804 | 0.000 | 0.67 | 0.833 | — | 0.101 / 0.056 |
| all kept | 194 | 1,085 | 406 | 0.473 | 0.177 | 0.258 [0.191, 0.327] | 0.855 | 0.103 | 1.10 | 0.823 | 3.24 | 0.097 / 0.066 |

\* Not meaningful: B0 has a constant score (see §2).

In the clear stratum, 140 pages miss at least one panel. Polygon IoU: no polygon pairs (box ground truth).

Per group, clear stratum:

| Group | Pages | GT | Pred | Precision | Recall | F1 [95% CI] | No-edit |
|---|---|---|---|---|---|---|---|
| Adventures Into Darkness | 33 | 198 | 37 | 0.054 | 0.010 | 0.017 [0.000, 0.046] | 0.000 |
| Alic1136 | 31 | 156 | 108 | 0.815 | 0.564 | 0.667 [0.498, 0.804] | 0.355 |
| Atomic Attack 05 | 36 | 145 | 136 | 0.581 | 0.545 | 0.562 [0.375, 0.732] | 0.194 |
| Buster Brown 001 | 35 | 141 | 64 | 0.250 | 0.114 | 0.156 [0.023, 0.304] | 0.057 |
| Dynamic Comics 01 | 56 | 427 | 56 | 0.071 | 0.009 | 0.017 [0.004, 0.035] | 0.000 |

### 3.2 Diagnostic: panel frames only (not the baseline)

Dropping the `full_page` frames:
- Clear stratum: P 0.684, R 0.164, F1 0.265 [0.190, 0.340], mean IoU 0.867, no-edit 0.178, FP/page 0.42.
- Non-panel pages: 2.68 predictions per page, with 44% of those pages getting any prediction.
- Paired ΔF1 (panel-only − all) = +0.007, CI [−0.005, +0.017]. Not a reason to switch.

### 3.3 Reading the B0 result

- **B0 is far below every proposed floor** (§4.2: P and R ≥ 0.90, F1 CI lower bound ≥ 0.85, no-edit ≥ 0.70, at most 1.0 non-panel prediction per page). It is a floor baseline, as intended. Any candidate that is non-inferior to B0 under §4.3 must still meet the floors.
- **Most of the loss comes from a fallback to a single full-page frame.**
  - On Dynamic Comics 01, B0 returns exactly one frame on every page (56 frames on 56 pages).
  - On Adventures Into Darkness it returns 37 frames on 33 pages.
  - Recall there is about 1%.
  - These books have no clean white gutters for the structural detector to find. Alic1136 and Atomic Attack 05, which have clearer gutters, reach F1 0.56–0.67.
- **Every non-panel page receives frames,** 3.24 per page. A `full_page` frame on a cover or text page counts as a false positive under the panel protocol.
- **Not comparable to Phase 2.** B0's Phase 2 score (F1 0.424 on Black Jack Vol 1) came from a different content type, ground truth and test set, so it cannot be compared with this score.

## 4. Candidates (C1 YOLO11s-seg, C2 RF-DETR Medium) and B1

**Aggregate numbers only.** Page images, crops and per-page outputs stay outside the repository. The full decision trace, the operational measurements and the release scope are in [MODEL_COMPARISON.md](./MODEL_COMPARISON.md); the identities and hashes are in [MODEL_RELEASE_MANIFEST.md](./MODEL_RELEASE_MANIFEST.md).

**Procedure.** One logged test read per candidate (`test-reads.log`, both at 2026-12-06T14:02:32Z), from the hash-verified lock records (`candidate-lock-c1.json` sha256 `826268ad…4edc`, `candidate-lock-c2.json` sha256 `3e75565a…1551`), under the frozen [pre-registration](./CANDIDATE_DECISION_PREREGISTRATION.md) (sha256 `9fbac979…aaf64c`). Same harness (`e5505731…29db`), seed 20261205, 10,000 page resamples. Both candidates were trained on DCM772 v2 train and valid only. Operating thresholds were chosen on valid: C1 score > 0.60, C2 score ≥ 0.63. B1 is the shipped Manga model at its shipped threshold 0.4, used out of domain and not retrained. B1's predictions file is the one read before the freeze.

### 4.1 Results, clear stratum (primary: 191 pages, 1,067 boxes, 25 non-panel pages)

| | B0 structural | B1 RF-DETR (Manga, out of domain) | **C1 YOLO11s-seg** | C2 RF-DETR Medium |
|---|---|---|---|---|
| Predictions | 401 | 1,115 | 1,057 | 1,067 |
| TP / FP / FN | 189 / 212 / 878 | 1,058 / 57 / 9 | 1,042 / 15 / 25 | 1,050 / 17 / 17 |
| Precision | 0.471 | 0.949 | 0.986 | 0.984 |
| Recall | 0.177 | 0.992 | 0.977 | 0.984 |
| **F1 [95% CI]** | 0.257 [0.189, 0.328] | 0.970 [0.957, 0.980] | **0.981 [0.972, 0.989]** | **0.984 [0.977, 0.990]** |
| Mean matched IoU | 0.856 | 0.963 | 0.982 | 0.978 |
| No-edit page rate | 0.105 | 0.764 | 0.869 | 0.848 |
| FP per page | 1.11 | 0.30 | 0.079 | 0.089 |
| Pages with a missed panel | 140 | 7 | 19 | 13 |
| Non-panel predictions per page | 3.24 | 1.40 | **0.00** | 0.28 |
| Non-panel pages with any prediction | 25 of 25 | 22 of 25 (0.88) | 0 of 25 | 5 of 25 (0.20) |
| mAP50 / mAP50:95 | not meaningful (constant score) | 0.979 / 0.949 | 0.970 / 0.964 | 0.980 / 0.965 |

C1 and C2 are not separable on F1 (paired ΔF1 C1 − C2 = −0.003, CI [−0.010, +0.004]); this comparison is diagnostic and bears on no decision, because C2 was not selected.

Per group, clear stratum, F1:

| Group (pages) | B1 | C1 | C2 |
|---|---|---|---|
| Adventures Into Darkness (33) | 0.946 | 0.977 | 0.982 |
| Alic1136 (31) | 0.981 | 0.987 | 0.981 |
| Atomic Attack 05 (36) | 0.973 | 0.979 | 0.986 |
| Buster Brown 001 (35) | 0.928 | 0.979 | 0.966 |
| Dynamic Comics 01 (56) | 0.991 | 0.982 | 0.992 |

Ambiguous stratum (3 pages, 18 boxes; reported only, no CI): F1 B1 0.850, C1 0.872, C2 0.833. All kept pages (194, diagnostic): F1 B1 0.968, C1 0.979, C2 0.982.

### 4.2 Paired comparisons (clear stratum, ΔF1 = candidate − comparator)

| Comparison | ΔF1 | 95% CI | Non-inferior (lower bound ≥ −0.01) | Reason to switch on F1 (ΔF1 ≥ 0.02 and lower bound > 0) | Group regressions (> 0.05 drop) |
|---|---|---|---|---|---|
| C1 vs B1 (decision-bearing) | +0.0114 | [−0.00001, +0.0237] | yes | no | none (worst: Dynamic Comics −0.0084) |
| C2 vs B1 (decision-bearing) | +0.0143 | [+0.0052, +0.0246] | yes | no | none (worst: Alic1136 −0.0006) |
| C1 vs B0 (recorded only) | +0.7237 | [+0.6532, +0.7921] | yes | yes | none |
| C2 vs B0 (recorded only) | +0.7266 | [+0.6558, +0.7952] | yes | yes | none |
| C1 vs C2 (diagnostic) | −0.0029 | [−0.0103, +0.0041] | flag false (lower bound −0.0103 < −0.01) | no | none |

The C1-vs-B1 interval lower bound is −0.00001, so C1's F1 advantage over B1 is not statistically established. Two candidates were each compared with B1 at 95% without correction (pre-registration §3), so the chance of a false "switch" is up to about twice the nominal rate.

### 4.3 Outcome of the rule

C1 satisfies every clause of the pre-registered rule and C2 does not. The clause-by-clause trace is in [MODEL_COMPARISON.md](./MODEL_COMPARISON.md) §2. **C1 is the only selected candidate.** This is a recommendation under owner decision 8's provisional thresholds, not a release approval.

### 4.4 Limits of these numbers

- 5 Golden-Age test books, 191 primary pages, and 25 non-panel pages. The non-panel figures rest on those 25 pages.
- Box ground truth only. Polygon IoU and reading order are not measured on this set.
- B1's training data was not audited (Manga109-s per its model card; overlap with DCM772 unverified).
- B1 was read once before the freeze; no threshold or setting of any model was changed after a test result was seen.
- A sha256 sidecar proves the pre-registration's integrity, not its time. It was not committed before the test read, so file times are the only timing evidence (pre-registration §7.1); they are consistent with the intended order (pre-registration 13:45 +0530, lock records 17:33, candidate reads 19:32). `test-reads.log` lists only the two candidate reads; the earlier B0 and B1 reads are not in it.

## 5. Reproduction

```bash
S=~/panel-reader-eval/datasets/dcm772/splits/v2
python ai-service/scripts/evaluate_detections.py score --holdout $S/holdout.json --ground-truth $S/split-manifest.json \
  --predictions <predictions.jsonl> --output <result.json> [--seed 20261205] [--resamples 10000] [--cross-check-pycocotools]
python ai-service/scripts/evaluate_detections.py compare --holdout $S/holdout.json --ground-truth $S/split-manifest.json \
  --baseline <B0.jsonl> --candidate <candidate.jsonl> --output <compare.json>
```

The B0 artifacts are kept outside the repository, under `~/panel-reader-eval/work/p3w6/b0/`:
- `imports.jsonl`, `cbz/page_map.json`, `server.log`;
- both predictions files, the `*.score.json` results, and `b0_all_vs_panelonly.compare.json`.

The export script is `work/p3w6/tools/export_b0.py`.
