# Repository Audit — Phase 0

**Snapshot:** 2026-12-04
**Status:** Audit completed; see [Phase 0 completion report](./PHASE_0_COMPLETION_REPORT.md).

## Scope and repository state

This audit describes the checked-out working tree, including changes that were already staged, unstaged, or untracked when work began. The existing edits across AI service, backend, Compose, configuration, and documentation were preserved. The audit added documentation only; it did not implement browser inference, alter schemas, or change application behavior.

## Existing product surface

- Go imports CBZ, CBR, and PDF archives, persists page images and metadata locally, and serves the REST API.
- React provides guided-frame, page, and continuous vertical reading; progress restoration; frame editing; and page approval.
- Frames support normalized rectangles and polygons, manual ordering, confidence and detector provenance, edit history, and revision-checked saves.
- Detection currently runs through Go orchestration: external Python AI candidates are validated and fused with the built-in structural detector; structural detection remains the fallback.
- The Python service supports local Ultralytics inference and hosted Roboflow variants and Gemini. Hosted providers may receive page images.
- Approved pages can be exported as YOLO or COCO training data. Docker Compose runs the optional AI service; local and hosted configurations are documented.

## Baseline findings

1. **No browser inference exists in this snapshot.** There is no `onnxruntime-web` dependency, ONNX artifact or browser inference module. Auto Detect is wired to the Go page-detection endpoint.
2. **The Go backend owns persisted frame data.** It validates detector responses, enforces revisions and manual-frame protection, stores frames and reports, and performs approval and export.
3. **Browser inference needs an explicit persistence contract.** Reusing frame save would classify the result as a manual correction and leave the stored detection report unchanged. A candidate-ingest endpoint can preserve current detection semantics, but is a backend design change.
4. **The configured local comic checkpoint is absent.** The `models/` runtime directory has no `comic-panel-seg.pt`. A separate local `yolo11n-seg.pt` is metadata-identified as a pretrained COCO base checkpoint, not a Panel Reader trained model. No ONNX export was present or tested.
5. **Performance is only partially measured.** The synthetic Go/API baseline is recorded separately. Actual browser reader rendering and ONNX inference have no baseline in this environment.
6. **Security review found material existing risks.** The backend has no authentication and defaults to a non-loopback bind; large upload temporary-file cleanup and image pixel limits need follow-up. See [security audit](./SECURITY_AUDIT.md).
7. **Image geometry has unverified edge cases.** The audit found no explicit EXIF orientation normalization, and Python polygon simplification may retain only the first 64 vertices for inputs from 65–127 points. Neither edge case was covered by a regression test in the inspected suite.

## Existing engineering boundaries

| Role | Audit ownership / future boundary |
|---|---|
| Lead Orchestrator | Coordinates contracts, file ownership, review, verification, and baseline approval. |
| System Architect | Cross-service architecture and API/data contract review. |
| Research Analyst | Sourced compatibility, licensing, and technology research. |
| Backend Engineer | Go API, imports, SQLite, validation, frame persistence, and exports. |
| Frontend Engineer | React reader/editor and browser integration. |
| AI/ML Engineer | Python inference, provider integrations, model and dataset tooling. |
| Image Processing Engineer | Decoding, detection geometry, coordinate transforms, and image behavior. |
| QA/Test Engineer | Independent behavior, contract, regression, and integration verification. |
| Security Engineer | Read-only threat review unless remediation is explicitly assigned. |
| DevOps Engineer | Compose, containers, Make, CI, and deployment workflows. |
| GitHub Manager | Draft epics/issues/PR conventions; no publication or merge without authorization. |
| Performance Engineer | Reproducible measurements and benchmark recommendations. |
| Documentation Engineer | Documentation accuracy and update checklist. |

## Documentation follow-up checklist

- Reconcile [the product vision](../../product/PRODUCT_VISION.md) with current support: CBR is implemented, while publishing states and service boundaries described there are proposals rather than registered functionality.
- Clarify startup schema evolution: current Go startup creates tables, inspects columns, adds missing columns, and backfills frame data; it is not an ordered versioned migration runner.
- Add the Python test command to README verification guidance; CI runs Go, frontend, and Python checks.
- Explain that Compose defaults to `roboflow_hybrid`, while the AI README examples describe plain Roboflow.
- Correct statements that conflate the Go API bind address with Compose's loopback-published AI port.
- Keep hosted-provider data use, model/data provenance, and runtime prerequisites explicit.

## Evidence map

The main source locations are `backend/internal/app/app.go` (routes, schema, page/frame records), `backend/internal/app/detection_routes.go`, `backend/internal/app/external_detector.go`, `backend/internal/app/review_routes.go`, `frontend/src/App.tsx`, `frontend/src/reader/editor/FrameEditor.tsx`, `ai-service/app/main.py`, `Makefile`, and `compose.yaml`. Detailed contracts, inference flow, tests, security findings, and migration gates are in the companion Phase 0 reports.
