# Phase 3 ONNX Export and Browser Parity Validation (C1, with C2 export checks)

**Status:** C1's export, Python pipeline and browser/Python parity are validated on the DCM772 v2 **valid** split and fixtures. Test images were not used for any check in this document. Chromium on one Linux host and the WASM provider are the only browser configuration covered.

[Documentation index](../../README.md) · [Model comparison](./MODEL_COMPARISON.md) · [Release manifest](./MODEL_RELEASE_MANIFEST.md) · [Registry design](./MODEL_REGISTRY_DESIGN.md) (§3.5 defines the parity gate) · [Completion report](./PHASE_3_COMPLETION_REPORT.md)

## 1. Export facts

Both models were exported on Kaggle (no local re-export) from the best checkpoint tracked on valid. Each ONNX file's sha256 was checked against its `provenance.json`, and the dataset archive (`4e669ace…f8698`) and a `passed` leak check were confirmed before scoring (pre-registration §2.1).

| | C1 (YOLO11s-seg) | C2 (RF-DETR Medium) |
|---|---|---|
| ONNX file | `best.onnx`, 40,774,824 B, sha256 `d9cbfd05…94e9` | `rfdetr-medium.onnx`, 126,772,589 B, sha256 `f1c5eacc…717d` |
| Checkpoint | `best.pt`, sha256 `0b9a8c6b…6461` (best on valid at epoch 110) | `checkpoint_best_total.pth`, sha256 `83c61ef0…a88c` (epoch 31) |
| Opset | 17 | 17 |
| Input | `images` `[1, 3, 1024, 1024]` float32, RGB, pixel / 255 | `input` `[1, 3, 576, 576]` float32, ImageNet mean/std |
| Outputs | `output0` `[1, 37, 21504]` (cx, cy, w, h, one panel score, 32 mask coefficients; already sigmoid), `output1` `[1, 32, 256, 256]` (mask prototypes, unused in the box-only product) | `dets` `[1, 300, 4]`, `labels` `[1, 300, 2]` |
| Panel class channel | single class, index 0 (`nc = 1`) | **channel 0**, not 1 (measured on valid: channel 1 scored 0 F1 at every threshold) |
| Training versions | ultralytics 8.3.230, torch 2.11.0+cu130, onnx 1.20.1, onnxruntime 1.22.1 | rfdetr 1.13.0, torch 2.11.0+cu130, onnx 1.20.1 |
| Loads in ONNX Runtime 1.22.1 CPU | yes | yes |
| Creates a session in ONNX Runtime Web 1.31.1 (WASM) | yes, and runs without errors | yes, and runs without errors (operational measurement only; no C2 browser decode path exists) |

The pins moved to `onnx==1.20.1` and `ultralytics==8.3.230` because `onnx==1.17.0` has no Python 3.13 wheel on the Kaggle image (decision 25). C1's `train.log` has no export line, so "`best.onnx` came from `best.pt`" rests on the training script, a null `exportError`, and the provenance hash, not on a log line.

## 2. Python pipeline sanity (pre-registration §2.2, valid split)

Each pipeline's unfiltered valid mAP50 was compared with the trainer's own valid mAP50. The limit is a gap of 0.02.

| | C1 | C2 |
|---|---|---|
| This pipeline (ONNX Runtime CPU) | 0.9744 | 0.9790 |
| Trainer | 0.985 | 0.9788 |
| Gap | 0.0107 (pass) | −0.0002 (pass) |

C1's residual is explained by known differences: Ultralytics validates with rectangular stride-padded letterbox batches in fp16 on GPU, while the ONNX path uses a static square 1024 letterbox in fp32 on CPU, and the two AP integrations differ (envelope against COCO 101-point sampling).

## 3. Browser and Python parity for C1 (design §3.5)

**Method.** The real `PanelInferenceWorker` (`inference.worker.ts`) ran in headless system Chromium with ONNX Runtime Web 1.31.1 and the WASM provider. Its path is manifest check, hash-verified model load, page decode, banded OpenCV-compatible letterbox, session run, and the box decoder. The reference is `ai-service/scripts/yolo_seg_browser_reference.py`, a product-decode wrapper around the locked, unchanged `predict_yolo_seg_onnx.py` functions (onnxruntime 1.22.1, opencv-python 5.1.0.95, 1 thread). **Pages:** all 122 DCM772 v2 valid pages, plus 9 edge fixtures the Python rules accept (baseline RGB, gray, ICC Rec.2020, palette with tRNS, 16-bit gray and RGB, partial-alpha RGBA, a 300×450 upscale case, and a synthetic landscape page): 131 comparable pages. The harness asserted that no test-split page was read.

| Metric | Gate | Measured over 131 pages | Result |
|---|---|---|---|
| Runtime failures or non-finite outputs | 0 | 0 | Pass |
| Decoded page samples, browser against reference | identical on every opaque page | 131 of 131 identical | Pass |
| Letterboxed uint8 input (mean / p99 / max difference) | mean ≤ 1, p99 ≤ 8 (target 0 / 0 / 0) | 0 / 0 / 0 | Pass |
| Pages with equal candidate count | ≥ 95% | 100% (670 against 670 detections) | Pass |
| Unmatched candidates | none | 0 | Pass |
| Matched-pair IoU, minimum | ≥ 0.95 | 0.99999911 | Pass |
| Per-page mean IoU, minimum | ≥ 0.98 | 0.99999959 | Pass |
| Normalised coordinate delta | p95 ≤ 0.005, max ≤ 0.01 | p95 8.4e-8, max 1.68e-7 | Pass |
| Confidence delta | p95 ≤ 0.05 | p95 1.19e-7, max 4.17e-7 | Pass |
| Reading order (port of Go `sortDetectedPanels`, left to right) | identical on all equal-count pages | 122 of 122 pages with a panel identical | Pass |
| Lock reconciliation (count only) | 639 TP + 15 FP = 654 detections on valid at 0.6 | 654 in the browser and 654 in Python | Consistent (not re-scored against labels) |

The browser output equals the Python reference to float32 noise. This is agreement between two runtimes, not a measure of detection accuracy (accuracy is in the [comparison](./MODEL_COMPARISON.md)).

**Building blocks, checked separately by fixtures and tests** (`frontend/tests/letterbox.test.ts`, `yolo-decoder.test.ts`, with fixtures generated by the locked Python):
- the TypeScript OpenCV `INTER_LINEAR` resize matched `cv2.resize` byte for byte on 465 of 465 scratch cases, and the letterbox matched the locked `letterbox()` on 9 of 9 full-size cases;
- the decoder matched the locked `decode_output0` and `scale_boxes` bit for bit on 60 of 60 random tensors (621 boxes), including scores tied or exactly at float32(0.6);
- the product rules that differ from a naive port are pinned by tests: the threshold compares in float32 (`score > Math.fround(0.6)`), `scale_boxes` computes its own pad (it differs from the letterbox pad by 1 px for many ordinary page shapes), and OpenCV 5.1 uses a SIMD vertical rounding for every byte.

**Sub-pixel candidates.** The decoder drops only empty boxes, as the locked Python does. The shared pre-submit filter in `App.tsx` (`dropSubPixelCandidates`) then drops candidates under one stored-page pixel per side, which the Go route would otherwise reject as a whole submission. A test pins this contract. On the parity artifacts (674 boxes) none were sub-pixel; the smallest side was 18 px.

## 4. Editor journey and rollback rehearsal

On a throwaway stack with a six-page Comic CBZ (valid pages, left to right):
- With only the Manga opt-in set, the Comic book showed the server provider, and no Manga model was downloaded.
- With the Comic opt-in set, page 1 saved 5 candidates in 7.1 s including the model download and verification. All five frames store `modelVersion` `browser/panel-reader/comic-panel-yolo11s-seg@a06a192+sha256:d9cbfd05…94e9`, in left-to-right order, and equal the Python reference (5 of 5 pairs, IoU 1.000000). Frames were byte-identical after a reload. No console errors.
- **Rollback rehearsal** (a scratch copy only, with `defaults.comic = "server"` in `manifest.ts` and `registry.json`): the editor lost the on-device provider option even with a stale Comic opt-in in `localStorage`, the C1 frames already stored still rendered, and the stored frames JSON was byte-identical. The registry test that asserts the shipped default (`comic → C1`) fails after such a change and has to be updated with it. The Go side was not rehearsed: the route would still accept C1 submissions after a frontend rollback.

## 5. Limits and open items

- **Browsers and providers.** Chromium 155 on Linux, WASM only. WebGPU is disabled in the build. Firefox, Safari, Windows and macOS are untested.
- **OpenCV bit-exactness is tied to this wheel and CPU class.** The resize rule was derived empirically on an x86-64 machine (AVX2, no AVX-512) because the wheel ships no source. A different OpenCV build or CPU dispatch could change the tail behaviour in principle, so the parity gate should be rerun on the same wheel after any dependency change.
- **Not run:** the 29 local 1988×3057 left-to-right pages used in Phase 2 (so very large pages and downscale-heavy resizing are covered only by the 974×1368 valid pages and one landscape fixture). The new landscape fixture produced 0 detections in both runtimes, so it exercises letterbox padding but not detection.
- **Reject-class inputs** (CMYK, EXIF orientation 3 and 6, aspect above 2.0) are rejected by the Python reference and, for the product, by the Go route and the App aspect check. The worker run here accepted some of them, as designed, and the Go and App rejects were not retested in Phase 3 (they were covered in Phase 2).
- **Common-mode risk.** The browser was compared with Python run through the same wrapper, so a bug shared by both (for example in a locked rule) would not show.
- **Manifest flag.** `frontend/public/models/comic-panel-yolo11s-seg.v2.json` still carries `"browser_parity_verified": false` and a note that parity is not measured. This document records that the gate passed, but the manifest file is application configuration, outside this documentation task, and was not edited here. A Python test (`ai-service/tests/test_model_registry.py`) currently asserts the flag is `false`, so flipping it needs that test changed in the same step. That is for the code owners to decide.
- **Mask path.** Not shipped (box-only), so mask and polygon parity is not applicable (decision 31, Q1).
- **C2** has no browser decode path and no browser parity measurement; it was not selected.
