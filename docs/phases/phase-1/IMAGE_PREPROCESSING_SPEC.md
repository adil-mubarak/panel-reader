# Image Preprocessing Specification

> **Historical Phase 1 record.** This document describes the Phase 1 YOLO11n-seg COCO proof-of-concept export: `[1,3,640,640]` letterbox input and 80 COCO classes. It is kept as written. It does not describe the current browser panel model, `forkger/manga-panel-rfdetr`, which uses `[1,3,576,576]` stretch-resize input and ImageNet mean/std normalization. For that model, see [MODEL_MANIFEST_SPEC.md](../phase-2/MODEL_MANIFEST_SPEC.md) and the manifest [`frontend/public/models/manga-panel-rfdetr.v1.json`](../../../frontend/public/models/manga-panel-rfdetr.v1.json).

## Current model: RF-DETR stretch contract

The RF-DETR browser model's preprocessing is defined in [MODEL_MANIFEST_SPEC.md](../phase-2/MODEL_MANIFEST_SPEC.md#preprocessing-resample-contract), not in this document. That definition covers the stretch to 576x576, Pillow 13.0.0 BILINEAR resampling and its browser port, and ImageNet normalization. The sections below are unchanged Phase 1 history.

## Contract

The verified exporter input is one static FP32 tensor with shape `[1,3,640,640]`, RGB channel order, values in `[0,1]`. The browser implements the reference letterbox contract; a numerical tensor-by-tensor Python/browser comparison has not yet been recorded.

The current reference path uses Ultralytics prediction preprocessing: image decoded for the model, aspect ratio preserved, resized and centered on a square canvas, pad value 114, then converted to contiguous RGB CHW FP32 and divided by 255. The browser implementation records decoded source width/height and resize/padding geometry; image orientation/alpha behavior and exact tensor pixel parity remain to be tested on authorized image cases. It must not apply the inverse transform twice if outputs are already in original-image coordinates.

## Geometry output

The existing frame contract uses normalized coordinates relative to the original page, top-left origin. A box is `{x,y,width,height}` in `[0,1]`; each polygon vertex is `{x,y}` in `[0,1]`. Conversion from model canvas to source pixels must remove padding, divide by resize scale, clamp to source bounds, then normalize x by original width and y by original height. Reject non-finite values, non-positive boxes, malformed polygons, and coordinates outside the permitted bounds rather than silently repairing them.

For a pure transform comparison, require matching oriented source dimensions, tensor preprocessing error no greater than `1/255`, restored box corners within one source pixel, and polygon round-trip within one source pixel (or polygon IoU at least 0.99 when rasterization is used). Model-output parity is separate from transform tolerance.

## Unresolved details

The exported graph output axes, class-score encoding, prototype/coefficients layout, and static dimensions are now documented in [MODEL_IO_CONTRACT.md](./MODEL_IO_CONTRACT.md). The browser uses a pinned decoder and fails closed on tensor name/shape mismatch. However, the four synthetic inputs produced no detections, so mask activation/cropping, contour extraction, and nonempty geometry parity are not empirically verified. Include portrait/landscape, odd padding, non-stride dimensions, edge-touching geometry, transparency, EXIF rotation, missing masks, degenerate polygons, and 65–127 vertex polygons in future regression coverage.
