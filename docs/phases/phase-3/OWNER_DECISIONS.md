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
