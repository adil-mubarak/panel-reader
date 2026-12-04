# Browser Inference POC Report

## Scope

The prototype is isolated in `poc/browser-inference/`, with its own Vite package, lockfile, and ONNX Runtime Web dependency. It is not imported by `frontend/`, does not call the Go API, and does not save predictions. Its purpose is feasibility testing only.

The POC selects an image and the pinned ONNX artifact locally, verifies its fixed expected SHA-256 before session creation, validates exact model input/output names and shapes, and returns structured generic COCO segmentation results with normalized top-left geometry and raw COCO pixel fields. Chromium 155 exposed WebGPU but returned no adapter; WASM session creation and inference succeeded on all four synthetic fixtures. Each produced zero detections, so mask decoding and panel accuracy remain unvalidated. Outputs must not be described as panel detections.

## Setup

```sh
cd poc/browser-inference
npm ci
npm run dev
```

Open the printed loopback URL in a supported browser. Select the local ONNX artifact matching the POC's pinned SHA-256 and byte size; the expected digest is shown read-only in the app. Generated models are not committed.

## Current capability boundary

Host checks found Chromium 155.0.8059.84 on Linux x86_64, Node 26.12.0, Intel i7-8650U with 8 logical CPUs, no `/dev/dri`, and no valid Vulkan GPU. On the loopback POC origin, Chromium exposed `navigator.gpu` but returned no adapter; inference used WASM. Model quality cannot be evaluated with this COCO checkpoint, and the synthetic pages only validate geometry contracts.

The prototype has no production-reader integration or browser-to-Go candidate API. Do not begin integration until the System Architect and Lead approve the model rights, graph contract, browser results, and quality/performance gates.
