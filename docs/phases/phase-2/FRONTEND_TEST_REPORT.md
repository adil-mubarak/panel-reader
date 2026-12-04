# Frontend Test Report: Browser Inference Candidate

**Status:** Frontend inference contract tests and build passed. Integrated-reader Chromium verification remains pending; the separate Chromium inference-worker smoke/benchmark is recorded below.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Inspected candidate code

Frontend source includes manifest validation, an inference worker, tensor decoding, normalized-box geometry conversion, and request construction in `frontend/src/reader/inference/`. Tests include `frontend/tests/inference-geometry.test.ts` for frame defaults, ordering, ties, and invalid geometry, plus `frontend/src/reader/inference/inference-contract.test.mjs` for manifest, decoder, and approved request-body behavior. `npm run test:inference` ran both test files successfully; QA also ran `node --experimental-strip-types frontend/tests/inference-geometry.test.ts` with 8 passing tests.

Manifest validation, ONNX Runtime Web worker/session setup, preprocessing, tensor decoding, box geometry, and request construction modules are present. The request builder source and its contract test use the approved top-level body fields. App/FrameEditor source implements an opt-in Manga provider and calls the worker and Go route, with server detection as the default when no browser preference is saved. The unit/build checks pass, but the integrated reader/editor journey remains unverified.

## Execution record

| Check | Status | Evidence |
|---|---|---|
| Frontend inference contract tests | Passed | `cd frontend && npm run test:inference` — 2 files passed |
| Focused geometry tests | Passed | Included in `npm run test:inference`; QA also ran `node --experimental-strip-types frontend/tests/inference-geometry.test.ts` — 8 passed |
| Frontend TypeScript/Vite build | Passed | `cd frontend && npm run build` |
| Model loading and tensor decoding | Worker smoke run | Chromium 155.0.8059.84 ran `MangaInferenceWorker` with ONNX Runtime Web 1.31.1; see performance report for fixture and host details |
| Browser inference and fallback behavior | Partial smoke evidence | WASM CPU worker ran; WebGPU returned no adapter on this host. Integrated reader/fallback behavior remains pending |
| Auto Detect server-default regression | Pending | Source defaults to server; integration test execution pending |
| Approved request body contract | Frontend contract test passed | `npm run test:inference` asserts the architect-approved top-level fields; App-to-Go journey remains unverified |
| Browser provider selection and failure states | Pending | UI code exists; integrated flow and accessibility review pending |

Supporting verification results:

- `PYTHONPATH=ai-service /tmp/panel-reader-phase1-venv/bin/python -B -m unittest discover -s ai-service/tests -v` — **41 passed**. The isolated environment contains repository-pinned FastAPI 0.116.1 and google-genai 3.6.1; no repository dependency files were changed.
- Node.js 26.12.0 with ONNX Runtime Web 1.31.1 WASM CPU loaded the model and returned input/output names and shapes. This metadata smoke is separate from Chromium inference and the frontend test-suite result.
- Chromium 155.0.8059.84 on Linux x86_64 ran the actual worker on one checked-in synthetic fixture using WASM CPU. This is browser worker smoke evidence, not a frontend suite/build or integrated App/editor run; the host was under swap pressure and Vite hot reload added measurement noise. See [PERFORMANCE_REPORT.md](./PERFORMANCE_REPORT.md) for complete environment, fixture identity, measurements, and limitations.

## Python/browser synthetic parity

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

Raw confidence values and candidate order differ between runtimes. The initial browser worker call returned a generic session-creation error; a subsequent diagnostic call succeeded and produced the compared output. This establishes close box parity for one generated synthetic fixture only. It is not representative Manga accuracy evidence or validation of the integrated reader-to-Go flow.

The inference contract/geometry suite and build commands passed; do not infer that this verifies the complete App/editor journey.

## Required coverage before release review

The actual ONNX artifact yielded four detections in Python and Chromium on the same checked-in synthetic fixture; the measured box parity is recorded above. This does not establish representative model quality, frontend behavior, or the integrated user flow. Add executed evidence for manifest/digest failures, unsupported content types, invalid boxes, cancellation and repeated runs, provider/runtime failure, request body contract tests, unchanged default Auto Detect behavior, and the complete user interaction once integration exists. Representative model quality and cross-device performance cannot be established by synthetic smoke or geometry unit tests.
