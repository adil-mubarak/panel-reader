# Phase 3 Candidate Decision Pre-registration (Western `comic`, DCM772 v2 test)

**Status:** PRE-REGISTERED, frozen 2026-12-06 by the system architect (task p3w7-prereg). It was written **before any candidate was scored on the test set**. Its integrity is checked with the sidecar `CANDIDATE_DECISION_PREREGISTRATION.md.sha256` (§7).

**Scope:** this document fixes how candidates C1 and C2 are chosen and scored, and the rule that decides whether either replaces the current state for content type `comic`. It does not adopt release criteria: the floors are still provisional (owner decision 8). The outcome of the rule is a **recommendation**, either "selected for integration" or "not selected". Release is a later, separate gate (§6.3).

[Evaluation methodology](./EVALUATION_METHODOLOGY_PROPOSAL.md) (§4.1–§4.3, which this document applies and amends for this decision) · [Model evaluation report](./MODEL_EVALUATION_REPORT.md) · [Owner decisions](./OWNER_DECISIONS.md) · [Kaggle training guide](./KAGGLE_TRAINING_GUIDE.md)

## 0. Facts at the time of freezing

These facts are stated as they were measured. The architect re-hashed every file listed here on 2026-12-06.

| Item | Value |
|---|---|
| Test set | `DCM772-test` v2. `holdout.json` sha256 `53aeee3fad7e48deaf4bc79a5e67f829e5df31a5bc1b48265f5b08536434c48c`. `split-manifest.json` sha256 `8dfd55e1423a541f8c427c0ebe734e435efe523c91ff25d8c3eaddcb3e8450f1`. Canonical test ground truth `a3463ba6022437add39cb831ef7a853580d38ba770846322a8ace4d07d41db91` |
| Primary stratum | `clear`: 191 pages, 1,067 boxes, 5 groups. 25 of the pages are non-panel pages |
| Harness | `ai-service/scripts/evaluate_detections.py`, version 1, sha256 `e55057317ed9521a864cb3c281527c80be8691610fc3ddd5cc54a6e5925129db` |
| B0 | `structural/v1`, all enabled frames. Predictions sha256 `a7f67a39f32237591a0b456835e8322ec2d67b210f9d57626d3090af91902549`. Clear stratum: P 0.471, R 0.177, F1 0.257 [0.189, 0.328] |
| B1 | `forkger/manga-panel-rfdetr@0f3e11d`, model sha256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`, 120,592,688 bytes, threshold 0.4 (the shipped Manga manifest). Used out of domain, not retrained. Predictions sha256 `ca3f4b396d70c533b5a882bfac8e4385b8c4c6532692cde54a1c2022c7966aa9`. Clear stratum: P 0.949, R 0.992, **F1 0.970 [0.957, 0.980]**, matched IoU 0.963, no-edit 0.764, FP/page 0.30, **non-panel 1.40 predictions per page (22 of 25 non-panel pages get at least one)**, mAP50 0.979 |
| B1 per group (clear stratum, F1) | Adventures Into Darkness 0.946, Alic1136 0.981, Atomic Attack 05 0.973, Buster Brown 001 0.928, Dynamic Comics 01 0.991 |
| B1 training data | Manga109-s, per its manifest and model card. No DCM772 page is known to be in it. This was **not verified** beyond the model card |
| Candidates (training on Kaggle) | C1: YOLO11s-seg, imgsz 1024, seed per run config. C2: RF-DETR Medium, resolution 576, seed 20261206. Both are trained on the DCM772 v2 train (432 images) and valid (122 images) splits only. Dataset archive sha256 `4e669ace1969299f56e3547a50b4e715cdae6b21ae71f6541e7644af5b8f8698`; leak check passed (decision 24) |
| Test reads so far | B0 (p3w6) and B1 (lead diagnostic, 2026-12-06). Neither model was trained or tuned on the test set. **No C1 or C2 output has been scored on the test set** |

## 1. Comparators

**Decision:** for clause 2 (non-inferiority) and clause 4 (group regression), the comparator is **B1 as shipped**. That means the predictions file `ca3f4b39…6aa9` above, at threshold 0.4. **B0 is a floor only.** A candidate is also run through `compare` against B0, and the result is recorded, but it does not bear on the decision.

Why B1 and not B0:
- Methodology §4.3 clause 3 lets a candidate that adds coverage for a new content type be compared against B0. That clause assumed no in-domain alternative existed. The B1 measurement shows that a model already in the repository reaches F1 0.970 on `comic` without retraining. Selecting a candidate on non-inferiority to B0 (F1 0.257) would accept a model up to about 0.70 F1 worse than an option already in hand. **For this decision, coverage of `comic` is therefore not a reason to switch by itself** (amending §4.3 clause 3, fourth bullet).
- B1 is a fixed artifact. Its model, threshold and predictions file are frozen and hashed, and the earlier test read did not tune anything. The B1 file is reused as it is; it is not regenerated.
- B1 is the realistic fallback (§5). The question this decision answers is "is a trained candidate better than enabling B1 for `comic`?", not "is a candidate better than nothing?".

The comparison is deliberately **not** made against a B1 with a re-tuned threshold. A diagnostic B1′ is allowed (§2.4), but it never changes the candidate decision.

## 2. What is scored: checkpoint, inference path, threshold

Each candidate has exactly **one** test read, of one frozen ONNX file at one frozen threshold. Everything in this section is decided on the train and valid splits only. **The test images, labels and scores are not opened until the lock record (§7.2) is frozen.**

### 2.1 Checkpoint

| Candidate | Checkpoint scored | Selection signal (the trainer's own, on valid) |
|---|---|---|
| C1 | `best.pt` and its export `best.onnx` (opset 17, static 1024) | Ultralytics fitness on the valid split |
| C2 | The checkpoint named in `provenance.json` `exportedFrom`: `checkpoint_best_total.pth`, falling back to `checkpoint_best_ema.pth` and then `checkpoint_best_regular.pth` after a deadline stop. Its ONNX export is the one in `c2/onnx/` | RF-DETR best-checkpoint tracking on the valid split |

Rules:
- The ONNX file's sha256 must equal `provenance.json` `onnx.sha256`. The dataset archive sha256 must equal `4e669ace…f8698`, and `leakCheck` must be `passed`. Otherwise that candidate is **not scored**.
- `last.pt`, `last.ckpt`, any other epoch, or a checkpoint picked by looking at test results is never scored. After resumes, the best checkpoint is the one tracked across the whole run.
- If the export failed on Kaggle, the export may be redone locally from the same best checkpoint. The checkpoint sha256 must match provenance, with opset 17 and the same settings. The local export command and output sha256 go into the lock record.

### 2.2 Inference path (fixed, not tuned)

- Inference runs in local ONNX Runtime CPU, using the repository pin (`onnxruntime==1.22.1`), on the exported ONNX file. It never uses PyTorch checkpoints or the Kaggle runtime.
- **C2** uses the Phase 2 reference pipeline (`ai-service/scripts/manga_panel_reference.py`), with C2's own manifest values: stretch to 576, Pillow 13.0.0 antialiased BILINEAR, ImageNet normalization, top-k as the exported model emits it, and no NMS. This is the browser contract B1 already uses, so a C2 score transfers to the browser path, subject to parity.
- **C1** uses an Ultralytics-equivalent pipeline: aspect-preserving letterbox to 1024 with pad value 114 and centered padding, RGB scaled to [0, 1], then class-agnostic NMS at IoU 0.7 with max_det 300 (Ultralytics defaults). Boxes are mapped back to page pixels.
  - Matching uses the **detection-head box**, not the bounding box of the mask.
  - The mask polygon may be emitted as `polygon` for the record. On this box-only test set it is not scored (`polygon_pairs = 0`).
- The panel class index is taken from the training class map recorded in the run config or provenance, never from test outcomes.
- **Pipeline sanity check (valid only).** Each pipeline is run on the valid split, and its mAP50 is compared with the last trainer-reported valid mAP50 for the selected checkpoint. A gap above 0.02 absolute is a pipeline bug, to be investigated on the valid split. Test is not touched until the gap is ≤ 0.02, or until the gap is explained in the lock record.
- The inference scripts are owned by AI/ML. They write harness JSONL in `normalized_page` or `pixels`, with a `detector` header carrying the model sha256 and threshold. Their sha256 goes into the lock record.

### 2.3 Operating threshold (valid only)

- **Where:** the valid split, all 122 images. Matching is the harness's IoU 0.5 one-to-one greedy match (`match` and `prf`, imported unchanged from the harness).
- **Grid:** score thresholds 0.05 to 0.95 in steps of 0.01.
- **Choice:** the threshold with the highest valid F1@0.5. Ties go to the lower FP per page, then to the **higher** threshold.
- **If the chosen threshold is 0.05 or 0.95:** it is recorded as a boundary choice and still used. The grid is not widened after the fact.
- **Fixed, not tuned:** NMS IoU, max_det and input size stay as stated in §2.2.
- **Tool:** a small valid-split threshold tool (owner AI/ML). It imports `evaluate_detections` and does not modify it, so the test harness hash stays `e5505731…29db`. If the harness itself must change, the new version must first reproduce the B0 and B1 test aggregates **bit-identically**, by recomputing from the existing prediction files, which needs no new test read. Its new hash then replaces the old one in the lock record.

### 2.4 Optional diagnostic B1′ (not decision-bearing)

B1 with a threshold chosen by the same §2.3 procedure on valid may be scored on test **once**, as a logged diagnostic. It informs the fallback decision (§5) only. It can never change whether C1 or C2 is selected.

## 3. Metrics and statistics

- **Tool:** the harness `score` and `compare` modes, as above. Seed **20261205** and **10,000** resamples, the same as for B0 and B1. The seed is not changed after any result is seen.
- **Primary stratum:** `clear` (191 pages). `ambiguous` (3 pages) and `all_kept` are reported but bear on no decision.
- **Decision-bearing metrics** (clear stratum):
  - P, R and F1 at IoU 0.5;
  - the F1 95% CI;
  - mean matched IoU;
  - the no-edit page rate;
  - non-panel predictions per page;
  - paired ΔF1 versus B1, with its CI;
  - per-group ΔF1 versus B1.
- **Reported only:** mAP50 and mAP50:95, FP per page, the missed rate, pages with a missed panel, the share of non-panel pages with any prediction, the comparison against B0, and every ambiguous and all-kept figure.
- **Not measurable on this set, and therefore not claimable:**
  - reading order, because DCM772 stores boxes in annotation order;
  - polygon IoU, because the ground truth is box only.
- **Multiplicity:** two candidates are each compared with B1 at 95%, without correction. The family-wise chance of a false "switch" is therefore up to about twice the nominal rate. This is accepted because a switch also needs the floors and a measured reason (§4). The same choice is disclosed in the report.

## 4. Decision rule for each candidate

Candidate C is **selected for integration** for `comic` only if every clause holds. This applies methodology §4.3 with the amendments marked ▲.

1. **Quality floors and licence.** Both are measured on the clear stratum.
   - Floors (§4.2):
     - P ≥ 0.90;
     - R ≥ 0.90;
     - F1 CI lower bound ≥ 0.85;
     - mean matched IoU ≥ 0.85;
     - no-edit ≥ 0.70;
     - non-panel predictions ≤ 1.0 per page.
   - Licence: acceptable for private use under owner decision 2. C1 is AGPL-3.0, and C2 is Apache-2.0 for the code, with DCM772 annotations under decision 16. The licence must be revisited before any sharing.
   - ▲ Browser parity and the end-to-end operational budgets are **release** gates (§6.3), not selection gates. Neither candidate has a browser path yet.
2. **Non-inferior to B1.** `compare --baseline B1 --candidate C`: the clear-stratum ΔF1 CI lower bound is ≥ −0.01.
3. **A measured reason to switch** (§4.1 below), at least one of the four.
4. **No group regression versus B1.** No test group with at least 10 pages (all five qualify) drops by more than 0.05 F1, per `compare` `perGroupPrimary`.
5. **Procedure fixed.** This document and the lock record are hashed before the test read (§7).

### 4.1 Reasons to switch, and how each is measured

| Reason | Threshold | Measurement | Owner |
|---|---|---|---|
| Quality | ΔF1 (C − B1) ≥ +0.02 **and** CI lower bound > 0 | Harness `compare`, as in §3. With B1 at 0.970, the largest possible ΔF1 is 0.030, so this reason is hard to reach by design | AI/ML (run), lead (verify) |
| Size | ONNX bytes ≤ 0.70 × 120,592,688 = **84,414,881 bytes**, measured with `stat -c %s` on the scored file. The other two operational metrics must not be worse than B1 by more than 10% | `stat` and sha256 of the scored ONNX | AI/ML |
| Latency | Warm model-forward p50 ≤ 0.70 × B1's, with p95 no worse than B1's | ONNX Runtime Web, WASM provider, same ORT version, Chromium and host as Phase 2 gate 4. Models are interleaved B1/C1/C2 within each browser launch; 3 launches; 5 warm-ups and 30 timed runs per model per launch. Inputs are fixed tensors at each model's native size, from 30 **valid** pages (no test images). Statistic: nearest-rank percentiles | Performance |
| Memory | Peak process-tree RSS delta during the first run ≤ 0.70 × B1's (PSS is reported as well) | The same launches and method as Phase 2 gate 4 | Performance |
| Polygon | — | **Not available in this decision.** The test set has no polygon labels. A polygon claim needs a polygon-labelled subset and its own pre-registration | — |
| Coverage | — | ▲ **Not a reason here** (§1) | — |

Limits of the operational measurement:
- It times the **model forward pass only**. C1's letterbox, NMS and mask decoding and C2's stretch resize run outside it. The model-only result supports **selection** only.
- Any operational reason must be confirmed end to end with the full Phase 2 gate 4 protocol before release.
- A candidate with no working ONNX Runtime Web session has the operational reasons marked **pending**. It cannot claim them.

### 4.2 Choosing between candidates

**If both C1 and C2 are selected:**
1. Run `compare --baseline C2 --candidate C1`.
2. If either candidate is better by ΔF1 ≥ 0.02 with the CI lower bound above 0, choose it.
3. Otherwise choose the candidate with more satisfied operational reasons.
4. If that is still tied, choose **C2**. Its licence is Apache-2.0, and it reuses the existing browser preprocessing and output contract, so no new letterbox, NMS or mask path is needed.

This step selects on the test set, so the report states it.

**If only one candidate is selected,** it is the recommendation. **If none is selected,** §5 applies.

## 5. If no candidate is selected

1. **No candidate is promoted.** The negative result is reported in `MODEL_EVALUATION_REPORT.md` §4 with every metric. A failed candidate may be re-scored on test only as a **changed model**: new training or a new checkpoint selected on valid. Each extra test read is logged with its reason (§7.3). Changing the threshold, NMS or seed after seeing test results is not allowed.
2. **The architect recommends a separate product decision: "enable B1 for `comic`".** It has its own evidence and gates, and it is not a consequence of this rule.
   - **Evidence on hand.** The B1 diagnostic above. B1 meets every quality floor except **non-panel predictions (1.40 per page against a 1.0 maximum)**, and that floor rests on only 25 pages.
   - The owner must decide:
     - whether to accept the non-panel miss;
     - whether to change B1's threshold for `comic`, which means choosing it on valid (§2.3), then a new logged test read and a per-content-type threshold in the manifest;
     - whether a non-panel guard is needed.
   - **Contract change (needs a design first).** The Go route rejects anything other than `manga` (`browser_detection_routes.go`, `invalid_content_type`). The frontend gates the feature to Manga in `App.tsx`, `FrameEditor.tsx` and `frames-api.ts`. The manifest has no content-type list.
     - Enabling `comic` is a public-contract change for both the backend and the frontend.
     - LTR reading order is already handled by Go's `sortDetectedPanels`.
     - Model identity, parity and the Phase 2 gate 4 numbers carry over unchanged, because the model is the same file.
   - **Risks.**
     - B1's training data was not audited. Overlap with DCM772 is unlikely (Manga109-s) but not verified.
     - The diagnostic comes from one test set of 5 Golden-Age books.
3. If the owner declines step 2, `comic` stays on B0. The B0 result is far below the floors, so it is reported as such.

## 6. Outputs and boundaries

### 6.1 What gets written
- **Score file per candidate**, outside the repository (`~/panel-reader-eval/work/<role>/p3/`):
  - `score` JSON;
  - `compare` JSON against B1;
  - `compare` JSON against B0;
  - the lock record and the inference-script hashes.
- **Report.** Aggregate numbers only go into `MODEL_EVALUATION_REPORT.md` §4. Page images, crops and per-page outputs never enter the repository.

### 6.2 What this decision does not touch
- It changes no stored data, API, manifest or frontend code.
- Candidate results never feed back into the training data or the split.

### 6.3 After a candidate is selected (release, not part of this rule)

Any shipping needs an agreed design covering:
- registry and manifest v2 (methodology §5);
- for C1, a browser preprocessing and NMS port with Phase 2 parity thresholds against its Python reference;
- the end-to-end gate 4 budgets;
- the backend content-type contract (§5 step 2, same change);
- the owner's licence confirmation.

## 7. Freeze and hash procedure

### 7.1 This document (stage A, now)
- `sha256sum CANDIDATE_DECISION_PREREGISTRATION.md > CANDIDATE_DECISION_PREREGISTRATION.md.sha256`, run in `docs/phases/phase-3/`. Check it with `sha256sum -c CANDIDATE_DECISION_PREREGISTRATION.md.sha256`.
- After freezing, the file is not edited. An amendment **before** the first candidate test read is a new file, `…_v2.md`, with its own sidecar, a reason, and the prior hash. After the first candidate test read, no amendment can change this decision.
- A sha256 proves integrity, not time. The strongest timestamp is a commit of this file and its sidecar before the test read. That needs the owner's approval, relayed by the lead. Without it, the order in §7.3's log, plus file mtimes, is the only timing evidence, and the report says so.

### 7.2 Lock record per candidate (stage B, after training and before its test read)

The lock record is `candidate-lock-<c1|c2>.json`, with a `.sha256` sidecar, under `~/panel-reader-eval/work/lead/p3/`. It contains:
- this document's sha256;
- the candidate ID;
- the `provenance.json` sha256;
- the checkpoint name and sha256;
- the ONNX sha256 and byte size;
- the inference-script and threshold-tool sha256;
- the class index;
- the threshold and the valid metrics at that threshold;
- the pipeline sanity gap (§2.2);
- the harness sha256, seed and resamples;
- the comparator file sha256s (B1 `ca3f4b39…6aa9`, B0 `a7f67a39…2549`).

The lead verifies the lock record and its sidecar **before** running the test inference.

### 7.3 Test-read log

Every test-set read is one line in `~/panel-reader-eval/work/lead/p3/test-reads.log`:
- UTC time;
- detector;
- predictions sha256;
- purpose (decision, diagnostic or resubmission);
- the lock-record sha256 where one applies.

The two reads before this freeze (B0 and B1) are entered first, as they were taken.
