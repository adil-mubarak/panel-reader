# Browser Model Manifest Specification

**Status:** Manifest and artifact hash/size are recorded. Browser-versus-Python parity has been measured through the real inference worker on 59 local pages (29 from a left-to-right Western comic and 30 openly licensed Manga pages), plus 17 edge-input fixtures, and passed the Gate 2 thresholds. Parity compares the two runtimes with each other; it is not accuracy against ground truth. Representative quality, supported-device performance, and release evidence remain pending.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Candidate identity

The architect-approved candidate is `forkger/manga-panel-rfdetr`. The supplied model-card description is Manga-only, box-only, approximately 121 MB, Apache-2.0, with Manga109-s attribution. `frontend/public/models/manga-panel-rfdetr.v1.json` records its source revision, artifact name, measured size, SHA-256, input/output contract, and attribution. The reported `make browser-model` run installed the ONNX file, upstream `LICENSE`, and `NOTICE`; its measured size was 120,592,688 bytes and its SHA-256 matched `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. The model binary is generated/ignored, not committed. Browser-versus-Python parity results are in [Parity evidence](#parity-evidence-gate-2); representative quality remains unverified.

## Required manifest evidence

The frontend has a manifest validator and worker that consume the versioned manifest. The following table separates declared contract from recorded Python and Chromium worker evidence. Parity was measured on local pages and fixtures (see [Parity evidence](#parity-evidence-gate-2)); broader runtime and reader integration remain pending:

| Information | Required evidence | Current state |
|---|---|---|
| Model identifier and immutable version | Model card and source revision | Declared in manifest: `forkger/manga-panel-rfdetr`, revision `0f3e11d`; full source revision pinned by fetch script |
| Artifact location, exact bytes, and SHA-256 | Measured artifact and reproducible digest | Fetch and Chromium worker run used 120,592,688 bytes; expected SHA-256 verified by the worker before session creation |
| Task and supported content | Model card and evaluation scope | Manga-only object detection; box-only |
| Input shape, layout, color order, range, resize/padding, and normalization | Export/runtime inspection and parity evidence | Manifest declares `[1,3,576,576]` FP32 RGB NCHW, stretch resize, bilinear resampling, and normalization. The preprocessing contract is the [resample contract](#preprocessing-resample-contract) plus the [edge-input rules](#edge-input-rules-browser-inference-path). A main-thread copy of the worker's resize produced input values identical to the Python reference's on all 59 measured pages; other engines are unmeasured |
| Output tensor names, shapes, box coordinate convention, class mapping, and confidence semantics | Artifact inspection and reference inference | Python reference validated `dets` `[1,300,4]` and `labels` `[1,300,5]`, decoded panel class channel 1 at threshold 0.4; browser and Python decoded the same boxes on all 59 measured pages (see [Parity evidence](#parity-evidence-gate-2)) |
| Runtime, provider, and compatible versions | Executed browser/device matrix | The manifest `runtime` block (`onnxruntime`, `CPUExecutionProvider`, sequential, one intra-/inter-op thread) describes only the Python reference runner. The manifest has no browser runtime, provider, or version field. Phase 2 browser inference runs on ONNX Runtime Web WASM only. `WEBGPU_EXECUTION_PROVIDER_ENABLED` is `false` in `frontend/src/reader/inference/model-store.ts`. The worker keeps a WebGPU code path, but it stays disabled until Gate 4 measures it. Node 26.12.0 metadata smoke and Chromium 155.0.8059.84 worker benchmark used ONNX Runtime Web 1.31.1 WASM CPU; WebGPU returned no adapter on the benchmark host; supported-device matrix pending |
| Model/software license and required attribution | Exact model-card/license text and distribution review | Apache-2.0 and Manga109-s attribution per supplied model-card description; manifest sets `attribution_required: true` and records the attribution string. See [THIRD_PARTY_NOTICES.md](../../../THIRD_PARTY_NOTICES.md). The UI displays the attribution in the frame editor's browser-provider ("Auto detect provider") panel for Manga comics. The credit links the model repository and Manga109, credits RF-DETR, and links the served model `LICENSE`/`NOTICE`. Legal review is **pending** |
| Training/evaluation data provenance and rights | Model-card lineage and owner review | Manga109-s attribution is noted; underlying data rights review pending |

The model identity is also pinned in frontend code, as `PINNED_MANGA_PANEL_MODEL` in `frontend/src/reader/inference/manifest.ts` (security finding F4). The pin covers `model_id`, `source.file_commit`, `source.file`, `source.sha256`, and `source.size_bytes`. The manifest validator rejects a served manifest that does not match these values before any model bytes are fetched, so replacing both the manifest and the ONNX file cannot load a different model. The Go route keeps its own allowlist constants in `backend/internal/app/browser_detection_routes.go`. `TestBrowserDetectionModelIdentityMatchesFrontendManifest` (`backend/internal/app/browser_detection_identity_test.go`) checks them against the manifest file.

The manifest must not be considered verified until each artifact-bound field is supported by recorded evidence. A SHA-256 digest establishes byte identity only; it does not establish provenance or permission to use or distribute the artifact.

## Preprocessing resample contract

The manifest's `input.preprocessing.resample` value is `"bilinear"`. It means Pillow 13.0.0 `Image.resize((576, 576), Image.BILINEAR)`, applied to the full-resolution decoded page as a stretch with no letterbox. The Python reference environment is defined by `ai-service/requirements-browser-reference.txt`, which pins `numpy==2.5.5`, `onnxruntime==1.22.1`, and `Pillow==13.0.0`. `ai-service/scripts/manga_panel_reference.py` records the installed numpy, Pillow, and onnxruntime versions in its output. No Make target or script installs this file automatically. `ai-service/requirements.txt` defines the AI inference service, not the browser-parity reference. Pillow's BILINEAR resize is antialiased: the filter widens when downscaling. It is not a plain two-tap bilinear sample. The steps are:

1. Decode the page to 8-bit RGB at full resolution, after the [edge-input rules](#edge-input-rules-browser-inference-path) have been applied (alpha is composited onto white before this step; the resampler itself ignores alpha).
2. Run a separable two-pass resample, rounding to uint8 between passes. The pass order follows Pillow 13's `ImagingResampleInner`. The vertical pass runs first only when `(inH - outH) > 0` and `(inH - outH) > 2 * (inW - outW)`. Otherwise the horizontal pass runs first.
3. Use a triangle filter with `support = max(1, in/out)` and `center = (i + 0.5) * in/out`.
4. Take taps from `trunc(center - support + 0.5)` to `trunc(center + support + 0.5)`, clamped to the image.
5. Normalize the weights and convert them to 22-bit fixed point, rounding half away from zero.
6. Start the accumulator at `2^21`. The result is `clamp(acc >> 22, 0, 255)`.
7. Scale by `1/255` and apply ImageNet mean/std normalization, as the manifest declares.

**Python reference.** `ai-service/scripts/manga_panel_reference.py` calls Pillow's `Image.resize` with `Image.Resampling.BILINEAR`. It does not read the `resample` field.

**Browser worker.** The worker implements an exact JavaScript port of this algorithm in `frontend/src/reader/inference/pil-resample.ts`. `pillowHorizontalFirst` implements the pass-order rule above. The worker reads the decoded page in row bands through a band-sized `OffscreenCanvas`. That canvas copies source rows 1:1 and does not resize, so the worker never holds a full-frame RGBA copy. Canvas `drawImage` resizing and `createImageBitmap` resize options are no longer used for model input. `tests/pil-resample.test.ts` runs as part of `npm run test:inference` and covers:
- byte-for-byte and SHA-256 equality with Pillow-generated fixtures;
- the pass-order rule;
- banded output that is bit-exact with the full-frame reference for both pass orders.

**Edge inputs.** EXIF orientation, ICC profiles, alpha, bit depth, CMYK, and extreme aspect ratios are governed by the [edge-input rules](#edge-input-rules-browser-inference-path), which apply before this resample.

**Possible future change.** After Gate 3 ground truth is frozen, a single A/B run may compare this antialiased resize with a non-antialiased bilinear variant. If the non-antialiased variant is chosen, both variants would be "bilinear", so the current value could no longer tell the two contracts apart. A machine-checked discriminator would then be required. The options are a new enum value under manifest schema version 2 (the frontend validator pins the exact `"bilinear"` string), or an additive `antialias` field that the validator and Python reference both enforce. The TypeScript validator, worker, Python reference, and manifest would change together. No such change has been made, and the current manifest JSON is unchanged.

## Edge-input rules (browser-inference path)

These rules apply to `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection` and to the browser and Python reference runtimes. Server detection, import, and stored data are unchanged. Every inference runtime works on the **raw stored raster** of the page. The route rejects pages it cannot treat that way; there is no silent fallback to server detection, and a rejection changes nothing in storage.

### Rules

| Input | Rule | Rejection |
|---|---|---|
| EXIF orientation (JPEG) | The stored page is not rotated or flipped. Go reads the page file's first 64 KiB, takes the first Exif APP1 segment before the scan data, and reads the IFD0 Orientation tag. A missing tag means 1. Any value other than 1 is rejected. | `422 unsupported_orientation` |
| EXIF orientation (PNG) | Go scans PNG chunks from the signature up to the first `IDAT` (or `IEND`) and reads an `eXIf` chunk if present. An `eXIf` after `IDAT` is not read. Every scanned chunk must lie inside the 64 KiB window and pass its CRC; at most 1,024 chunks are scanned. | `422 unsupported_orientation` |
| EXIF/eXIf that cannot be verified | Truncated or malformed headers, metadata that extends past the 64 KiB window, a bad TIFF header, an Orientation tag that is not a single SHORT, a value outside 1 to 8, a duplicate Orientation tag, and **more than one `eXIf` chunk in a PNG** all fail closed. | `422 unsupported_orientation` |
| GIF | GIF has no orientation tag and counts as orientation 1. | none |
| CMYK | `image.DecodeConfig` reports the CMYK color model. | `422 unsupported_color_model` |
| Aspect ratio | `max(width/height, height/width)` of the **stored** page dimensions is greater than 2.0. Exactly 2.0 is accepted. This check runs first, before the file is read. | `422 unsupported_aspect` |
| ICC profile | Ignored. All runtimes use the raw decoded samples. | none |
| Alpha, palette transparency | Composited onto opaque white before resampling. Python uses `alpha_composite` over white (palette and `tRNS` pages go through RGBA first); the browser fills the canvas white before drawing. | none |
| 16-bit samples | Reduced to 8 bits with `>> 8`. | none |
| Grayscale | Replicated to three channels. | none |

The three codes use the existing error body. The exact messages are in [UPDATED_API_DOCUMENTATION.md](./UPDATED_API_DOCUMENTATION.md#edge-input-rejections-on-browser-detection). The route runs these checks after the Manga content-type check and before the submitted-dimension check (`400 image_dimensions_mismatch`) and the revision check (`409 revision_conflict`). The code is in `backend/internal/app/browser_detection_routes.go` (`checkBrowserInferencePage`) and `backend/internal/app/page_orientation.go`. An unreadable stored file returns `500 storage_error`.

### Implementations

- **Go (trusted).** The route above enforces the orientation, CMYK, and aspect rules from the stored file and stored dimensions. The browser's own checks are best effort.
- **Browser client.** `frontend/src/reader/inference/browser-detection.ts` decodes the page from its bytes (a `Blob`), not from the reader's `<img>`, using `RAW_BITMAP_OPTIONS`: `imageOrientation: "none"`, `colorSpaceConversion: "none"`, and `premultiplyAlpha: "none"`. If the engine throws a `TypeError` for `"none"`, it retries with `"from-image"`. It requires the decoded size to equal the stored size, which catches a 90-degree rotation (EXIF orientations 5 to 8) before inference. `browserAspectError` applies the 2.0 bound before decoding. `frontend/src/reader/frames-api.ts` maps the three 422 codes to user messages that point to server detection. The worker composites onto white and reads the bitmap in row bands (see the [resample contract](#preprocessing-resample-contract)).
- **Python reference.** `ai-service/scripts/manga_panel_reference.py` runs `check_page_geometry`, the orientation checks, and `page_to_rgb` before the unchanged resize. It raises a `RuntimeError` whose message starts with the Go code (`unsupported_orientation`, `unsupported_color_model`, `unsupported_aspect`) and also `page_too_large` for pages over 65,535 pixels a side or 60 megapixels. PNG orientation is a line-by-line port of the Go reader and runs on the file's first 64 KiB before Pillow opens it. JPEG orientation uses Pillow's `getexif` instead of a port of the Go reader, so its handling of malformed JPEG EXIF data can differ from Go's. CMYK and other unsupported Pillow modes are rejected; 16-bit grayscale uses `>> 8`; 16-bit grayscale with transparency is rejected.

### What Chromium 155 does (measured)

These measurements are from Chromium 155 on full-resolution bitmaps, compared with Pillow. Firefox, Safari, and other engines have not been measured.

- **`imageOrientation: "none"` is accepted without error but ignored.** Chromium still applies EXIF orientation. For JPEG orientations 2 to 8 the bitmap equals Pillow's `exif_transpose` exactly. The client therefore cannot obtain a raw raster in Chromium. Orientations 5 to 8 are caught by the decoded-size check. For orientations 2 to 4 the page size does not change, so inference runs on oriented pixels and the **Go `422 unsupported_orientation` is what stops the submission**. Nothing is persisted, but that inference run is wasted.
- **PNG `eXIf`:** Chromium applies it when it comes before `IDAT` and ignores it after `IDAT`. Go reads only before `IDAT`, which matches Chromium here. No gap was measured in Chromium 155.
- **ICC:** `colorSpaceConversion: "none"` returns the raw samples, identical to Pillow. The default option converts them.
- **CMYK:** the browser decodes to RGB identically to Pillow's plain `convert("RGB")`. The client does not reject CMYK; Go does.
- **Alpha:** compositing onto white matched Pillow exactly on all 65,536 color-and-alpha combinations of a probe image, and on a partial-alpha PNG and a palette-transparency PNG.
- **16-bit:** Chromium reduces with `>> 8`, matching on all 65,536 values for grayscale and RGB.

### Edge-fixture agreement

Python, the browser client, and the Go route agree on all 17 edge fixtures: eight that all runtimes accept with matching output (baseline RGB, grayscale, an ICC-tagged file, palette with transparency, 16-bit grayscale, 16-bit RGB, partial-alpha RGBA, and a 300x450 page), CMYK, JPEG orientations 2 to 8, and an extreme 600x12000 page. The Go route outcomes for these fixtures come from the backend tests and code reading, not from the parity harness. Four supplementary PNG `eXIf` fixtures were added later. After Python gained the PNG orientation check, a re-run of the 80 parity items showed that the three PNG fixtures with an `eXIf` before `IDAT` now reject in Python, as in Go, while the fixture with `eXIf` after `IDAT` still runs with identical output.

### Not verified

- Firefox and Safari behavior for any rule above, and WebGPU (disabled in Phase 2).
- A page near the 60 megapixel limit, and a real page with a transparent background.
- Exact Python/Go agreement on malformed JPEG EXIF data (see the Python note above).
- The reader and editor already misalign pages whose EXIF orientation is not 1, because the stored dimensions ignore EXIF. This predates Phase 2, was found by code reading, and was not reproduced in a browser. The edge rules do not fix it; they only keep such pages out of browser inference.

All 29 local library pages and 430 pages in the two evaluation volumes were checked by header scan and carry no ICC profile and no EXIF orientation, so none of them is affected by these rules.

## Parity evidence (Gate 2)

**What this measures.** Browser-versus-Python agreement for the same page, model, and threshold (0.40). It does not measure detection accuracy against ground truth; representative quality is a separate, pending gate.

**Method.** The real `MangaInferenceWorker` ran in headless Chromium 155 on ONNX Runtime Web 1.31.1 WASM, from a frozen snapshot of the frontend whose inference sources were hash-verified against the live code. Each page went through the product path: manifest validation, SHA-256-verified model load, raw-bitmap decode, banded Pillow-exact resize, inference, and decoding. The Python side was `manga_panel_reference.py` with ONNX Runtime 1.22.1 CPU and Pillow 13.0.0 (see the reference environment in the [resample contract](#preprocessing-resample-contract)). Candidates were matched one to one by IoU on normalized top-left boxes, and reading order used a port of the Go `sortDetectedPanels` rule for left-to-right pages. No provider other than WASM ran. Page images and local paths are not part of this document.

**Results (aggregates).**

| Metric | Gate 2 threshold | 29 left-to-right pages (JPEG, 1988x3057) | 30 Manga pages from two other volumes, not in the ground-truth selection (JPEG, 3143x4445) |
|---|---|---|---|
| Runtime failures / non-finite outputs | 0 | 0 | 0 |
| Pages with equal candidate count | at least 95% | 29 of 29 (147 vs 147 candidates) | 30 of 30 (130 vs 130 candidates) |
| Unmatched candidates | none outside the borderline rule | 0 | 0 |
| Matched-pair IoU (minimum) | at least 0.95 | 0.99995 | 0.99994 |
| Per-page mean IoU (minimum) | at least 0.98 | 0.99997 | 0.99994 |
| Normalized coordinate delta | p95 at most 0.005, max at most 0.01 | p95 2.4e-6, max 6.5e-6 | p95 2.6e-6, max 2.2e-5 |
| Confidence delta | p95 at most 0.05 | p95 1.7e-5, max 1.8e-4 | p95 1.2e-5, max 3.5e-3 |
| Reading order identical | 100% of equal-count pages | 29 of 29 | 30 of 30 |
| Resized input values vs Python (mean/p99/max abs. level difference) | advisory: mean at most 1, p99 at most 8 | 0 / 0 / 0 on 29 of 29 | 0 / 0 / 0 on 30 of 30 |

All thresholds passed. The input-value comparison used a main-thread copy of the worker's resize on the same bitmap, not a tensor read from inside the worker. The remaining box and confidence differences therefore come from WASM versus CPU floating-point math, not preprocessing. For comparison, the earlier canvas-resize path disagreed on candidate count on 6 of the 29 pages (minimum IoU 0.739); the Pillow-exact resize removed that.

**Not covered.**
- Both page sets are JPEG and use the horizontal-first resize branch. The vertical-first branch is covered by unit fixtures and a NumPy pass-order check, not by a real-browser page.
- Representative quality, the worker's behavior in the App/editor journey, other browsers and devices, WebGPU, and Go route execution inside this harness.
- The 30-page set is a parity set, not a quality set; its pages were chosen only by page number, with no overlap with the ground-truth selection.

## Compatibility with current code

The manifest's `decoding.box_output` value, `"normalized xyxy clipped to [0, 1]"`, describes the Python reference decoder's output. The browser decoder (`frontend/src/reader/inference/decoder.ts`) applies the same clipping but then converts each box to top-left `x`, `y`, `width`, `height`. The frontend manifest validator requires the exact `box_output` string, so the field identifies the reference decoding rather than the browser's output format. Renaming or redefining this field requires a manifest schema v2; schema version 1 keeps the current value.

The frontend worker decodes the declared tensor outputs into panel candidates, and the geometry helper maps normalized top-left `x`, `y`, `width`, `height`, and confidence values to rectangle frames. Frontend inference contract tests/build passed, and the Chromium worker run verified manifest/model loading, hash verification, ONNX session setup, preprocessing and inference execution. Browser/Python parity results are in [Parity evidence](#parity-evidence-gate-2). The parity runs call the worker directly; the full App/editor journey is not covered by them, and representative accuracy remains unverified.

## Validation status

The reported artifact fetch/hash verification, Python ONNX execution, Node WASM CPU model-metadata smoke, Chromium WASM worker smoke, and the real-worker Python/browser parity runs described in [Parity evidence](#parity-evidence-gate-2) are complete for the recorded artifact. The earlier one-fixture synthetic parity result is not carried forward, because it was measured before the Pillow-exact resize and the edge-input rules. `npm run test:inference` and `npm run build` passed. Integrated reader execution, parity on authorized representative pages, supported-browser/device validation, legal/provenance review, and representative quality remain **pending**. A SHA-256 digest establishes byte identity, not provenance or permission to use or distribute the artifact.
