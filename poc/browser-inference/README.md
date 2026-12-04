# Isolated browser inference POC

This directory contains a standalone Vite app and Python export/reference tools. The POC does not import into `frontend/`, call the Go API, change production Auto Detect, write frames, or alter storage. It verifies the pinned ONNX artifact and has implemented model-specific preprocessing, YOLO11-seg decoding, and WASM browser inference. A Chromium run completed, but returned no detections on the synthetic fixture; mask-output parity therefore remains unvalidated.

The available `yolo11n-seg.pt` is a generic 80-class COCO segmentation checkpoint. It is **not trained to detect comic panels**. Its provenance and distribution rights are unverified. Do not describe its outputs as panel detections, use them as panel labels, or redistribute its weights.

## Status

| Capability | Status |
|---|---|
| Isolated Vite app, local image/model pickers, image/model size checks, and expected SHA-256 verification before creating a session | Implemented in this POC; see `src/main.ts`. |
| Python-to-ONNX export of the local generic COCO checkpoint, graph metadata validation, and JSON sidecar generation | Export was run and recorded in [`../../ONNX_EXPORT_REPORT.md`](../../docs/phases/phase-1/ONNX_EXPORT_REPORT.md). This verifies export and ONNX graph metadata, not browser inference. |
| Chromium ONNX inference using WASM | Completed on the recorded Linux headless host across all four synthetic fixtures. The runtime outputs matched the pinned tensor metadata; each run returned zero detections. |
| Image preprocessing, YOLO output decoding, and normalized geometry restoration | Implemented for the pinned generic YOLO11-seg artifact. TypeScript geometry tests cover restoration and invalid geometry. |
| Empirical mask parity against Ultralytics | Pending. The browser run and all four synthetic Python reference fixtures produced zero detections, so no predicted mask exercised contour decoding. |
| Chromium WASM browser benchmark | Measured on the recorded loopback host; see the recorded metrics below. |
| WebGPU inference | Not available on the tested host: `navigator.gpu` was exposed on loopback, but the adapter request returned no adapter. |
| Panel detection quality, production integration, and approval | Not established or approved. |

The current recorded ONNX artifact is `artifacts/yolo11n-seg.onnx`; its SHA-256 is `cc5e788a1940807371c4889d54322d4783c1e11630b0572b5ce4c8bf0432e82d`. The exporter writes `artifacts/yolo11n-seg.onnx.json` beside it. Both are ignored runtime artifacts and should not be committed. Recompute and use the sidecar digest for any regenerated artifact rather than assuming it matches this recorded file. The browser digest check detects a mismatch against the expected value; it is not a signature and does not establish who produced the model or whether its use is authorized.

## Browser app setup

Requirements: Node.js and npm compatible with the pinned Vite toolchain, plus a browser in which the chosen ONNX Runtime Web provider can run. The recorded host used Node.js 26.12.0; the POC does not declare a Node engine range. Start the app on loopback at port 5173; Vite may select the next available port if 5173 is occupied.

From the repository root:

```sh
cd poc/browser-inference
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --no-strictPort
```

Open the printed loopback URL (normally `http://127.0.0.1:5173`). Choose an image and the matching ONNX file from the local machine, then choose **Verify and load model**. The expected digest is pinned in the app and shown read-only; the selected file must match the pinned SHA-256 and byte size before session creation. The app currently accepts image files up to 80 MiB, 12,000 pixels per side, and 25 megapixels total; ONNX files are limited to 256 MiB.

Pinned direct npm dependencies are `onnxruntime-web@1.31.1`, `typescript@7.0.2`, and `vite@8.4.1`; `package-lock.json` pins the dependency tree used by `npm ci`. Build the standalone app with:

```sh
npm run build
```

There is no npm test script and no production deployment or model-hosting setup in this POC.

## Python export environment and commands

The checked export/reference environment is Python 3.12 on Linux x86_64 with CPU PyTorch wheels. The fully resolved `scripts/requirements-lock.txt` is the reproducible install input; `scripts/requirements-export.txt` records the pinned top-level export stack. The exporter checks Python 3.12 and exact versions of torch, torchvision, Ultralytics, ONNX, and ONNX Runtime. It does not install dependencies or download model weights.

From the repository root, create an isolated environment and install the lock:

```sh
python3.12 -m venv /tmp/panel-reader-browser-inference-export
/tmp/panel-reader-browser-inference-export/bin/python -m pip install -r poc/browser-inference/scripts/requirements-lock.txt
```

The export command uses the existing root `yolo11n-seg.pt` and writes the default artifact and JSON sidecar under `poc/browser-inference/artifacts/`:

```sh
/tmp/panel-reader-browser-inference-export/bin/python poc/browser-inference/scripts/export_model.py
```

To export another already-present checkpoint or replace an existing artifact, pass explicit paths and `--overwrite` only when replacement is intended:

```sh
/tmp/panel-reader-browser-inference-export/bin/python poc/browser-inference/scripts/export_model.py \
  --checkpoint /absolute/path/to/checkpoint.pt \
  --output /absolute/path/to/output.onnx
```

The exporter refuses to overwrite the ONNX or manifest unless `--overwrite` is supplied. It validates that the checkpoint is identifiable as a segmentation model and that the graph has one static batch-1 FP32 input of `[1,3,640,640]` by default. The sidecar records source and ONNX SHA-256 hashes and sizes, class map, graph input/output names/shapes/types, export settings, and tool versions. Keep the ONNX and sidecar paired; the browser requires the ONNX digest from the sidecar as its expected hash.

The exporter only establishes that this checkpoint can be exported and that ONNX graph checks pass. The recorded export is static CPU FP32, opset 17, with no dynamic axes or simplification. Its verified graph has `images: FLOAT[1,3,640,640]`, `output0: FLOAT[1,116,8400]`, and `output1: FLOAT[1,32,160,160]`. The browser POC now preprocesses and decodes this pinned YOLO11-seg graph; successful export and a zero-detection browser run do not establish panel quality or mask parity.

To independently print the exported file's digest for the browser's expected-hash field:

```sh
sha256sum poc/browser-inference/artifacts/yolo11n-seg.onnx
```

Compare that value with `onnx_model.sha256` in the matching `.onnx.json` sidecar before loading the file.

## Python reference comparison

Once the artifact and sidecar exist, the Python reference script can compare the source checkpoint and ONNX model on the same input. This command uses a generated fixture and writes a report outside the repository:

```sh
/tmp/panel-reader-browser-inference-export/bin/python poc/browser-inference/scripts/python_reference.py \
  --onnx poc/browser-inference/artifacts/yolo11n-seg.onnx \
  --image poc/browser-inference/tests/fixtures/western_ltr_six_panels.png \
  --output-json /tmp/panel-reader-python-reference.json
```

This is generic-object runtime/parity plumbing, not a panel-accuracy test. The recorded reference run produced zero detections from both `.pt` and ONNX on that synthetic fixture; matching empty outputs do not validate panel quality.

## Synthetic fixtures and tests

The fixtures are deterministic generated geometry images, not comics and not detector-quality examples. They cover Western LTR, Manga RTL, vertical Webtoon, and a concave polygon touching page edges. Regenerate them from the repository root:

```sh
python3 poc/browser-inference/fixtures/generate_fixtures.py
```

Run the standard-library fixture contract tests:

```sh
python3 -m unittest discover -s poc/browser-inference/tests -v
```

The Python tests check manifest provenance, dimensions, normalized geometry, reading order, polygon constraints, and byte-for-byte fixture regeneration. They do not load ONNX, execute a browser provider, compare Python and browser outputs, or test panel accuracy. The regeneration test writes the checked-in POC fixture PNGs and manifest; inspect the resulting diff if fixture definitions have changed.

The standalone package has no npm test script. Focused TypeScript geometry tests are present and can be run from `poc/browser-inference` with:

```sh
node --experimental-strip-types --test tests/restore-coco-segmentation.test.ts
```

Those tests cover synthetic candidate geometry restoration, normalized bounds, polygon reduction, and rejection cases; they do not exercise ONNX inference or mask parity. `npm run build` checks TypeScript and bundles the app, but does not by itself demonstrate runtime session creation or inference.

### Recorded browser inference run

Chromium 155.0.8059.84 on Linux x86_64 completed WASM inference on all four synthetic fixtures: Western LTR, Manga RTL, vertical Webtoon, and the concave page-edge polygon. The pinned model digest and output tensor names, FP32 types, shapes, and element counts matched. Every run returned zero detections. This confirms the pinned graph executes through WASM on this host; it does not establish general browser support, nonempty mask decoding, or panel detection.

The recorded benchmark used five warmups followed by 30 sequential inferences on the Western fixture. WASM results: local file verification and session setup **1,576.9 ms**; runtime WASM transfer **29,521,271 bytes**; end-to-end inference **p50 810.3 ms / p95 967.8 ms**; peak Chromium process-tree RSS delta **455,315,456 bytes** (~434 MiB). The model itself was selected locally, not downloaded over HTTP. These measurements are from one headless Linux host and synthetic input, not targets or guarantees for other devices or real comics. See [`../../INFERENCE_BENCHMARK.md`](../../docs/phases/phase-1/INFERENCE_BENCHMARK.md) for method and caveats.

## Browser compatibility and provider behavior

The package pins ONNX Runtime Web 1.31.1. The compatibility report records documented WASM targets across listed Chrome/Edge, Safari, and Firefox versions. Its WebGPU support table lists Chrome/Edge targets on Windows, Android, and macOS; Safari, Firefox, iOS, and Linux support is not established there, and WebGPU is described as experimental. These are version-specific documented targets, not proof that this model graph executes successfully.

The recorded host was headless Chromium 155.0.8059.84 on Linux x86_64 without a usable GPU adapter or `/dev/dri`. On the loopback origin, `navigator.gpu` was exposed but its adapter request returned no adapter, so the POC used WASM. WebGPU model execution remains unavailable and unverified on this host. WASM execution is demonstrated only for this browser/runtime/model combination, not as a cross-browser compatibility result.

The current provider code behaves as follows:

- If `navigator.gpu` is absent or no adapter is returned, it attempts a WASM session. The tested loopback host exposed the API but returned no adapter.
- If WebGPU session creation fails, it attempts a WASM session and reports that fallback.
- If WASM session creation also fails, model loading fails visibly.
- A reported provider is the session provider requested/created; the UI does not report per-operator graph placement.

WASM has broader documented operator coverage than WebGPU, but the actual graph still needs execution testing. Multithreaded WASM may require cross-origin isolation; WebGPU requires a secure context, normally HTTPS or a trusted loopback origin. Check compatibility against the pinned runtime version and target devices before expanding support claims.

## Output geometry and mask-parity status

For each decoded generic COCO object, the POC reports `bounding_box: {x, y, width, height}` and `polygon: [{x, y}, ...]` normalized to the original image with a top-left origin and values in `[0,1]`. The output also includes raw COCO pixel-space `bbox` and `segmentation` fields, confidence, category ID/name, area, and `iscrowd`. These are generic segmentation results, not Panel Reader `FocusFrame` records and not persisted frames.

The decoder composes prototype masks, crops and thresholds them, then traces outer-boundary polygons. The synthetic Python and browser runs returned no objects, so they did not execute this mask-to-contour path for a prediction. The contour method is not verified as byte-for-byte equivalent to Ultralytics/OpenCV `masks2segments`. Do not claim empirical mask parity until a nonempty prediction is compared with the pinned Python reference on the same image and settings.

## Scope, privacy, and limitations

- The app uses a local file picker and browser object URLs for the selected image and model. It does not call the production Go API, Python AI service, hosted providers, or persist predictions. Do not send private comic pages to external tools when testing this isolated app.
- `npm ci` downloads dependencies from the configured npm registry. Model export requires the existing local checkpoint and installed Python packages; the exporter itself does not download weights. The generated ONNX file is selected locally in the browser.
- This POC does not prove that all browser, runtime, operating-system, or telemetry paths are offline or private. Do not claim local-only production processing from this isolated setup.
- The generic COCO checkpoint is not panel-trained. Its source/data lineage and distribution rights are unverified; the export manifest preserves its hash and generic scope, not a legal determination.
- The browser measurements above cover one host, a synthetic input, and one run series. They are not representative production benchmarks; WebGPU metrics are unavailable on this host ([`../../INFERENCE_BENCHMARK.md`](../../docs/phases/phase-1/INFERENCE_BENCHMARK.md)).
- No panel-trained checkpoint or authorized real-page evaluation corpus is available. The generic COCO checkpoint is not panel-trained; its provenance and distribution rights remain unverified. Production integration, quality acceptance, and rights approval remain explicitly unapproved.
- Production Auto Detect still uses the existing Go/Python path. Browser detections are not converted to persisted frames, and this POC does not replace current provider or structural fallback behavior.

For additional recorded evidence and unresolved decisions, see [`../../ONNX_EXPORT_REPORT.md`](../../docs/phases/phase-1/ONNX_EXPORT_REPORT.md), [`../../INFERENCE_BENCHMARK.md`](../../docs/phases/phase-1/INFERENCE_BENCHMARK.md), [`../../BROWSER_COMPATIBILITY_REPORT.md`](../../docs/phases/phase-1/BROWSER_COMPATIBILITY_REPORT.md), [`../../BROWSER_INFERENCE_POC_REPORT.md`](../../docs/phases/phase-1/BROWSER_INFERENCE_POC_REPORT.md), [`../../MODEL_IO_CONTRACT.md`](../../docs/phases/phase-1/MODEL_IO_CONTRACT.md), and [`../../PYTHON_BROWSER_COMPARISON.md`](../../docs/phases/phase-1/PYTHON_BROWSER_COMPARISON.md).
