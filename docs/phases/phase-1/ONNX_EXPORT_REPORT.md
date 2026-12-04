# ONNX Export Report

## Scope and model identity

The only local checkpoint available for this POC is `yolo11n-seg.pt` (6,182,636 bytes; SHA-256 `55ed65c56c91713d23e8402371c6c49a6fd84f257f7dce452e8d70e41dcbe152`). Safe metadata inspection identifies an Ultralytics YOLO11 nano segmentation checkpoint, 80 COCO classes, Ultralytics 8.2.100, `pretrained=true`, and epoch `-1`. This is a generic COCO model, not a comic-panel detector. Its provenance and distribution rights are unverified; do not redistribute it or use its outputs as panel labels.

## Reproducible export

The isolated exporter is `poc/browser-inference/scripts/export_model.py`. It requires Python 3.12 and pins the top-level export stack in `poc/browser-inference/scripts/requirements-export.txt`. Defaults: static `1x3x640x640` FP32, CPU, ONNX opset 17, `dynamic=false`, `simplify=false`, segmentation task. It refuses unidentified/non-segmentation checkpoints and writes an ONNX SHA-256, byte size, graph input/output names/shapes/types, class map, settings, and package versions beside the artifact as JSON.

Run from the repository root:

```sh
python3.12 -m venv /tmp/panel-reader-phase1-venv
/tmp/panel-reader-phase1-venv/bin/python -m pip install -r poc/browser-inference/scripts/requirements-export.txt
/tmp/panel-reader-phase1-venv/bin/python poc/browser-inference/scripts/export_model.py
```

## Export result

Export succeeded on Python 3.12.16, CPU Intel Core i7-8650U, with torch 2.7.1+cpu, torchvision 0.22.1+cpu, Ultralytics 8.3.176, ONNX 1.17.0, and ONNX Runtime 1.22.1. The graph has one input `images: FLOAT[1,3,640,640]`; outputs are `output0: FLOAT[1,116,8400]` and `output1: FLOAT[1,32,160,160]`. ONNX opset 17, no simplification, no dynamic axes. File size: 11,719,608 bytes (11.18 MiB); SHA-256: `cc5e788a1940807371c4889d54322d4783c1e11630b0572b5ce4c8bf0432e82d`.

For this YOLO11n-seg export, output0 contains four box values, 80 COCO class scores, and 32 mask coefficients per candidate; output1 contains the 32 mask prototypes. Browser postprocessing still requires parity verification. Python reference inference on the synthetic Western fixture completed and returned zero detections for both `.pt` and ONNX. This validates execution plumbing, not panel quality.

For the exact environment used in the reported run, install `poc/browser-inference/scripts/requirements-lock.txt` instead of the top-level requirements file. Its SHA-256 is `b7716e7fe7de04e3bbafde7deda30f3276150947aa3e56c605cf2303c769c39e`. The generated ONNX model and JSON sidecar are ignored under `poc/browser-inference/artifacts/`; model binaries must not be committed.

## Limitations and rights

Ultralytics documents YOLO11 segmentation ONNX export, but that does not establish ONNX Runtime Web or WebGPU compatibility. The exact graph and operators must be checked against the selected runtime version. Ultralytics states its AGPL-3.0 terms apply to its software and models by default, with Enterprise licensing as an alternative; this is the vendor's position, not legal advice. Checkpoint lineage, dataset rights, attribution, and distribution authority remain unverified. See [Ultralytics licensing](https://www.ultralytics.com/license), [ONNX integration](https://docs.ultralytics.com/integrations/onnx), and the [versioned ONNX Runtime Web operator list](https://github.com/microsoft/onnxruntime/blob/v1.31.1/js/web/docs/webgpu-operators.md).
