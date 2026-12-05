# Frame Provenance Specification

**Status:** Draft for the candidate browser path; backend and frontend contract checks passed, but the integrated browser inference submission has not been verified end to end.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Existing frame fields

The backend frame representation already includes `source`, `confidence`, and `modelVersion` fields. The current frontend helper maps supplied boxes into rectangle frames with `source: "detected"`, confidence, and a caller-provided model-version string. The helper's test value `rfdetr/panel-v1` is a fixture, not the server's approved candidate identity. The Go browser candidate route constructs `modelVersion` as `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29` and persists detector source/confidence through existing frame fields when called.

The frontend's reading order and model-version string are not persisted. In the App flow, `adaptRfdetrPanelBoxes` sorts candidates and passes the manifest revision (`0f3e11d`) as the local frames' model version. Only `x`, `y`, `width`, `height`, and `confidence` are submitted, however. The Go route (`backend/internal/app/browser_detection_routes.go`) assigns its constant `browserDetectionModelVersion` to every frame. It then re-sorts with `sortDetectedPanels` (`backend/internal/app/external_detector.go`), which sets `order` to 1..N and `name` to `Detected panel N`. The persisted order and `modelVersion` are the Go values, and the App uses the server response. Reading-order checks must therefore use the Go order.

These fields alone do not bind a stored frame to all manifest and license details. A Go ingestion route is present and App source submits candidates to it in the opt-in browser path; the Chromium run exercised the worker only, not this submission path. End-to-end provenance behavior has not been verified. No new persistence column is introduced by the route.

## Provenance evidence needed for an eventual integration

For each inference run, retain enough evidence to identify the source of a candidate and audit its acceptance. The proposed evidence record should be tied to the model manifest and include:

- Stable model identifier and immutable model version.
- Manifest/artifact digest, with the manifest version.
- Detector path/provider identity and inference timestamp or run identifier where supported by the agreed contract.
- Page/comic association and image dimensions used for normalized coordinates.
- Confidence and normalized rectangle geometry for each candidate.
- User review/edit state kept distinct from machine-generated provenance.

The architect-approved top-level request fields are `revision`, `imageWidth`, `imageHeight`, `coordinateSpace`, `modelId`, `modelRevision`, `modelSha256`, and `candidates`. The current Go route accepts these fields and requires `coordinateSpace` to equal `normalized_page`. App source now builds and submits this shape in the opt-in browser path, but the end-to-end flow has not been exercised. The route associates the candidate with the URL page and validates submitted dimensions/revision against stored page metadata. Go remains the owner of persisted frames; the browser must not write directly to storage or SQLite.

## Empty results

**Current behavior; whether it is the intended behavior is pending confirmation.** The route handles an empty `candidates` list as follows:

- **Page with no frames:** the route accepts the request in one transaction. It increments the page revision, sets `frame_setup_complete=1`, stores zero frames, and records a detection report with the `no_panels` warning, so `review_status` becomes `review_recommended`. The response is HTTP 200 with zero frames.
- **Page with existing frames:** the route rejects the request with HTTP 409 `empty_candidates` and makes no changes, even with `reset=true`.

As a result, a page with no detections is marked as set up with zero frames. This matters for non-panel pages during Phase 2 quality evaluation. The behavior should be confirmed or changed before release.

## Candidate limits

The supplied model-card description is Manga-only and box-only. Provenance must not imply polygon segmentation, Comic or Webtoon support, panel accuracy, or production approval. Model rights and Manga109-s attribution must remain traceable to the exact reviewed model-card revision.

## Validation status

The route records `source: detected`, confidence, and `modelVersion` in existing frame fields. Its model version is `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`; it does not persist separate manifest/license fields. Go route tests passed in `GOCACHE=/tmp/panel-reader-go-cache make test` (exit code 0); frontend inference contract tests and the frontend build also passed as recorded. Execution of the wired frontend-to-route flow, export traceability, and rights review remain pending; these tests do not verify end-to-end provenance.
