# Phase 2 Completion Report

**Status (2026-12-05):** The Phase 2 engineering work is complete, and every release gate has been measured.
- Four gates are met: 1 (licensing), 2 (parity), 5 (integration) and 6 (security).
- Gate 3 (quality) is **partially met**, and gate 4 (performance) is **not met**.
- **Release approval is not granted.** Browser inference remains an experimental, opt-in Manga feature; server detection remains the default.
- All thresholds are the architect's **proposed** criteria. The project owner has not yet adopted them as release criteria.

[Documentation index](../../README.md)

## Scope

- **Model:** `forkger/manga-panel-rfdetr` at revision `0f3e11d`: Manga-only, box-only, Apache-2.0 with Manga109-s attribution.
- **Artifact:** ONNX, 120,592,688 B, SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. It is pinned in the frontend and in Go, and is not committed.
- **Runtime:** ONNX Runtime Web 1.31.1, WASM only. WebGPU is disabled until it is measured.
- **Availability:** opt-in per user, with the server as the default. Phones and tablets are unsupported.

## Gate decisions

| # | Gate | Decision | Evidence |
|---|---|---|---|
| 1 | Model artifact, license and attribution | **Met** | Size and hash verified. Upstream `LICENSE`/`NOTICE` are fetched with hash pins. The UI credits the model, and `THIRD_PARTY_NOTICES` is served at `/THIRD_PARTY_NOTICES.txt`. Formal legal review was **waived by the project owner** (2026-12-05); see [THIRD_PARTY_NOTICES.md](../../../THIRD_PARTY_NOTICES.md). |
| 2 | Browser/Python parity | **Met** | A Pillow-exact BILINEAR resampler runs in the worker. On real pages in Chromium 155, the worker matched the Python reference on 277/277 candidates over 59 pages (29 LTR Western comic, 30 Manga), with minimum matched-pair IoU 0.99994, a bit-exact tensor, and identical reading order. All 17 edge fixtures agreed. Unsupported inputs (EXIF/eXIf orientation ≠ 1, CMYK, aspect > 2.0) are rejected with 422. See [MODEL_MANIFEST_SPEC.md](./MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2). |
| 3 | Manga detection quality | **Partially met** | On Vol 1 clear pages: precision 0.969, recall 1.000, F1 0.984 [95% CI 0.963–0.997], matched IoU 0.975, no-edit rate 0.882. The structural server detector scored F1 0.424 on the same pages. Every measured metric is above its proposed minimum. **Not met:** the evaluation set is a single title (the proposed set needs at least 5 titles and 3 artists); the ground truth is AI-labeled with no human audit, and labeler count agreement was 87% (target 95%); reading order was not measured. See [QUALITY_REPORT.md](./QUALITY_REPORT.md). |
| 4 | Performance and devices | **Not met** | Linux Chromium only, on a noisy host. Within the proposal: warm per-page p50/p95 of 5.46/7.09 s, download 115 MiB, 0 failures, cancel under 1 ms. **Over the proposal:** cold initialisation p95 is 21.4 s (budget 15 s). **Borderline:** peak RSS delta is 915–1,005 MiB against a 1.0 GiB limit (the target is 768 MiB), and PSS exceeds 1 GiB. **Not covered:** Windows/macOS Chrome, Firefox, a min-spec device, and WebGPU. See [PERFORMANCE_REPORT.md](./PERFORMANCE_REPORT.md). |
| 5 | Integration | **Met** | QA ran the integrated browser journey: opt-in with the server as default, the approved request schema, revision and manual-frame semantics, persistence, the "Full page" label on frameless pages, and clamped rectangle placement. Contract tests are in Go and the frontend; see [FRONTEND_TEST_REPORT.md](./FRONTEND_TEST_REPORT.md) and [BACKEND_COMPATIBILITY_REPORT.md](./BACKEND_COMPATIBILITY_REPORT.md). |
| 6 | Security and privacy | **Met** (security engineer: "Gate 6 can close on the security side") | Host allowlist (421), exact Origin allowlist (403), JSON Content-Type (415), and nosniff. Limits of 60 MP and 65,535 px, with fail-closed PDF checks. Strict validation of browser candidates. Bounded JPEG EXIF / PNG eXIf readers. A pinned model identity, a 120 s deadline, and a production CSP. Each fix was independently re-verified. Residual risks are listed below and in [SECURITY_REVIEW.md](./SECURITY_REVIEW.md). |

## Verification recorded

Run after the final code change on 2026-12-05:
- `cd backend && go test ./...`: passed.
- `cd frontend && npm run test:inference`: 72/72 passed.
- `cd frontend && npm run build`: passed.
- `cd ai-service && python -m unittest discover -s tests` (Phase 1 venv): 65/65 passed.
- `python -m unittest discover -s scripts/tests`: 8/8 passed.

CI does not run on `feat/deploy` pushes, because it triggers only on pushes to `main` and on pull requests.

## Residual risks and known limitations

- **Limited quality evidence.** Quality evidence covers one Manga title. Western comics (LTR) and webtoons have no quality evidence for this model. The model is offered for Manga only.
- **Pages without panels.** On cover and back pages, the model returns one high-confidence box instead of zero frames.
- **Cold first run.** The first run downloads about 121 MB, and cold initialisation took 14–21 s on the test host. The UI discloses the size.
- **Memory.** Peak memory is about 1 GB. Memory retained after a cancel (S7) is unproven, and the memory reduction from the worker changes is design-level only.
- **Client-reported provenance.** Browser candidates are client-reported. Go validates their shape, confidence, and size, and the pinned model identity, but it cannot prove they came from the model.
- **Node version.** The frontend tests need Node ≥ 22.18, for type stripping.
- **External font request.** The production page loads Google Fonts, which is an external request. Resolved on `feat/ui-redesign`: the fonts are bundled locally, and the production CSP no longer allows Google Fonts origins.
- **No authentication.** The API has none; keep it on loopback (see the README).

## Remaining work before release approval

1. The owner adopts, or revises, the proposed gate thresholds.
2. **Gate 3.** Add at least 4 more Manga titles from different artists, under authorised licenses. Get a human audit of a sample of the ground truth. Add reading-order labels.
3. **Gate 4.** Measure on Windows or macOS Chrome, Firefox and a min-spec device. Reduce cold initialisation (for example, by streaming the hash, or by caching after the first verification) or relax its budget. Confirm which memory metric the budget uses.
4. Decide the expected behaviour on non-panel pages.

## Completion decision

The Phase 2 implementation, verification and documentation are complete. Phase 2 **release approval is not granted**, because gates 3 and 4 do not meet the proposed criteria. Browser inference ships only as an experimental opt-in.
