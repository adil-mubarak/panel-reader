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

Run only one backend server at a time. If startup reports `bind: address already in use` on port `8080`, stop the earlier backend process in its terminal before starting `make run backend` again.

Then run the frontend in another terminal:

```sh
make run frontend
```

See `ai-service/README.md` for hosted provider setup, health checks, and the local YOLO workflow.

Open `http://localhost:5173`. Runtime data is stored under `storage/` by default.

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
