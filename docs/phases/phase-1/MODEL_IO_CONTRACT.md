# Model I/O Contract

> **Historical Phase 1 record.** This document describes the Phase 1 YOLO11n-seg COCO proof-of-concept export: `[1,3,640,640]` letterbox input and 80 COCO classes. It is kept as written. It does not describe the current browser panel model, `forkger/manga-panel-rfdetr`, which uses `[1,3,576,576]` stretch-resize input and ImageNet mean/std normalization. For that model, see [MODEL_MANIFEST_SPEC.md](../phase-2/MODEL_MANIFEST_SPEC.md) and the manifest [`frontend/public/models/manga-panel-rfdetr.v1.json`](../../../frontend/public/models/manga-panel-rfdetr.v1.json).

## Intended input

| Field | Value | Evidence |
|---|---|---|
| Task | Instance segmentation | Local checkpoint metadata; verify exporter task |
| Batch | 1, static | Export setting |
| Shape | `[1,3,640,640]` | Exporter validates graph |
| Type | FP32 | Exporter validates graph |
| Layout | NCHW | Expected by Ultralytics image model; confirm graph |
| Channels/range | RGB, `[0,1]` | Ultralytics predictor path; parity required |
| Resize | Aspect-preserving centered letterbox, pad 114 | Reference behavior; record exact rounding |

## Outputs

Verified outputs are `output0: FLOAT[1,116,8400]` and `output1: FLOAT[1,32,160,160]`. For this YOLO11n-seg export, output0 has four box values, 80 COCO class scores, and 32 mask coefficients per candidate; output1 is a 32-channel mask prototype tensor. Candidate thresholding, class-aware NMS, mask reconstruction/cropping, polygon extraction, and coordinate restoration must match the reference behavior. Reject any graph name/shape/type mismatch.

## Structured POC result

After validated decoding, the isolated prototype returns generic detections with normalized `bounding_box: {x,y,width,height}` and `polygon: [{x,y}]` relative to the original page, plus raw COCO pixel `bbox`/`segmentation`, `category_id`, `category_name`, confidence (`score`), area, and crowd flag. Normalized fields are bounded to `[0,1]`; polygons are reduced to 3–100 vertices. These are generic COCO object instances, not panel detections. Conversion to the existing frame shape would require a separately approved integration design; this POC only previews results.

## Contract status

Input/output graph metadata is verified by the generated ONNX manifest and ONNX checker. Browser WASM inference validated the pinned names/shapes and emitted structured empty-result objects on the synthetic fixtures. Since there were no detections, the mask decoder and nonempty Python/browser geometry parity remain empirically unvalidated. No production candidate-ingest contract is introduced.
