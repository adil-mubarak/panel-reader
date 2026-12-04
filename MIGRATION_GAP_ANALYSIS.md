# Browser Inference Migration Gap Analysis

**Target:** Optional browser-local panel inference with ONNX Runtime Web, preferring WebGPU where supported and retaining a WASM path. Existing provider paths remain available.

## Current-to-target gap

| Area | Current state | Gap before migration |
|---|---|---|
| Frontend entry point | Auto Detect calls Go `POST .../pages/{n}/detect`. | Add a browser detector module and explicit provider/fallback interaction without changing existing providers. |
| Runtime | No `onnxruntime-web` dependency or browser model loader. | Select and pin runtime version; validate browser/device support and package assets. |
| Model | Local service expects `/models/comic-panel-seg.pt`; configured comic checkpoint is absent. Separate local `yolo11n-seg.pt` is a pretrained COCO base. | Select a legally distributable, task-appropriate model; prove export and output parity. |
| Pre/postprocessing | Python performs model input and decodes boxes/masks into normalized candidates. | Port resizing/letterbox, normalization, NMS, mask decode, and polygon conversion with parity tests. |
| Persistence | Go validates and saves detections; current page detection has reset, revision, report, and structural-fusion semantics. | Define browser-candidate ingest contract; do not write client data directly to SQLite or storage. |
| Model delivery | Compose only describes Python model mount; no production frontend/model serving path. | Choose versioned asset origin, integrity checking, caching/offline behavior, CSP/CORS and worker policy. |
| Device support | No browser/device matrix or timing baseline for inference. | Set supported browser/OS/device matrix, latency/memory budgets, and WebGPU/WASM fallback rules. |
| Evaluation | Existing Go structural calibration uses synthetic fixtures; no labeled held-out comic benchmark is established here. | Build authorized evaluation data and compare quality, latency, memory, and fallback. |
| Provenance/licensing | AI README includes Ultralytics AGPL and dataset attribution cautions; model/data lineage is incomplete. | Record checkpoint, training data rights, export settings, software/model licenses, attribution, hashes, and distribution terms. |
| Image parity | Current pipeline has no explicit EXIF orientation normalization, and Python contour simplification has an untested 65–127 point edge case. | Establish orientation and polygon parity fixtures before browser output is compared or accepted. |

## Recommended sequence and decision gates

1. **Define target scope.** Decide whether Phase 1 is editor-only Auto Detect or includes import-time and comic-wide detection. An editor-only pilot leaves the existing Python/Go import path intact.
2. **Select model and rights path.** Identify the exact project-trained or otherwise authorized checkpoint and its provenance. Gate model packaging on rights review.
3. **Prove export and parity.** Produce a reproducible ONNX export; validate input/output tensors, preprocessing transforms, postprocessing, normalized geometry, and representative quality. No export has been run yet.
4. **Choose runtime policy.** Define supported browsers/devices; test WebGPU graph coverage and fallback. ONNX Runtime Web documents broad WASM operator coverage and narrower WebGPU coverage. WASM threading may require cross-origin isolation.
5. **Set budgets and evaluation.** Agree model size, cold-start, per-page latency, peak memory, accuracy, and offline behavior. Current synthetic Go timings are not browser inference targets.
6. **Agree Go boundary.** Choose candidate-ingest API versus existing frame-save reuse. To preserve detection semantics, Go should validate image/page association, dimensions, normalized coordinates, point/frame limits, provenance, current revision, and manual-frame policy, then persist transactionally and define report/status behavior.
7. **Design deployment/privacy.** Determine where model/runtime assets live, how versions are cached and integrity checked, and what headers/workers/CSP/CORS are needed. Do not claim local-only page processing until the full request and telemetry paths are verified.
8. **Roll out opt-in.** Keep current Roboflow, Gemini, local YOLO, and structural fallback usable. Show when browser runtime/model fails and whether fallback actually ran.

## Critical architecture questions

- Which browsers, operating systems, minimum versions, and mobile devices are required, especially Linux browsers and Safari?
- Does local inference need offline operation after an initial download? What model size and cache retention are acceptable?
- Which exact model/task/checkpoint will be exported, and who owns its weights, training data, and license approvals?
- Must the whole graph run on WebGPU, or is mixed WebGPU/WASM or WASM-only acceptable?
- Which resize/letterbox, output tensors, NMS, mask decoding, polygon limits, and frame metadata define parity with current Go/Python output?
- Should browser detections be selected alongside existing providers or become the default? What fallback should occur on unsupported devices?
- How will Go preserve revision conflicts, manual-frame confirmation/reset, hybrid structural recovery, detection reports, review status, and model provenance?
- Which authorized evaluation corpus and thresholds establish acceptable segmentation quality?
- Is cross-origin isolation acceptable for WASM threads, and what deployment origin serves runtime/model files?
- Does local-first mean only inference pixels remain in the browser, or must model downloads and telemetry also meet a stricter policy?

## Draft epic and issue sequence

**Proposed epic:** Add browser-based ONNX inference as an optional panel detector. Preserve Roboflow, Gemini, Python local inference, and structural fallback. Go remains the authority for validating and persisting frames. This is a draft only; no external issue was created.

### Phase 0 issues completed by this audit

| Issue draft | Acceptance evidence | State |
|---|---|---|
| Inventory current architecture, detection contracts, and frame lifecycle | Current architecture/API/AI pipeline reports map routes, normalized geometry, provider boundaries, revisions, manual-frame protection, reports, approvals, and export. | Complete |
| Record model/export and licensing evidence | Current checkpoint state and provenance limits are documented; Ultralytics/dataset licensing questions are identified. No export or legal determination is claimed. | Audit complete; decision unresolved |
| Record tests and deployment baseline | Go and frontend checks, Python limitation, Compose validation, and current deployment shape are documented. | Complete |
| Establish safe performance and security baselines | Synthetic Go/API timings and security findings are documented; browser rendering/inference and real-page quality remain unmeasured. | Partial by design; gaps documented |

### Discovery and design issues before implementation

| # | Issue draft | Acceptance criteria / gate | Depends on |
|---|---|---|---|
| 1 | Decide migration scope and supported browsers/devices | Owner selects editor-only or import/comic-wide scope, supported browser/OS/device versions, offline expectations, and fallback behavior. | None |
| 2 | Define browser-candidate API and frame lifecycle | Contract specifies page association, expected revision, dimensions, normalized geometry, provenance, validation, reset/manual rules, review state, report behavior, and errors. Go remains the only persistence owner. | 1 |
| 3 | Approve model, lineage, and distribution rights | Exact checkpoint, base weights, training data provenance, license terms, attribution, and distribution path are recorded. No model asset is packaged before approval. | 1 |
| 4 | Set quality, latency, memory, and size budgets | Authorized evaluation corpus and target devices are named; acceptance thresholds and cold/warm measurement method are approved. | 1, 3 |

### Model, runtime, and integration issues

| # | Issue draft | Acceptance criteria / gate | Depends on |
|---|---|---|---|
| 5 | Add reproducible ONNX export and parity checks | Export is repeatable from approved source; input/output tensors, preprocessing, NMS, mask/polygon decoding, normalized geometry, and output parity have automated checks. | 3, 4 |
| 6 | Prototype ONNX Runtime Web providers | Agreed target browsers run the approved graph; WebGPU, WASM, unsupported hardware, session failure, and operator fallback paths are measured and reported. | 1, 4, 5 |
| 7 | Add Go validation/ingestion for browser candidates | Go rejects wrong-page, stale-revision, oversized, malformed, or out-of-bounds candidates; valid candidates persist transactionally with defined reports and manual-frame semantics. | 2, 6 |
| 8 | Integrate browser detector at Auto Detect | Browser result maps to current frame geometry; progress, cancellation, replacement confirmation, save/reload, provider selection, and visible fallback work without removing existing providers. | 6, 7 |

### Deployment, security, and rollout issues

| # | Issue draft | Acceptance criteria / gate | Depends on |
|---|---|---|---|
| 9 | Design model/runtime asset delivery | Model version, approved origin, integrity verification, cache/offline policy, and missing/corrupt asset behavior are documented and tested. | 3, 6 |
| 10 | Review browser data flow and resource limits | Security review covers image dimensions, inference work/memory, model loading, CSP/CORS, workers, cross-origin isolation, logs, and page-data egress. No local-only claim until verified end to end. | 2, 8, 9 |
| 11 | Add opt-in rollout and provider compatibility tests | Browser detection can be disabled; current providers and structural fallback remain selectable and covered; failures identify the path that actually ran. | 7–10 |
| 12 | Evaluate release readiness on approved targets | Quality, latency, memory, fallback, privacy, and licensing meet owner-approved thresholds on the named device matrix; unsupported cases and residual risks are documented. | 11 |

### Suggested PR conventions

- Keep each PR focused on one issue and use a title such as `[Inference] Add ONNX export parity checks` or `[Backend] Validate browser detection candidates`.
- State model/version and license, browsers/devices tested, exact commands/results, data used, and whether page pixels leave the browser.
- Include contract examples and failure behavior for API changes; include migration/recovery behavior for any persistence changes.
- Do not commit model weights, user comic pages, generated datasets, credentials, or local databases unless separately authorized.
- Require review from the owning engineer; add QA for behavioral changes and Security for data flow, model delivery, storage, or exposure changes.
- Do not claim performance, accuracy, offline operation, or local-only processing without the corresponding measured evidence.

These drafts remain unpublished and do not authorize implementation or deployment.
