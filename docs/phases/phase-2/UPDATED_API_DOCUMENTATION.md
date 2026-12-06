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

## Request guards (all routes)

The guards below are implemented in `backend/internal/app/request_guard.go` and `app.go`. They are covered by `backend/internal/app/security_regression_test.go` and `backend/cmd/server/main_test.go`. All error responses use the existing error shape that `writeError` emits:

```json
{"error":{"code":"<code>","message":"<message>"}}
```

| Status | Code | Message (exact) | When |
|---|---|---|---|
| `421 Misdirected Request` | `invalid_host` | `Request host is not allowed.` | On every route and method, including `OPTIONS` preflight, when the `Host` header names a hostname outside the allowlist or is empty. |
| `403 Forbidden` | `invalid_origin` | `Request origin is not allowed.` | For any method other than `GET`, `HEAD`, or `OPTIONS` that carries an `Origin` header that does not exactly match an allowed origin (see the origin allowlist below). That covers non-`http`/`https` schemes and `Origin: null`. This includes multipart upload and body-less `POST`/`DELETE` routes. |
| `415 Unsupported Media Type` | `unsupported_media_type` | `Content-Type must be application/json.` | On the JSON-body routes listed below, when `Content-Type` is missing, unparsable, or has a media type other than `application/json`. Parameters such as `; charset=utf-8` are accepted. |

The host check runs before the origin check, and both run before CORS and route handling. Requests without an `Origin` header, such as `curl`, are not subject to the origin check.

**Host allowlist.** `127.0.0.1`, `localhost`, and `::1` (written `[::1]` in a `Host` header) are always allowed on any port. Hostnames are matched case-insensitively and ports are ignored. `PANEL_READER_ALLOWED_HOSTS` adds hostnames for deliberate non-loopback deployments. It is a comma-separated list, read by `envHostList` in `backend/cmd/server/main.go`:
- Blank entries are skipped.
- An entry containing `/`, `*`, `@`, or a space is ignored, and the server logs a warning.
- An entry with a `host:port` form is reduced to its hostname.

The variable is unset by default. It governs only the `Host` check.

**Origin allowlist.** For mutating requests, the `Origin` header must exactly match an allowed origin after normalization (`normalizeOrigin` in `request_guard.go`):
- Scheme and host are lowercased.
- Default ports (`http` 80, `https` 443) are dropped.
- Any other port must match exactly.

Values with a user, a path other than `/`, a query, or a fragment are not valid origins.

The default allowed origins are the local Vite dev-server origins: `http://localhost:5173` and `http://127.0.0.1:5173`. `PANEL_READER_ALLOWED_ORIGINS` adds origins as a comma-separated list of `scheme://host[:port]` values, read by `envList` in `backend/cmd/server/main.go`. Entries are trimmed and blank entries skipped. Entries that are not valid origins are ignored, and the server logs a warning. The variable is unset by default.

Requests without an `Origin` header are not subject to this check.

**JSON-body routes that require `Content-Type: application/json`:**

```http
PUT  /api/v1/comics/{comicID}
PUT  /api/v1/comics/{comicID}/progress
PUT  /api/v1/comics/{comicID}/pages/{pageNumber}/panels
PUT  /api/v1/comics/{comicID}/pages/{pageNumber}/frames
POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection
```

`POST /api/v1/comics`, which takes a multipart upload, is not subject to the content-type check.

**`X-Content-Type-Options: nosniff`.** Every JSON response, including errors, carries this header together with `Content-Type: application/json`. Page image responses (`GET /api/v1/comics/{comicID}/pages/{pageNumber}/image`) also set it, alongside the stored page media type.

## Page size limits

Pages are limited to 60,000,000 pixels (60 megapixels) and 65,535 pixels per side (`maxPagePixels` and `maxPageSide` in `backend/internal/app/importers.go`). `checkPageDimensions` reads only the image header, before decoding the full image. It applies at the following points:

- **CBZ/CBR pages and rendered PDF pages, during import.** An oversized or invalid page fails the import. The import is asynchronous, so the failure does not arrive as an HTTP error response: the comic's `status` and `phase` become `failed`, and `error_message` holds the text below.
- **PDFs, before rendering.** PDF import requires both `pdftocairo` and `pdfinfo` (Poppler). The importer reads the page count and every page size with `pdfinfo` and converts each size at the 160 DPI render resolution. If any page would exceed the limits, the import fails before `pdftocairo` runs. Rendered pages are checked again during import.
- **Server detection.** Both detect routes return HTTP 422 when a stored page exceeds the limits; see [Detection page-size errors](#detection-page-size-errors). The built-in structural detector also checks the image header before the full decode.

The error text is exact. The page name is the archive entry name or `PDF page <n>`:

```text
<name> is too large (<width> x <height> pixels); pages are limited to 60 megapixels and 65535 pixels per side
<name> has invalid image dimensions
```

### PDF import failure messages

These messages come from `renderPDF` and `failComic`. Like the page-size errors, they appear in the comic's `error_message` with `status` and `phase` set to `failed`. They are not HTTP error responses.

| Condition | `error_message` (exact) |
|---|---|
| `pdftocairo` or `pdfinfo` is not on `PATH` | `PDF support requires pdftocairo and pdfinfo from the poppler-utils package.` |
| `pdfinfo` fails, reports no page count, or reports fewer or more page sizes than pages | `The PDF is malformed, encrypted, or could not be inspected.` |
| `pdfinfo` reports more pages than the import entry limit | `The PDF contains too many pages.` |
| `pdftocairo` fails while rendering a page | `The PDF is malformed, encrypted, or could not be rendered.` |

## Detection page-size errors

`POST /api/v1/comics/{comicID}/pages/{pageNumber}/detect` and `POST /api/v1/comics/{comicID}/detect` (each with optional `?reset=true`) return HTTP 422 when a page exceeds the page size limits. The message is the exact `checkPageDimensions` text:

```json
{"error":{"code":"page_too_large","message":"Page <n> is too large (<width> x <height> pixels); pages are limited to 60 megapixels and 65535 pixels per side"}}
```

- **Single-page route.** The route reads the stored page file's image header before detection runs and before any external detector sees the page.
- **Whole-comic route.** Before any detection runs, the route checks every page against the limits using both its stored `width`/`height` and its file's image header, because the stored size may be out of date. A 422 `page_too_large` is therefore returned before any page is detected, and no page's frames or revision change (`TestDetectComicRejectsOversizedFileWithStaleStoredSize`, `TestDetectComicOversizedLaterFileDetectsNothing`). Other failures during the run, such as `500 detection_error`, keep the pages already detected, because each page is saved independently. Each of those pages gets one revision increment, and later pages are left untouched (`TestDetectComicMidwayFailureKeepsEarlierPagesIndependently`).

## RF-DETR integration status

Backend code registers `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection` with optional `?reset=true`. App source calls it when the opt-in Manga provider is selected; the worker was run in Chromium, but reader-to-route execution remains unverified. It limits JSON bodies to 1 MiB, accepts at most 300 candidates, allowlists the model ID/revision/digest, requires every request and candidate key, validates normalized bounds, a 0.4 confidence floor, and a one-page-pixel minimum side (see [Browser-detection request validation](#browser-detection-request-validation)), requires Manga content and matching image dimensions/revision, protects manual frames unless reset is requested, and persists frames/report transactionally while marking frame setup complete. A successful response uses the existing frames response shape with the incremented revision, frames, review status, and detection report. Backend route tests passed as part of the recorded `make test` run.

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

### Browser-detection request validation

The route requires `Content-Type: application/json` (`415 unsupported_media_type` otherwise; see [Request guards](#request-guards-all-routes)). Its body is decoded strictly:

- Every top-level key above and every candidate key (`x`, `y`, `width`, `height`, `confidence`) must be present.
- A missing key or a `null` value is rejected. `candidates: null` is rejected; `candidates: []` is allowed.
- Unknown keys, trailing JSON, and bodies over 1 MiB are rejected.

Rejections return HTTP 400:

```json
{"error":{"code":"invalid_detection","message":"A revision, image dimensions, coordinate space, model identity, and candidates are required."}}
```

Rejected metadata also returns HTTP 400. That covers a negative `revision`, non-positive dimensions, a wrong `coordinateSpace`, a model identity that is not allowlisted, or more than 300 candidates:

```json
{"error":{"code":"invalid_detection","message":"Browser detection metadata or candidate count is invalid."}}
```

Each candidate must:

- be finite;
- have `x >= 0`, `y >= 0`, `width > 0`, `height > 0`, `x + width <= 1`, and `y + height <= 1`;
- have `confidence` between `0.4` and `1` inclusive (the floor matches the manifest/decoder panel threshold);
- be at least one page pixel per side (`width * imageWidth >= 1` and `height * imageHeight >= 1`).

Otherwise the route returns HTTP 400:

```json
{"error":{"code":"invalid_detection","message":"Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between 0.4 and 1."}}
```

None of these rejections change stored data.

### Edge-input rejections on browser-detection

After the body validation above and the Manga content-type check (`400 invalid_content_type`), the route checks the stored page itself. It trusts the stored page dimensions and reads the stored page file's header, because EXIF orientation and the color model are not recorded at import. These checks run before the submitted-dimension check (`400 image_dimensions_mismatch`) and the revision check (`409 revision_conflict`). They run in the order below, and a rejection changes no stored data. The rules and their reasoning are in [Edge-input rules](./MODEL_MANIFEST_SPEC.md#edge-input-rules-browser-inference-path). The code is `checkBrowserInferencePage` in `backend/internal/app/browser_detection_routes.go` and `backend/internal/app/page_orientation.go`; the codes are covered by `TestSubmitBrowserDetectionEdgeRules` and `TestSubmitBrowserDetectionPNGOrientation`.

All three use HTTP `422 Unprocessable Entity` and the standard error body.

**`unsupported_aspect`.** The stored page's `max(width/height, height/width)` is greater than 2.0. Exactly 2.0 is accepted.

```json
{"error":{"code":"unsupported_aspect","message":"On-device detection supports pages up to a 2:1 aspect ratio; use server detection for this page."}}
```

**`unsupported_orientation`.** The page's EXIF orientation is not 1, or it cannot be verified. That covers a JPEG Exif APP1 or a PNG `eXIf` chunk before the first `IDAT`. Truncated or malformed headers, metadata past the first 64 KiB, an invalid Orientation tag, and a PNG with more than one `eXIf` chunk are rejected the same way.

```json
{"error":{"code":"unsupported_orientation","message":"On-device detection does not support rotated or flipped pages (EXIF orientation); use server detection for this page."}}
```

**`unsupported_color_model`.** The page uses the CMYK color model.

```json
{"error":{"code":"unsupported_color_model","message":"On-device detection does not support CMYK pages; use server detection for this page."}}
```

If the stored page file cannot be read or decoded, the route returns `500`:

```json
{"error":{"code":"storage_error","message":"Could not read the stored page image."}}
```

Server detection (`POST .../detect`) is not subject to these three rules. The frontend maps all three 422 codes to messages that direct the user to server detection, and it checks the aspect bound before inference so no work is wasted on that case.

The current Go route reads these approved top-level fields and enforces `coordinateSpace: "normalized_page"`. It validates page dimensions and revision against stored page metadata, restricts the content type to Manga, allowlists `modelId`, `modelRevision`, and `modelSha256`, and assigns the approved model provenance to persisted detected frames. It does not store separate manifest/license fields.

The frontend `createBrowserDetectionRequest` source constructs the approved body, including `imageWidth`, `imageHeight`, and `coordinateSpace: "normalized_page"`. App code calls the worker and submits this body to the route when the opt-in Manga provider is selected. `npm run test:inference` and `npm run build` passed; the Chromium worker smoke ran. The complete browser-to-route flow remains pending.

The route's persisted `modelVersion` is `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`; frames use the existing `source`, `confidence`, and `modelVersion` fields.

Integrated browser-to-route execution is **pending**. Backend and frontend test evidence are recorded in [BACKEND_COMPATIBILITY_REPORT.md](./BACKEND_COMPATIBILITY_REPORT.md) and [FRONTEND_TEST_REPORT.md](./FRONTEND_TEST_REPORT.md). See [CURRENT_API_CONTRACTS.md](../phase-0/CURRENT_API_CONTRACTS.md) for the existing API snapshot.

## Comic browser detection (Phase 3, C1)

The same route, `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection`, now accepts a second pinned model. The body fields are unchanged. The backend selects a registry entry from the exact `(modelId, modelRevision, modelSha256)` triple (`backend/internal/app/browser_model_registry.go`, which tests require to equal `models/registry.json`). Each entry sets the content types it may write, a confidence floor and a candidate cap. Revoked or unknown triples return `400 invalid_detection`.

| Entry | `modelId` | `modelRevision` | `modelSha256` | Content type | Confidence floor |
|---|---|---|---|---|---|
| `manga-b1` | `forkger/manga-panel-rfdetr` | `0f3e11d` | `38d42cd9…c37a29` (full value above) | `manga` | 0.4 |
| `comic-c1` | `panel-reader/comic-panel-yolo11s-seg` | `a06a192` | `d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9` | `comic` | 0.6 |

- **Per-model confidence message.** A candidate below the entry's floor, or above 1, returns `400 invalid_detection` with `Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between <floor> and 1.` where `<floor>` is `0.4` or `0.6`. The 0.4 text in the section above applies to the Manga model only.
- **Content-type gate.** The stored `comics.content_type` must be in the entry's list; otherwise `400 invalid_content_type` with `This browser model does not support <type> pages.` A webtoon has no browser model.
- **Persisted provenance.** `modelVersion` is `browser/<modelId>@<revision>+sha256:<sha256>` for the selected entry. The candidate cap (300), 1 MiB body limit, edge-input rules (including the 2.0 aspect bound) and revision checks are unchanged.
- **Client opt-in.** The frontend stores the browser-provider choice per content type; server detection is the default and the only rollback for `comic`.
- **Localhost only, personal use.** C1 is AGPL-3.0 weights trained on DCM772 annotations with no stated licence (owner decision 31). See [THIRD_PARTY_NOTICES.md](../../../THIRD_PARTY_NOTICES.md). Install the ONNX with `make browser-model-comic SOURCE=<path>`.
- **Evidence.** Backend registry and route tests exist (`browser_model_registry_test.go`, `browser_detection_routes_test.go`); end-to-end reader execution and browser parity for C1 are not yet documented as verified.
