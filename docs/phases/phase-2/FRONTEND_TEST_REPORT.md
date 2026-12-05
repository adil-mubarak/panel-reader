# Frontend Test Report: Browser Inference Candidate

**Status:** Frontend inference contract tests (42) and build passed. The frontend API layer was exercised live against the Go routes on a storage copy (13/13 steps). A click-through of the integrated App/editor in a real browser, including on-device model execution inside the App, remains pending; the separate Chromium inference-worker smoke/benchmark is recorded below.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Inspected candidate code

Frontend source includes manifest validation, an inference worker, tensor decoding, normalized-box geometry conversion, and request construction in `frontend/src/reader/inference/`. Tests include `frontend/tests/inference-geometry.test.ts` for frame defaults, ordering, ties, and invalid geometry, plus `frontend/src/reader/inference/inference-contract.test.mjs` for manifest, decoder, and approved request-body behavior. `npm run test:inference` ran both test files successfully; QA also ran `node --experimental-strip-types frontend/tests/inference-geometry.test.ts` with 8 passing tests.

Manifest validation, ONNX Runtime Web worker/session setup, preprocessing, tensor decoding, box geometry, and request construction modules are present. The request builder source and its contract test use the approved top-level body fields. App/FrameEditor source implements an opt-in Manga provider and calls the worker and Go route, with server detection as the default when no browser preference is saved. The unit/build checks pass, but the integrated reader/editor journey remains unverified.

## Execution record

| Check | Status | Evidence |
|---|---|---|
| Frontend inference contract tests | Passed | `cd frontend && npm run test:inference` — 6 files, 42 tests passed, 0 failed (Node 26.12.0) |
| Focused geometry tests | Passed | Included in `npm run test:inference`; QA also ran `node --experimental-strip-types frontend/tests/inference-geometry.test.ts` — 8 passed |
| Frontend TypeScript/Vite build | Passed | `cd frontend && npm run build` |
| Model loading and tensor decoding | Worker smoke run | Chromium 155.0.8059.84 ran `MangaInferenceWorker` with ONNX Runtime Web 1.31.1; see performance report for fixture and host details |
| Browser inference and fallback behavior | Partial smoke evidence | WASM CPU worker ran; WebGPU returned no adapter on this host. Integrated reader/fallback behavior remains pending |
| Auto Detect server-default regression | Unit + live API passed | `tests/frames-api.test.ts`: no saved/invalid/unreadable preference → `server`; non-Manga always `server`; server path posts to `/detect` with `?reset=true` only when confirmed. Live: server detect on the existing route succeeded. In-browser click-through pending |
| Browser provider opt-in persistence | Unit passed | Only an explicit `browser` choice is stored; choosing server clears it; storage exceptions fall back to server without throwing. Not exercised in a real browser |
| Approved request body contract | Unit + live API passed | Unit test asserts URL, method, JSON header, exact key order and values of the body. Live: Go accepted the body built by `createBrowserDetectionRequest` and persisted frames with `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:…` provenance in RTL order |
| Revision conflicts | Unit + live API passed | Stale browser-detection submit and stale frame save both raise `FrameRevisionConflictError` with the reloaded latest frames; no write occurred. FrameEditor replaces stale frames with the latest and keeps the previous frames on the Undo stack (code change; UI not exercised in a browser) |
| Manual-frame protection | Unit + live API passed | Without reset, both browser and server detection return 409 `manual_frames`; frames and revision unchanged; client does not retry or reload. With confirmed reset, frames are replaced |
| Other Go validation seen from the client | Live API passed | Non-Manga content 400 `invalid_content_type`; dimension mismatch 400 `image_dimensions_mismatch`; wrong model digest 400 `invalid_detection`; empty candidates over existing frames 409 `empty_candidates` |
| Worker failure states | Unit passed (fake Worker) | Worker-posted SHA-256/load errors reject with the worker message; a worker-level `error` rejects, terminates, and the next run starts a new worker (previously a broken worker could leave detection hanging); cancel rejects with `AbortError` and terminates; >60 MP pages are refused before a worker starts. Real-browser model-hash failure not exercised |
| Decoder output vs. Go bounds check | Unit passed | 50 rounds of pseudo-random tensors: every decoded candidate satisfies `x+width<=1`, `y+height<=1` after a JSON round trip |
| Execution provider (Phase 2) | Unit passed | WebGPU disabled by `WEBGPU_EXECUTION_PROVIDER_ENABLED = false` in `model-store.ts` until Gate 4 measures it; the worker always creates a WASM session. The WebGPU code path is kept but unreachable |
| CacheStorage failures | Unit passed | Open/read/put failures no longer fail inference: the SHA-256-verified in-memory bytes are used, and a non-fatal note is shown with the result. Cached bytes are used only after size and SHA-256 match; mismatches are evicted. Not exercised in a real browser with a full quota |
| Download/storage disclosure and model credit | Build passed | The Manga provider settings state the one-time download size (from the manifest, "~121 MB") and browser-storage use before the first run. They credit "Panel detection by Manga Panel Detector (forkger), trained on Manga109-s", link the Hugging Face repo, the Manga109 site, RF-DETR (Roboflow, Apache-2.0), and the same-origin `/models/LICENSE` and `/models/NOTICE`. They also link the full third-party notices at `/THIRD_PARTY_NOTICES.txt`; that file is generated from the repository-root `THIRD_PARTY_NOTICES.md` by a Vite plugin (served in dev, emitted into dist), so there is no hand-maintained copy. `vite preview` served it with `200`, `Content-Type: text/plain`, and the production CSP and `nosniff` headers. Rendering, link behavior, and screen-reader output have not been checked in a browser |
| Model identity pinned in code (F4) | Unit + Chromium passed | `PINNED_MANGA_PANEL_MODEL` (model id, revision, file, SHA-256, size) must match the served manifest before any model fetch, in both the main thread and the worker; swapped values are rejected (`tests/model-pin.test.ts`) |
| Overall inference timeout (F8) | Unit passed | 120 s timeout stops the worker with a clear error, and the next run uses a fresh worker. The timeout did not fire in real Chromium (cold run 29.5 s) |
| Browser provider UI and accessibility | Partly verified | The scripted Chromium run covered the provider select, persistence, disclosure, credit links, `aria-describedby`, and in-App model execution. Keyboard-only operation, screen-reader output, and the conflict/error UI in a browser are not yet reviewed |

Supporting verification results:

- `PYTHONPATH=ai-service /tmp/panel-reader-phase1-venv/bin/python -B -m unittest discover -s ai-service/tests -v` — **41 passed**. The isolated environment contains repository-pinned FastAPI 0.116.1 and google-genai 3.6.1; no repository dependency files were changed.
- Node.js 26.12.0 with ONNX Runtime Web 1.31.1 WASM CPU loaded the model and returned input/output names and shapes. This metadata smoke is separate from Chromium inference and the frontend test-suite result.
- Chromium 155.0.8059.84 on Linux x86_64 ran the actual worker on one checked-in synthetic fixture using WASM CPU. This is browser worker smoke evidence, not a frontend suite/build or integrated App/editor run; the host was under swap pressure and Vite hot reload added measurement noise. See [PERFORMANCE_REPORT.md](./PERFORMANCE_REPORT.md) for complete environment, fixture identity, measurements, and limitations.

### Production-build Chromium journey with CSP (2026-12-05)

Setup:
- Built the production bundle (`npm run build`) and served it with `vite preview` on `127.0.0.1:4174`. Preview sends the production `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, and `Referrer-Policy: no-referrer` headers; `curl` confirmed them on the page and on the inference worker script.
- The `/api` proxy (`PANEL_READER_API_PROXY`) pointed at a Go server on `127.0.0.1:18480`. That server used a copy of the user's storage and had `PANEL_READER_ALLOWED_ORIGINS=http://127.0.0.1:4174`. Without that setting, the Go Origin guard returns 403 for mutating requests from the preview origin.
- Chromium 155 ran headless with a fresh profile. A Node script drove it through the DevTools protocol.

Result: **16 passed, 0 failed.**
- **Startup:** the CSP meta tag is present; web fonts load; a fresh profile has no saved opt-in; the provider defaults to server.
- **Provider settings:** the ~121 MB download and browser-storage disclosure is shown before the first run; the model credit and its 5 links render; `aria-describedby` is wired to the help text and credit; the on-device option is enabled, so the manifest passed the pinned-identity check.
- **Persistence:** choosing browser is saved.
- **Inference:** the cold run (download, SHA-256, streamed cache put, WASM session, submit) ran in the App under the CSP: "Saved 5 Manga candidates with WASM", 29.5 s.
- **Cache:** the verified model was stored in CacheStorage.
- **Reload:** the browser choice survives a reload; the cached-model run took 9.8 s.
- **Persistence on the server:** saved frames carry the `browser/forkger/manga-panel-rfdetr@0f3e11d+sha256:…` provenance.
- **Opt-out:** switching back to server clears the saved choice.
- **CSP:** no CSP violation messages were logged for the page or the worker targets.

Chromium process-tree RSS, sampled every 250 ms (one run each; shared mappings may be double-counted):

| Run | Baseline KiB | Peak KiB | Delta |
|---|---:|---:|---:|
| Cold | 1,455,332 | 2,430,132 | 974,800 (~952 MiB) |
| Cached | 1,242,320 | 1,714,624 | 472,304 (~461 MiB) |

Caveats:
- The comic is a Western LTR comic switched to Manga on the copy, so the candidate count is not quality evidence.
- No before/after comparison of the memory change was run under identical conditions.
- The DevTools-based CSP-violation capture was not positive-controlled.
- The only network error was a 404 for `/favicon.ico`.

### Live API journey (2026-12-05)

Script: the real `frontend/src/reader/frames-api.ts`, `createBrowserDetectionRequest`, and `adaptRfdetrPanelBoxes` modules run under Node 26.12.0 against the Go server built from the working tree, listening on `127.0.0.1:18480` with `PANEL_READER_STORAGE`/`PANEL_READER_DATABASE` pointed at a copy (database backup plus one page image; the user's `storage/` was not modified). Candidates were two synthetic boxes, not model output. Result: **13 passed, 0 failed**. Steps: non-Manga rejection; server-provider detect; switch copy to Manga (direction became RTL); stale-revision conflict with reload and no write; approved body persisted with provenance and RTL order; dimension mismatch; manual edit save; manual frames protected (browser and server providers); stale save conflict; reset replace; empty candidates rejected; wrong model digest rejected. The script and log stay in the agent scratch area, not the repository.

Not covered: React rendering, FrameEditor/App UI behavior in a browser, ONNX inference inside the App, and accessibility. Ports 5173/8080 were in use by another process during this run, so no Vite/browser session was started.

## Python/browser synthetic parity (historical)

> **Historical result, superseded.** This one-fixture comparison was measured when the browser resized pages with canvas `drawImage`, before the Pillow-exact resize and the edge-input rules. The current parity results, from the real inference worker on 59 local pages (29 from a left-to-right Western comic and 30 openly licensed Manga pages) and 17 edge fixtures, are in [MODEL_MANIFEST_SPEC.md](./MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2). The measurements below are kept as recorded.

QA compared the same checked-in synthetic 1000x1500 PNG in Python ONNX Runtime 1.22.1 CPU and the Chromium inference worker using ONNX Runtime Web 1.31.1 WASM. Fixture SHA-256: `674fd1c85aeb385014da884c75da8baaca9821c83248085dc3863d226a485772`. Model SHA-256: `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. Both paths produced four detections.

Comparison used greedy one-to-one IoU matching after converting browser `xywh` boxes to Python `xyxy`. All four matches met the QA thresholds of IoU >= 0.99 and maximum coordinate delta <= 0.001:

| Match | IoU | Maximum coordinate delta |
|---|---:|---:|
| Bottom-right | 0.997159 | 0.000597 |
| Bottom-left | 0.997584 | 0.000425 |
| Top-right | 0.997133 | 0.000640 |
| Top-left | 0.997739 | 0.000466 |
| Mean IoU / overall maximum delta | 0.997404 | 0.000640 |

Raw normalized boxes (Python `xyxy`; browser `xywh`):

| Match | Python | Browser |
|---|---|---|
| Bottom-right | `[0.50036828, 0.50533032, 0.95921512, 0.97084320]` | `[0.50051108, 0.50547151, 0.45810741, 0.46580520]` |
| Bottom-left | `[0.04274093, 0.50537805, 0.47968473, 0.97128589]` | `[0.04244262, 0.50523545, 0.43746912, 0.46647522]` |
| Top-right | `[0.49914922, 0.02716063, 0.95779167, 0.49199040]` | `[0.49926598, 0.02768438, 0.45857820, 0.46494588]` |
| Top-left | `[0.04250294, 0.02658692, 0.47924405, 0.49198994]` | `[0.04237050, 0.02684215, 0.43733907, 0.46530938]` |

Raw confidence values and candidate order differ between runtimes. The initial browser worker call returned a generic session-creation error; a subsequent diagnostic call succeeded and produced the compared output. This established close box parity for one generated synthetic fixture only, with the preprocessing of that time. It is not representative Manga accuracy evidence or validation of the integrated reader-to-Go flow.

The inference contract/geometry suite and build commands passed; do not infer that this verifies the complete App/editor journey.

## Required coverage before release review

The actual ONNX artifact yielded four detections in Python and Chromium on the same checked-in synthetic fixture; the synthetic box parity recorded above is historical; current parity results are in [MODEL_MANIFEST_SPEC.md](./MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2). This does not establish representative model quality, frontend behavior, or the integrated user flow. Request-body, unsupported content type, revision, manual-frame, server-default, and worker failure/cancel/reuse evidence is recorded above. Still needed: real-browser manifest/digest failure, the complete App/editor interaction in a browser, and an accessibility review. Representative model quality and cross-device performance cannot be established by synthetic smoke or geometry unit tests.
