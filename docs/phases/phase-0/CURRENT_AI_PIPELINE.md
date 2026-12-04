# Current AI Pipeline

**Snapshot:** 2026-12-04

## Runtime flow

Go resolves a stored page path and sends an internal JSON request to the FastAPI service when `PANEL_READER_AI_URL` is configured. The AI service validates the path against `PANEL_ALLOWED_IMAGE_ROOTS`, dispatches to the configured provider, and returns candidate geometry. Go validates the full response, performs postprocessing/fusion with structural detections, persists accepted frames, and uses its structural detector if external inference fails.

There is no browser inference or ONNX Runtime Web path in this snapshot.

## Providers and current behavior

| Provider path | Behavior |
|---|---|
| `local` | Lazily loads Ultralytics segmentation from `PANEL_MODEL_PATH` (default `/models/comic-panel-seg.pt`), then converts masks or boxes to normalized geometry. |
| `roboflow` / workflow | Calls hosted Roboflow detector or segmentation workflow; provider selection uses comic content type. Hosted inference sends page content to the configured provider. |
| `roboflow_hybrid` | Runs detector and segmentation workflow serially, matches masks to boxes, and can retain a successful side when the other fails. Compose currently defaults to this provider. |
| `gemini` | Sends the page image as Base64 in a structured, stateless request and converts normalized 0–1000 box coordinates. It returns rectangles, not polygons. |
| Go structural detector | Built-in non-AI fallback based on image gutters; the backend can also run structural completeness/recovery after external success. |

The provider details are in `ai-service/app/main.py`, `backend/internal/app/external_detector.go`, `backend/internal/app/detector.go`, `compose.yaml`, and `compose.local.yaml`. Runtime provider defaults differ by entry point: Compose defaults to `roboflow_hybrid`; the Python service defaults to `local` when run without a provider setting.

The image-processing audit identified an untested polygon simplification edge case in the Python response conversion: inputs of 65–127 vertices may be truncated to the first 64 points instead of sampled across the contour. It also found no explicit EXIF orientation normalization in either the Go or Python path. These findings need focused regression cases; no behavior was changed during Phase 0.

## Model and training state

- The configured `models/comic-panel-seg.pt` checkpoint is not present in the runtime model directory.
- A separate local `yolo11n-seg.pt` checkpoint was inspected by metadata only. Metadata identifies Ultralytics 8.2.100, epoch `-1`, `pretrained=true`, and COCO classes. It is a pretrained base checkpoint, not evidence of a Panel Reader comic-trained detector. Its upstream origin/checksum history is not recorded.
- Training uses Ultralytics (local requirements pin 8.3.176), default base `yolo11n-seg.pt`, an external dataset YAML, and writes a best checkpoint. No training dataset or project-trained runtime checkpoint is bundled.
- The approved-export preparation script splits individual page/image pairs; it can place pages from the same comic in different splits. Dataset preparation has no complete source/model lineage manifest.
- The AI README records Ultralytics AGPL licensing and dataset-attribution caveats. Rights for each checkpoint, underlying image, training data, and intended distribution need separate review.

## ONNX export feasibility

Ultralytics documents ONNX export for YOLO segmentation, so export is plausible in principle. It is unverified for this project: there is no export workflow, no ONNX artifact, no browser preprocessing/postprocessing implementation, and ONNX/ONNX Runtime are not installed in the audited environment. The configured local Panel Reader checkpoint is absent, and no graph parity or browser operator coverage test has been run. No model was downloaded or exported for this audit.

## Browser migration implications

The existing frontend can load page images from the Go image endpoint and has an Auto Detect adapter. Browser output still needs to be converted from model coordinates to page-normalized boxes/polygons and submitted to Go for validation and persistence. A model must specify input shape, color/channel order, normalization, resize/letterbox behavior, output tensors, NMS, mask decoding, and polygon conversion.

ONNX Runtime Web requires target-browser verification. WASM has broader operator coverage; WebGPU has a narrower operator set and requires supported browsers/devices and a secure context. WASM multithreading depends on cross-origin isolation. These requirements and exact support are version-sensitive; recheck official ONNX Runtime Web docs when a runtime version is selected:

- [ONNX Runtime Web support](https://onnxruntime.ai/docs/get-started/with-javascript/web.html)
- [ONNX Runtime Web execution providers](https://onnxruntime.ai/docs/tutorials/web/)
- [ONNX Runtime Web session options](https://onnxruntime.ai/docs/tutorials/web/env-flags-and-session-options.html)
- [Ultralytics ONNX integration](https://docs.ultralytics.com/integrations/onnx)
- [Ultralytics licensing](https://www.ultralytics.com/license)

The exact model, browser/device support, asset distribution, rights, latency/memory budgets, and the Go candidate-ingest contract remain Phase 1 gates.
