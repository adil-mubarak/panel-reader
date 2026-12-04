# Browser inference POC handoff

## Implemented

- Standalone Vite/TypeScript app isolated under `poc/browser-inference`; production frontend, Auto Detect, API, and storage were not changed.
- Local image and ONNX selection, image pixel/dimension caps, and a 256 MiB model-file cap before reading model bytes.
- SHA-256 is pinned to `cc5e788a1940807371c4889d54322d4783c1e11630b0572b5ce4c8bf0432e82d`, with the exact 11,719,608-byte file size. Digest, IO names/types/shapes, and class map are tied to this contract. SHA-256 verifies byte integrity; it does not prove provenance.
- WebGPU capability detection and a real WebGPU session attempt, with a WASM retry on missing adapter or session failure. The used provider and fallback reason are shown.
- Inference uses the pinned `images [1,3,640,640]`, `output0 [1,116,8400]`, and `output1 [1,32,160,160]` FP32 graph contract. It performs square centered letterbox preprocessing, raw YOLO11 candidate confidence selection, class-aware NMS, prototype-mask composition/cropping, thresholding, and output-shape validation.
- Results include normalized top-left `[0,1]` `{ bounding_box, polygon }` geometry relative to the original image, plus pixel COCO fields. Geometry must be finite and in range with positive box dimensions. Polygon simplification is deterministic and capped at 100 vertices.
- UI labels the output generic COCO objects and never calls them panel detections.

## Known validation limit

The synthetic Western fixture produced zero detections. Its structured JSON was recorded by the browser UI, but the empty result did not exercise mask decoding, so empirical mask parity against Ultralytics remains unvalidated. A nonempty prediction also requires comparison with Ultralytics before claiming parity. The browser contour conversion is an outer-boundary polygon implementation, not a verified byte-for-byte match for OpenCV `masks2segments` contour extraction.

## Dependencies and commands

Pinned versions: `onnxruntime-web@1.31.1`, `typescript@7.0.2`, and `vite@8.4.1`.

```sh
cd poc/browser-inference
npm ci
npm run dev
```

Build command: `npm run build`.

## Verification

- `npm run build` — passed after the normalized geometry and prototype-space crop updates.
- Chromium `155.0.8059.84` headless browser inference using `artifacts/yolo11n-seg.onnx` — completed for all four synthetic fixtures: Western LTR, Manga RTL, Webtoon vertical, and concave polygon edge.
- In a 30-run Western-fixture series, local model verification and session setup took 1,576.9 ms. This supersedes the earlier one-run selection-to-ready measurement recorded in the initial handoff.
- Actual provider: WASM. Fallback: `WebGPU is present but no adapter is available; loaded the WASM session.`
- Raw outputs: `output0` FP32 `[1,116,8400]` (974,400 elements); `output1` FP32 `[1,32,160,160]` (819,200 elements).
- Structured result on each of the four fixtures: `generic_coco_segmentation`, 0 detections. Normalized geometry summary: empty array, so no per-detection bounds or polygons were produced. `mask_parity_status` was `unvalidated: no detections exercised mask decoding`.
- A 30-run Western-fixture benchmark measured end-to-end inference p50 810.3 ms / p95 967.8 ms. Runtime WASM transfer was 29,521,271 bytes and peak Chromium process-tree RSS delta was 455,315,456 bytes (~434 MiB); see `../../docs/phases/phase-1/INFERENCE_BENCHMARK.md` for method and limits.
- The earlier one-run console report recorded a resource 404 without capturing its URL. Follow-up identified it as the missing `/favicon.ico`; it did not prevent model loading or inference. No page errors were observed. Do not use this single-page observation to claim broader offline behavior.
- Model SHA-256: `cc5e788a1940807371c4889d54322d4783c1e11630b0572b5ce4c8bf0432e82d` — matched.
- Fixture SHA-256: `f68cf428d64bb90df4309ff05520c689b52e0b94cae844ece263322af276bd93`.
- `git diff --check` — passed for the POC changes.
