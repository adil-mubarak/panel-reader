# Backend Compatibility Report: Browser Inference Candidate

**Status:** `GOCACHE=/tmp/panel-reader-go-cache make test` passed with exit code 0; browser end-to-end compatibility remains pending.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Current contract boundary

The Go API currently handles page detection and owns persisted frame state. The current frontend Auto Detect route posts to the existing `/api/v1/comics/{comicID}/pages/{pageNumber}/detect` endpoint. Existing frames include normalized geometry, source, confidence, and model-version metadata. The backend validates detector output and applies existing revision/manual-frame behavior.

The backend registers `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection`. It checks Manga content, page dimensions, revision, an allowlisted model identity/revision/SHA-256, `normalized_page` candidate geometry and confidence, a 1 MiB request-body cap, and a maximum of 300 candidates; it protects manual frames unless `reset=true`, writes frames/report in a transaction, increments the revision, and marks frame setup complete. App source calls this route for the opt-in browser provider. The Go route tests are included in the successful `GOCACHE=/tmp/panel-reader-go-cache make test` run.

## Compatibility questions still open

- Exercise the wired frontend App/editor path against the route using the approved request builder.
- Verify page identity, image dimensions, `normalized_page` boxes, revision, manual-frame/reset, review-state, and detection-report semantics end to end.
- Verify persisted provenance through review/export and confirm relevant boundary/error cases in the executed suites.

The architect-approved body fields are top-level `revision`, `imageWidth`, `imageHeight`, `coordinateSpace`, `modelId`, `modelRevision`, `modelSha256`, and `candidates`. The current Go route accepts these fields and requires `coordinateSpace: "normalized_page"`; candidate boxes contain `x`, `y`, `width`, `height`, and `confidence`. The frontend request-builder and App source construct and submit these fields, but the complete client/server path has not been executed. Frontend contract tests and build passed; the Chromium benchmark exercised the inference worker rather than the App/editor submission journey. Do not describe the integrated flow as verified. Do not persist candidates through the manual frame-save contract.

## Verification status

`GOCACHE=/tmp/panel-reader-go-cache make test` — **passed, exit code 0**. This Make target runs `go -C backend test ./...`, including the browser-route tests. `cd frontend && npm run test:inference` and `cd frontend && npm run build` also passed as reported. Browser-to-Go integration and the full App/editor journey remain **pending**. No source files were changed for this report.
