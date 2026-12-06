"""Generate synthetic C1 ``output0`` decoder fixtures for the browser YOLO-seg box decoder.

Consumers: frontend/tests/yolo-decoder.test.ts (image-processing role), for
frontend/src/reader/inference/yolo-decoder.ts (MODEL_REGISTRY_DESIGN §3.3, box-only per D4).

Run from the repository root with the Phase 1 venv (numpy 2.5.5 was used for the C1 lock):
    /tmp/panel-reader-phase1-venv/bin/python frontend/tests/fixtures/yolo-decoder/generate.py

No model is run. Every case is a synthetic ``output0`` of shape [1, 37, 21504] (channel-major:
``data[c * 21504 + i]``), stored sparsely: all values are 0 except the listed anchors, which set
channels 0..4 (cx, cy, w, h in letterboxed 1024 pixels, then the panel score); the 32 mask
coefficient channels stay 0. Every stored number is exactly representable in float32, so writing it
into a Float32Array reproduces the tensor bit for bit.

Expected detections come from the **locked** ``decode_output0`` and ``scale_boxes`` of
ai-service/scripts/predict_yolo_seg_onnx.py, via ai-service/scripts/yolo_seg_browser_reference.py
(``decode_boxes``): normalized x, y, width, height, confidence and box [x1, y1, x2, y2] in decode
order, unrounded float64. Compare with an absolute tolerance of 1e-12, or exactly.

Threshold semantics: under NumPy 2 (NEP 50) the float32 scores are compared with the threshold
**in float32**, so a score equal to float32(0.6) is dropped. A port must use
``score > Math.fround(threshold)`` (case ``threshold-strict-float32``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "ai-service" / "scripts"))

import predict_yolo_seg_onnx as locked  # noqa: E402  (locked, read-only)
import yolo_seg_browser_reference as wrapper  # noqa: E402

OUT = Path(__file__).with_name("fixtures.json")
SIZE = wrapper.PINNED["size"]
ANCHORS = wrapper.PINNED["anchors"]
CHANNELS = 4 + 1 + wrapper.PINNED["num_masks"]
F32 = np.float32


def f32(value: float) -> float:
    return float(np.float32(value))


def anchor(index: int, x1: float, y1: float, x2: float, y2: float, score: float) -> dict:
    """An anchor whose float32 cx, cy, w, h decode exactly to the given letterbox xyxy (checked)."""
    cx, cy, w, h = F32((x1 + x2) / 2), F32((y1 + y2) / 2), F32(x2 - x1), F32(y2 - y1)
    decoded = (float(cx) - float(w) / 2, float(cy) - float(h) / 2, float(cx) + float(w) / 2, float(cy) + float(h) / 2)
    if decoded != (x1, y1, x2, y2):
        raise AssertionError(f"anchor {index}: {decoded} != {(x1, y1, x2, y2)}; pick float32-exact coordinates")
    return {"index": index, "cx": float(cx), "cy": float(cy), "w": float(w), "h": float(h), "score": float(F32(score))}


def tensor(anchors: list[dict]) -> np.ndarray:
    data = np.zeros((1, CHANNELS, ANCHORS), dtype=np.float32)
    seen = set()
    for a in anchors:
        if a["index"] in seen:
            raise AssertionError(f"duplicate anchor index {a['index']}")
        seen.add(a["index"])
        data[0, 0:5, a["index"]] = [a["cx"], a["cy"], a["w"], a["h"], a["score"]]
    return data


def iou(a: tuple, b: tuple) -> float:
    return float(locked.box_iou_one_to_many(np.asarray(a, dtype=np.float64), np.asarray([b], dtype=np.float64))[0])


def cases() -> list[dict]:
    above_06 = float(np.nextafter(F32(0.6), F32(1)))
    out = []

    out.append({"name": "threshold-strict-float32", "page": [1024, 1024],
                "note": "float32(0.6) is dropped (compare in float32); the next float32 above is kept; 0.59 dropped",
                "anchors": [anchor(10, 100, 100, 200, 200, 0.6), anchor(11, 300, 100, 400, 200, above_06),
                            anchor(12, 500, 100, 600, 200, 0.59), anchor(13, 700, 100, 800, 200, 0.95)]})

    out.append({"name": "stable-ties", "page": [1024, 1024],
                "note": "equal scores keep ascending anchor index; identical boxes with equal scores keep the lower index",
                "anchors": [anchor(500, 100, 100, 150, 150, 0.8), anchor(20, 300, 100, 350, 150, 0.8),
                            anchor(9000, 500, 100, 550, 150, 0.8), anchor(7, 700, 700, 800, 800, 0.7),
                            anchor(3, 700, 700, 800, 800, 0.7)]})

    a, b, c = (100, 500, 110, 510), (100, 500, 107, 510), (100, 500, 107.5, 510)
    if iou(a, b) != 0.7 or not iou(a, c) > 0.7:
        raise AssertionError("NMS boundary boxes are not at the intended IoU")
    d, e, f = (300, 300, 400, 310), (310, 300, 410, 310), (320, 300, 420, 310)
    if not (iou(d, e) > 0.7 and iou(e, f) > 0.7 and iou(d, f) <= 0.7):
        raise AssertionError("NMS chain boxes are not at the intended IoU")
    out.append({"name": "nms-boundary-and-chain", "page": [1024, 1024],
                "note": "IoU exactly 0.7 is kept, 0.75 suppressed; a suppressed box does not suppress others",
                "anchors": [anchor(1, *a, 0.9), anchor(2, *b, 0.8), anchor(3, *c, 0.85),
                            anchor(4, *d, 0.9), anchor(5, *e, 0.85), anchor(6, *f, 0.8)]})

    grid, scores = [], np.linspace(0.65, 0.99, 305, dtype=np.float32)
    for k in range(305):
        row, col = divmod(k, 20)
        x, y = col * 50 + 5, row * 50 + 5
        grid.append(anchor(1000 + 37 * k, x, y, x + 40, y + 40, float(scores[(k * 7) % 305])))
    out.append({"name": "max-det-cap", "page": [1024, 1024],
                "note": "305 non-overlapping candidates above the threshold; the 300 highest scores are kept",
                "anchors": grid})

    # Portrait 1988x3057: resized 666x1024, letterbox left 179, scale_boxes padX = 179.
    out.append({"name": "scale-clip-portrait-1988x3057", "page": [1988, 3057],
                "note": "inside; crosses the left pad (clipped to 0); entirely in the pad (empty, dropped); "
                        "past the bottom (clipped); zero width (dropped)",
                "anchors": [anchor(100, 300, 200, 600, 700, 0.9), anchor(101, 150, 50, 400, 300, 0.85),
                            anchor(102, 20, 400, 170, 600, 0.8), anchor(103, 600, 800, 800, 1030, 0.75),
                            anchor(104, 500, 500, 500, 600, 0.7)]})

    out.append({"name": "scale-clip-landscape-1500x1000", "page": [1500, 1000],
                "note": "pad top/bottom 170: a box in the top pad is dropped, one straddling it is clipped",
                "anchors": [anchor(200, 100, 20, 300, 160, 0.9), anchor(201, 100, 150, 300, 400, 0.8),
                            anchor(202, 400, 300, 1000, 850, 0.7)]})

    out.append({"name": "scale-pad-differs-618x1026", "page": [618, 1026],
                "note": "scale_boxes padX (from unrounded shapes) differs from the letterbox left by one pixel",
                "anchors": [anchor(300, 210, 100, 500, 400, 0.9), anchor(301, 400, 500, 700, 900, 0.8)]})

    out.append({"name": "round-tie-1025x2048", "page": [1025, 2048],
                "note": "w * r = 512.5: Python round gives 512, Math.round 513",
                "anchors": [anchor(400, 256, 0, 512, 512, 0.9), anchor(401, 300, 600, 700, 1024, 0.8)]})

    out.append({"name": "upscale-300x450", "page": [300, 450],
                "note": "r > 1 (ratio 1024/450)",
                "anchors": [anchor(500, 180, 10, 500, 500, 0.9), anchor(501, 600, 600, 900, 1000, 0.8)]})

    out.append({"name": "empty", "page": [1024, 1024], "note": "no anchor above the threshold",
                "anchors": [anchor(1, 10, 10, 20, 20, 0.5)]})

    for case in out:
        detections, stats = wrapper.decode_boxes(tensor(case["anchors"]), case["page"][0], case["page"][1])
        case["expected"] = detections
        case["stats"] = stats
    return out


ERROR_CASES = [
    {"name": "wrong-channel-count", "shape": [1, 36, ANCHORS], "expect": "throw"},
    {"name": "wrong-anchor-count", "shape": [1, CHANNELS, ANCHORS - 1], "expect": "throw"},
    {"name": "wrong-batch", "shape": [2, CHANNELS, ANCHORS], "expect": "throw"},
    {"name": "nan-in-box", "shape": [1, CHANNELS, ANCHORS], "set": {"channel": 0, "index": 5, "value": "NaN"},
     "expect": "throw"},
    {"name": "infinite-score", "shape": [1, CHANNELS, ANCHORS], "set": {"channel": 4, "index": 5, "value": "Infinity"},
     "expect": "throw"},
]


def build() -> dict:
    return {"generator": "frontend/tests/fixtures/yolo-decoder/generate.py",
            "numpyVersion": np.__version__,
            "lockedScriptSha256": wrapper.common.sha256_file(Path(locked.__file__)),
            "layout": {"name": "output0", "shape": [1, CHANNELS, ANCHORS], "dtype": "float32",
                       "indexing": "data[channel * anchors + anchor]",
                       "channels": "0 cx, 1 cy, 2 w, 3 h (letterboxed pixels), 4 score (sigmoid), 5..36 mask coefficients"},
            "settings": {"size": SIZE, "threshold": wrapper.PINNED["threshold"],
                         "thresholdRule": "score > float32(threshold)", "iou": wrapper.PINNED["iou"],
                         "suppress": "iou > threshold", "preNmsTop": locked.MAX_NMS,
                         "maxDet": wrapper.PINNED["max_det"]},
            "cases": cases(), "errorCases": ERROR_CASES}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
