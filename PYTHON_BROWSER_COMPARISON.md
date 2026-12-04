# Python and Browser Comparison

## Test inputs

`poc/browser-inference/tests/fixtures/` contains fixed synthetic geometry images and a golden manifest: six-panel Western LTR (1000x1500), four-panel Manga RTL (1000x1500), three-panel vertical webtoon (720x4000), and a concave page-edge polygon. The generator is deterministic and uses no third-party artwork. These inputs test geometry and ordering contracts; they are not representative manga/comic quality examples.

## Comparison procedure

`poc/browser-inference/scripts/python_reference.py` runs the local checkpoint and exported ONNX through the same pinned Ultralytics CPU settings (`imgsz=640`, `rect=false`, `conf=0.25`, `iou=0.7`, `max_det=300`, FP32). It records normalized source-image boxes, class/confidence, polygons, hashes, environment, and timing. The browser POC uses the same image and export manifest; compare per-class detection counts, matched box IoU, confidence deltas, polygon IoU, and normalized geometry. Geometry-only round-trip limits are one source pixel and `1/255` tensor-value error.

## Result and limits

The `.pt` and exported ONNX both ran with the same CPU settings on all four synthetic inputs: Western LTR 1000x1500, Manga RTL 1000x1500, vertical webtoon 720x4000, and concave polygon edge 1000x1000. Both produced zero detections on every input. Chromium 155 ONNX Runtime Web WASM also ran each of the same inputs and returned zero detections. Detection-count difference is 0 for each Python comparison; browser count also matches. Box, confidence, and polygon deltas are not applicable because there were no matched outputs. Therefore the browser path is verified to execute the pinned graph, but the mask decoder and nonempty geometry parity remain unvalidated. The Western input SHA-256 is `f68cf428d64bb90df4309ff05520c689b52e0b94cae844ece263322af276bd93`.

The available model is a pretrained generic COCO checkpoint, not trained to identify panel boundaries. Empty outputs on synthetic pages or matching generic-object outputs only establish runtime/parity plumbing; they cannot establish panel accuracy. Rights-cleared representative manga, Western comic, and webtoon evaluation pages and an approved panel-trained checkpoint are still required for a meaningful accuracy decision.
