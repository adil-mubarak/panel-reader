# Phase 3 Owner Decisions

Recorded by the lead orchestrator from the project owner's answers on 2026-12-05. These answer the decisions in [EVALUATION_METHODOLOGY_PROPOSAL.md](./EVALUATION_METHODOLOGY_PROPOSAL.md) §6.

| # | Decision | Answer |
|---|---|---|
| 1 | Content-type priority | **Western comics (`comic`, LTR) first.** Manga keeps the Phase 2 RF-DETR incumbent (B1). |
| 2 | Distribution intent | **Personal use only.** Models and data are not redistributed. Research-only or non-commercial dataset licenses, and AGPL-3.0 tooling, are acceptable for private use, provided the license terms for private use are followed. Revisit this decision before any sharing. |
| 3 | Label authority | **AI-produced test labels, with the owner auditing a stratified random 20%.** If audited count agreement falls below 95%, the whole set is re-reviewed. |
| 4 | Training compute | **No Kaggle account yet.** The owner will create one; preparation continues meanwhile. Claude never handles Kaggle credentials. |

## Defaults taken by the lead orchestrator (owner may override)

| # | Decision | Default |
|---|---|---|
| 5 | Black Jack ground truth | Test-only, as Manga stratum `BJ-v1` |
| 6 | Hosted Roboflow baseline (B2) | Not evaluated, because no pages are uploaded to hosted providers |
| 7 | Owner library pages | Not used for test or training until the owner approves |
| 8 | Thresholds and decision rule (§4.2, §4.3) | Provisional; reported against, but not yet adopted as release criteria |
| 9 | Model registry location | Repository root `models/registry.json`, pending architect detail before a second browser model is added |

## Data acquisition (owner answers, 2026-12-05)

| # | Decision | Answer |
|---|---|---|
| 10 | Dataset downloads | **Approved:** DCM772 and Comiman, both into `~/panel-reader-eval/datasets/` (outside the repository; never committed). **Not approved:** CoMix and COMICS. |
| 11 | eBDtheque | Skipped. The test set is built from held-out DCM books instead. |

Lead-orchestrator plan, following the research report:
- **Splitting:** split by book across all DCM-derived sources, because the same scans recur across datasets.
- **Candidates:** train both YOLO11-seg (the brief's baseline; private use only, under AGPL-3.0) and RF-DETR (Apache-2.0).
- **Selection:** a candidate is selected only by the pre-registered decision rule.

## Export label policy (owner answers, 2026-12-05)

| # | Decision | Answer |
|---|---|---|
| 12 | `full_page` frames in training exports | **Not labeled as panels.** Only `frame_type = panel` frames become class 0. |
| 13 | `manually_corrected` pages that were not approved | **Not exported.** Only `approved` pages are exported; approval is the deliberate correctness signal. |
| 14 | Approved pages whose enabled frames are all non-panel (for example only `full_page`) | **Skipped** with reason `no_panel_frames`, not exported as empty negatives, because a splash page contains a panel. Pages with no enabled frames are exported as explicit negatives. (Lead default, following decision 12.) |
| 15 | DCM772 image source | **Accepted** (lead): `github.com/nhuvan/dcm772` at `a0f1971a…`. It is the first author's account: commits carry his `univ-lr.fr` email, and the account hosts the related FGC competition repo. All 781 files match their git blob hashes. The annotations come from the official `gitlab.univ-lr.fr/crigau02/dcm-dataset` with TLS verified. |
| 16 | DCM772 annotations (no license stated) | Used for **personal use only**. **[LEGAL] Must be revisited before any sharing** of data or derived models. |
| 17 | Role of Comiman | **Weak pre-training only, if used at all.** Its labels are heuristic, and it is mostly 19th-century caricature (a domain mismatch). It is never used for test or validation. DCM772 (27 books, 772 pages, human panel boxes) is the core Western dataset, re-split **by book**, because its original split is per page. |
| 18 | DCM772 test-set size | v1 (6 groups, 35% of kept pages) is **superseded before any model run** and kept on record. **v2** is pre-registered with a page-share cap of 20–30% and at least 5 groups and 100 kept pages. The reason is size only: training data is scarce, and v1's group-count cap drew the two largest books. No model output existed for either draw. (Lead.) |
| 19 | Unframed vignettes (D3) | Flagged pages form a separate **ambiguous stratum**, reported but not decision-bearing. The primary test score uses unflagged pages only, following the Phase 2 clear/ambiguous precedent. (Lead.) |
| 20 | DCM772 omissions and splash inconsistencies (D1/D2) | **Excluded** from training and test, by the recorded page review. Relabeling is optional later work. (Lead.) |
| 21 | Owner audit of the DCM772 v2 test labels | **Passed** (2026-12-05). The owner reviewed the 38 audit overlays (20% of the 191 clear test pages, seeded selection) and reported all of them correct: 38/38, at least 95% required. This includes DCM772's handling of captions outside a frame, as on A001. The v2 test labels are accepted as ground truth. |
| 22 | Kaggle credentials | The owner stored a regenerated API token in `~/.kaggle/access_token` (mode 600). It is never copied into the repository, documents, memory or agent messages. Each upload to Kaggle needs owner approval. |
| 23 | Kaggle plan (KAGGLE_TRAINING_GUIDE.md A1–A8) | **Approved by the owner (2026-12-06).** Steps: (A1) upload DCM772 v2 train+valid as a private dataset; (A3, A4) 1-hour smoke runs for C1 YOLO11s-seg and C2 RF-DETR Medium; (A5, A6) full runs **only if both smoke runs succeed**; (A7) resumes; (A8) download the outputs to `~/panel-reader-eval`. Pretrained COCO starting weights are downloaded on Kaggle only. The test split never leaves the host. The lead reports after each step. |
| 24 | Kaggle execution log | 2026-12-06: (A1) private dataset `adlmbrk/dcm772-v2-trainval` created and ready. Archive sha256 `4e669ace…f8698`; 554 images, 0 holdout overlap, checked independently by the lead. (A3, A4) smoke kernels `adlmbrk/panel-reader-c1-yolo11-seg` v1 and `adlmbrk/panel-reader-c2-rfdetr` v1 pushed: private, T4 GPU, 1-hour limit. |
| 25 | Smoke-run fix | 2026-12-06: the C2 smoke v1 failed at pip, because `onnx==1.17.0` has no Python 3.13 wheel on the Kaggle image. The C1 v1 run would have failed the same way. The pins were changed to `onnx==1.20.1` (both) and `ultralytics==8.3.230` (C1); the exports stay at opset 17, and the reason is recorded in KAGGLE_TRAINING_GUIDE.md. C1 smoke v2 was pushed. The C2 smoke v2 push is retried until a GPU slot frees up, because Kaggle limits batch GPU sessions to 2. |
| 26 | Smoke runs passed, so the full runs were started | 2026-12-06: smoke v2 for C1 (1 epoch, 0.09 GPU-h) and C2 (4 steps, 0.04 GPU-h) completed end to end: install, GPU, leak check, training, checkpoints with sha256, opset-17 ONNX export (both load in ONNX Runtime 1.22 locally) and provenance. The smoke metrics are not meaningful. Under decision 23, the full runs (A5: C1 at 16,200 s; A6: C2 at 18,900 s) were pushed. |
| 27 | Full runs | 2026-12-06: C1 full = `panel-reader-c1-yolo11-seg` v3 (pushed about 13:38). C2 full = `panel-reader-c2-rfdetr` v3 (pushed 13:59, after the owner cancelled the stale queued C1 v1 that held a GPU session). |
| 28 | Full runs completed | 2026-12-06: C1 v3 trained 150 epochs (1.23 GPU-h; valid box mAP50 0.985, P 0.974, R 0.963; ONNX exported). C2 v3 early-stopped at epoch 31 after no improvement over 15 records (0.40 GPU-h; best EMA mAP 0.937; ONNX exported). Outputs are in `~/panel-reader-eval/work/kaggle/out/full-v3-*` (A8). Total GPU use about 1.8 h. |
| 29 | Single test read and decision rule | 2026-12-06: the lead ran one logged test read per candidate, from the hash-verified lock records. On the clear test stratum (191 pages), F1 was B1 0.970, **C1 0.981**, **C2 0.984**. ΔF1 versus B1 was C1 +0.011 (CI −0.000…+0.024) and C2 +0.014 (CI +0.005…+0.025). Both are non-inferior with no group regression, and neither reaches the +0.02 quality reason. Non-panel predictions per page: B1 1.40, C1 0.00, C2 0.28. Operational measurement (ORT Web WASM, forward pass only, valid inputs): C1 is 40,774,824 B (size reason holds), with RSS Δ 0.55× B1 (memory reason holds) and p50 latency 1.066× B1 (within +10%). C2 has no operational reason. **C1 is the only selected candidate.** |
| 30 | C1 approved for Western comics | **Approved by the owner (2026-12-06).** C1 (YOLO11s-seg) becomes the browser model for the `comic` content type. **Manga keeps B1**, because C1 was not evaluated on Manga. B1 stays available as the rollback. Release still needs the §6.3 gates: a design for the `comic` contract change, browser parity for C1's letterbox, NMS and mask path, end-to-end performance, and an AGPL-3.0 licence review before any sharing (personal use only, decision 2). |
| 31 | MODEL_REGISTRY_DESIGN §7 answers | 2026-12-06. **Owner:** Q2: the `comic` rollback target is **`server` only**; B1 is not added for `comic`. Q6: the app with C1 stays **localhost-only (personal use)** until an AGPL-3.0 and DCM772 licence review is done; no hosting of `frontend/dist` with C1 beyond localhost. **Lead:** Q1: box-only C1 is accepted, so the mask-path parity gate in decision 30 is N/A and polygons are later work. Q3: identity `panel-reader/comic-panel-yolo11s-seg`, revision `a06a192`. Q4: per-content-type provider preference keys. Q5: keep the 2.0 aspect bound for C1. |
| 32 | Empty browser result on a page that already has frames | **Option (a) chosen by the owner (2026-12-07).** When the browser model finds no panels on a page that already has frames, the Go route's `409 empty_candidates` is shown as "No panels found on this page with <model>; your existing frames were kept." The existing frames stay in the editor. This is a frontend-only change (`App.tsx`, and `isEmptyResultKeptFrames` in `frames-api.ts`, with a test in `tests/frames-api.test.ts`). The API and the Go rejection are unchanged. Background: the end-to-end measurement hit this on 2 of 30 valid pages at C1's 0.6 threshold (see [MODEL_RELEASE_MANIFEST.md](./MODEL_RELEASE_MANIFEST.md) and [PHASE_3_COMPLETION_REPORT.md](./PHASE_3_COMPLETION_REPORT.md)). |
