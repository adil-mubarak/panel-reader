# Browser Inference Implementation Status

**Status:** In progress. Browser inference modules and candidate submission code are present; reader/editor integration and release evidence remain incomplete.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Candidate and scope

The architect-approved candidate is `forkger/manga-panel-rfdetr`. Its model card describes a Manga-only, box-only detector of approximately 121 MB, licensed Apache-2.0 with Manga109-s attribution. `make browser-model` succeeded in the reported run: it installed the ONNX artifact plus upstream `LICENSE` and `NOTICE`. The artifact measured 120,592,688 bytes and its SHA-256 matched `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. The manifest records short file revision `0f3e11d` and the full source revision. The downloaded model is ignored/generated rather than committed. These checks establish artifact identity for that run, not representative quality or independent rights review.

The candidate is intended only for Manga pages. Its box-only output maps to rectangular frames; polygon output is not available from this model. No comic or webtoon support is claimed.

## Current code boundary

The frontend contains manifest validation, an ONNX Runtime Web worker, preprocessing and tensor decoding, normalized-box geometry conversion, and a request builder. Phase 2 browser inference runs on ONNX Runtime Web WASM only; the WebGPU path is kept in the worker but disabled (`WEBGPU_EXECUTION_PROVIDER_ENABLED` is `false` in `frontend/src/reader/inference/model-store.ts`) until Gate 4. The request builder uses the architect-approved top-level fields. App/FrameEditor code implements an opt-in Manga provider, checks local model availability, runs the worker, and submits candidates to the Go route. Server detection remains the default when no browser preference is saved. Frontend inference contract tests and build passed; a Chromium worker smoke/benchmark also ran. The full App/editor journey through candidate review and persistence has not been verified. The Go `POST /api/v1/comics/{comicID}/pages/{pageNumber}/browser-detection` route accepts the approved fields, including `coordinateSpace: "normalized_page"`, and stores candidates with model provenance.

The actual ONNX artifact ran with ONNX Runtime 1.22.1 on `CPUExecutionProvider` and with ONNX Runtime Web 1.31.1 WASM in the Chromium worker on the same checked-in synthetic 1000x1500 fixture. Both returned four detections; greedy one-to-one IoU matching after converting browser `xywh` to Python `xyxy` passed QA thresholds (mean IoU 0.997404, maximum coordinate delta 0.000640). That one-fixture result is historical: it predates the Pillow-exact resize, and the current parity results (real worker, 59 local pages (29 from a left-to-right Western comic and 30 openly licensed Manga pages), 17 edge fixtures) are in [MODEL_MANIFEST_SPEC.md](./MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2). Per-box results and the initial generic session-creation error followed by a successful diagnostic run are recorded in [FRONTEND_TEST_REPORT.md](./FRONTEND_TEST_REPORT.md). The Chromium benchmark was noisy due to host swap pressure and Vite hot reload; see [PERFORMANCE_REPORT.md](./PERFORMANCE_REPORT.md) for timing, memory, and caveats. Parity is agreement between runtimes, not accuracy: integrated-reader execution, representative quality, accessibility review, and broader device measurements remain pending.

Supporting checks now recorded: `cd frontend && npm run test:inference` and `cd frontend && npm run build` passed; the AI-service unittest suite passed all 41 tests in `/tmp/panel-reader-phase1-venv` using repository-pinned FastAPI 0.116.1 and google-genai 3.6.1; `GOCACHE=/tmp/panel-reader-go-cache make test` passed with exit code 0; ONNX Runtime Web 1.31.1 WASM CPU under Node 26.12.0 loaded the model and returned input/output names and shapes; and the Chromium WASM worker smoke/benchmark is recorded in [PERFORMANCE_REPORT.md](./PERFORMANCE_REPORT.md). The integrated reader/editor journey and its accessibility review remain pending.

## Release boundary

The Chromium worker run verified browser-side artifact/manifest/session execution on this host, and box parity passed against the Python reference on local pages (see the parity evidence above). Do not describe this candidate as production-ready until the full App/editor journey is exercised, Manga quality on authorized representative pages is measured, supported-device performance is measured, and integration/security review is complete. The current decision is **not approved for release**.

## Evidence needed to update this report

- Rights/provenance review for the recorded model-card revision, Manga109-s attribution, and redistribution path.
- Executed App/editor flow verification, including provider-selection persistence and server-default behavior.
- Executed frontend and backend checks, including failure and fallback cases.
- Representative Manga quality results on authorized pages. Browser/Python parity passed the Gate 2 thresholds on 59 local pages ([MODEL_MANIFEST_SPEC.md](./MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2)); parity does not measure accuracy.
- Broader browser/device matrix and clean cold-start, inference latency, memory, and model-transfer measurements.
- Security/privacy review and an explicit release decision.
