# Phase 3 Design: Model Registry and C1 Browser Detection for `comic`

**Status:** PROPOSED (design only, 2026-12-06). Nothing in this document is implemented. "Current" statements describe the code at `feat/deploy` HEAD `e5bbd29`. "Proposed" statements need owner and orchestrator agreement before any code changes.

**Inputs:** [OWNER_DECISIONS.md](./OWNER_DECISIONS.md) decisions 1, 2, 9, 16, 29 and 30; [CANDIDATE_DECISION_PREREGISTRATION.md](./CANDIDATE_DECISION_PREREGISTRATION.md) §2.2, §5 step 2 and §6.3; [EVALUATION_METHODOLOGY_PROPOSAL.md](./EVALUATION_METHODOLOGY_PROPOSAL.md) §5; Phase 2 [MODEL_MANIFEST_SPEC.md](../phase-2/MODEL_MANIFEST_SPEC.md) and [FRAME_PROVENANCE_SPEC.md](../phase-2/FRAME_PROVENANCE_SPEC.md); the C1 lock record (`~/panel-reader-eval/work/lead/p3/candidate-lock-c1.json`, outside the repository); and the Python reference, `ai-service/scripts/predict_yolo_seg_onnx.py` with `panel_predict_common.py`.

## 0. Decision summary

| # | Proposal | Why |
|---|---|---|
| D1 | A checked-in registry, `models/registry.json`, is the **build-time source of truth**. Go and TypeScript keep their own pinned tables in code, and tests require both tables to equal the registry. The registry is never fetched at runtime. | Keeps security finding F4: identity is pinned in code, not in served configuration. Neither `go:embed` (Go cannot embed files from outside its module directory) nor Vite needs to read outside its root. |
| D2 | Two entries: `manga-b1` (the existing RF-DETR, unchanged) and `comic-c1` (YOLO11s-seg). A per-content-type `defaults` map selects `comic → comic-c1` and `manga → manga-b1`. | Owner decision 30. |
| D3 | **The request body is unchanged.** The submitted `modelId`, `modelRevision` and `modelSha256` triple selects a registry entry, and that entry's `contentTypes` gate the page. | No public field is added. Phase 2 clients and requests stay valid byte for byte. |
| D4 | **C1 ships box-only.** The browser uses the detection-head box and does not run the mask→polygon path. | §3.4: this is what was scored, and the request contract is box-only. It also avoids porting OpenCV contour code without parity evidence. |
| D5 | C1 has its own manifest, **schema v2**, at `/models/comic-panel-yolo11s-seg.v2.json`. The Phase 2 v1 manifest, its URL, its validator and its caches are unchanged. | Backward compatibility. The v1 validator hard-codes RF-DETR (576 stretch, ImageNet normalization, Hugging Face `download_url`), so C1 cannot be expressed in v1. |
| D6 | Browser preprocessing is an exact port of the **locked** C1 path: Ultralytics letterbox and OpenCV uint8 `INTER_LINEAR`, not Pillow. The parity reference is a product-decode wrapper around the locked functions, and it does not edit them. | The locked script's sha256 is recorded in the lock record. Changing it would invalidate decision 29. |
| D7 | Rollback is per content type: change `defaults.<type>` in the registry and the code tables, then rebuild. `comic` can roll back to `server`. Rolling `comic` back to B1 is a **separate owner decision** (§1.5). | Methodology §5.5: this local-first app has no remote kill switch. B1 is not approved for `comic` (prereg §5 step 2). |
| D8 | The C1 ONNX file is installed from a local path, verified by sha256 and size, and is git-ignored. It is served same-origin under `/models/` with AGPL-3.0 and DCM772 notices. | It has no public source (Kaggle private output), and owner decision 2 limits it to personal use. |

Decisions the owner must make are listed in §7.

---

## 1. Model registry and manifests

### 1.1 Current state (verified)

- **One browser model, pinned three times:**
  - `PINNED_MANGA_PANEL_MODEL` in `frontend/src/reader/inference/manifest.ts`;
  - the `browserDetectionModel*` constants in `backend/internal/app/browser_detection_routes.go` (lines 15–31);
  - `scripts/fetch_browser_panel_model.py`, which pins the Hugging Face revision, sha256, and LICENSE/NOTICE digests.
- **Existing sync tests:**
  - `TestBrowserDetectionModelIdentityMatchesFrontendManifest` (`browser_detection_identity_test.go`) checks the Go constants against `frontend/public/models/manga-panel-rfdetr.v1.json`;
  - `inference-contract.test.mjs` and `tests/model-pin.test.ts` check the TypeScript side.
- **The manifest is RF-DETR-only by construction.** `validateMangaPanelManifest` requires all of the following, and the worker's `assertManifestGraph` repeats the shape checks:
  - `schema_version: 1`, input shape `[1,3,576,576]`, `resize_mode: "stretch"`;
  - outputs `dets`/`labels`, `nms: false`;
  - a Hugging Face-shaped `download_url`.
- **Caches:** the manifest cache is `panel-reader-manga-model-manifests-v1`, keyed by URL. The model cache is `panel-reader-verified-manga-panel-models-v1`, keyed by `/__verified_panel_model__/<sha256>`. A cache hit is used only if its size and SHA-256 are re-verified (`model-store.ts`).
- **Stored provenance:** `panels.model_version` (TEXT) holds `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:38d42cd9…7a29` for browser frames (Go route line 201). There is no manifest or licence column.
- `models/` exists at the repository root with only `.gitkeep`, and `.gitignore` ignores `models/*.pt`. There is no `registry.json` yet (decision 9 left the location open).

### 1.2 Registry file (proposed): `models/registry.json`

```jsonc
{
  "registryVersion": 1,
  "defaults": { "comic": "comic-c1", "manga": "manga-b1", "webtoon": "server" },
  "entries": [
    {
      "key": "manga-b1",
      "status": "active",                       // active | deprecated | revoked
      "modelId": "forkger/manga-panel-rfdetr",
      "revision": "0f3e11d",
      "sha256": "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
      "sizeBytes": 120592688,
      "file": "manga-panel-rfdetr-med-576.onnx",
      "manifest": "/models/manga-panel-rfdetr.v1.json",
      "manifestSchema": 1,
      "family": "rfdetr-box",
      "outputGeometry": "box",
      "contentTypes": ["manga"],
      "minConfidence": 0.4,
      "maxCandidates": 300,
      "source": { "kind": "huggingface", "repository": "forkger/manga-panel-rfdetr" },
      "licence": { "spdx": "Apache-2.0", "files": ["LICENSE", "NOTICE"],
                   "attribution": "Panel detection by Manga Panel Detector (forkger), trained on Manga109-s" }
    },
    {
      "key": "comic-c1",
      "status": "active",
      "modelId": "panel-reader/comic-panel-yolo11s-seg",   // proposed, see 1.3
      "revision": "a06a192",                                // proposed, see 1.3
      "sha256": "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
      "sizeBytes": 40774824,
      "file": "comic-panel-yolo11s-seg-1024.onnx",
      "manifest": "/models/comic-panel-yolo11s-seg.v2.json",
      "manifestSchema": 2,
      "family": "yolo-seg",
      "outputGeometry": "box",                  // D4: the mask output is not used
      "contentTypes": ["comic"],
      "minConfidence": 0.6,
      "maxCandidates": 300,
      "source": { "kind": "local", "provenanceSha256": "a06a1927432c98483f57b24209856cd723d1a80021e91b932005e62475d3a68f",
                  "checkpointSha256": "0b9a8c6b3b859b06a81fe46deda2b21396f8a49b61759fc060fcabe47fb86461" },
      "licence": { "spdx": "AGPL-3.0-only", "files": ["LICENSE-ultralytics-AGPL-3.0", "NOTICE-comic-panel-yolo11s-seg"],
                   "attribution": "Panel detection fine-tuned from Ultralytics YOLO11s-seg (AGPL-3.0) on DCM772 annotations (personal use only)",
                   "usage": "personal-only" }
    }
  ]
}
```

The rules below are enforced by tests, not by runtime parsing:
- At most one entry per (`modelId`, `revision`, `sha256`) triple.
- `defaults.<type>` is either `"server"` or the key of an `active` entry whose `contentTypes` contains that type.
- `webtoon` stays `"server"`, because no model has been evaluated for it.
- The registry is JSON, not JSONC. The comments above are for the reader only.

### 1.3 Identity strings for C1

- **Current B1 format:** the Go `modelVersion` is `browser/<modelId>@<revision>+sha256:<sha256>`, and the frontend v1 validator requires `file_commit` to match `/^[a-f0-9]{7,40}$/`.
- **The problem:** C1 has no git or Hugging Face commit.
- **Proposed:**
  - `modelId` `panel-reader/comic-panel-yolo11s-seg`;
  - `revision` = the first 7 hex digits of the training `provenance.json` sha256 (`a06a192`). This ties the revision to the run record that the lock record pins.
- **Resulting version string:** `browser/panel-reader/comic-panel-yolo11s-seg@a06a192+sha256:d9cbfd05…94e9`. The format is unchanged, so every existing parser and export (`review_routes.go` labels and COCO `attributes.modelVersion`) carries it as is.
- **Alternative:** a human revision such as `v3-e110`. The format allows it, because Go compares revisions by exact match only. It is less self-verifying. **Owner/lead choice; this design defaults to `a06a192`.**

### 1.4 Manifest schema v2 (C1 only)

The new file `frontend/public/models/comic-panel-yolo11s-seg.v2.json` is owned by AI/ML, like v1. Its required fields:
- `schema_version: 2`, `family: "yolo-seg"`, `content_types: ["comic"]`, `output_geometry: "box"`;
- `source`: `{ kind: "local", file, sha256, size_bytes, provenance_sha256, checkpoint_sha256 }`. There is no `download_url`.
- `input`:
  - `name: "images"`, `shape: [1,3,1024,1024]`, `dtype: float32`, `layout: NCHW`, `color_space: RGB`, `scale: "pixel / 255.0"`, with no mean/std;
  - `preprocessing`: `{ resize_mode: "letterbox", size: 1024, pad_value: 114, center: true, scaleup: true, resample: "opencv_inter_linear_u8", rounding: "python_round_half_even" }`. The `resample` value is a new explicit discriminator, which methodology §5.2 asked for.
- `outputs`:
  - `output0` `[1,37,21504]`: channel-major, `cx,cy,w,h` in letterbox pixels, then 1 already-sigmoid class score, then 32 mask coefficients;
  - `output1` `[1,32,256,256]`: prototypes. The graph computes them, but they are unused under D4.
- `decoding`: `{ score_channel: 4, threshold: 0.6, threshold_rule: "score > threshold", nms: { class_agnostic: true, iou: 0.7, suppress: "iou > threshold", pre_nms_top: 30000, max_det: 300 }, geometry: "detection_head_box", box_output: "normalized xyxy clipped to [0, 1]" }`.
- `licence` and `attribution`, mirroring the registry entry.

**Validators.**
- A new `validateYoloSegManifest` in `manifest.ts` pins every value above and the C1 identity (`PINNED_COMIC_PANEL_MODEL`). It is separate from `validateMangaPanelManifest`, and that v1 validator is **not changed**.
- `21504 = 128² + 64² + 32²` (strides 8/16/32 at 1024). The worker also checks this against the session metadata, as `assertSessionContract` does today.

### 1.5 Versioning, status and rollback

| Action | Mechanism | Effect on stored data |
|---|---|---|
| New C1 revision (retrained) | New registry entry and new manifest file. The old entry becomes `deprecated`. | Old frames keep their `modelVersion`. Nothing is rewritten. |
| `deprecated` | Not offered in the UI. Go still accepts the entry's identity for one release, so an open tab with a cached manifest does not fail mid-session. | None |
| `revoked` | Go rejects the identity (`400 invalid_detection`). The worker deletes cached bytes whose SHA-256 is not in the pinned table (new, §4.3). | Frames are kept and never rewritten. Flagging them `review_recommended` is **deferred**. It would need a migration that matches on `model_version`; that is not proposed now. |
| **Owner rollback `comic` → server** | `defaults.comic = "server"`, then rebuild. The Go table stops accepting C1 for `comic` (C1 becomes `deprecated` or `revoked`). | None. Server detection is unchanged. |
| **Owner rollback `comic` → B1** | Requires adding `"comic"` to B1's `contentTypes`, which is the prereg §5 step 2 product decision. B1 had non-panel 1.40/page against a 1.0 floor, and its `comic` threshold was never chosen on valid. **Not available until the owner decides (§7 Q2).** | None |
| Manga rollback | Already B1, the incumbent. `defaults.manga = "server"` disables it. | None |

**Alternative considered: a runtime kill switch.** For example, an environment variable `PANEL_BROWSER_MODELS_DISABLED=comic-c1` that Go reads at startup and exposes through `GET /api/v1/browser-models`, so the frontend follows the backend.
- **For:** rollback without a rebuild. The trusted backend owns the policy.
- **Against:** it adds a new public endpoint and a new configuration key.
- **Recommendation:** defer it. Methodology §5.5 already accepted "status change plus redeploy" for a local-first app. It can be added later as a narrowing-only switch: it can disable a pinned entry, never add one.

### 1.6 Backward compatibility checklist

- Unchanged: the Phase 2 manifest file, its URL, `validateMangaPanelManifest`, `PINNED_MANGA_PANEL_MODEL`, `MANIFEST_CACHE_NAME`, and `MODEL_CACHE_NAME`. Renaming the caches would orphan a cached 121 MB B1 file.
- Unchanged: the request body, the field set, `coordinateSpace: "normalized_page"`, the 1 MiB body cap, and the 300-candidate cap.
- Unchanged: all B1 error codes and messages for Manga pages. The `invalid_content_type` message text changes (§2.1). Clients key on the code, and `frames-api.ts` maps codes, not messages.
- No schema migration and no new column. `model_version` already stores any identity string.
- The `make browser-model` target and `scripts/fetch_browser_panel_model.py` are unchanged (B1 only).

---

## 2. The `comic` contract change

### 2.1 Go route (`backend/internal/app/browser_detection_routes.go`)

**Current (verified):**
- The submitted triple must equal the single constant set (lines 125–127). Otherwise the route returns `400 invalid_detection`.
- Confidence must be in [0.4, 1].
- After the page is loaded, any `content_type` other than `manga` gets `400 invalid_content_type` (lines 166–168).
- `checkBrowserInferencePage` then applies the orientation, CMYK and aspect rules (aspect ≤ 2.0), followed by the dimension and revision checks.
- Frames are built with `defaultFrame` (rectangle, `source: "detected"`) and ordered by `sortDetectedPanels(frames, direction)`.

**Proposed:**
1. Add a new file `browser_model_registry.go` with a fixed table: `[]browserModel{ {Key, ModelID, Revision, SHA256, ContentTypes, MinConfidence, MaxCandidates, Status} }`. Add a `lookupBrowserModel(id, rev, sha)` function that returns the entry, or nothing if the triple is unknown or `revoked`.
   - Keep the existing `browserDetectionModel*` constants as the B1 row's values, so existing tests and the identity test still compile.
   - The `ModelVersion` string is derived per entry in the same format.
2. In the pre-DB validation, replace the constant comparison with the lookup. An unknown or revoked identity returns `400 invalid_detection`, as today.
3. The confidence floor becomes `entry.MinConfidence`: 0.4 for B1 (unchanged) and 0.6 for C1.
   - C1 emits only `score > 0.6`, so a value of exactly 0.6 is accepted but never produced.
   - The error message must stop hard-coding "0.4". Today's message ("…confidence between 0.4 and 1") is part of the 400 body.
4. After the page loads, if the content type is not in `entry.ContentTypes`, return `400 invalid_content_type` with the message "This browser model does not support <type> pages." A Manga page submitted with C1's identity, or a Comic page with B1's identity, is rejected **before any write**. Webtoon is always rejected, because no entry lists it.
5. `frame.ModelVersion = entry.ModelVersion`.
6. Ordering: no change. `sortDetectedPanels` with `direction` from `comics.reading_direction`, which `comicReadingMetadata` sets to `ltr` for `comic`, already produces row-banded left-to-right order. The row tolerance is `max(.015, 0.4·min height)`, and the same rule passed the Phase 2 left-to-right parity check (29/29 pages). No Go ordering change is needed.
   - **Note:** the reader's local RTL toggle (`reading-prefs.ts`) does not reach Go. Stored order follows the database direction, as it does for server detection today.
7. Unchanged: the aspect ≤ 2.0 bound, all edge-input rules, the empty-candidate rule (`409 empty_candidates`), the manual-frame rule, and the revision rule.
   - **Aspect bound:** it was justified by the RF-DETR stretch. A letterbox does not distort the page, but C1 was not evaluated beyond 2:1 either. **Keep 2.0 for C1** in this phase. Moving it into the registry entry (`maxAspect`) is deferred.

### 2.2 Frontend gates (current → proposed)

| File | Current (verified) | Proposed |
|---|---|---|
| `frontend/src/reader/frames-api.ts` | `effectiveDetectionProvider(contentType, preferred)` returns `preferred` only when `contentType === "manga"`. There is one global opt-in key, `panel-reader:auto-detect-provider`. | It returns `preferred` only if the pinned table has a non-`server` default for `contentType`. **Preference keys are per content type:** the existing key keeps meaning Manga, and a new key `panel-reader:auto-detect-provider:comic` holds the Comic choice. A user who opted in for Manga must not silently start downloading a second 41 MB model for Comic. Server stays the default. |
| `frontend/src/App.tsx` | One `mangaManifest` state. `checkMangaModelAvailability()` runs at mount. `MangaInferenceWorker` and `adaptRfdetrPanelBoxes` are used directly, and progress and status strings say "Manga". | Manifest state is keyed by registry key and checked lazily for the open comic's content type. The worker request carries the manifest plus its family. Strings come from the entry, for example "On-device Comic model". After decoding, the same `dropSubPixelCandidates` → (`adapt…`) → `createBrowserDetectionRequest` path runs. |
| `frontend/src/reader/editor/FrameEditor.tsx` | The provider section renders only when `contentType === "manga"` (line 567). The option label is "On-device Manga model", and the credit text (forkger / Manga109-s) is hard-coded. | The section renders when the content type has a browser default. The label and credit come from the entry's attribution and licence files. The Comic credit names Ultralytics YOLO11 (AGPL-3.0, linked to the served licence) and DCM772, and states "personal use only". |
| `frontend/src/reader/inference/browser-detection.ts` | Manga-named availability check, worker class and messages. `browserAspectError` mirrors the Go 2.0 bound. | Generalize the names: `checkModelAvailability(manifestUrl, validator)` and `PanelInferenceWorker`, keeping `MangaInferenceWorker` as an alias for tests. Keep the aspect bound. |
| `frontend/src/reader/inference/manifest.ts` | v1 types, validator and pin. | Add the v2 types, `validateYoloSegManifest`, `PINNED_COMIC_PANEL_MODEL`, and a `PINNED_BROWSER_MODELS` table with `defaults`. v1 is untouched. |
| `frontend/src/reader/inference/inference.worker.ts` | RF-DETR only. `assertManifestGraph` checks 576 / `dets` / `labels`, and `preprocess` runs the Pillow resize. | Dispatch on `family`: `rfdetr-box` keeps the existing path byte for byte; `yolo-seg` calls the new letterbox and decoder modules (§3). One session at a time: `closeSession()` already releases the old session when the manifest SHA changes, which bounds memory when switching between a Manga and a Comic book. |

### 2.3 Model identity validation per content type: defense in depth

1. **Frontend:** the manifest must match the pinned identity before any byte is fetched (existing F4 rule, extended to v2). The bytes must match size and SHA-256 before a session is created (existing rule).
2. **Frontend:** the entry must list the comic's content type before the provider is offered.
3. **Go (trusted):** the triple must be a known, non-revoked registry entry, and the entry must list the page's stored `content_type`. Confidence must be at least the entry's floor. The page geometry and edge rules come from the stored file.

As in Phase 2, Go cannot prove that the browser really ran the named model. It verifies only that the claimed identity is pinned and allowed for that page, and that every candidate is well-formed. This trust limit is the same for C1 and is restated, not changed.

---

## 3. The C1 browser pipeline

### 3.1 Reference: what is locked

From the lock record and `predict_yolo_seg_onnx.py`:
- **Decode:** `cv2.imdecode(IMREAD_COLOR)` → BGR, then RGB.
- **Letterbox** (`letterbox_params`), all with Python `round`, which rounds half to even:
  - r = `min(1024/h, 1024/w)`;
  - resized size = `(round(w·r), round(h·r))`;
  - padding = `round(d−0.1)` before and `round(d+0.1)` after;
  - `cv2.resize(INTER_LINEAR)` runs only when the size changes, then `copyMakeBorder` with 114.
- **Input:** /255, float32 NCHW.
- **Decode of `output0`:**
  - keep anchors with `score > conf` (strict);
  - convert xywh → xyxy in float64;
  - stable sort by descending score and keep the top 30,000;
  - greedy NMS that suppresses IoU > 0.7, with ties by ascending index;
  - keep at most `max_det` 300.
- **Box mapping (`scale_boxes`):**
  - gain from the unrounded shapes;
  - pad = `round(free/2 − 0.1)`;
  - subtract pad, divide by gain, clip to source pixels;
  - normalize by the stored width/height (`harness_detection` → `clamp_unit`) and drop empty boxes.
- **Matched geometry:** the detection-head box.
- **Mask path:** prototypes @ coefficients, cropped, upsampled with `INTER_LINEAR`, thresholded at logit > 0, then `findContours` keeps the largest area and `approxPolyDP` runs at ε = 0.004 × perimeter. Polygons were **not scored** (`polygon_pairs = 0`).

### 3.2 Two deliberate differences between the product path and the locked script

1. **Pixel decode.**
   - `cv2.imdecode(IMREAD_COLOR)` applies EXIF orientation, **drops alpha** without compositing, and has its own 16-bit handling.
   - The product browser path follows the Phase 2 edge-input rules. Go rejects non-1 orientation, CMYK and aspect > 2. Alpha is composited onto **white**, 16-bit uses `>> 8`, and grayscale is replicated.
   - **Proposal:** the parity reference is a small new wrapper owned by AI/ML. It decodes with the Phase 2 `page_to_rgb` and `check_page_geometry` (from `manga_panel_reference.py`), then calls the **unchanged** `letterbox`, `to_input_tensor`, `decode_output0` and `scale_boxes` functions from `predict_yolo_seg_onnx.py`. The locked script and its sha256 stay intact.
   - On an opaque 8-bit RGB JPEG with orientation 1, both decoders should give the same samples. This is **to be measured, not assumed**: OpenCV-python and Pillow bundle their own libjpeg builds. A sample-equality check over the parity set is part of the gate (§3.5).
   - **Not verified:** whether every DCM772 valid/test page has EXIF orientation 1 and no alpha. The Phase 2 header scan covered the local library and the two Phase 2 volumes only.
2. **Mask path:** not shipped (D4).

### 3.3 Browser implementation (proposed modules)

- **`frontend/src/reader/inference/letterbox.ts`** (image processing):
  - `letterboxParams(h, w, size)`, with an explicit `pythonRound` (half to even). JavaScript `Math.round` rounds .5 up, which would differ, for example at `round(d − 0.1)` when d is a .6 multiple.
  - An exact port of OpenCV 5.1 (opencv-python 5.1.0.95, the locked version) uint8 `INTER_LINEAR` resize: half-pixel source mapping `fx = (dx+0.5)·scale − 0.5`, edge clamping, 11-bit fixed-point coefficients (`INTER_RESIZE_COEF_BITS`), horizontal then vertical pass, and the final rounding shift.
  - **The exact integer arithmetic must be confirmed from the OpenCV source.** OpenCV's SIMD vertical pass is known to use a different intermediate shift than its scalar code. The port's target is whatever the locked wheel produces on x86-64, proven by byte fixtures, as `pil-resample.ts` was for Pillow.
  - Then the 114 border.
  - Row-banded reading through a band-sized `OffscreenCanvas`, as `pil-resample.ts` does. Linear interpolation needs only two source rows per output row, so no full-frame RGBA copy is made.
- **`frontend/src/reader/inference/yolo-decoder.ts`** (image processing): `decodeYoloSegBoxes(output0, layout, settings, pageW, pageH)`.
  - Validates the FP32 shape `[1,37,21504]` and finite values, as the existing `assertTensor` and `assertFinite` do. It reads `output0` channel-major (`data[c·N + i]`).
  - Uses the strict `>` threshold, float64 math (JavaScript numbers, matching `astype(np.float64)`), a stable sort, top 30,000, greedy NMS with IoU > 0.7 and the union > 0 guard, max_det 300, then `scale_boxes`, clip, normalize and the empty filter.
  - Outputs normalized top-left `x, y, width, height, confidence`, the same type the RF-DETR decoder returns. From that point the App path, `dropSubPixelCandidates` and the request are unchanged.
  - **Cost:** about 21.5k score reads, and fewer than a few hundred NMS candidates. The lock record saw at most 264 pre-NMS candidates even at conf 0.001. This is negligible next to the forward pass.
- **Worker (frontend):** the family dispatch from §2.2. `output1` is fetched from the session but not read. Graph surgery to drop it would change the sha256 and is out of scope. The extra cost is about 8 MiB of float32 output per run.

### 3.4 Why box-only (D4) and not mask → polygon

The frame contract **could** store polygons. Go `validateFrame` accepts `shapeType: "polygon"` with 3–100 normalized points (`app.go` ~958–970), and the server detector path already stores polygons and snaps near-rectangles back to rectangles (`normalizeDetectedShape`, rectangularity 0.9). Box-only is still chosen because:
1. **Evidence:** C1 was selected on detection-head boxes. Polygon quality was never measured (`polygon_pairs = 0`; the DCM772 test set is box-only). Shipping polygons would ship unevaluated geometry.
2. **Contract:** the browser route request is box-only. Polygons need a new versioned field with bounded vertices. Methodology §5.4 classifies that as a public API change that needs its own design.
3. **Parity cost:** exact parity of the mask path needs browser ports of `findContours` (Suzuki–Abe border following) and `approxPolyDP`, plus a 1024² float upsample per detection. These are much harder to make exact than the box path, for no measured gain.
4. **Product fit:** most Western panels are rectangles. The server path itself turns any polygon of ≥ 0.9 rectangularity into a rectangle.

**Consequence.** Owner decision 30 lists "browser parity for … the mask path" among the release gates. Under D4 that gate becomes **not applicable, because the path is not shipped**. This needs owner acknowledgement (§7 Q1). Polygons can follow as a separate design (`outputGeometry: "polygon"`, a new request field, and polygon evaluation on a polygon-labeled set).

### 3.5 Parity method and tolerances (Gate 2 carried over)

**Harness:** the Phase 2 method.
- The real worker runs in headless Chromium on ONNX Runtime Web 1.31.1 WASM, from a hash-verified frontend snapshot, through the product path: manifest → verified load → raw decode → letterbox → inference → decode.
- The other side is the §3.2 Python wrapper on ONNX Runtime 1.22.1 CPU.
- Pairs are matched one to one by IoU on normalized boxes. The reading order is compared with the Go `sortDetectedPanels` left-to-right port.

**Parity set (never the test split):**
- the 29 local left-to-right pages from Phase 2 (JPEG, 1988×3057);
- the 122 DCM772 **valid** pages;
- the 17 Phase 2 edge fixtures plus **two new fixtures**: a landscape page, so padding is left/right rather than top/bottom, and a small page with r > 1, which exercises upscaling (the existing 300×450 fixture is a candidate);
- unit fixtures for the `pythonRound` tie cases.

| Metric | Threshold | Source |
|---|---|---|
| Runtime failures / non-finite outputs | 0 | Gate 2 |
| Decoded page samples, browser vs reference decoder | identical on every opaque page (new; it guards §3.2 item 1) | new |
| Letterboxed uint8 input vs `cv2` (mean / p99 / max level difference) | **target 0/0/0**. Gating: mean ≤ 1, p99 ≤ 8 (the Phase 2 advisory, promoted to a gate for C1 because a non-Pillow resampler is new) | Gate 2 advisory → gate |
| Pages with equal candidate count | ≥ 95% | Gate 2 |
| Unmatched candidates | none outside the borderline rule. Extended for C1: a candidate within ±0.01 of the 0.6 threshold, **or** in a pair whose reference IoU is within ±0.01 of the 0.7 NMS threshold, may flip | Gate 2 + NMS extension |
| Matched-pair IoU, minimum | ≥ 0.95 | Gate 2 |
| Per-page mean IoU, minimum | ≥ 0.98 | Gate 2 |
| Normalized coordinate delta | p95 ≤ 0.005, max ≤ 0.01 | Gate 2 |
| Confidence delta | p95 ≤ 0.05 | Gate 2 |
| Reading order identical | 100% of equal-count pages | Gate 2 |

Phase 2 reached 0/0/0 input differences and 277/277 matched candidates with Pillow-exact resampling. The same bar is the **expectation** for C1. The thresholds above are the **gate**.

**Lock reconciliation (not a gate):** the browser outputs on DCM772 valid should reproduce the locked valid run (TP 639, FP 15, FN 30 at 0.6), within the differences the decoder from §3.2 explains.

---

## 4. Serving, caching and licence attribution

### 4.1 Installing the model file (it is not committed)

- **Current:** `make browser-model` runs `scripts/fetch_browser_panel_model.py`. It downloads B1 and its LICENSE/NOTICE from Hugging Face at a pinned revision, with size caps and sha256 pins, into `frontend/public/models/`. `.gitignore` ignores only the B1 ONNX file there.
- **Proposed:**
  - New script `scripts/install_local_browser_model.py --key comic-c1 --source <path>`. It reads the expected size and sha256 from the registry entry and refuses anything else.
    - Size cap 64 MiB.
    - Streams to a temporary file in the same directory, verifies, then renames atomically.
    - **No network access.**
  - New Make target `browser-model-comic SOURCE=…`.
  - Add `/frontend/public/models/comic-panel-yolo11s-seg-1024.onnx` to `.gitignore`.
  - The source file stays outside the repository (`~/panel-reader-eval/...`), as the lock record does.

### 4.2 Serving

- Same-origin under `/models/`, from Vite in dev/preview or from any static host of `frontend/dist`. The existing `localModelUrl` origin and path guard applies unchanged.
- **Production CSP:** no change. `connect-src 'self'` and `'wasm-unsafe-eval'` already cover the existing model.
- **Deployment risk:** the Go backend does not serve frontend assets (no file server for `dist` or `/models` exists in `backend/`). Whoever hosts `dist` serves the model, so the AGPL review (§4.4) must happen **before** the `feat/deploy` work exposes `/models/` beyond localhost.

### 4.3 Caching

- **Existing behavior, reused as is:**
  - model bytes go into the existing `MODEL_CACHE_NAME`, keyed `/__verified_panel_model__/<sha256>`, and are re-verified on every read;
  - manifests go into `MANIFEST_CACHE_NAME`, keyed by URL, and v1 and v2 URLs differ.
- **Storage:** with both models cached, the cache holds about 161 MB. `storeVerifiedModel` already degrades to a user note when storage is full.
- **New:** after loading the pinned table, the worker deletes `__verified_panel_model__/*` entries whose sha256 is not pinned (methodology §5.5). This is best effort and never blocks inference.

### 4.4 Licence attribution (decisions 2 and 16)

- **Ultralytics:** YOLO11 code and pretrained weights are AGPL-3.0, so the fine-tuned ONNX is treated as an AGPL-3.0 derivative.
  - Serve `LICENSE-ultralytics-AGPL-3.0`: the AGPL-3.0 text from the Ultralytics repository at tag `v8.3.230`, the training version, pinned by sha256 in the install script.
  - Serve a `NOTICE-comic-panel-yolo11s-seg` that records: base model YOLO11s-seg (COCO-pretrained, Ultralytics); fine-tuned on DCM772 v2 train+valid; the provenance and ONNX sha256 values; "personal use only".
- **DCM772:** the annotations have **no stated licence**. They are used for personal use only, and decision 16 has a [LEGAL] revisit before any sharing. The NOTICE and the UI credit say so. Image source: `github.com/nhuvan/dcm772` at `a0f1971a…` (decision 15).
- **Where:**
  - a new `THIRD_PARTY_NOTICES.md` section (none exists for Ultralytics or DCM772 today);
  - the FrameEditor Comic provider credit, which links the served licence and NOTICE;
  - the `licence` block of the registry entry and the manifest.
- The owner's licence confirmation is a §6.3 release gate. This design does not perform or replace it.

---

## 5. Ownership, sequencing and test plan

### 5.1 File ownership (no two roles edit the same file)

| Role | Files |
|---|---|
| AI/ML | `models/registry.json` (entries, from the lock record); `frontend/public/models/comic-panel-yolo11s-seg.v2.json`; new `ai-service/scripts/yolo_seg_browser_reference.py` (the §3.2 wrapper); OpenCV fixture generator for resize, letterbox and decoder fixtures; their Python tests. The locked `predict_yolo_seg_onnx.py` and `panel_predict_common.py` are **read-only**. |
| Backend | new `backend/internal/app/browser_model_registry.go` and its test; `browser_detection_routes.go`; `browser_detection_identity_test.go` (iterate every registry entry and manifest; compare the Go table with the registry); `browser_detection_routes_test.go`; `browser_detection_contract_test.go`. |
| Image processing | new `frontend/src/reader/inference/letterbox.ts`, `yolo-decoder.ts`; new `frontend/tests/letterbox.test.ts`, `yolo-decoder.test.ts`, and fixtures under `frontend/tests/fixtures/`. |
| Frontend | `manifest.ts`, `inference.worker.ts`, `browser-detection.ts`, `model-store.ts` (purge), `frames-api.ts`, `App.tsx`, `FrameEditor.tsx`; existing tests (`model-pin`, `frames-api`, `inference-contract`, `inference-worker-client`, `model-store`); the `test:inference` script list in `package.json`. |
| DevOps | `scripts/install_local_browser_model.py` and its test under `scripts/tests/`; `Makefile`; `.gitignore`. |
| Documentation | `THIRD_PARTY_NOTICES.md`, `README.md`, the API docs (Comic browser detection, per-model confidence message), and the Phase 3 completion report. |
| Security (read-only) | Review of the install script, the registry pinning, cache purge and AGPL exposure. |
| QA / Performance | The parity harness run (§3.5); Gate 4 end-to-end budgets for C1 (1024 input, letterbox, decode); the App/editor journey. |

**Order:**
1. Registry and manifest (AI/ML) → the Go table and identity test (backend), and the TypeScript pin and validator (frontend), in parallel.
2. Letterbox and decoder modules (image processing), together with the reference wrapper and fixtures (AI/ML).
3. Worker dispatch and UI gates (frontend).
4. Install script (DevOps).
5. Parity, then performance, then security.
6. Documentation.

### 5.2 Test plan

- **Go:**
  - B1 identity on a Manga page: unchanged success, including the stored `modelVersion` string.
  - C1 identity on a Comic page: accepted, LTR order, `modelVersion` equals the C1 string.
  - C1 on a Manga or Webtoon page, and B1 on a Comic page: `400 invalid_content_type`, with no write.
  - C1 with a candidate at confidence 0.59: rejected. At 0.6: accepted.
  - Unknown, revoked or mixed triple (C1 id with the B1 sha): `400 invalid_detection`.
  - A deprecated entry is still accepted.
  - Aspect, orientation and CMYK rules apply on Comic pages.
  - The identity test covers every registry entry against its manifest, and the Go table against the registry.
- **TypeScript:**
  - The v2 validator accepts the real manifest. It rejects each pinned field changed one at a time, and a v1-shaped document.
  - The v1 validator is unchanged (existing tests stay green, unmodified).
  - `pythonRound` tie cases; `letterboxParams` for portrait, landscape, square and r > 1.
  - Byte-exact letterbox against OpenCV fixtures, banded vs full frame.
  - Decoder: synthetic `output0` covering the strict threshold, stable ties, NMS at exactly IoU 0.7 (kept) and above it (suppressed), the max_det cap, `scale_boxes` rounding, clipping, and wrong shapes or non-finite values (throw).
  - Provider gating per content type and per-type preference keys, including that the existing Manga key does not enable Comic.
  - Cache purge removes only unpinned SHAs.
- **Python (AI/ML):** the wrapper equals the locked script on opaque 8-bit JPEGs (box identity), and fails closed on edge-rule rejects.
- **Parity:** the §3.5 table. **Performance:** Gate 4 budgets, re-measured for C1 end to end, not forward pass only. **Manual:** one Comic book through the editor journey, then a rollback rehearsal (`defaults.comic = "server"`, rebuild, the provider disappears, existing C1 frames intact).
- **Baseline before this design (executed 2026-12-06):** `cd backend && go test ./...` → `ok` for both packages; `cd frontend && npm run test:inference` → 93 pass, 0 fail.

---

## 6. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| OpenCV `INTER_LINEAR` uint8 arithmetic (SIMD vs scalar rounding) is not reproduced exactly | Input differences, borderline count flips | Byte fixtures from the locked wheel; the gate allows mean ≤ 1 / p99 ≤ 8, with the extended borderline rule |
| JavaScript `Math.round` vs Python round-half-even in letterbox and `scale_boxes` | One-pixel pad offset, which shifts every box | Explicit `pythonRound` with tie-case tests |
| Decoder mismatch: the locked `cv2.imdecode` vs the product raw decode (alpha, EXIF, libjpeg build) | Parity and quality on non-opaque or EXIF pages | §3.2 wrapper; a sample-equality gate; Go still rejects orientation ≠ 1 |
| C1 quality outside DCM772 (Golden-Age, 5 test books) | Worse on modern comics | Server stays the default; per-type opt-in; review status from the detection report; rollback to server |
| C1 has non-panel 0.00/page, so a page with **no** detections hits `409 empty_candidates` if frames exist | The user must clear frames first | Existing behavior (FRAME_PROVENANCE_SPEC "Empty results"); unchanged and documented |
| AGPL-3.0 model served beyond localhost (`feat/deploy`) | Licence obligations; DCM772 rights unknown | §4.4 owner review gate before any non-local hosting |
| Two cached models (~161 MB) | Storage quota | Existing degrade-to-note; purge of unpinned SHAs |
| The mask parity gate in decision 30 becomes N/A under D4 | Gate interpretation | Owner acknowledgement (§7 Q1) |
| Go cannot verify that the browser ran the model it names | Wrong boxes under a valid identity | Unchanged Phase 2 trust limit; candidates are still fully validated |

## 7. Decisions required (owner / lead)

1. **Q1:** accept **box-only C1** (D4), so the decision 30 "mask path" parity gate is N/A, with polygons as a later design.
2. **Q2:** is "rollback `comic` → B1" wanted as a ready option? If yes, B1 needs `"comic"` in `contentTypes` and a `comic` threshold chosen on valid (prereg §5 step 2: non-panel 1.40/page, which misses the floor). If no, the `comic` rollback target is `server` only.
3. **Q3:** C1 identity strings: `modelId` `panel-reader/comic-panel-yolo11s-seg`, `revision` `a06a192` (provenance prefix), or an alternative.
4. **Q4:** per-content-type provider preference keys (recommended) vs reusing the single existing opt-in.
5. **Q5:** keep the 2.0 aspect bound for C1 (recommended) or relax it for letterboxed models in a later phase.
6. **Q6:** confirm that the AGPL and DCM772 licence review precedes any hosting of `frontend/dist` beyond localhost.

**Resolved (2026-12-06, OWNER_DECISIONS 31):** Q1 box-only accepted; Q2 rollback `comic` → `server` only; Q3 the proposed identity strings; Q4 per-content-type keys; Q5 keep the 2.0 bound; Q6 localhost-only until the licence review.
