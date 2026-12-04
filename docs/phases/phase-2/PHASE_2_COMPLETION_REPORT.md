# Phase 2 Completion Report

**Status:** In progress; completion and release approval are pending.

[Documentation index](../../README.md)

## Scope decision

The architect-approved candidate is `forkger/manga-panel-rfdetr`, described by its model card as Manga-only, box-only, approximately 121 MB, Apache-2.0, with Manga109-s attribution. Browser inference is opt-in, with server detection as the default unless the browser provider was previously selected. This candidate selection is not a model release, production integration, quality approval, or device-support decision.

## Deliverables and evidence status

| Deliverable | Current status |
|---|---|
| Browser implementation report | Worker/decoder/request modules and opt-in App/editor/Go route path are present; frontend contract tests/build and one Chromium worker smoke ran, while integrated-reader execution remains pending |
| Model manifest specification | Fetch succeeded; 120,592,688-byte artifact SHA-256 verified; one synthetic fixture passed browser/Python box-parity thresholds; representative validation and rights review pending |
| Frame provenance specification | Go route records detected source, confidence, and pinned model version; end-to-end provenance validation pending |
| Updated API documentation | Go endpoint, frontend builder, and App source use architect-approved top-level body; end-to-end execution pending |
| Frontend test report | Inference contract tests and build passed; integrated-reader verification remains pending; Chromium worker smoke recorded |
| Backend compatibility report | `GOCACHE=/tmp/panel-reader-go-cache make test` passed with exit code 0, including route tests; frontend end-to-end integration pending |
| Performance report | Chromium WASM worker benchmark recorded on one synthetic fixture/host; representative-device and quality evidence pending |
| Security review | Read-only code review and findings are documented; independent legal review, adversarial verification, and release approval remain pending |
| Phase 2 completion report | Open; completion gates not met |
| README setup/support notes | Candidate, opt-in/server-default behavior, and smoke evidence documented |

## Verification evidence recorded

- `GOCACHE=/tmp/panel-reader-go-cache make test` — **passed, exit code 0**. The Make target runs `go -C backend test ./...`, including the browser-detection route tests.
- `PYTHONPATH=ai-service /tmp/panel-reader-phase1-venv/bin/python -B -m unittest discover -s ai-service/tests -v` — **41 passed**. The isolated environment used repository-pinned FastAPI 0.116.1 and google-genai 3.6.1. No repository dependency files were changed.
- ONNX Runtime Web 1.31.1 WASM CPU under Node.js 26.12.0 loaded the model and returned input/output names and shapes. This metadata smoke is not Chromium/browser inference or a performance measurement.
- The actual ONNX CPU Python smoke on one generated 1000x1500 synthetic Manga-like page returned four panel candidates. A Chromium worker run on the same fixture also returned four candidates; see [FRONTEND_TEST_REPORT.md](./FRONTEND_TEST_REPORT.md) for the box-parity measurements. This is not representative quality evidence.
- Chromium 155.0.8059.84 on Linux x86_64 with an Intel i7-8650U/8 logical CPUs ran the actual `MangaInferenceWorker` on the checked-in synthetic 1000x1500 fixture (`manga_rtl_four_panels.png`, 5,748 bytes, SHA-256 `674fd1c85aeb385014da884c75da8baaca9821c83248085dc3863d226a485772`). The verified model was 120,592,688 bytes with SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. WebGPU returned no adapter; the run used WASM CPU. Cold request was 11,986.3 ms; acquisition/hash/cache 1,088.6 ms; session setup 3,761.9 ms; preprocessing 95.5 ms; inference/decode 7,015.5 ms. Five warmups had p50/p95 5,040.9/5,406.4 ms; 30 sequential runs had p50/p95 5,478.1/6,583.9 ms (range 4,475.6–7,017.9 ms). Chromium process-tree RSS delta was 935,560 KiB (~914 MiB), peak 1,894,576 KiB. Shared mappings may be double-counted; host swap pressure and Vite hot reload made the run noisy. This is a worker smoke/benchmark only, not integrated-reader verification, WebGPU evidence, representative quality evidence, or a supported-device performance result.
- `cd frontend && npm run test:inference` and `cd frontend && npm run build` passed. These verify the frontend inference contract suite and production build, not the integrated App/editor journey or accessibility.
- Setup/security facts recorded from current configuration: Go listens on `127.0.0.1:8080` by default; deliberate `PANEL_READER_ADDR=:8080` exposure is unauthenticated. Page image responses set `Cache-Control: private, max-age=31536000, immutable`. Vite is pinned to 8.4.1 and binds `127.0.0.1:5173`. Frontend direct dependencies match the pinned lockfile versions. `npm install --package-lock-only --ignore-scripts --offline` reported 0 vulnerabilities; an independent audit endpoint query was unavailable because registry DNS resolution failed.

## Release gates

Release approval remains **pending** until all of the following have evidence and owner approval:

1. Exact model artifact, manifest, digest, provenance, license, and attribution are verified. Artifact size/hash and upstream `LICENSE`/`NOTICE` fetch are recorded; provenance/legal review remains open.
2. Preprocessing/output parity is measured against a reference implementation on authorized representative pages; one synthetic fixture passed the recorded box-parity thresholds.
3. Manga detection quality is evaluated on authorized representative data with agreed metrics and thresholds.
4. Supported browsers/devices, WASM/WebGPU behavior, latency, memory, download size, and fallback are measured against approved budgets. The single-host Chromium/WASM result is preliminary; WebGPU did not provide an adapter and representative device coverage remains open.
5. Frontend and backend integration tests confirm server-default/opt-in behavior, approved request-schema conformance, validation, revision/manual-frame semantics, persistence, and existing provider compatibility.
6. Security/privacy review closes model delivery, image-data flow, resource limits, and browser-originated candidate risks.

Go, Python, and frontend inference contract/build tests and Chromium worker execution are recorded as passed/run. Box parity was measured on one synthetic fixture; representative parity/quality evaluation, the integrated-reader browser journey, and representative browser/device performance coverage remain **pending**. One Chromium worker run and preliminary performance measurements do not satisfy those release gates. A model-card statement, source-code presence, test pass, or synthetic smoke alone does not establish release readiness.

## Completion decision

Phase 2 is not complete. The Go test target, AI-service Python suite, frontend inference contract tests, and frontend build passed as recorded above. The model ran in Python and in the Chromium worker on one checked-in synthetic fixture, with close box parity on that input. The Chromium measurement is noisy and host-specific; these results do not establish integrated frontend correctness, representative quality, or supported-device performance. The current documentation records these gaps and does not claim production readiness. Change the status only after the listed gates are closed and release approval is recorded.
