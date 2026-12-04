# Panel Reader Improvement Plan

**Status:** Proposed, evidence-based roadmap

**Scope:** Project reliability, security, reader quality, developer workflow, and evaluation. This document plans future work; it does not claim that proposed changes are implemented.

## Executive direction

Panel Reader already has a useful end-to-end foundation: local comic imports, a Go service that owns persisted data, a React reader and frame editor, and an optional Python inference service. The best next step is to make the existing workflows safer and easier to verify before expanding the architecture.

Recommended order:

1. Put explicit limits around network exposure and expensive image/PDF work; make dataset preparation non-destructive and honest about missing provenance.
2. Document the contracts the code actually implements, then make import, deletion, and export failures recoverable or visible.
3. Establish cross-service and frontend tests around user workflows and data boundaries.
4. Improve frame-editor accessibility and reduced-motion behavior.
5. Measure reader, import, and inference costs on representative material before optimizing them.
6. Set a deliberate toolchain, dependency, and model-licensing policy.

This ordering reflects the specialist peer review. Security and data-loss cases were treated as actionable because the code paths are visible. Performance concerns were retained as hypotheses because no benchmarks were run. Several API and product choices remain owner decisions and are listed below.

## Project snapshot

### Architecture and technology

| Area | Current implementation |
| --- | --- |
| Web client | React, TypeScript, Vite, CSS; reader modes, camera/zoom handling, frame editor, and API integration live under `frontend/`. |
| Trusted API and persistence | Go with Chi, SQLite via `modernc.org/sqlite`, and `rardecode`; routes, import processing, frame workflows, detection orchestration, and persistence are primarily under `backend/internal/app/`. |
| PDF import | Poppler's `pdftocairo` executable, invoked by the Go importer. |
| Optional inference | Python, FastAPI, Uvicorn, Pillow, and Roboflow Inference SDK under `ai-service/`; hosted and local provider paths are configurable. Optional local training/inference uses Ultralytics, PyTorch, and torchvision. |
| Local operations | Docker Compose, Make, GitHub Actions, and local filesystem storage, normally under `storage/`. |

The Go API is the trusted owner of comic state. The AI service supplies detections; the backend must validate results before persisting them. Frame geometry is normalized to the page in the reader/editor flow, with image and viewport transforms handled by the client.

### Important current-state facts

- The live database uses `comics`, `pages`, `panels`, and `reading_progress`; startup code creates/evolves columns. The design material in [the product vision](../product/PRODUCT_VISION.md) also describes a proposed schema. Treat the implementation and the proposal as distinct until the document is reconciled.
- `GET /pages` currently returns frame data in both `panels` and `frames`. The client consumes `frames` and has a compatibility fallback to `panels`; removing either field is an API decision.
- Comic import is asynchronous, but the reviewed path does not persist a job record or recover interrupted work on startup. Filesystem cleanup after comic deletion can fail after database records have been removed.
- The backend and AI service listen on all interfaces by default in the reviewed configuration, and their APIs do not provide authentication. This deserves a clear local-only boundary or an explicit remote-access design.
- The backend checks archive/file limits, but decoded image dimensions are not capped before full image decode. The PDF fallback can render before it knows whether the resulting page count is within the configured bound.
- Dataset preparation currently has destructive-output and provenance concerns: one script removes an existing output directory, and another can fill in plausible source/license attribution when the input metadata is absent. Page-level random splits also do not provide a held-out-by-comic evaluation.
- The project has Go tests, a frontend production build, and Python tests in CI. The frontend package has no dedicated test script/setup. Existing backend tests cover more than the initial review suggested; new coverage should target specific gaps rather than assume entire areas are untested.

## Prioritized roadmap

Each item is a proposed workstream. Split work into small changes with focused ownership; do not bundle unrelated API, schema, and visual changes into one release.

### Priority 0 — Bound exposure, resource use, and destructive data workflows

**Why:** These are directly evidenced safety gaps and do not require a broad redesign.

1. **Default services to local-only access.** Bind the Go API and the published AI-service port to loopback for the normal local workflow. If LAN access is a supported product use case, define an explicit opt-in with an authentication/access-control boundary and document the threat model. CORS is not authentication. Make hosted inference behavior and the fact that page images may leave the machine clear in setup guidance.
2. **Reject oversized decoded images before allocation.** Use image headers to enforce agreed width, height, and total-pixel limits before any full decode or detector preprocessing. Apply the same policy to imported formats and later detection/reprocess paths. Return a clear per-page error and preserve the rest of the comic when safe to do so.
3. **Bound PDF rendering before bulk output.** Avoid rendering an unknown/unbounded document and checking page count only after output has been written. Require usable page-count metadata or render through a bounded strategy that stops at the configured page/output limits; keep subprocess time and temporary disk usage bounded too.
4. **Make dataset generation non-destructive.** Refuse an existing/non-empty output path by default, or require an explicit replacement option with staged output and controlled replacement. Detect flattened filename collisions instead of silently overwriting samples.
5. **Preserve attribution as supplied.** If source or license metadata is absent, record it as unknown/missing and make that visible. Never synthesize a URL, dataset name, or license claim. Validate ZIP entry count/size and path handling in the preparation tools as well.

**Acceptance evidence:** tests show image limits run before full decode; PDF output is capped on unknown-page-count inputs; output directories and colliding files are preserved/rejected safely; missing attribution remains unknown; service defaults bind only as intended. Document any explicit remote-access setting. These tests should use generated fixtures and temporary directories, not comic archives or datasets from the user.

### Priority 1 — Make contracts and operational failures explicit

#### 1A. Reconcile current behavior with project documentation

Update the current-vs-proposed sections in [the product vision](../product/PRODUCT_VISION.md) and the root/AI READMEs. The document should clearly label proposed API/schema material as design, and provide a concise current inventory based on registered routes and actual JSON/database structures. Include current supported import formats, frame field names and ID types, progress request/response shape, approval/export routes, provider configuration, and verification commands. Clarify that ordinary backend startup and the AI-enabled startup path differ.

Do not turn this documentation pass into an undocumented API migration. Keep the existing `panels`/`frames` aliases until their compatibility purpose and retirement path are decided.

#### 1B. Define schema evolution before adding persistent workflow state

The current startup migration logic uses schema creation, column inspection, and alterations. Before adding persistent import-job or provider-provenance fields, establish a tested migration path from the database as it exists today. Preserve existing comic data. Do not combine this work with table renames, ID-type changes, or JSON-field removals.

#### 1C. Recover imports and deletion cleanup

- Decide whether an interrupted import is marked failed and safely re-imported or resumed. For the current local-first scope, marking it failed and cleaning staging data is the simpler first design; resumption requires persisted input/job details.
- Propagate an application shutdown context to workers, bound concurrent jobs, and wait for or safely cancel work before database shutdown.
- Persist enough state to reconcile `processing` records after restart and show a meaningful failure/retry path.
- Make deletion cleanup retryable. Avoid a successful-looking deletion that drops database references while leaving files behind with no record of the cleanup obligation; consider a tombstone/cleanup record and a visible retry/doctor report.

#### 1D. Make training-export failures detectable

The export handler streams ZIP content, so errors after the response starts cannot be replaced with a clean HTTP error. Preflight/stage the archive where practical, check every ZIP/JSON/label/file write and close operation, and define what clients can detect if streaming is retained. Add failure-injection coverage so partial output is not reported as a complete successful export.

**Acceptance evidence:** a migration test opens a database created by the previous code and verifies rows survive; restart tests cover an interrupted import; cleanup failure remains retryable and visible; export failures are observable to callers or prevented before headers are sent; docs match actual routes and payloads.

### Priority 2 — Test complete user workflows across service boundaries

Build test coverage around concrete behavior as each workstream lands. Avoid a large test-framework migration detached from user-visible behavior.

- **Backend:** progress save/restore; import size/failure cleanup; process interruption/reconciliation; deletion outcomes; approval/unapproval and export filtering; archive write failures; migration compatibility; `/pages` compatibility fields.
- **Python:** FastAPI request validation and response behavior with mocked providers; allowed/disallowed image roots; inference failures; dataset preparation output safety, collision behavior, missing attribution, and comic-grouped splits.
- **Go–Python contract:** feed canonical mocked AI responses through the Go client; verify malformed/out-of-range geometry and provider/model identity are rejected or represented safely.
- **Frontend:** introduce a lightweight test setup for camera geometry, progress restore/persistence, page-boundary navigation, frame edits and save failures, reduced-motion behavior, API error states, and export interactions.
- **End-to-end:** exercise a generated CBZ through import, page reading, progress persistence, frame edit, approval, and export. Cover PDF where Poppler is available. Keep model/network calls mocked in deterministic CI.
- **CI:** include existing Python tests in documented verification commands and validate both default hosted-AI and local-AI Compose configurations without requiring credentials or model weights.

**Acceptance evidence:** tests assert user-visible results and persisted contracts, not internal implementation choices. Document the exact command and any cases that require Poppler, a browser/device, authorized data, credentials, or model weights.

### Priority 3 — Improve frame-editor access and motion preferences

- Add keyboard operation and a single-pointer, non-drag way to move and resize frames. Numeric geometry controls can complement handles; ensure keyboard focus and visible focus state are clear.
- Respect `prefers-reduced-motion` for the reader's page fade and camera/page transitions, including inline animation durations.
- Review small-screen control discoverability, labels, and touch target sizes using real device/browser checks. The current use of Pointer Events means “pointer-driven” should not be described as “mouse-only”; verify the actual touch experience before changing gestures.

**Acceptance evidence:** keyboard-only users can create, move, resize, and save frames; a single pointer can perform the same core edit without dragging; reduced-motion checks show no nonessential page fade; phone checks record supported browsers and any remaining limits. WCAG keyboard and dragging guidance are references for evaluation, not a claim of full conformance.

### Priority 4 — Measure before performance changes

The code shows work patterns but no measured bottleneck. Collect a baseline first on synthetic or rights-cleared representative books; record hardware, provider/configuration, cold/warm state, and repeat variation. Establish improvement and quality/experience non-regression targets with owners after the baseline.

Profile in this order:

1. **Import/detection:** per-stage inference and structural-detection time, provider calls per page, total import duration, pages/second, CPU, peak RSS, and failures. Compare detector quality separately on a rights-cleared held-out set.
2. **Reader:** time to first usable page, page-navigation latency, long vertical-scroll responsiveness, DOM image count, fetched/decoded images, and browser memory across short and long books and cold/warm cache.
3. **Pages payload:** response bytes, Go serialization time, browser parse time, and memory for sparse and dense frame sets. The duplicate `panels`/`frames` fields are a confirmed payload duplication; the user impact still needs measurement.
4. **PDF:** total/per-page render time, process count, CPU/RSS, output dimensions, page order, and temporary disk use for both known and unknown page-count paths.

Only after data collection, evaluate focused options such as summary-first page loading with current/nearby frame retrieval, cache limits based on decoded bytes, bounded parallel import, or a different PDF render strategy. Preserve navigation continuity, frame quality, ordering, and API compatibility while evaluating them. Do not remove detector stages or reduce image quality solely to improve a timing metric.

### Priority 5 — Build trustworthy model and dataset evaluation

- Assemble an authorized, rights-cleared, multi-comic evaluation set with source/license metadata. Keep every comic/source wholly within one train/validation/test split; page-level random splits within one comic cannot establish held-out-comic generalization.
- Report panel detection quality by content/layout class as well as latency; retain representative splash/no-gutter, dense, thin-gutter, uneven, and mixed-layout cases. Keep synthetic fixtures for deterministic regression but do not mistake them for real-world quality evidence.
- Carry explicit detector provider/model identity through the Python response, Go validation, persistence, and exports. Treat legacy or unknown identity as unknown rather than relabeling a generic endpoint as Roboflow.
- Decide whether the product will support Ultralytics under its AGPL terms, obtain an appropriate commercial license, or choose a differently licensed path. Evaluate model weights, dependencies, and dataset rights independently; a library license alone does not establish model/data rights.

**Acceptance evidence:** dataset provenance is inspectable; split grouping is tested; evaluation reports its corpus, metrics, and limitations; provider identity survives end-to-end; the chosen licensing policy is documented before shipping local-model workflows.

### Priority 6 — Establish a supported and reproducible dependency policy

- The repository declares Go 1.24. At the time of this review, Go's release policy supports a release until two newer major releases exist; the official release history lists Go 1.27.4. Check project compatibility and CI, then move to a supported toolchain deliberately.
- Replace frontend manifest entries using `latest` with deliberate version ranges and use `npm ci` for reproducible installs (the lockfile is already present; `npm ci` checks manifest/lock agreement). Update the Make workflow consistently.
- Pin or deliberately constrain Python dependencies and the Docker base image, with a scheduled dependency review/update workflow rather than floating unnoticed changes.
- Add Compose config validation for supported hosted/local profiles. Do not download model weights as part of ordinary CI.

This is a maintenance policy, not an instruction to mass-upgrade all dependencies in one change. Upgrade one ecosystem at a time and review runtime/license effects.

### Priority 7 — Add non-destructive storage diagnostics; defer broad refactoring

Provide a read-only storage health/doctor command that reports missing page assets, orphaned comic directories, pending cleanup, and SQLite integrity results. It must not delete or rewrite user content automatically. Offer a separate, explicit repair action only after the report is understandable and the behavior is tested.

The main Go app file is large, but broad module extraction is lower priority than safety, recoverability, contracts, and tests. Extract modules incrementally when a well-tested change naturally establishes a seam; do not combine structural cleanup with public behavior changes.

## Cross-layer coordination rules for future work

- Agree on route, JSON, database, provider-identity, and geometry contracts before frontend/backend/AI implementation begins.
- Assign one owner per file area. Ask for an independent review from QA and, for exposure/import/storage/dataset changes, Security.
- Preserve current behavior through additive or explicitly versioned contract changes. Write migration and rollback/recovery behavior before altering persisted data.
- Keep image and AI evaluation inputs synthetic or explicitly authorized. Never add user comic archives, generated training sets, or model weights to the repository by default.
- Report implementation, exact checks run, untested cases, risks, and decisions still needed.

## Decisions for the project owner

These choices affect design and should be resolved before their dependent implementation:

1. Is the application strictly loopback/local, or should LAN access be a supported mode with an access-control design?
2. Should hosted inference remain available, and what user-facing notice/consent should explain that comic pages are sent to an external provider?
3. Should interrupted imports fail safely for re-import, or resume from persisted inputs?
4. Should page summaries use an additive/versioned API, or may the local-only `/pages` response evolve in place? When, if ever, can `panels` be retired in favor of `frames`?
5. Will dataset preparation combine multiple comics so train/validation/test splits can be grouped by comic? What should happen if source/license information is absent?
6. What is the intended Ultralytics licensing and distribution path?
7. Should replacement of an existing generated dataset require an explicit command-line option every time?

## Research references

- Go release support policy and release history: [Go releases](https://go.dev/doc/devel/release).
- npm lockfile and clean-install behavior: [npm install](https://docs.npmjs.com/cli/install/).
- Keyboard operation and alternatives to dragging: [WCAG keyboard](https://www.w3.org/WAI/WCAG22/Understanding/keyboard), [WCAG dragging movements](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements).
- Ultralytics licensing options: [Ultralytics licensing](https://www.ultralytics.com/license). Review the actual distribution and model/data terms before adoption.
- Detection metric background: [COCO detection evaluation](https://cocodataset.org/dataset/detection-eval.htm). Use as a reference; the project should choose metrics that fit its annotation format and reading use cases.

## Review record and limitations

This plan incorporates read-only reviews from architecture, backend, frontend, AI/ML, image processing, QA, security, DevOps, GitHub, performance, research, and documentation roles, followed by peer challenge from architecture, security, QA, performance, research, and documentation. Reviewers corrected overbroad claims about missing test coverage, touch support, and performance impact.

No application files were changed, no builds/tests/benchmarks were run for this planning task, and no dataset or model was inspected for licensing. Repository findings describe the checked source tree; external release and licensing information can change and should be rechecked when implementation begins.
