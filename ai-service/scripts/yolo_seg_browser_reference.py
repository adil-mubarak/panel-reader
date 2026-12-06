#!/usr/bin/env python3
"""Product-path parity reference for the C1 browser detector (MODEL_REGISTRY_DESIGN §3.2).

The locked C1 evaluation script (``predict_yolo_seg_onnx.py``) decodes pages with
``cv2.imdecode(IMREAD_COLOR)``: EXIF orientation applied, alpha dropped, OpenCV's own libjpeg. The
browser product path instead follows the Phase 2 edge-input rules. This wrapper reproduces the
**product** path and is the Python side of the C1 browser parity check:

1. Edge rules and pixel decode from ``manga_panel_reference``: PNG/JPEG orientation must be 1,
   CMYK is rejected, stored size limits and the 2.0 aspect bound apply, alpha is composited onto
   white, 16-bit grayscale uses ``>> 8``, grayscale is replicated to RGB (``page_to_rgb``).
2. The **unchanged** locked functions ``letterbox``, ``to_input_tensor``, ``decode_output0`` and
   ``scale_boxes`` from ``predict_yolo_seg_onnx``. That script and ``panel_predict_common`` are
   imported, never modified (their sha256 values are pinned by the C1 lock record).
3. Box-only output (design D4): the detection-head box; ``output1`` (mask prototypes) is not read.

Numeric note for ports: ``decode_output0`` compares the float32 ``output0`` scores with the Python
float threshold under NumPy 2 (NEP 50) promotion, so the comparison happens in float32. A score
equal to float32(0.6) is therefore **not** kept. A JavaScript port must compare against
``Math.fround(threshold)``, not the float64 threshold.

Coordinate spaces: letterboxed model-input pixels (1024 x 1024) -> source-page pixels
(``scale_boxes``, clipped) -> normalized page (divided by the decoded width/height, which equal the
stored dimensions because orientation must be 1). Output detections are normalized top-left
``x, y, width, height`` plus ``confidence``, the shape the browser decoder returns.

Model output is untrusted: shapes, finiteness and the session layout are checked, and the manifest
identity and ONNX sha256/size must match the pinned v2 manifest. The test split is refused outright;
the parity set is synthetic images, local left-to-right pages and DCM772 *valid* pages only.
No network access; model files are never downloaded. Ultralytics-derived weights are AGPL-3.0;
personal use only (owner decisions 2 and 16).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

import manga_panel_reference as edge  # noqa: E402  (Phase 2 edge rules and page_to_rgb)
import panel_predict_common as common  # noqa: E402  (locked, read-only)
import predict_yolo_seg_onnx as locked  # noqa: E402  (locked, read-only)

MANIFEST_PATH = SCRIPT_DIRECTORY.parents[1] / "frontend" / "public" / "models" / "comic-panel-yolo11s-seg.v2.json"

# Pinned C1 identity and pipeline (registry entry comic-c1; OWNER_DECISIONS 31). The manifest must
# match these values exactly; a different manifest is a different model and needs a new pin.
PINNED = {
    "model_id": "panel-reader/comic-panel-yolo11s-seg",
    "revision": "a06a192",
    "sha256": "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
    "size_bytes": 40774824,
    "size": 1024,
    "anchors": 21504,  # 128^2 + 64^2 + 32^2 (strides 8/16/32 at 1024)
    "num_masks": 32,
    "threshold": 0.6,
    "iou": 0.7,
    "max_det": 300,
}
PREPROCESSING = {"resize_mode": "letterbox", "size": 1024, "pad_value": 114, "center": True, "scaleup": True,
                 "resample": "opencv_inter_linear_u8", "rounding": "python_round_half_even"}


class BrowserReferenceError(RuntimeError):
    """The manifest, model, page or model output failed validation."""


# ---------------------------------------------------------------------------------------------
# manifest and model identity


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise BrowserReferenceError(f"cannot read manifest {path}: {error}") from error
    validate_manifest(manifest)
    return manifest


def validate_manifest(manifest: Any) -> None:
    """Fail closed unless the manifest is the pinned C1 schema v2 document (box-only)."""
    if not isinstance(manifest, dict):
        raise BrowserReferenceError("manifest must be a JSON object")
    source = manifest.get("source") or {}
    input_spec = manifest.get("input") or {}
    decoding = manifest.get("decoding") or {}
    nms = decoding.get("nms") or {}
    outputs = {o.get("name"): o.get("shape") for o in manifest.get("outputs") or [] if isinstance(o, dict)}
    size, anchors, masks = PINNED["size"], PINNED["anchors"], PINNED["num_masks"]
    checks = {
        "schema_version": manifest.get("schema_version") == 2,
        "model_id": manifest.get("model_id") == PINNED["model_id"],
        "family": manifest.get("family") == "yolo-seg",
        "content_types": manifest.get("content_types") == ["comic"],
        "output_geometry": manifest.get("output_geometry") == "box",
        "source.kind": source.get("kind") == "local",
        "source.file_commit": source.get("file_commit") == PINNED["revision"],
        "source.sha256": source.get("sha256") == PINNED["sha256"],
        "source.size_bytes": source.get("size_bytes") == PINNED["size_bytes"],
        "source.download_url": "download_url" not in source,
        "input.name": input_spec.get("name") == locked.INPUT_NAME,
        "input.shape": input_spec.get("shape") == [1, 3, size, size],
        "input.dtype": input_spec.get("dtype") == "float32",
        "input.layout": input_spec.get("layout") == "NCHW",
        "input.color_space": input_spec.get("color_space") == "RGB",
        "input.scale": input_spec.get("scale") == "pixel / 255.0",
        "input.mean/std": "mean" not in input_spec and "std" not in input_spec,
        "input.preprocessing": input_spec.get("preprocessing") == PREPROCESSING,
        "outputs": outputs == {locked.BOX_OUTPUT: [1, 4 + 1 + masks, anchors],
                               locked.PROTO_OUTPUT: [1, masks, size // 4, size // 4]},
        "decoding.score_channel": decoding.get("score_channel") == 4,
        "decoding.threshold": decoding.get("threshold") == PINNED["threshold"],
        "decoding.threshold_rule": decoding.get("threshold_rule") == "score > threshold",
        "decoding.geometry": decoding.get("geometry") == "detection_head_box",
        "decoding.nms": nms == {"class_agnostic": True, "iou": PINNED["iou"], "suppress": "iou > threshold",
                                "pre_nms_top": locked.MAX_NMS, "max_det": PINNED["max_det"]},
    }
    failed = sorted(name for name, ok in checks.items() if not ok)
    if failed:
        raise BrowserReferenceError(f"manifest does not match the pinned C1 contract: {', '.join(failed)}")


def verify_model(path: Path, manifest: dict) -> str:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise BrowserReferenceError(f"model must exist locally: {path}")
    size = path.stat().st_size
    if size != manifest["source"]["size_bytes"]:
        raise BrowserReferenceError(f"model size {size} differs from the manifest ({manifest['source']['size_bytes']})")
    digest = common.sha256_file(path)
    if digest != manifest["source"]["sha256"]:
        raise BrowserReferenceError("model sha256 differs from the manifest")
    return digest


def check_layout(session: Any) -> dict:
    """The locked session check, plus the pinned size, anchor count and mask count."""
    try:
        layout = locked.check_session(session)
    except common.PredictorError as error:
        raise BrowserReferenceError(str(error)) from error
    expected = {"size": PINNED["size"], "numMasks": PINNED["num_masks"], "anchors": PINNED["anchors"]}
    actual = {key: layout[key] for key in expected}
    if actual != expected:
        raise BrowserReferenceError(f"session layout {actual} differs from the pinned {expected}")
    return layout


# ---------------------------------------------------------------------------------------------
# product decode (Phase 2 edge rules) and preprocessing (locked functions)


def decode_page(image_path: Path) -> np.ndarray:
    """Decode a page with the Phase 2 product rules; returns RGB uint8 HWC. Fails closed on edge rejects."""
    image_path = Path(image_path)
    try:
        edge.check_png_orientation(image_path)
        with Image.open(image_path) as image:
            edge.check_page_geometry(*image.size)
            edge.check_orientation(image)
            rgb = np.asarray(edge.page_to_rgb(image), dtype=np.uint8)
    except (OSError, Image.DecompressionBombError) as error:
        raise BrowserReferenceError(f"cannot decode image {image_path}: {error}") from error
    except RuntimeError as error:  # edge-rule rejects from manga_panel_reference
        raise BrowserReferenceError(f"{image_path}: {error}") from error
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise BrowserReferenceError(f"{image_path}: decoded array has shape {rgb.shape}, expected HxWx3")
    return np.ascontiguousarray(rgb)


def letterbox_rgb(rgb: np.ndarray, size: int = PINNED["size"]) -> tuple[np.ndarray, dict]:
    """Locked ``letterbox`` on an RGB page; returns the letterboxed **RGB** uint8 image and params.

    The locked function works on BGR; resize and the grey border are per channel, so flipping the
    channel order before and after gives the same samples as letterboxing RGB directly.
    """
    try:
        padded_bgr, params = locked.letterbox(np.ascontiguousarray(rgb[..., ::-1]), size)
    except common.PredictorError as error:
        raise BrowserReferenceError(str(error)) from error
    return np.ascontiguousarray(padded_bgr[..., ::-1]), params


def input_tensor(letterboxed_rgb: np.ndarray) -> np.ndarray:
    """Locked ``to_input_tensor`` (expects BGR) -> RGB NCHW float32 in 0..1."""
    return locked.to_input_tensor(np.ascontiguousarray(letterboxed_rgb[..., ::-1]))


# ---------------------------------------------------------------------------------------------
# output decode (locked functions, box-only)


def decode_boxes(output0: np.ndarray, page_width: int, page_height: int, *,
                 conf: float = PINNED["threshold"], iou: float = PINNED["iou"], max_det: int = PINNED["max_det"],
                 size: int = PINNED["size"], num_masks: int = PINNED["num_masks"]) -> tuple[list[dict], dict]:
    """``output0`` [1, 4 + 1 + nm, N] or [4 + 1 + nm, N] -> browser-shaped detections and stats.

    Each detection: normalized ``x``, ``y``, ``width``, ``height``, ``confidence`` (float64), and the
    normalized ``box`` [x1, y1, x2, y2], in decode order (descending score, ties by anchor index).
    Boxes are clipped to the page; boxes that are empty after clipping are dropped, as
    ``harness_detection`` does (unrounded here, so ports can compare at full precision).
    """
    array = np.asarray(output0)
    if array.ndim == 3:
        if array.shape[0] != 1:
            raise BrowserReferenceError(f"output0 batch must be 1, got shape {array.shape}")
        array = array[0]
    if array.dtype != np.float32:
        raise BrowserReferenceError(f"output0 must be float32, got {array.dtype}")
    if array.ndim != 2 or array.shape[0] != 4 + 1 + num_masks:
        raise BrowserReferenceError(f"output0 has shape {array.shape}; expected [{4 + 1 + num_masks}, anchors]")
    if not np.all(np.isfinite(array)):
        raise BrowserReferenceError("output0 contains non-finite values")
    if not (isinstance(page_width, int) and isinstance(page_height, int) and page_width > 0 and page_height > 0):
        raise BrowserReferenceError("page width/height must be positive integers")
    try:
        boxes, scores, _coefficients, candidates = locked.decode_output0(array, num_masks, conf, iou, max_det)
    except common.PredictorError as error:
        raise BrowserReferenceError(str(error)) from error
    source_boxes = locked.scale_boxes(boxes, (size, size), (page_height, page_width)) if len(boxes) else boxes
    detections, dropped = [], 0
    for (px1, py1, px2, py2), score in zip(source_boxes, scores):
        x1, y1 = common.clamp_unit(px1 / page_width), common.clamp_unit(py1 / page_height)
        x2, y2 = common.clamp_unit(px2 / page_width), common.clamp_unit(py2 / page_height)
        if not (x2 > x1 and y2 > y1):
            dropped += 1
            continue
        detections.append({"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1,
                           "confidence": float(score), "box": [x1, y1, x2, y2]})
    return detections, {"candidates": candidates, "afterNms": int(len(boxes)), "droppedEmpty": dropped,
                        "kept": len(detections)}


# ---------------------------------------------------------------------------------------------
# end to end


def predict_image(run_session: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]], image_path: Path) -> dict:
    """Decode, letterbox, run, decode boxes; ``run_session(tensor) -> (output0, output1)``."""
    rgb = decode_page(image_path)
    height, width = rgb.shape[:2]
    letterboxed, params = letterbox_rgb(rgb)
    output0, _protos = run_session(input_tensor(letterboxed))  # output1 is not read (design D4)
    output0 = np.asarray(output0)
    if output0.shape != (1, 4 + 1 + PINNED["num_masks"], PINNED["anchors"]):
        raise BrowserReferenceError(f"{image_path}: output0 shape {output0.shape} differs from the pinned layout")
    detections, stats = decode_boxes(output0, width, height)
    return {"image": str(image_path), "width": width, "height": height,
            "letterbox": {"ratio": params["ratio"], "resized": list(params["resized"]), "top": params["top"],
                          "bottom": params["bottom"], "left": params["left"], "right": params["right"]},
            "detections": detections, "stats": stats}


def image_paths(args) -> list[Path]:
    paths = [Path(p).expanduser().resolve() for p in args.image or []]
    if args.split_manifest:
        if args.split == "test":
            raise BrowserReferenceError("the test split is never part of the parity set")
        pages, _ = common.load_split_pages(args.split_manifest, args.split, False, args.limit)
        paths.extend(page["path"] for page in pages)
    if not paths:
        raise BrowserReferenceError("give --image and/or --split-manifest with --split valid")
    return paths


def run(args, session_factory=common.create_cpu_session) -> dict:
    manifest = load_manifest(Path(args.manifest))
    model_sha = verify_model(Path(args.model), manifest)
    session, runtime = session_factory(Path(args.model).expanduser().resolve(), args.threads)
    check_layout(session)

    def run_session(tensor: np.ndarray):
        return session.run([locked.BOX_OUTPUT, locked.PROTO_OUTPUT], {locked.INPUT_NAME: tensor})

    pages = [predict_image(run_session, path) for path in image_paths(args)]
    result = {"kind": "c1-browser-reference", "schemaVersion": 1, "coordinateSpace": "normalized_page",
              "model": {"modelId": PINNED["model_id"], "revision": PINNED["revision"], "sha256": model_sha},
              "runtime": runtime, "decode": "Pillow + Phase 2 edge rules (page_to_rgb)",
              "scripts": {"wrapperSha256": common.sha256_file(Path(__file__)),
                          "lockedScriptSha256": common.sha256_file(Path(locked.__file__)),
                          "lockedCommonSha256": common.sha256_file(Path(common.__file__))},
              "versions": common.package_versions(("numpy", "opencv-python", "opencv-python-headless",
                                                   "onnxruntime", "pillow")),
              "createdUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "pages": pages}
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return {"pages": len(pages), "detections": sum(len(p["detections"]) for p in pages), "output": str(output)}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, help="local C1 ONNX file (verified against the manifest)")
    parser.add_argument("--manifest", default=str(MANIFEST_PATH))
    parser.add_argument("--image", action="append", help="page image; repeatable")
    parser.add_argument("--split-manifest", help="DCM772 split manifest (valid/train pages only)")
    parser.add_argument("--split", default="valid", choices=("train", "valid", "test"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--output", required=True)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        summary = run(args)
    except (OSError, BrowserReferenceError, common.PredictorError, ValueError) as error:
        print(f"yolo_seg_browser_reference failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
