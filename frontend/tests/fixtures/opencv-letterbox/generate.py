"""Generate synthetic OpenCV INTER_LINEAR resize and Ultralytics letterbox fixtures for the C1 browser path.

Consumers: frontend/tests/letterbox.test.ts (image-processing role), for
frontend/src/reader/inference/letterbox.ts (MODEL_REGISTRY_DESIGN §3.3).

Run from the repository root with the Phase 1 venv (the C1 lock used opencv-python 5.1.0.95,
numpy 2.5.5, Python 3.12.16 on x86-64; regenerate only with those versions):
    /tmp/panel-reader-phase1-venv/bin/python frontend/tests/fixtures/opencv-letterbox/generate.py

All inputs are synthetic: seeded random bytes or the closed-form pattern shared with
pil-resample (``pattern_value``, also patternImage() in pil-resample.test.ts). No comic pages are used.
Expected outputs come from the **locked** functions of ai-service/scripts/predict_yolo_seg_onnx.py,
called through the product wrapper ai-service/scripts/yolo_seg_browser_reference.py (RGB in, RGB out).

Sections:
* ``resize``: small RGB cases, raw input and expected bytes (base64, HWC RGB), straight
  ``cv2.resize(INTER_LINEAR)``. One case is an exact 2x downscale on both axes, which OpenCV routes
  to its INTER_AREA code inside INTER_LINEAR; a port must reproduce that too.
* ``letterboxSmall``: the locked letterbox at a small target ``size`` with raw bytes.
* ``params``: ``letterbox_params`` and the ``scale_boxes`` pad at size 1024, including cases where
  Python's round-half-even differs from JavaScript ``Math.round`` (``mathRoundDiffers``) and where
  the ``scale_boxes`` pad differs from the letterbox top/left (``scaleBoxesPadDiffersFromLetterbox``).
* ``letterboxPattern``: full 1024 letterbox of pattern pages; SHA-256 of the RGB HWC output and of
  the float32 NCHW input tensor (little-endian), plus probe pixels for debugging.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "ai-service" / "scripts"))

import cv2  # noqa: E402
import predict_yolo_seg_onnx as locked  # noqa: E402  (locked, read-only)
import yolo_seg_browser_reference as wrapper  # noqa: E402

OUT = Path(__file__).with_name("fixtures.json")
SIZE = 1024

RESIZE_CASES = [
    # (name, in_w, in_h, out_w, out_h)
    ("downsample-both", 37, 23, 7, 5),
    ("upsample-both", 5, 4, 13, 9),
    ("exact-2x-down-area-path", 20, 14, 10, 7),
    ("2x-horizontal-only-down", 20, 14, 10, 9),
    ("4x-down", 40, 40, 10, 10),
    ("horizontal-only", 40, 6, 9, 6),
    ("vertical-only", 3, 50, 3, 7),
    ("single-pixel-up", 1, 1, 4, 3),
    ("non-integer-ratio", 29, 31, 11, 13),
    ("wide-upsample", 7, 3, 50, 21),
    ("simd-width-down", 300, 7, 130, 5),
    ("simd-both-down", 97, 61, 64, 40),
    ("simd-both-up", 33, 47, 80, 120),
]

LETTERBOX_SMALL_CASES = [
    # (name, in_w, in_h, size)
    ("small-upscale-portrait", 10, 7, 16),
    ("small-downscale-landscape", 40, 25, 16),
    ("small-identity", 16, 16, 16),
    ("small-exact-2x", 32, 32, 16),
    ("small-odd-pad", 9, 13, 24),
]

PATTERN_CASES = [
    # (name, width, height): portrait/landscape/square/r>1/exact 2x/identity/tie
    ("portrait-1988x3057", 1988, 3057),
    ("portrait-1000x1500", 1000, 1500),
    ("landscape-1500x1000", 1500, 1000),
    ("landscape-2047x1024", 2047, 1024),
    ("square-1200x1200", 1200, 1200),
    ("upscale-300x450", 300, 450),
    ("exact-2x-2048x2048", 2048, 2048),
    ("identity-1024x1024", 1024, 1024),
    ("round-tie-1025x2048", 1025, 2048),
]

# (height, width). The second group was found by an offline sweep of valid pages (aspect <= 2):
# Math.round differs from Python round on the resized size when height or width is 2048-like
# (w * r exactly k + 0.5); the scale_boxes pad (from unrounded shapes) differs from the letterbox
# top/left by one pixel on many ordinary pages (e.g. 618 x 1026), so a port must not reuse it.
PARAM_CASES = [(3057, 1988), (1500, 1000), (1000, 1500), (1024, 1024), (2048, 2048), (450, 300),
               (1024, 2047), (1, 1), (2, 1), (1, 2),
               (2048, 1025), (2048, 1027), (2048, 1033), (2048, 1045), (1025, 2048), (1089, 2048), (1173, 2048),
               (1026, 618), (1026, 624), (536, 1042), (543, 1040), (60, 81), (60, 42), (67, 52)]


def pattern_rgb(width: int, height: int) -> np.ndarray:
    """Vectorized ``pattern_value`` from pil-resample/generate.py (same formula, HWC RGB uint8)."""
    y, x, c = np.meshgrid(np.arange(height, dtype=np.int64), np.arange(width, dtype=np.int64),
                          np.arange(3, dtype=np.int64), indexing="ij")
    value = x * 37 + y * 91 + c * 53 + ((x * y) % 29) * 7 + ((x // 17 + y // 23) % 2) * 128
    return (value & 255).astype(np.uint8)


def js_math_round(value: float) -> int:
    """JavaScript Math.round: floor(x + 0.5) (rounds .5 up, also for negatives)."""
    return math.floor(value + 0.5)


def scale_boxes_pad(height: int, width: int, size: int = SIZE) -> tuple[int, int]:
    """The pad that the locked ``scale_boxes`` derives from the unrounded shapes (x, y)."""
    gain = min(size / height, size / width)
    return round((size - width * gain) / 2 - 0.1), round((size - height * gain) / 2 - 0.1)


def params_case(height: int, width: int) -> dict:
    params = locked.letterbox_params(height, width, SIZE)
    r = params["ratio"]
    dw, dh = (SIZE - params["resized"][0]) / 2, (SIZE - params["resized"][1]) / 2
    js = (js_math_round(width * r), js_math_round(height * r))
    js_pads = (js_math_round(dh - 0.1), js_math_round(dh + 0.1), js_math_round(dw - 0.1), js_math_round(dw + 0.1))
    pad_x, pad_y = scale_boxes_pad(height, width)
    gain = min(SIZE / height, SIZE / width)
    js_scale = (js_math_round((SIZE - width * gain) / 2 - 0.1), js_math_round((SIZE - height * gain) / 2 - 0.1))
    return {"width": width, "height": height, "size": SIZE, "ratio": r,
            "resizedWidth": params["resized"][0], "resizedHeight": params["resized"][1],
            "top": params["top"], "bottom": params["bottom"], "left": params["left"], "right": params["right"],
            "scaleBoxesPadX": pad_x, "scaleBoxesPadY": pad_y,
            "scaleBoxesPadDiffersFromLetterbox": (pad_x, pad_y) != (params["left"], params["top"]),
            "mathRoundDiffers": (js != params["resized"]
                                 or js_pads != (params["top"], params["bottom"], params["left"], params["right"])
                                 or js_scale != (pad_x, pad_y))}


def b64(array: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(array, dtype=np.uint8).tobytes()).decode("ascii")


def probes(image: np.ndarray, rng: random.Random, count: int = 12) -> list[dict]:
    height, width = image.shape[:2]
    points = [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1), (width // 2, height // 2)]
    while len(points) < count:
        points.append((rng.randrange(width), rng.randrange(height)))
    return [{"x": x, "y": y, "rgb": [int(v) for v in image[y, x]]} for x, y in points]


def build() -> dict:
    rng = random.Random(20261206)
    resize = []
    for name, iw, ih, ow, oh in RESIZE_CASES:
        raw = np.frombuffer(bytes(rng.randrange(256) for _ in range(iw * ih * 3)), dtype=np.uint8).reshape(ih, iw, 3)
        expected = cv2.resize(raw, (ow, oh), interpolation=cv2.INTER_LINEAR)
        resize.append({"name": name, "inWidth": iw, "inHeight": ih, "outWidth": ow, "outHeight": oh,
                       "input": b64(raw), "expected": b64(expected)})

    letterbox_small = []
    for name, iw, ih, size in LETTERBOX_SMALL_CASES:
        raw = np.frombuffer(bytes(rng.randrange(256) for _ in range(iw * ih * 3)), dtype=np.uint8).reshape(ih, iw, 3)
        out, params = wrapper.letterbox_rgb(raw, size)
        letterbox_small.append({"name": name, "inWidth": iw, "inHeight": ih, "size": size,
                                "resizedWidth": params["resized"][0], "resizedHeight": params["resized"][1],
                                "top": params["top"], "bottom": params["bottom"], "left": params["left"],
                                "right": params["right"], "input": b64(raw), "expected": b64(out)})

    params = [params_case(height, width) for height, width in PARAM_CASES]

    pattern = []
    for name, width, height in PATTERN_CASES:
        out, lb = wrapper.letterbox_rgb(pattern_rgb(width, height))
        tensor = wrapper.input_tensor(out)
        pattern.append({"name": name, "inWidth": width, "inHeight": height, "size": SIZE,
                        "resizedWidth": lb["resized"][0], "resizedHeight": lb["resized"][1],
                        "top": lb["top"], "bottom": lb["bottom"], "left": lb["left"], "right": lb["right"],
                        "resized": (width, height) != tuple(lb["resized"]),
                        "expectedSha256": hashlib.sha256(out.tobytes()).hexdigest(),
                        "tensorSha256": hashlib.sha256(tensor.astype("<f4").tobytes()).hexdigest(),
                        "probes": probes(out, rng)})

    return {"generator": "frontend/tests/fixtures/opencv-letterbox/generate.py",
            "opencvVersion": cv2.__version__, "numpyVersion": np.__version__,
            "lockedScriptSha256": wrapper.common.sha256_file(Path(locked.__file__)),
            "interpolation": "cv2.INTER_LINEAR on uint8 HWC RGB",
            "padValue": locked.PAD_VALUE,
            "layouts": {"image": "HWC RGB uint8, row-major", "tensor": "NCHW RGB float32 little-endian, pixel / 255"},
            "pattern": "pil-resample pattern_value(x, y, c)",
            "resize": resize, "letterboxSmall": letterbox_small, "params": params, "letterboxPattern": pattern}


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n")
    print(f"wrote {OUT} with OpenCV {cv2.__version__}")


if __name__ == "__main__":
    main()
