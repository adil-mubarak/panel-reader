# Security Review: Browser Inference Candidate

**Status:** Read-only review findings and confirmed code controls are documented. The fixes for the findings were independently re-verified. The security engineer stated that Gate 6 can close on the security side; residual risks are listed below. Formal legal review was waived by the project owner (2026-12-05). Release approval remains pending.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Candidate facts and boundaries

The proposed `forkger/manga-panel-rfdetr` model is described by its supplied model-card summary as Manga-only, box-only, approximately 121 MB, Apache-2.0, with Manga109-s attribution. The reported fetch installed the model plus upstream `LICENSE` and `NOTICE`; its 120,592,688-byte size and expected SHA-256 were verified. This confirms byte identity for that download, not independent provenance or legal review. Frontend worker/decoder/App integration code and the Go candidate route are present. Frontend inference contract tests/build passed, and a Chromium worker smoke/benchmark ran; there is no verified integrated App/editor journey.

## Required security evidence

- Verify the model-card source, exact artifact/version, digest, provenance, license text, attribution obligations, and distribution path.
- Review model/package supply chain, integrity checking, cache behavior, and failure handling before a model can load.
- Bound image decode dimensions, model input size, candidate count, inference work, model-byte buffering/cache use, memory use, and cancellation behavior.
- Review worker/provider isolation, CSP/CORS and cross-origin requirements, browser storage, logs/telemetry, and whether page pixels leave the browser.
- Review the implemented Go validation and authorization boundary for accepted candidates; the browser must not persist directly to the database or storage.
- Verify server-default/opt-in behavior and that existing server Auto Detect behavior remains intact.

## Controls visible in current code (not a completed security review)

The fetch script caps model downloads at 128 MiB, checks the expected SHA-256, stages the model and attribution files, then replaces the destination files. The browser worker fetches same-origin model bytes, checks manifest size and SHA-256 before session creation, and caches verified bytes. The response is collected in chunks, copied into a contiguous buffer, and copied again for CacheStorage; session/runtime allocations add further memory use. There is no explicit browser memory budget or limit on those overlapping copies. The Chromium benchmark reported approximately 914 MiB process-tree RSS delta, with shared mappings potentially double-counted.

`MangaInferenceWorker.run` reads `naturalWidth`/`naturalHeight` and rejects invalid pages or images above 60 megapixels before calling `createImageBitmap`. That prevents its additional bitmap allocation for rejected images. The reader preload has already decoded the HTML image, so this check does not prevent or bound the initial decode allocation. The worker repeats the dimension limit against the bitmap. Cancellation closes the bitmap and terminates the worker; broader workload and memory behavior still need review.

The Go route caps JSON at 1 MiB and candidates at 300, rejects unknown JSON fields, allowlists model ID/revision/digest, requires `normalized_page`, checks finite normalized geometry/confidence, restricts to Manga pages, checks dimensions and page revision, protects manual frames unless reset, and commits frame/report writes transactionally. The accepted model identity and digest are supplied by the client. Allowlisting and storage of these claims do not prove that the claimed model actually ran; there is no inference attestation or signature in this contract.

The Go server defaults to `127.0.0.1:8080`; setting `PANEL_READER_ADDR=:8080` binds all interfaces. The API has no authentication, so deliberate all-interface exposure leaves every route unauthenticated and is a material deployment risk. Page image responses set `Cache-Control: private, max-age=31536000, immutable`. The Vite development server is pinned to 8.4.1 and binds `127.0.0.1:5173`. `GOCACHE=/tmp/panel-reader-go-cache make test` passed with exit code 0, as did `cd frontend && npm run test:inference` and `cd frontend && npm run build`; functional tests do not constitute security-specific adversarial validation.

Frontend direct dependencies are pinned to lockfile versions: `@vitejs/plugin-react` 6.0.5, React and react-dom 19.2.8, TypeScript 7.0.2, `@types/react` 19.2.18, and `@types/react-dom` 19.2.4. `npm install --package-lock-only --ignore-scripts --offline` completed and reported 0 vulnerabilities. This is install output only. A separate independent `npm audit` query could not reach the registry audit endpoint because registry DNS resolution failed; no independent npm audit or security clearance is claimed.

The backend route, frontend request-builder, and App source use the architect-approved top-level body fields. Go route tests, frontend inference contract tests, frontend build, and Chromium worker smoke are recorded as passed/run; the integrated reader/editor flow remains pending. The browser path submits candidate geometry and metadata to Go; no page image is included in that request. The model bytes are still transferred to and cached by the browser, and the unauthenticated API boundary described above applies to browser-submitted candidates.

## Findings and disposition

Confirmed controls do not close residual risks. Independent model provenance/license review, rights and attribution approval, client-claimed provenance limitations, model-byte buffering/cache memory budgeting, unauthenticated all-interface exposure, and independent npm audit evidence remain open. No security pass, privacy guarantee, local-only processing claim, or release recommendation is made. Formal legal review was waived by the project owner (2026-12-05). Release approval remains **pending**.
