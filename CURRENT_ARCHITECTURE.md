# Current Architecture

**Snapshot:** 2026-12-04

## Boundaries

```mermaid
flowchart LR
  Browser[React reader and frame editor]
  API[Go Chi API and detection orchestration]
  DB[(SQLite)]
  Store[(Local archive and page-image storage)]
  AI[Python FastAPI inference service]
  Providers[Roboflow / Gemini / local Ultralytics]
  Browser -->|REST /api/v1| API
  API --> DB
  API --> Store
  API -->|internal JSON request with stored image path| AI
  AI --> Providers
  API -->|structural fallback and fusion| API
```

The React/Vite frontend owns rendering, reading controls, progress UI, and local frame-editor state. It calls Go through `/api/v1`; Vite proxies `/api` during development. The Go service is the trusted owner of imports, persisted page images, frame geometry, revision checks, approval, and exports. SQLite is embedded through `database/sql` and `modernc.org/sqlite`. The Python service returns candidates only and does not persist reader data. Compose publishes its AI port on loopback and mounts storage and models read-only.

Sources: `frontend/src/App.tsx`, `frontend/vite.config.ts`, `backend/internal/app/app.go`, `backend/internal/app/external_detector.go`, `ai-service/app/main.py`, `compose.yaml`, and `compose.local.yaml`.

## Current detection path

1. The editor's Auto Detect action calls the `onDetect` adapter in `frontend/src/App.tsx`, which posts to the Go page-detection endpoint. The browser sends no image pixels or detection candidates.
2. Go resolves the stored page path, comic content type, and reading direction, then calls `/internal/v1/panel-detection` when an AI URL is configured.
3. FastAPI checks that the requested path is under configured image roots and dispatches to the configured provider.
4. Go bounds and validates the response, sorts detections, performs structural completeness/recovery processing, and falls back to its built-in structural detector on external failure.
5. Go transactionally replaces detected frames subject to page revision and manual-frame protections, updates review state, then returns frames and a detection report.

See `frontend/src/App.tsx`, `backend/internal/app/detection_routes.go`, `backend/internal/app/external_detector.go`, and `ai-service/app/main.py`.

## Frame lifecycle

- **Import:** Go extracts CBZ/CBR images or renders PDF pages, detects frames, and writes comics/pages/frames and local assets.
- **Load:** `/pages` returns page dimensions, image URL, frames (also exposed as legacy `panels`), revision, review state, and detection report. The frontend sorts frames and preloads the selected page.
- **Edit:** `FrameEditor` maintains local frame state, supports geometry edits and ordering, marks changed detections as manual edits, and autosaves after edits settle.
- **Save:** the editor submits the complete frame collection plus the current revision. Go validates the collection, replaces persisted rows in a transaction, increments revision, and updates frame setup/review state.
- **Review/export:** approval is stored on the page; YOLO/COCO exports include approved pages and enabled frames.

Sources: `backend/internal/app/app.go`, `backend/internal/app/detection_routes.go`, `backend/internal/app/review_routes.go`, and `frontend/src/reader/editor/FrameEditor.tsx`.

## Smallest migration path and ownership choices

The narrowest frontend seam is the `onDetect` callback supplied to `FrameEditor` in `frontend/src/App.tsx`. A browser detector module can consume the current page image URL and map its output to the existing normalized `FocusFrame` geometry. This keeps import-time and comic-wide detection on the current path during an editor-only pilot.

Persistence is a separate decision. The current frame-save endpoint is revisioned and validates geometry, but treats saves as manual correction and does not recompute the detection report. To preserve current detection semantics, Go needs an explicit browser-candidate ingestion contract that validates page association, dimensions, geometry, provenance, manual-frame policy, and revision before saving. The browser must not write SQLite or storage directly.

An editor-only pilot does not remove the Python service: import-time and comic-wide detection still use the server path. The model, preprocessing, postprocessing, execution-provider policy, and model-asset delivery must be decided before integration.

## Contract dependencies and risks

- Coordinates are normalized to page dimensions; resize/letterbox transforms must be inverted before frame output.
- Existing detection reports count sources from `modelVersion` prefixes; browser model identity will need explicit semantics.
- The current external detection response includes page width/height, but Go's inspected response validation checks positivity and does not compare them to stored page dimensions.
- No explicit EXIF orientation normalization was found in the Go import/detection or Python image paths. A rotated JPEG may display and detect in different orientations; this needs a targeted fixture and coordinate check.
- Python polygon simplification has a confirmed code-path issue for polygons with 65–127 points: integer step selection can keep the first 64 points rather than sampling around the full outline. This is an image-quality issue to test/fix separately before relying on high-detail masks.
- Manual frames require explicit reset before detection replaces them; revision conflicts protect concurrent edits.
- ONNX Runtime Web's WebGPU operator coverage is narrower than WASM coverage; graph-specific testing is required.
- Import-time detection happens before pages are available in the reader, so including import in the migration needs a distinct workflow design.
- There is no production frontend container/model-serving configuration in the repository. Browser delivery may require HTTPS, model versioning/caching, CSP/CORS review, workers, and possibly COOP/COEP for multithreaded WASM.

Open questions and proposed gates are listed in `MIGRATION_GAP_ANALYSIS.md`.
