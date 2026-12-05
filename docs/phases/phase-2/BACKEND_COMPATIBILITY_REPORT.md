# Backend Compatibility Report: Browser Inference Candidate

**Status:** Backend route contract, validation, revision/manual-frame, persistence/provenance, and provider-coexistence tests pass in `go test -count=1 ./...`. Browser-to-Go end-to-end compatibility remains pending.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Current contract boundary

The Go API currently handles page detection and owns persisted frame state. The current frontend Auto Detect route posts to the existing `/api/v1/comics/{comicID}/pages/{pageNumber}/detect` endpoint. Existing frames include normalized geometry, source, confidence, and model-version metadata. The backend validates detector output and applies existing revision/manual-frame behavior.

The backend registers `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection`. It checks Manga content, page dimensions, revision, an allowlisted model identity/revision/SHA-256, `normalized_page` candidate geometry and confidence, a 1 MiB request-body cap, and a maximum of 300 candidates; it protects manual frames unless `reset=true`, writes frames/report in a transaction, increments the revision, and marks frame setup complete. App source calls this route for the opt-in browser provider. The Go route tests are included in the successful `GOCACHE=/tmp/panel-reader-go-cache make test` run.

## Compatibility questions still open

- Exercise the wired frontend App/editor path against the route using the approved request builder.
- Verify page identity, image dimensions, `normalized_page` boxes, revision, manual-frame/reset, review-state, and detection-report semantics end to end.
- Verify persisted provenance through review/export and confirm relevant boundary/error cases in the executed suites.

The architect-approved body fields are top-level `revision`, `imageWidth`, `imageHeight`, `coordinateSpace`, `modelId`, `modelRevision`, `modelSha256`, and `candidates`. The current Go route accepts these fields and requires `coordinateSpace: "normalized_page"`; candidate boxes contain `x`, `y`, `width`, `height`, and `confidence`. The frontend request-builder and App source construct and submit these fields, but the complete client/server path has not been executed. Frontend contract tests and build passed; the Chromium benchmark exercised the inference worker rather than the App/editor submission journey. Do not describe the integrated flow as verified. Do not persist candidates through the manual frame-save contract.

## Backend route verification (Gate 5, backend side)

`backend/internal/app/browser_detection_contract_test.go` adds route-level tests next to the existing `browser_detection_routes_test.go`. They cover the following behavior:

- **Request schema:** the route rejects these with `400 invalid_detection` and leaves stored state unchanged: an empty or invalid JSON body, a non-object body, unknown top-level or candidate fields (for example `queryIndex` or `polygon`), trailing JSON values, a wrong-typed or fractional `revision`, a string coordinate, missing model identity, and a body over 1 MiB. Frontend `createBrowserDetectionRequest` and the App caller send only the eight approved top-level fields and the five candidate fields, so they match the route.
- **Bounds:** the route rejects a negative revision, non-positive dimensions, an empty coordinate space, a short digest, a full 40-character revision, a negative origin, right/bottom overflow, pixel-space values, zero or negative extents, negative confidence, and an invalid later candidate. Swapped dimensions return `400 image_dimensions_mismatch`. A candidate that touches the page edge exactly (`x+width == 1`) is accepted.
- **Page lookup:** page `0` and non-numeric page numbers return `400 invalid_page`; a missing page or comic returns `404 not_found`.
- **Revision and manual frames:** the revision check runs before manual-frame protection, so a stale revision returns `409 revision_conflict` even with `reset=true`, including a resubmission after an accepted submission. Frames with source `manual` or `manual_edited` return `409 manual_frames` unless `reset=true`. The `reset` value is compared case-insensitively against `true`; `reset=1` and `reset=false` do not reset. An empty candidate list cannot clear existing frames, even with `reset=true` (`409 empty_candidates`). Rejected requests leave the revision, frames, review status, and setup flag unchanged.
- **Persistence and provenance:** `GET .../frames` returns the incremented revision and frames ordered by reading order, numbered `1..N` and named `Detected panel N`. Each frame has `source: detected`, the submitted confidence, the pinned browser `modelVersion`, a rectangle shape, the `panel` frame type, and `isEnabled: true`. After `approve`, the COCO training export carries the same `source`, `confidence`, and `modelVersion` attributes.
- **Provider compatibility:** on the same page, server `/detect` (structural, and an external detector stub that yields `hybrid/roboflow/...`) and browser submission each replace the other's `detected` frames with correct revisions and model versions. Server `/detect` still returns `409` for manual frames.
- **Review status:** a browser submission resets `review_status` from the detection report, so an approved page loses its approval. Server `/detect` behaves the same way. This is existing behavior, not a regression.

- **Security hardening (p2-sec):**
  - All routes reject a `Host` outside loopback and `PANEL_READER_ALLOWED_HOSTS` with `421 invalid_host`.
  - `POST`/`PUT`/`DELETE` requests whose `Origin` is not an exact allowlisted origin get `403 invalid_origin`. The defaults are `http://localhost:5173` and `http://127.0.0.1:5173`, extended by `PANEL_READER_ALLOWED_ORIGINS`.
  - PDF import fails closed when `pdfinfo` is missing or cannot report every page size.
  - `/detect` on a stored page over the limits returns `422 page_too_large`, and an external detector is never called for it. Bulk `POST /comics/{id}/detect` checks every page's stored size and file header before detecting anything, so a 422 commits no page. Other mid-run failures (for example, a missing page file returning `500 detection_error`) keep the earlier pages, as documented in `phase-0/CURRENT_API_CONTRACTS.md` ("Each page is saved independently").
  - The five JSON-body routes, including browser-detection, require `Content-Type: application/json` (`415 unsupported_media_type`).
  - JSON responses carry `X-Content-Type-Options: nosniff`.
  - Browser-detection now requires every top-level and candidate key: an omitted or `null` key returns `400 invalid_detection`.
  - Candidates need confidence ≥ 0.4, the manifest/decoder threshold, and at least one stored-page pixel per side.
  - Imports reject pages over 60 MP or 65,535 px on either side. PDFs are checked with `pdfinfo` before rendering.
  - Server detection checks the image header before a full decode.

- **Browser-inference edge rules (p2-edge-route; architect Option B, aspect bound 2.0):** before any write, `POST .../browser-detection` checks the stored page and returns:
  - `422 unsupported_aspect` when max(w/h, h/w) of the stored dimensions is over 2.0 (exactly 2.0 is accepted);
  - `422 unsupported_orientation` when the stored page's EXIF orientation is not 1, or when its header cannot be verified:
    - JPEG: the first Exif APP1 decides.
    - PNG (p2-png-exif; Chromium applies PNG `eXIf`, as measured by pr-security-engineer): the `eXIf` chunk before IDAT decides. Chunks are scanned from the signature to IDAT or IEND, every scanned chunk's CRC must match, IHDR must come first, the scan is capped at 1,024 chunks, and more than one `eXIf` chunk is rejected.
    - GIF has no orientation.
    - "Cannot be verified" covers malformed or truncated EXIF, an invalid or duplicated orientation tag, and metadata that extends past the 64 KiB scan window before SOS or IDAT;
  - `422 unsupported_color_model` for CMYK (`image.DecodeConfig` `ColorModel`);
  - `500 storage_error` when the page file is missing or unreadable.

  These checks run before the dimensions and revision checks, so a client that reports the EXIF-rotated size still gets `unsupported_orientation`. The bounded readers are in `backend/internal/app/page_orientation.go`; they share one TIFF parser that reads IFD0 only, follows no IFD links, and adds no dependency. Server `/detect` is unchanged and still detects on oriented JPEG, oriented PNG, and CMYK pages. There is no schema or stored-data change.

A mutation check confirmed the tests fail when unknown-field rejection, `manual_edited` protection, or the revision check is removed from the route. The `manual_edited` case was not covered before.

## Verification status

`cd backend && GOCACHE=/tmp/panel-reader-go-cache go test -count=1 ./...` passed (`ok panel-reader/backend/internal/app`). `go vet ./...` and `gofmt -l .` reported no issues. No production Go code changed. These are Go `httptest` route tests. They do not execute the browser App/editor journey or a real browser-to-Go request, which remains **pending**.
