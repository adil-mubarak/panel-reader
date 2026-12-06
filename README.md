# Panel Reader

Local-first CBZ, CBR, and PDF reader with a Go backend and React frontend.

Reader modes include animated guided frames, single pages, and continuous vertical book scrolling. Imports are explicitly classified as Comic (LTR), Manga (RTL), or Webtoon (vertical), and the classification can be changed later without reordering manually edited frames.

The reader keeps a bounded decoded-page cache, crossfades already-decoded pages, supports direct page jumps and transition speed presets, and provides 25%-500% zoom with fit-page, fit-width, wheel, touch-drag, and pan controls.

Optional custom instance-segmentation is provided by `ai-service/`. See `ai-service/README.md` for model training, licensing, and runtime setup. Without a configured AI checkpoint, the Go backend uses its built-in gutter detector.

Roboflow hosted detection selects `comic-panel-detectors/7` for Comic imports and the `manga-test/2` specialist for Manga imports. Both continue through polygon refinement and structural recovery. The AI service also supports the optional Gemini `gemini-4-hydrogen` provider; its comic-panel accuracy has not been benchmarked against Roboflow. See `ai-service/README.md` for provider setup and hosted data-use considerations.

For local YOLO, run `make dataset-validate DATASET=/path/to/data.yaml`, `make train-ai DATASET=/path/to/data.yaml`, then `make ai-local`. Training requires an authorised dataset and appropriate hardware; no dataset or model weights are bundled.

Roboflow exports with extra classes can be normalized first with `make dataset-prepare DATASET_SOURCE=/path/to/export DATASET_OUTPUT=/path/to/normalized`.

The frame editor includes conservative splash/no-panel fallback, adaptive rectangle/polygon output, and hybrid completeness checks. When hosted AI omits a bordered panel, the backend also runs its structural detector, recovers reliable missing candidates, and reports AI, structural, and recovered counts for creator review. Existing pages can be reprocessed with **Auto detect**.

The editor also includes detection quality warnings, split/merge tools, page approval, and approved-page YOLO/COCO exports for building an authorised correction dataset.

## Documentation

See the [documentation index](./docs/README.md) for project guidance and the Phase 0, Phase 1, and Phase 2 reports, including their current approval status.

## Experimental browser inference

### Candidate and artifact

The architect-approved candidate for the in-progress, opt-in browser inference path is `forkger/manga-panel-rfdetr`. Its model card describes a Manga-only, box-only detector of approximately 121 MB, under Apache-2.0, with Manga109-s attribution. In the recorded fetch, `make browser-model` installed the model plus upstream `LICENSE` and `NOTICE`; the ONNX file measured 120,592,688 bytes and SHA-256 matched `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. The model binary is ignored/generated rather than committed. Follow the model card's attribution requirements before any redistribution. [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) lists the license and attribution for the model, the Manga109-s training data, RF-DETR, and ONNX Runtime Web. The project owner waived formal legal review of these items on 2026-12-05.

### Current scope

Browser inference is opt-in for Manga; server detection remains the default when no browser preference is saved. The frontend checks model availability, runs the worker, converts box candidates, and submits them to Go using the approved request fields: `revision`, `imageWidth`, `imageHeight`, `coordinateSpace`, `modelId`, `modelRevision`, `modelSha256`, and `candidates`. This box-only model produces rectangular frames.

### Verification snapshot

- `cd frontend && npm run test:inference` — passed.
- `cd frontend && npm run build` — passed.
- Chromium 155.0.8059.84 ran the WASM worker. WebGPU returned no adapter on that host. This worker run did not exercise the integrated App/editor journey.
- The real inference worker in Chromium 155 (ONNX Runtime Web WASM) matched the Python reference on 59 local pages (29 from a left-to-right Western comic and 30 openly licensed Manga pages): 277 of 277 candidates matched, minimum matched-pair IoU 0.99994, and the same reading order on every page. All 17 edge-input fixtures agreed. This is agreement between the two runtimes, not detection accuracy. See [Parity evidence](./docs/phases/phase-2/MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2). An earlier one-fixture synthetic comparison (mean IoU 0.997404) predates the Pillow-exact resize and is superseded.
- ONNX Runtime Web 1.31.1 WASM CPU under Node.js 26.12.0 loaded the model and returned input/output names and shapes; this metadata smoke is separate from Chromium inference.

### Open release gates

All six gates have been measured, and release approval is not granted. On one openly licensed Manga title, the model scored precision 0.969, recall 1.000 and F1 0.984 (the structural detector scored F1 0.424). The evaluation set is too narrow for release: one title, with AI-produced labels. Measured on Linux Chromium only, warm detection takes about 5.5 s per page, which is within the proposed budget. Cold first-run initialisation, at about 21 s p95, exceeds the proposed 15 s, and peak memory is about 1 GB. Windows, macOS and Firefox are unmeasured. See the [quality report](./docs/phases/phase-2/QUALITY_REPORT.md) and the [performance report](./docs/phases/phase-2/PERFORMANCE_REPORT.md). Model download is optional and does not enable browser inference by itself. See [Phase 2 completion](./docs/phases/phase-2/PHASE_2_COMPLETION_REPORT.md) and the [documentation index](./docs/README.md) for current status and evidence.

### Comic browser detection (C1, personal use only)

For Western `comic` pages, the browser path uses a second model, `panel-reader/comic-panel-yolo11s-seg` (YOLO11s-seg fine-tuned on DCM772; box output only, 40,774,824 bytes). Manga keeps the model above, and webtoon has no browser model.

- **Licence:** the model inherits **AGPL-3.0** from Ultralytics, and the DCM772 annotations have **no stated licence**. It is **personal use only**, and the app must stay **localhost-only** (Vite and the Go server bind to 127.0.0.1 by default). Nothing enforces this: `npm run build` copies an installed model into `frontend/dist/models/`, so do not host or share `dist` while C1 is installed. An AGPL-3.0/DCM772 licence review is required before any sharing or hosting. See [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
- **Install (optional, offline):** `make browser-model-comic SOURCE=/path/to/best.onnx` copies a locally trained ONNX into `frontend/public/models/` after checking the pinned file size and SHA-256 from `models/registry.json`. It does not download anything. The model is not committed.
- **Opt-in per content type:** the browser provider is chosen separately for Manga and for comics and is stored in browser `localStorage`; with no saved choice, server detection is used. Rollback for `comic` is server detection only.
- **Confidence floor per model:** the backend enforces each model's own floor on submitted candidates, 0.6 for the comic model and 0.4 for the Manga model, and rejects the whole submission if any candidate is lower.
- **Status:** C1 was selected for `comic` under a pre-registered rule (test F1 0.981 against 0.970 for the Manga model used out of domain, and 0.257 for the structural detector, on 5 Golden-Age books). Browser output matched the Python reference on 131 of 131 pages. Release is **not approved**: one performance budget is not met as defined (retained memory, also for the Manga model), two are borderline, and only Linux Chromium on one noisy host was measured. Thresholds are still proposed. Evidence: [Phase 3 completion report](./docs/phases/phase-3/PHASE_3_COMPLETION_REPORT.md), [model comparison](./docs/phases/phase-3/MODEL_COMPARISON.md), [ONNX export and parity validation](./docs/phases/phase-3/ONNX_EXPORT_VALIDATION.md), [model release manifest](./docs/phases/phase-3/MODEL_RELEASE_MANIFEST.md) (identities, hashes, install and rollback), and the [evaluation report](./docs/phases/phase-3/MODEL_EVALUATION_REPORT.md).
- **No panels found:** when the browser model finds nothing on a page that already has frames, the editor shows "No panels found on this page with <model>; your existing frames were kept." (owner decision 32).

### Download the model

For development work that needs the pinned artifact, run `make browser-model`. The command downloads the model and its `LICENSE`/`NOTICE` files into `frontend/public/models/` and checks the expected SHA-256; it requires network access. It is not part of normal setup.

PDF import requires Poppler's `pdftocairo` command:

```sh
sudo apt install poppler-utils
```

CBR extraction is implemented in Go and does not require an external command.

## Development

### Hosted AI development

Hosted AI development needs the AI service and Go backend running at the same time. Copy `.env.example` to `.env` once and configure the provider you intend to use as described in `ai-service/README.md`. Compose defaults to Roboflow hybrid when `PANEL_AI_PROVIDER` is unset, so set that variable explicitly for another provider. For Gemini, for example, add these settings to your local `.env`:

```dotenv
PANEL_AI_PROVIDER=gemini
GEMINI_API_KEY=your_google_ai_studio_api_key
GEMINI_MODEL=gemini-4-hydrogen
```

Keep real provider keys only in the ignored local `.env`; never commit them.

In the first terminal, build the hosted AI image once (and again after changing its Dockerfile or Python requirements), then start the service:

```sh
make ai-build
make run ai
```

`make run ai` stays in the foreground; leave that terminal running while using the app.

In a second terminal, start the Go backend with its AI URL and `/data` storage mapping configured:

```sh
make run backend
```

This is the standard backend target and defaults to `PANEL_READER_AI_URL=http://127.0.0.1:8090`, `PANEL_READER_AI_STORAGE_ROOT=/data`, and a `PANEL_READER_AI_TIMEOUT` of `120s` for slower hosted inference. Exported environment variables or Make variable assignments override these defaults. `make run backend-ai` remains an explicit alias for this AI-enabled target. For AI-free development using only the backend's built-in structural detector, use `make run backend-structural`.

Run only one backend server at a time. By default it listens on `127.0.0.1:8080`. Set `PANEL_READER_ADDR=:8080` only when you intentionally need to expose it on all interfaces; the API has no authentication, so do not expose it to an untrusted network. The backend accepts requests only when the `Host` header names `127.0.0.1`, `localhost`, or `[::1]` (any port). Other hosts receive `421 Misdirected Request`, which blocks DNS-rebinding pages from reading the library. If you deliberately serve the API under another name or LAN address, list those hostnames in `PANEL_READER_ALLOWED_HOSTS`, comma-separated, without a scheme; any port is ignored (for example `PANEL_READER_ALLOWED_HOSTS=reader.lan,192.168.1.20`). A `POST`, `PUT`, or `DELETE` that carries an `Origin` header must come from an exact allowed origin (scheme, host, and port); any other origin receives `403`. By default only the Vite frontend origins `http://localhost:5173` and `http://127.0.0.1:5173` are allowed. To add others, such as a frontend served under a LAN name, list them in `PANEL_READER_ALLOWED_ORIGINS`, comma-separated (for example `PANEL_READER_ALLOWED_ORIGINS=http://reader.lan:5173`). This includes a production build served with `npm run preview`: its saves return `403` until you add its origin, for example `PANEL_READER_ALLOWED_ORIGINS=http://localhost:4173,http://127.0.0.1:4173`. Requests without an `Origin` header, such as `curl` or scripts, are not affected. If `pdfinfo` is unavailable or cannot read a PDF's page sizes, PDF imports fail instead of rendering unchecked pages. Detection on a stored page that exceeds the page limits (60 megapixels, or 65,535 pixels on a side) returns `422 page_too_large`. JSON request bodies must be sent with `Content-Type: application/json`; other content types receive `415`. If startup reports `bind: address already in use` on port `8080`, stop the earlier backend process in its terminal before starting `make run backend` again.

Then run the frontend in another terminal:

```sh
make run frontend
```

See `ai-service/README.md` for hosted provider setup, health checks, and the local YOLO workflow.

The frontend uses Vite 8.4.1 and binds to `127.0.0.1:5173` (strict port; startup fails if that port is occupied). Open `http://127.0.0.1:5173`. `npm install --package-lock-only --ignore-scripts --offline` completed and reported **0 vulnerabilities**; a separate npm audit endpoint query could not be completed because of registry DNS resolution failure. The install output is not an independent audit or security clearance.

Runtime data is stored under `storage/` by default. Page image responses use `Cache-Control: private, max-age=31536000, immutable`.

### Backend debugging

Run the API under Delve and attach a debugger to port `2345`:

```sh
make debug backend
```

For VS Code, select `Launch Panel Reader backend` and press `F5`. VS Code starts Delve itself, so `make debug backend` is not needed when using this launch configuration.

## Verification

```sh
cd backend && go test ./...
cd frontend && npm run build
```
