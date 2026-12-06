#!/usr/bin/env python3
"""Run an Ultralytics YOLO-seg ONNX export (candidate C1) on one split and write harness JSONL.

Export contract (``YOLO(best.pt).export(format="onnx", imgsz=S, dynamic=False)``, Ultralytics 8.3):

* input ``images`` float32 [1, 3, S, S], RGB, 0..1, letterboxed;
* ``output0`` [1, 4 + nc + nm, N]: per anchor cx, cy, w, h (letterboxed input pixels), nc class
  scores (already sigmoid-activated), nm mask coefficients. The DCM772 training is ``single_cls``
  with ``names {0: panel}``, so nc must be 1 (checked; anything else fails closed);
* ``output1`` [1, nm, mh, mw]: mask prototypes (mh = S / 4).

Pre- and post-processing reproduce Ultralytics' predictor (``LetterBox`` with ``auto=False``,
``non_max_suppression``, ``process_mask`` with ``retina_masks=False``, ``scale_boxes``,
``scale_coords``); see the function docstrings. Pixel decoding is ``cv2.imdecode(IMREAD_COLOR)``
(BGR, alpha dropped, EXIF orientation applied by OpenCV) like Ultralytics' ``imread``; a decoded
size that differs from the manifest's width/height fails closed.

Coordinate spaces: letterboxed model-input pixels (S x S) -> source-image pixels (``scale_boxes`` /
``scale_coords``) -> normalized page (divide by the manifest width/height). Only the last leaves
this script. Polygons: the largest-area external contour of each detection's mask, simplified with
``cv2.approxPolyDP`` (epsilon = ``--polygon-epsilon`` x contour perimeter), in source pixels; a
polygon that the harness would reject (not simple, < 3 or > 512 points) is omitted, the box is kept.

Licence: Ultralytics code and weights are AGPL-3.0; private evaluation use only (owner decision 2).
This script does not import Ultralytics and never downloads anything.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

import panel_predict_common as common  # noqa: E402

PAD_VALUE = 114  # Ultralytics LetterBox padding colour
MAX_NMS = 30_000  # Ultralytics non_max_suppression max_nms
DEFAULT_CONF = 0.25  # Ultralytics predict defaults
DEFAULT_IOU = 0.7
DEFAULT_MAX_DET = 300
DEFAULT_POLYGON_EPSILON = 0.004
INPUT_NAME, BOX_OUTPUT, PROTO_OUTPUT = "images", "output0", "output1"


def _cv2():
    try:
        import cv2
    except ImportError as error:
        raise common.PredictorError("OpenCV (opencv-python-headless) is required for YOLO letterbox/contours") from error
    return cv2


# ---------------------------------------------------------------------------------------------
# letterbox (model-input pixels <-> source pixels)


def letterbox_params(height: int, width: int, size: int) -> dict:
    """Ultralytics ``LetterBox(new_shape=(size, size), auto=False, scaleup=True, center=True)``.

    r = min(size / h, size / w); resized (w, h) = (round(w r), round(h r)); the padding is split
    with ``round(d - 0.1)`` before and ``round(d + 0.1)`` after (Python round, as Ultralytics).
    """
    r = min(size / height, size / width)
    new_w, new_h = int(round(width * r)), int(round(height * r))
    dw, dh = (size - new_w) / 2, (size - new_h) / 2
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    return {"ratio": r, "resized": (new_w, new_h), "top": top, "bottom": bottom, "left": left, "right": right}


def letterbox(image_bgr: np.ndarray, size: int) -> tuple[np.ndarray, dict]:
    cv2 = _cv2()
    height, width = image_bgr.shape[:2]
    params = letterbox_params(height, width, size)
    if (width, height) != params["resized"]:
        image_bgr = cv2.resize(image_bgr, params["resized"], interpolation=cv2.INTER_LINEAR)
    padded = cv2.copyMakeBorder(image_bgr, params["top"], params["bottom"], params["left"], params["right"],
                                cv2.BORDER_CONSTANT, value=(PAD_VALUE, PAD_VALUE, PAD_VALUE))
    if padded.shape[:2] != (size, size):
        raise common.PredictorError(f"letterbox produced {padded.shape[:2]}, expected {(size, size)}")
    return padded, params


def to_input_tensor(letterboxed_bgr: np.ndarray) -> np.ndarray:
    """BGR HWC uint8 -> RGB NCHW float32 in 0..1 (Ultralytics ``preprocess``)."""
    rgb = letterboxed_bgr[..., ::-1].transpose(2, 0, 1)
    return np.ascontiguousarray(rgb[np.newaxis], dtype=np.float32) / np.float32(255.0)


def scale_boxes(boxes: np.ndarray, input_shape: tuple[int, int], source_shape: tuple[int, int]) -> np.ndarray:
    """Ultralytics ``scale_boxes`` + ``clip_boxes``: letterboxed xyxy -> source pixels (shapes are (h, w)).

    gain from the unrounded shapes; pad = round(free / 2 - 0.1), the letterbox's top/left.
    """
    gain = min(input_shape[0] / source_shape[0], input_shape[1] / source_shape[1])
    pad_x = round((input_shape[1] - source_shape[1] * gain) / 2 - 0.1)
    pad_y = round((input_shape[0] - source_shape[0] * gain) / 2 - 0.1)
    out = np.asarray(boxes, dtype=np.float64).copy()
    out[:, [0, 2]] -= pad_x
    out[:, [1, 3]] -= pad_y
    out[:, :4] /= gain
    out[:, [0, 2]] = out[:, [0, 2]].clip(0, source_shape[1])
    out[:, [1, 3]] = out[:, [1, 3]].clip(0, source_shape[0])
    return out


def scale_coords(points: np.ndarray, input_shape: tuple[int, int], source_shape: tuple[int, int]) -> np.ndarray:
    """Ultralytics ``scale_coords`` (used for ``Masks.xy``): unrounded pad, then clip to the page."""
    gain = min(input_shape[0] / source_shape[0], input_shape[1] / source_shape[1])
    pad_x = (input_shape[1] - source_shape[1] * gain) / 2
    pad_y = (input_shape[0] - source_shape[0] * gain) / 2
    out = np.asarray(points, dtype=np.float64).reshape(-1, 2).copy()
    out[:, 0] = ((out[:, 0] - pad_x) / gain).clip(0, source_shape[1])
    out[:, 1] = ((out[:, 1] - pad_y) / gain).clip(0, source_shape[0])
    return out


# ---------------------------------------------------------------------------------------------
# decode + NMS


def box_iou_one_to_many(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    ix = np.clip(np.minimum(box[2], boxes[:, 2]) - np.maximum(box[0], boxes[:, 0]), 0, None)
    iy = np.clip(np.minimum(box[3], boxes[:, 3]) - np.maximum(box[1], boxes[:, 1]), 0, None)
    inter = ix * iy
    area = (box[2] - box[0]) * (box[3] - box[1])
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    union = area + areas - inter
    return np.where(union > 0, inter / np.where(union > 0, union, 1), 0.0)


def nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> np.ndarray:
    """Greedy NMS with ``torchvision.ops.nms`` semantics: a box is dropped when IoU > threshold.

    Order: descending score, ties by ascending index (stable; torch's sort is not, ties are rare).
    """
    order = np.argsort(-scores, kind="stable")
    keep = []
    suppressed = np.zeros(len(boxes), dtype=bool)
    for position, index in enumerate(order):
        if suppressed[index]:
            continue
        keep.append(index)
        rest = order[position + 1:]
        rest = rest[~suppressed[rest]]
        if rest.size:
            suppressed[rest[box_iou_one_to_many(boxes[index], boxes[rest]) > iou_threshold]] = True
    return np.asarray(keep, dtype=np.int64)


def decode_output0(output0: np.ndarray, num_masks: int, conf: float, iou: float,
                   max_det: int = DEFAULT_MAX_DET) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """``output0[0]`` [4 + 1 + nm, N] -> (xyxy letterboxed boxes, scores, mask coefficients, candidates).

    Ultralytics ``non_max_suppression``: keep score > conf (strict), xywh -> xyxy, sort by score and
    keep at most 30,000, NMS, keep at most ``max_det``.
    """
    channels = output0.shape[0]
    if output0.ndim != 2 or channels != 4 + 1 + num_masks:
        raise common.PredictorError(f"output0 has {channels} channels; expected 4 + 1 class + {num_masks} masks")
    scores = output0[4]
    candidates = np.nonzero(scores > conf)[0]
    count = int(candidates.size)
    if not count:
        empty = np.zeros((0, 4), dtype=np.float64)
        return empty, np.zeros(0), np.zeros((0, num_masks), dtype=np.float32), 0
    rows = output0[:, candidates].T.astype(np.float64)
    cx, cy, w, h = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    cand_scores = rows[:, 4]
    coefficients = output0[5:, candidates].T.astype(np.float32)
    top = np.argsort(-cand_scores, kind="stable")[:MAX_NMS]
    boxes, cand_scores, coefficients = boxes[top], cand_scores[top], coefficients[top]
    keep = nms(boxes, cand_scores, iou)[:max_det]
    return boxes[keep], cand_scores[keep], coefficients[keep], count


def detection_mask(coefficients: np.ndarray, protos: np.ndarray, box_xyxy: np.ndarray,
                   input_shape: tuple[int, int]) -> np.ndarray:
    """Ultralytics ``process_mask(upsample=True)`` for one detection; bool mask at the input size.

    logits = coefficients @ protos at prototype resolution, zeroed outside the box scaled to that
    resolution (``crop_mask``: r >= x1 and r < x2, pixel indices), bilinearly upsampled to the input
    size (half-pixel centres, = ``F.interpolate(align_corners=False)``), thresholded at > 0
    (= sigmoid > 0.5).
    """
    cv2 = _cv2()
    num, mh, mw = protos.shape
    logits = (coefficients.astype(np.float32) @ protos.reshape(num, -1)).reshape(mh, mw)
    sx, sy = mw / input_shape[1], mh / input_shape[0]
    x1, y1, x2, y2 = box_xyxy[0] * sx, box_xyxy[1] * sy, box_xyxy[2] * sx, box_xyxy[3] * sy
    cols = np.arange(mw, dtype=np.float64)[None, :]
    rows = np.arange(mh, dtype=np.float64)[:, None]
    logits = logits * ((cols >= x1) & (cols < x2) & (rows >= y1) & (rows < y2))
    upsampled = cv2.resize(logits, (input_shape[1], input_shape[0]), interpolation=cv2.INTER_LINEAR)
    return upsampled > 0.0


def mask_polygon(mask: np.ndarray, epsilon: float) -> np.ndarray | None:
    """Largest-area external contour of a bool mask, simplified; (k, 2) input-pixel points or None.

    Ultralytics' own ``masks2segments(strategy="largest")`` picks the contour with the most points;
    area is used here because a panel's outline is its largest region, not its most jagged one.
    Points are pixel indices (OpenCV contour convention), as in Ultralytics. More than 512 points:
    epsilon doubles until the harness limit is met.
    """
    cv2 = _cv2()
    contours = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    perimeter = cv2.arcLength(contour, True)
    factor = epsilon
    points = contour if factor <= 0 else cv2.approxPolyDP(contour, factor * perimeter, True)
    while len(points) > common.MAX_POLYGON_POINTS:
        factor = max(factor * 2, 0.001)
        points = cv2.approxPolyDP(contour, factor * perimeter, True)
    points = points.reshape(-1, 2).astype(np.float64)
    return points if len(points) >= 3 else None


# ---------------------------------------------------------------------------------------------
# model session


def check_session(session: Any) -> dict:
    """Validate the export layout; return {"size", "numMasks", "protoShape", "anchors"}."""
    inputs, outputs = session.get_inputs(), session.get_outputs()
    if len(inputs) != 1 or inputs[0].name != INPUT_NAME or inputs[0].type != "tensor(float)":
        raise common.PredictorError(f"expected one float input {INPUT_NAME!r}, got {common.describe_session(session)}")
    shape = list(inputs[0].shape)
    if len(shape) != 4 or shape[:2] != [1, 3] or not all(isinstance(v, int) for v in shape[2:]) or shape[2] != shape[3]:
        raise common.PredictorError(f"input must be a static square [1, 3, S, S], got {shape}")
    by_name = {node.name: list(node.shape) for node in outputs}
    if set(by_name) != {BOX_OUTPUT, PROTO_OUTPUT}:
        raise common.PredictorError(f"outputs must be {BOX_OUTPUT}/{PROTO_OUTPUT}, got {sorted(by_name)}")
    proto, boxes = by_name[PROTO_OUTPUT], by_name[BOX_OUTPUT]
    if len(proto) != 4 or proto[0] != 1 or len(boxes) != 3 or boxes[0] != 1:
        raise common.PredictorError(f"unexpected output shapes {by_name}")
    num_classes = boxes[1] - 4 - proto[1]
    if num_classes != 1:
        raise common.PredictorError(f"export has {num_classes} classes; the panel predictor needs exactly 1 (panel)")
    return {"size": shape[2], "numMasks": proto[1], "protoShape": proto[2:], "anchors": boxes[2]}


def decode_image(data: bytes, page: dict) -> np.ndarray:
    cv2 = _cv2()
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise common.PredictorError(f"{page['key']}: OpenCV cannot decode the image")
    if image.shape[:2] != (page["height"], page["width"]):
        raise common.PredictorError(f"{page['key']}: decoded {image.shape[1]}x{image.shape[0]}, manifest says "
                                    f"{page['width']}x{page['height']} (EXIF orientation?)")
    return image


def predict_page(session: Any, layout: dict, settings: dict, page: dict, data: bytes) -> tuple[list, dict]:
    size = layout["size"]
    image = decode_image(data, page)
    padded, _ = letterbox(image, size)
    tensor = to_input_tensor(padded)
    started = time.perf_counter()
    output0, protos = session.run([BOX_OUTPUT, PROTO_OUTPUT], {INPUT_NAME: tensor})
    model_ms = (time.perf_counter() - started) * 1000.0
    output0, protos = np.asarray(output0, dtype=np.float32), np.asarray(protos, dtype=np.float32)
    if output0.shape[0] != 1 or protos.shape[0] != 1 or protos.shape[1] != layout["numMasks"]:
        raise common.PredictorError(f"{page['key']}: unexpected output shapes {output0.shape}, {protos.shape}")
    if not (np.all(np.isfinite(output0)) and np.all(np.isfinite(protos))):
        raise common.PredictorError(f"{page['key']}: model outputs contain non-finite values")
    boxes, scores, coefficients, candidates = decode_output0(output0[0], layout["numMasks"], settings["conf"],
                                                             settings["iou"], settings["maxDet"])
    input_shape, source_shape = (size, size), (page["height"], page["width"])
    source_boxes = scale_boxes(boxes, input_shape, source_shape) if len(boxes) else boxes
    detections, polygons = [], 0
    for index in range(len(boxes)):
        polygon_px = None
        if settings["polygons"]:
            mask = detection_mask(coefficients[index], protos[0], boxes[index], input_shape)
            points = mask_polygon(mask, settings["polygonEpsilon"])
            if points is not None:
                polygon_px = scale_coords(points, input_shape, source_shape).tolist()
        detection = common.harness_detection(tuple(source_boxes[index]), float(scores[index]),
                                             page["width"], page["height"], polygon_px)
        if detection is not None:
            polygons += "polygon" in detection
            detections.append(detection)
    detections.sort(key=lambda d: -d["score"])
    return detections, {"modelMs": round(model_ms, 1), "candidates": candidates, "kept": len(detections),
                        "polygons": polygons}


def build_header(args, model_sha: str, runtime: dict, session: Any, layout: dict, settings: dict,
                 manifest_info: dict) -> dict:
    detector_id = args.detector_id or f"C1 yolo-seg onnx {model_sha[:12]} conf>{settings['conf']} iou{settings['iou']}"
    return {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "normalized_page",
            "detector": {"id": detector_id, "family": "ultralytics-yolo-seg-onnx", "model": str(args.model),
                         "modelSha256": model_sha, "classLayout": {"0": "panel"}, "layout": layout,
                         "settings": settings, "runtime": runtime, "session": common.describe_session(session),
                         "splitManifest": manifest_info,
                         "scriptSha256": common.sha256_file(Path(__file__)),
                         "commonSha256": common.sha256_file(Path(common.__file__)),
                         "versions": common.package_versions(("numpy", "opencv-python", "opencv-python-headless",
                                                              "onnxruntime")),
                         "createdUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}


def run(args, session_factory=common.create_cpu_session) -> dict:
    settings = {"conf": args.conf, "iou": args.iou, "maxDet": args.max_det, "polygons": not args.no_polygons,
                "polygonEpsilon": args.polygon_epsilon, "letterbox": "ultralytics auto=False center pad=114 INTER_LINEAR",
                "decode": "cv2.imdecode IMREAD_COLOR (BGR) -> RGB /255", "maskThreshold": "logit > 0 (sigmoid > 0.5)",
                "nms": "greedy, IoU > iou suppressed (torchvision semantics), score > conf strict"}
    if not (0 <= args.conf < 1 and 0 < args.iou <= 1 and args.max_det > 0 and args.polygon_epsilon >= 0):
        raise common.PredictorError("need 0 <= conf < 1, 0 < iou <= 1, max-det > 0, polygon-epsilon >= 0")
    if args.score and args.split == "test":
        raise common.PredictorError("--score is refused on the test split")
    pages, manifest_info = common.load_split_pages(args.split_manifest, args.split, args.confirm_test_read, args.limit)
    model = Path(args.model).expanduser().resolve()
    if not model.is_file():
        raise common.PredictorError(f"model must exist locally: {model}")
    model_sha = common.sha256_file(model)
    session, runtime = session_factory(model, args.threads)
    layout = check_session(session)
    header = build_header(args, model_sha, runtime, session, layout, settings, manifest_info)
    rows, timing = common.run_pages(pages, lambda page, data: predict_page(session, layout, settings, page, data),
                                    progress=not args.quiet)
    return common.finish(args, header, rows, pages, timing)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common.add_common_arguments(parser)
    parser.add_argument("--conf", type=float, default=DEFAULT_CONF, help="keep score > conf (default 0.25)")
    parser.add_argument("--iou", type=float, default=DEFAULT_IOU, help="NMS IoU threshold (default 0.7)")
    parser.add_argument("--max-det", type=int, default=DEFAULT_MAX_DET)
    parser.add_argument("--polygon-epsilon", type=float, default=DEFAULT_POLYGON_EPSILON,
                        help="approxPolyDP epsilon as a fraction of the contour perimeter; 0 = unsimplified")
    parser.add_argument("--no-polygons", action="store_true", help="emit boxes only")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        summary = run(args)
    except (OSError, common.PredictorError, ValueError) as error:
        print(f"predict_yolo_seg_onnx failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
