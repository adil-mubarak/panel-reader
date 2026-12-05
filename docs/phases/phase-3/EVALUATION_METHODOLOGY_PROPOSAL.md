# Phase 3 Evaluation Methodology and Baseline Proposal

**Status:** PROPOSAL for owner approval. Nothing in this document is an agreed release criterion. Every threshold is marked **PROPOSED**. No model was trained, downloaded, or evaluated to write this document.

[Documentation index](../../README.md) · [Phase 2 completion](../phase-2/PHASE_2_COMPLETION_REPORT.md) · [Phase 2 quality report](../phase-2/QUALITY_REPORT.md)

Labels used below:
- **CURRENT** means verified in the repository at the time of writing.
- **PROPOSED** means a recommendation that needs an owner decision.

## 1. Starting facts (CURRENT)

- **No trained panel model exists.**
  - `ai-service/yolo11n-seg.pt` is the generic Ultralytics COCO checkpoint. It has no panel class.
  - The local YOLO path in `ai-service/app/main.py` loads `PANEL_MODEL_PATH` (default `/models/comic-panel-seg.pt`), which is not present.
- **Deployed detectors:**
  - The server default is the structural detector (`structural/v1`), or the hosted Roboflow hybrid when a provider is configured.
  - The opt-in, Manga-only, box-only browser model is `forkger/manga-panel-rfdetr` @ `0f3e11d`, SHA-256 `38d42cd9…7a29`.
- **Training data is effectively absent.** The owner library holds 1 comic: 29 LTR `comic` pages, of which 1 is approved and 1 manually corrected.
- **The training export leaks by construction.**
  - `GET` export (`backend/internal/app/review_routes.go`) writes **one ZIP per comic** (`images/page-NNNN.*`, `labels/page-NNNN.txt`).
  - `ai-service/prepare_approved_export.py` shuffles those pages at random (`random.Random(seed)`) into 80/10/10 train/valid/test splits.
  - Every split therefore comes from the same comic. Adjacent pages share artist, layout style, and often content, so test scores are inflated.
- **Phase 2 Manga ground truth** comes from *Give My Regards to Black Jack*, Japanese volumes 1 and 7: 103 pages, of which 71 are clear pages carrying 250 panels.
  - The labels are box-only, AI-produced, and AI-adjudicated. There is no human audit and no reading-order labels.
  - Vol 7 clear pages were used to choose the resize variant. Gate 3 was reported on Vol 1.
  - The data is held under `~/panel-reader-eval`, outside the repository.
- **Model identity is pinned in three places:**
  - `PINNED_MANGA_PANEL_MODEL` in `frontend/src/reader/inference/manifest.ts`.
  - The Go constants in `backend/internal/app/browser_detection_routes.go`.
  - The served `frontend/public/models/manga-panel-rfdetr.v1.json` (`schema_version: 1`, single URL constant).
  - `browser_detection_identity_test.go` checks that Go and the manifest agree.
  - Persisted frames carry `modelVersion = browser/<id>@<rev>+sha256:<sha>`.

## 2. (a) Baseline definition (PROPOSED)

A **baseline** is a frozen, reproducible record of an incumbent detector's measured performance, defined per **content type** (`manga`, `comic`, `webtoon`). It is not a single model. A baseline record contains:
- the model identity (ID, revision, artifact SHA-256), runtime and version, preprocessing contract, and operating threshold;
- the test-set version (§3) and scoring-script hash;
- the metric values (§4) and the date.

A candidate is always compared against the baseline for the same content type and the same test-set version.

| ID | Detector | Content types | Role | Notes |
|---|---|---|---|---|
| B0 | Structural `structural/v1` (Go) | all | **Mandatory floor baseline** | Always available, deterministic, local. Phase 2 measured F1@0.5 = 0.424 on Black Jack Vol 1 |
| B1 | Browser RF-DETR `forkger/manga-panel-rfdetr@0f3e11d` | manga | **Incumbent for Manga** | Phase 2 measured F1@0.5 = 0.984 on Black Jack Vol 1 (one title, AI ground truth). Not applicable to `comic`/`webtoon`: run as an out-of-domain diagnostic only, never as an incumbent |
| B2 | Hosted Roboflow hybrid | all (when configured) | Optional baseline | Requires uploading pages to a hosted provider and a provider key. Evaluate only with explicit owner consent; otherwise report "not evaluated" |
| — | `yolo11n-seg.pt` (COCO) | — | **Not a baseline** | Has no panel class. Zero-shot COCO output is meaningless for panels |
| C* | YOLO-seg (or other) trained on project data | per training data | **Candidate**, not baseline | Becomes the incumbent only by passing §4.3 |

The incumbent for each content type is B1 for Manga and B0 for comic and webtoon, unless B2 is evaluated and is better. When a candidate is promoted, its baseline record becomes the new incumbent record. The old records are kept, never overwritten.

## 3. (b) Fixed test-set policy (PROPOSED)

1. **Split by series/title, never by page or volume.**
   - Every page of a title, across all volumes, editions, and scans, goes to exactly one of train, validation (selection), or test.
   - Split keys are title-level IDs assigned in a dataset manifest. They are not comic IDs, because one title may be imported as several comics.
2. **One frozen test set per content type, versioned.**
   - Each test set is recorded as `TESTSET-<type>-vN`: a manifest of page image SHA-256s, the ground-truth file hash, the label protocol, and the stratum assignments.
   - A frozen test set is never used for training, threshold tuning, preprocessing choices, or model selection; all of those use the validation split.
   - Each candidate decision reads the test set once. Additional reads are logged in the pre-registration.
   - A new version is created only to add data or fix labels. Both versions are reported until the old one is retired.
3. **Leakage controls.**
   - Detect duplicate pages across splits by perceptual hash.
   - Exclude from the test set any title known to be in a candidate's training data, such as Manga109 titles for RF-DETR. For public models with unknown training data, record the risk.
   - Never use model output, including RF-DETR pseudo-labels, as test ground truth.
4. **Minimum size**, carried over from Phase 2 and still PROPOSED:
   - at least 100 pages per content type, from at least 5 titles and at least 3 artists or publishers, with no more than 25 pages per title;
   - each layout stratum (regular grid, bleed/borderless, irregular/diagonal, spread, non-panel) reported separately;
   - until this is met, results are labeled **provisional**.
5. **Reusing the Black Jack ground truth.** It may be reused as Manga test stratum `BJ-v1`, under these conditions:
   - The title becomes **permanently test-only**: it is never used for training or fine-tuning. If the owner prefers to train on it, it must be removed from every test set and replaced.
   - Vol 1 and Vol 7 stay together in the same split, since they are the same title. Vol 7 influenced only the RF-DETR resize choice and is clean for new candidates. The RF-DETR incumbent's Vol 7 score is marked "selection-influenced".
   - The labels are tagged `AI-GT, unaudited`. Before any **promotion decision** rests on BJ-v1, a human audits at least 20% of pages, stratified. If audited count agreement falls below 95%, the whole set is re-reviewed.
   - It counts as **one title**. It cannot satisfy the diversity minimum alone.
   - It is box-only, so it cannot score polygon quality. Polygon ground truth must be added for an irregular-panel subset before any segmentation model is compared on geometry.
   - It has no reading-order labels. Reading-order accuracy stays "not measured" until order labels are added.
6. **Owner library pages** (29 LTR `comic` pages) may form a `comic` test stratum only with owner approval. They are too few to stand alone and are the only owner-labeled pages. Because there is so little data, every page assigned to test is unavailable for training. **PROPOSED:** fix the test sets first, then source training data from other titles.
7. **Fix the export split.** Replace the page-level random split with a title-grouped split. Pages from one export ZIP (one comic) must all go to the same split, and a multi-export merge must respect title keys. The owner is AI/ML, with the design reviewed by the architect before implementation. Until it is fixed, results from `prepare_approved_export.py` test splits must not be reported as held-out performance.

## 4. (c) Metrics and decision rule

### 4.1 Metrics (all computed per content type, per stratum, and overall)

| Group | Metric | Applies to |
|---|---|---|
| Detection at the operating point | Precision, recall, and F1 at IoU ≥ 0.5, one-to-one, predictions in descending confidence (Phase 2 protocol); page-level bootstrap 95% CI (10,000 resamples, fixed seed) | all models |
| Threshold-free | mAP50 and mAP50:95, COCO-style with 101-point interpolation | all models with scores |
| Errors | Missed rate = 1 − recall; pages with at least one missed panel; false positives per page; predicted boxes per non-panel page | all |
| Geometry (box) | Mean IoU of matched pairs; no-edit-needed page rate (count equal and every pair IoU ≥ 0.75) | all |
| Geometry (polygon) | Mean polygon IoU of matched pairs (exact polygon intersection in normalized page space); boundary F-score at a tolerance of 0.5% of the page diagonal; measured on the polygon-ground-truth subset | **all models**: box-only models are scored by treating their rectangle as a polygon, so the geometry a reader would show is compared fairly |
| Reading order | Fraction of fully matched pages where the Go `sortDetectedPanels` order equals the ground-truth order | all, once order labels exist |
| Operational | Artifact bytes; cold init; warm p50/p95 latency; peak memory; failures over 30 runs. Browser models use the Phase 2 protocol (WASM baseline). Server models use the same statistics on the server CPU | all |
| Legal | Weight license; training-data license and attribution; compatibility with how the model is distributed | gate, not a score |

Ultralytics YOLO code and weights are generally distributed under AGPL-3.0, unless an enterprise license applies. Shipping a YOLO-seg model in the browser bundle, or as part of a distributed app, has obligations that the owner must accept before any YOLO candidate can be promoted. This is not a legal opinion. The Research Analyst should verify the exact current terms.

### 4.2 Thresholds (PROPOSED)

Absolute floors for any detector to be offered to users:

| Metric | Threshold |
|---|---|
| Precision@0.5 | ≥ 0.90 |
| Recall@0.5 | ≥ 0.90 |
| F1 CI lower bound | ≥ 0.85 |
| Mean matched IoU | ≥ 0.85 |
| No-edit-needed page rate | ≥ 0.70 |
| Non-panel predicted boxes | ≤ 1.0 per page |
| Reading order, once measurable | ≥ 0.90 |
| Browser budgets (Phase 2 gate 4) | Download ≤ 128 MiB; warm p50 ≤ 6 s and p95 ≤ 10 s (WASM, minimum-spec device); peak memory ≤ 1 GiB |
| Server budget | p95 ≤ 5 s per page on the reference server CPU |
| Polygon claim | Seg models only: mean polygon IoU on the irregular subset ≥ 0.85 **and** better than the incumbent's rectangle-as-polygon by ≥ 0.05, with CI above 0. Otherwise the model may ship but must not claim polygon benefit |

### 4.3 Decision rule (PROPOSED, pre-registered before each test-set read)

Candidate C replaces or augments incumbent I for content type T only if all of the following hold:
1. **Hard gates pass.** License approved, §4.2 floors met, and the operational budgets met. Browser candidates must also pass the Phase 2 parity thresholds against their reference implementation.
2. **Non-inferior overall.** Paired page-level bootstrap ΔF1 (C − I) has a 95% CI lower bound of at least −0.01.
3. **There is a reason to switch**, meaning at least one of:
   - ΔF1 ≥ +0.02 with CI above 0;
   - Δ(polygon IoU on the irregular subset) ≥ +0.05 with CI above 0;
   - at least 30% better size, latency, or memory with ΔF1 CI lower bound ≥ −0.01;
   - coverage of a content type the incumbent does not support. In this case clause 2 compares against B0.
4. **No stratum regression.** No title or layout stratum with at least 10 pages drops by more than 0.05 F1.
5. **The procedure is fixed in advance.** The rule, test-set version, seeds, and scoring-script hash are hashed before scoring, following the Phase 2 practice.

The test set is never used to tune C. If C fails, a re-submission requires a changed model, and the extra test read is logged.

## 5. (d) Model versioning, manifest, and rollback (PROPOSED, compatible with the current code)

These rules keep the current code working:
- The v1 manifest file, `validateMangaPanelManifest`, the `PINNED_MANGA_PANEL_MODEL` pin, the Go constants, and the request body stay valid. The existing RF-DETR entry becomes the first entry of the registry described below; its file and behavior are unchanged.
- The persisted `modelVersion` format `browser/<id>@<rev>+sha256:<sha>` is unchanged. Every existing frame stays attributable.
- Identity stays pinned **in code**, not in served configuration (security finding F4). A served manifest may only select among identities the build already pins.

Proposed changes:
1. **A single checked-in model registry** with one entry per model:
   - Each entry records `modelId`, `revision`, `sha256`, `sizeBytes`, `file`, `manifestPath`, `family` (`rfdetr-box` or `yolo-seg`), `outputGeometry` (`box` or `polygon`), `contentTypes`, and `status` (`active`, `deprecated`, or `revoked`).
   - The TypeScript pin list and the Go allowlist are both derived from it, by code generation or by a test that compares both to the registry. This extends `browser_detection_identity_test.go` and the frontend contract test to every entry.
   - The file location is an owner and architect decision. A repository-root `models/registry.json` avoids frontend/backend coupling.
2. **Manifest schema v2**, for new models only:
   - It adds `family`, `content_types`, `output_geometry`, and an explicit `preprocessing.resample` discriminator (for example `pil_bilinear_aa`, the discriminator the p2 resample review called for).
   - Each family has its own validator. The v1 validator stays for the RF-DETR entry.
   - Manifests are served per model at `/models/<slug>.v<schema>.json`. Caches stay keyed by SHA-256.
3. **Selection.**
   - At most one `active` model per content type is offered by default. The user may pick any `active` model allowed for the page's content type.
   - Server detection remains the default, and the Manga-only gate of the current model is kept per entry.
4. **Go route.**
   - The single-identity check becomes a registry lookup. The route rejects identities that are revoked or unknown, and rejects content types outside the entry's list.
   - Box-family entries keep today's body. Polygon candidates need a **new, versioned request field** (for example `geometry: "polygon"` with a bounded vertex count and validation like the existing polygon rules).
   - That polygon field is a public API contract change. It is designed only when a seg candidate has passed §4.3, not before.
5. **Rollback.** Rollback is a registry status change plus a redeploy. This is a local-first app, so there is no remote kill switch.
   - **deprecated:** not offered in the UI. Go still accepts submissions for one release, so in-flight clients don't fail.
   - **revoked:** Go rejects submissions. Existing frames are kept, never rewritten, and are flagged `review_recommended` through the existing detection report.
   - The worker deletes cached bytes whose SHA-256 is not pinned.
6. **Server-side models** (`ai-service` local YOLO):
   - The service reports the SHA-256 of the loaded weights in `modelVersion`.
   - Go accepts only allowlisted weight hashes, from the same registry with `runtime: server`.
   - This changes the AI-service response contract and is designed together with AI/ML and Backend.

## 6. (e) Data-sourcing options and owner decisions

Licenses and availability below were **not verified** in this task, and no data was downloaded. The Research Analyst must verify each option before use.

| Option | Content type | Strengths | Risks / unknowns |
|---|---|---|---|
| Owner library, labeled in the editor and approved | comic (today) | Most relevant; already supported by export | Very slow (2 pages so far); personal-use rights may not allow distributing a trained model |
| Openly licensed titles (for example Black Jack's free secondary-use terms) | manga | Rights may allow ML use | Black Jack is reserved for testing (§3.5); the terms for training and redistributing the resulting model need checking |
| Manga109 / Manga109-s | manga | Large, with panel boxes | Application-based license, restricted use; overlaps RF-DETR's training data, so those titles must be excluded from tests |
| Public-domain Western comics (for example Golden Age scans) and academic comic datasets with panel annotations, some with polygons | comic | Diversity; possible polygon ground truth | Dataset licenses are often academic-only; label quality is unknown |
| Community datasets (for example Roboflow Universe projects) | mixed | Quick to obtain | Mixed licenses and quality; duplicate and leakage risk |
| Model-assisted labeling (RF-DETR or structural pre-labels, corrected by a human) | any | Speeds up labeling | Anchoring bias. **Training data only, never test ground truth** |
| Synthetic page composition | any | Cheap pre-training | Domain gap; must not be used for evaluation |
| Webtoon | webtoon | — | No known suitable public set; likely requires owner labeling |

**Owner decisions required:**
1. **Content-type priority** for Phase 3: Manga, Western comic, or webtoon.
2. **Distribution intent.** Will trained models be shared or bundled? This determines which data and model licenses are acceptable, including AGPL for Ultralytics.
3. **Label authority.** Is AI-produced ground truth acceptable for test sets with a 20% human audit, or is full human labeling required? Who performs the audit?
4. **Black Jack** stays test-only, or moves to training and is replaced in the test set.
5. Whether the **hosted Roboflow baseline (B2)** may be evaluated. That requires uploading pages.
6. Whether owner library pages may be used for test, for training, or for neither.
7. Approval of the §3 minimum test-set size, the §4.2 floors, and the §4.3 decision rule. Optionally, a training-data target; a rough, unvalidated planning estimate is a few hundred labeled pages across at least 10 titles before a first fine-tune is worth evaluating.
8. A labeling-time budget and whether polygon ground truth is wanted. Polygon labels cost more but are required to justify any segmentation model.
9. The registry location and the schema v2 rollout (§5), before any second browser model is added.

## 7. Affected files if approved (no changes made)

| File or area | Change | Owner |
|---|---|---|
| `ai-service/prepare_approved_export.py` | Title-grouped split | AI/ML |
| Evaluation harness (new, outside the repository or under `ai-service/scripts/`) | §4 metrics, bootstrap, pre-registration hashing | AI/ML with QA |
| `frontend/src/reader/inference/manifest.ts`, `backend/internal/app/browser_detection_routes.go`, identity tests, new registry file | §5 registry, validators, allowlist | Frontend, Backend |
| `ai-service/app/main.py` and `backend/internal/app/external_detector.go` | Server model hash reporting and allowlisting | AI/ML, Backend |
| Documentation (API, manifest spec, README) | Updated when implemented | Documentation |

An ADR is recommended for §5 (registry and schema v2) and for §3.7 (the export split), because both are contract or data changes.

## Addendum: export contract (p3w2)

**Status:** Architect review of the AI/ML group-split implementation (uncommitted), plus the PROPOSED export-contract additions for Backend. Owner decisions 12 (only `frame_type = panel` frames become class 0) and 13 (only `approved` pages are exported) are applied. **MUST** means required before Phase 3 training or evaluation data is produced. **LATER** means deferred.

### A1. Group-split review (`prepare_approved_export.py`, `validate_dataset.py`, [DATASET_SPLIT_SPEC.md](./DATASET_SPLIT_SPEC.md))

**Approved as designed.** The following parts meet §3.1/§3.3/§3.7:
- whole-group assignment with a deterministic sorted, seeded shuffle and greedy fill;
- a minimum group count enforced before any write;
- `--group-map` for title-level keys;
- rejection of cross-group byte-identical pages;
- limits on untrusted ZIPs;
- output-deletion safety;
- a `split-manifest.json` v2 that records groups and hashes;
- validator rejection of legacy page-level datasets.

Required changes:

| # | Change | Priority | Why |
|---|---|---|---|
| S1 | **Frozen test set.** Add `--holdout <file>`: a versioned list of group IDs pinned to `test`, plus page SHA-256s that must never appear in `train` or `valid`. Pinned groups are not reshuffled. New groups fill only `train` and `valid`. Fail if a holdout SHA-256 appears in `train` or `valid`. Record the holdout file hash in `split-manifest.json`. With an external test set such as `BJ-v1`, run with `--test-fraction 0` and list that set's page hashes | **MUST** | Today, adding one comic reshuffles every split, so test membership changes between runs. That violates §3.2. The page-hash list also guards the external test sets against leaking into training |
| S2 | **Consume export manifest v2 (A2).** Reject exports without `schemaVersion ≥ 2` and `classPolicy == "panel-only/v1"`. Reject any page whose `reviewStatus` is not `approved` or whose `orientation` is not 1, as defense in depth on top of Go. Copy per-label provenance and `contentSha256` into `split-manifest.json` | **MUST** | Pre-v2 exports label `full_page`/`focus`/`speech`/`object` frames as class 0, which decision 12 forbids. The tool cannot tell old exports from new ones without the version marker |
| S3 | **Default group key.** When the export carries `seriesKey` (A3, LATER), group by it by default. Until then, grouping by `comicId` must print a warning, and `split-manifest.json` must record `groupKeyWarning: "comicId is not a title key; multi-volume titles may leak"` | MUST (warning) / LATER (seriesKey) | §3.1 requires title-level splits. `comicId` is a random per-import ID |
| S4 | Warn when a held-out split's actual page fraction is more than 2× the requested fraction (a dominant group) | LATER | Already recorded in `actualFractions`. The warning only makes it visible |
| S5 | Perceptual-hash near-duplicate detection | LATER | Already listed as open in the split spec |

### A2. Export contract additions (Go `GET /api/v1/comics/{comicID}/training-export?format=yolo|coco`)

**CURRENT:**
- One ZIP per comic, containing `images/page-NNNN.<ext>` (the stored bytes), and either `labels/page-NNNN.txt` (YOLO) or `annotations.json` (COCO).
- `manifest.json` is written last and contains `{format, comicId, normalization, pages:[{page,image,width,height}]}`.
- Only `approved` pages are exported. This already satisfies decision 13; no change is needed.
- Every enabled frame becomes class 0 (YOLO) or `category_id 1 "panel"` (COCO), regardless of `frame_type`.
- COCO annotations carry `attributes.{source, confidence, modelVersion}`.

**Compatibility rules:**
- File names, the YOLO line format (`0 x1 y1 … xn yn`, normalized, polygon or 4-point rectangle), the COCO category, and all existing manifest keys are unchanged.
- New information is added only as **new JSON keys** in `manifest.json` and in COCO `images`/`attributes`. Existing consumers ignore unknown keys.
- The only semantic change is the class filter (decision 12). `schemaVersion: 2` and `classPolicy` make it detectable.

| Item | Where | Value / rule | Priority | Storage change |
|---|---|---|---|---|
| `schemaVersion` | manifest top level | `2` (absent means legacy v1) | MUST | none |
| `title`, `contentType`, `readingDirection` | manifest top level | From the existing `comics.title`, `content_type` and `reading_direction` columns | MUST | none (columns exist) |
| `coordinateSpace` | manifest top level | `"normalized_page"`. The existing `normalization` text is kept | MUST | none |
| `classPolicy`, `classes` | manifest top level | `"panel-only/v1"`, `{"0": "panel"}` (YOLO) / `{"1": "panel"}` (COCO) | MUST | none |
| **Class filter** | labels / annotations | Only enabled frames with `frame_type = 'panel'` become labels. Every other enabled frame is counted in the page's `excludedFrames` by type. Disabled frames are excluded, as today | MUST (decision 12) | none |
| Pages with no panel frames | manifest `skippedPages[]` | An approved page that has enabled frames, all of them non-panel (for example only `full_page`), is **skipped** with reason `no_panel_frames` and is not exported as an empty negative. An approved page with **no enabled frames** is exported with an empty label file (an explicit negative) | MUST (owner may override) | none |
| `contentSha256` | manifest top level | SHA-256 over the sorted list of `"<page>:<page sha256>"` lines of **all** pages of the comic, not only approved ones. Stable across re-imports of the same archive, because pages are stored as extracted bytes | MUST | none (computed at export) |
| Per-page `sha256` | `pages[]` | SHA-256 of the exported image bytes, computed while streaming | MUST | none |
| Per-page `reviewStatus`, `revision`, `mediaType` | `pages[]` | From `pages` (`reviewStatus` is always `approved` under decision 13; recorded for validation) | MUST | none |
| Per-page `orientation` | `pages[]` | EXIF/PNG orientation from the existing `page_orientation.go` helpers; `0` means unreadable | MUST | none |
| Orientation exclusion | `skippedPages[]` | Pages with orientation ≠ 1 are skipped with reason `exif_orientation`. Their labels are misaligned (Phase 2 backlog B1) | MUST | none |
| Per-label provenance | `pages[].labels[]`, in the same order as the YOLO lines; COCO `attributes` | `{line, frameId, frameType, shapeType, source, confidence, modelVersion}`. COCO adds `frameId`, `frameType` and `shapeType` to the existing `attributes` | MUST | none |
| COCO `images[].sha256` and `images[].orientation` | `annotations.json` | Additive keys | MUST | none |
| Source archive identity | manifest `source.{archiveSha256, originalFilename}` | Captured at import by hashing the upload stream (the temporary upload is deleted after import). `null` for comics imported before the change; no backfill is possible | LATER | new nullable columns `comics.source_sha256`, `comics.source_filename`, via the existing additive `ALTER TABLE` pattern |
| `seriesKey` | manifest top level | Owner-editable title/series key; defaults to `null` | LATER | new nullable `comics.series_key` column, plus an API field to edit it |
| Export metadata | manifest top level | `exportedAt` and the app version | LATER | none |
| Multi-comic COCO `image_id` uniqueness | `annotations.json` | `image_id` is the page number today and collides on merge. A merge tool must remap it | LATER | none |

**No database migration is needed for any MUST item.** Each one is either computed at export time or read from existing columns. The LATER items add three nullable `comics` columns through the existing additive migration in `app.go` (`ALTER TABLE comics ADD COLUMN …`). Existing rows stay `NULL` and are reported as `null`.

**Error handling (MUST, Backend).** Several `zw.Create` errors are currently discarded (`entry, _ :=`). Every create or write error must be propagated. If an error occurs, the manifest must not be written. Its absence, together with `schemaVersion`, is how consumers detect a truncated or partial export, and `prepare_approved_export.py` already rejects ZIPs without a manifest.

### A3. Owners and tests

| Owner | Work |
|---|---|
| Backend | All MUST rows of A2 in `review_routes.go`. Go tests for: class filtering (`panel` vs `full_page`/`focus`/`speech`/`object`, and disabled frames); `skippedPages` reasons; label/provenance order matching the YOLO lines; `contentSha256` stability; orientation skipping; and backward-compatible legacy keys |
| AI/ML | S1–S3 in `prepare_approved_export.py`/`validate_dataset.py`, with tests: a frozen holdout surviving the addition of a new comic; holdout SHA-256 leak detection; v1-export rejection |
| Documentation | API documentation for the export manifest v2, after implementation |
| Owner decision | Confirm the `no_panel_frames` skip rule versus treating such pages as negatives |
