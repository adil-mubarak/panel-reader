# API Documentation Update: Browser Inference Status

**Status:** The candidate-submission route and frontend request builder use the architect-approved top-level body. Backend route tests, frontend inference contract tests/build, and a Chromium worker smoke ran/passed; end-to-end App/editor submission remains unverified.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Current detection API

The reader's existing Auto Detect action continues to post to:

```http
POST /api/v1/comics/{comicID}/pages/{pageNumber}/detect
POST /api/v1/comics/{comicID}/pages/{pageNumber}/detect?reset=true
```

The Go backend owns existing detection orchestration, validation, persistence, revision behavior, and response construction. The current reader action still uses server detection by default; App source also has an opt-in Manga browser path. Its worker ran in Chromium, but the complete reader/editor journey remains unverified.

Page image responses set `Cache-Control: private, max-age=31536000, immutable`; this is a private browser-cache policy and does not make the image response public.

## RF-DETR integration status

Backend code registers `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection` with optional `?reset=true`. App source calls it when the opt-in Manga provider is selected; the worker was run in Chromium, but reader-to-route execution remains unverified. It limits JSON bodies to 1 MiB, accepts at most 300 candidates, allowlists the model ID/revision/digest, validates normalized bounds/confidence, requires Manga content and matching image dimensions/revision, protects manual frames unless reset is requested, and persists frames/report transactionally while marking frame setup complete. A successful response uses the existing frames response shape with the incremented revision, frames, review status, and detection report. Backend route tests passed as part of the recorded `make test` run.

## API compatibility work pending

The architect-approved top-level browser-detection body fields are:

| Field | Meaning/status |
|---|---|
| `revision` | Expected page/frame revision |
| `imageWidth` | Source page width in pixels |
| `imageHeight` | Source page height in pixels |
| `coordinateSpace` | Must be `normalized_page` |
| `modelId` | Must be `forkger/manga-panel-rfdetr` |
| `modelRevision` | Must be the pinned file revision `0f3e11d` |
| `modelSha256` | Must be `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29` |
| `candidates` | List of `{x, y, width, height, confidence}` boxes in the declared normalized coordinate space |

The current Go route reads these approved top-level fields and enforces `coordinateSpace: "normalized_page"`. It validates page dimensions and revision against stored page metadata, restricts the content type to Manga, allowlists `modelId`, `modelRevision`, and `modelSha256`, and assigns the approved model provenance to persisted detected frames. It does not store separate manifest/license fields.

The frontend `createBrowserDetectionRequest` source constructs the approved body, including `imageWidth`, `imageHeight`, and `coordinateSpace: "normalized_page"`. App code calls the worker and submits this body to the route when the opt-in Manga provider is selected. `npm run test:inference` and `npm run build` passed; the Chromium worker smoke ran. The complete browser-to-route flow remains pending.

The route's persisted `modelVersion` is `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`; frames use the existing `source`, `confidence`, and `modelVersion` fields.

Integrated browser-to-route execution is **pending**. Backend and frontend test evidence are recorded in [BACKEND_COMPATIBILITY_REPORT.md](./BACKEND_COMPATIBILITY_REPORT.md) and [FRONTEND_TEST_REPORT.md](./FRONTEND_TEST_REPORT.md). See [CURRENT_API_CONTRACTS.md](../phase-0/CURRENT_API_CONTRACTS.md) for the existing API snapshot.
