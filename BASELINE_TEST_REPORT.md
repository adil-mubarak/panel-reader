# Baseline Test Report

**Run date:** 2026-12-04
**Snapshot:** Existing staged, unstaged, and untracked repository changes were present. Results apply to this working tree, not a clean main-branch checkout.

## Results

| Command | Result | Notes |
|---|---|---|
| `cd backend && go test ./...` | **Passed on rerun** | The first sandboxed run could not bind an `httptest` listener on `[::1]:0`; rerunning `go test ./...` from `backend/` with socket permission passed. `cmd/server` has no test files; `internal/app` passed. |
| `cd frontend && npm run build` | **Passed** | TypeScript build and Vite production build completed. |
| `python -m unittest discover -s ai-service/tests` | **Unavailable** | Four discovered test modules errored during import. FastAPI is missing in the current Python environment and the training/dataset modules were not importable from the repository root. No dependencies were installed. |
| `docker compose config --quiet` | **Passed** | No configuration errors. |
| `docker compose -f compose.yaml -f compose.local.yaml config --quiet` | **Passed** | Hosted and local overlay configuration parsed successfully. |
| `make -n help` | **Passed** | Make target help rendered. |

CI is defined in `.github/workflows/ci.yml` and covers Go tests, frontend build, and Python unit tests. The Python CI environment may install dependencies that are absent in this local audit environment.

## Coverage already present

- Go tests cover archive/import behavior, frame geometry and persistence, stale revisions, manual-frame detection protection, reset behavior, detector response validation/fallback, hybrid structural recovery, reading order, approval, and YOLO export.
- Python tests cover provider conversion and mocked provider behavior, training argument/data validation, and dataset validation/preparation.
- Frontend production build verifies TypeScript and bundling. No browser ONNX inference behavior exists to test.

## Regression checklist

- Import CBZ, CBR, and PDF; confirm page count/order, image display, metadata, and safe failure behavior.
- Read in guided-frame, single-page, and vertical modes; verify LTR/RTL ordering, navigation, and progress restoration.
- Run Auto Detect with structural-only, configured provider success, provider failure, malformed response, and manual-frame reset cases.
- Edit rectangle and polygon frames, reorder, autosave, reload, and verify revision and geometry persistence.
- Verify revision conflicts do not overwrite another edit; verify manual frames require explicit detection reset.
- Approve/unapprove pages and confirm only approved pages/enabled frames are exported in YOLO and COCO formats.
- Verify provider selection and both hosted/local service configurations; avoid live hosted calls with private pages.
- For future browser inference, verify WebGPU, WASM-only, unsupported-browser, failed model download, invalid model output, cancellation, and Go validation paths.

No tests were weakened and no application files were edited during this audit. The baseline is not a clean-tree comparison; pre-existing source changes may affect test outcomes.
