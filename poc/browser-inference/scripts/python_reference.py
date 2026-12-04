#!/usr/bin/env python3
"""Compare local .pt and ONNX inference on one identical image/settings.

This POC uses a generic COCO base checkpoint with unverified provenance. It is
not a comic-panel accuracy evaluation; do not redistribute checkpoint weights.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import platform
import sys
import time
from pathlib import Path
from typing import Any

from export_model import (
    DEFAULT_CHECKPOINT,
    EXPECTED_PYTHON,
    EXPECTED_VERSIONS,
    MODEL_SCOPE,
    require_segmentation_model,
    sha256_file,
)


def installed_versions() -> dict[str, str]:
    if sys.version_info[:2] != EXPECTED_PYTHON:
        raise RuntimeError(
            f"Python 3.12 is required for the pinned POC environment; found {sys.version_info.major}."
            f"{sys.version_info.minor}. No packages were installed."
        )
    versions: dict[str, str] = {}
    mismatches: list[str] = []
    for package, expected in EXPECTED_VERSIONS.items():
        try:
            actual = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            actual = "not installed"
        versions[package] = actual
        if actual != expected:
            mismatches.append(f"{package}: expected {expected}, found {actual}")
    if mismatches:
        raise RuntimeError("Pinned POC dependencies are required; no packages were installed. " + "; ".join(mismatches))
    return versions


def normalized_coordinate(value: float, size: int) -> float:
    if not math.isfinite(value) or size <= 0:
        raise RuntimeError("Model returned non-finite coordinates or invalid image dimensions")
    return round(min(1.0, max(0.0, value / size)), 8)


def detections_from_result(result: Any, names: dict[int, str]) -> list[dict[str, Any]]:
    height, width = result.orig_shape
    detections: list[dict[str, Any]] = []
    boxes = result.boxes
    masks = result.masks
    if boxes is None:
        return detections

    xyxy_values = boxes.xyxy.detach().cpu().tolist()
    class_ids = boxes.cls.detach().cpu().tolist()
    confidences = boxes.conf.detach().cpu().tolist()
    polygons = masks.xy if masks is not None else []

    for index, (xyxy, raw_class_id, raw_confidence) in enumerate(zip(xyxy_values, class_ids, confidences)):
        if not float(raw_class_id).is_integer():
            raise RuntimeError(f"Model emitted non-integer class ID {raw_class_id!r}")
        class_id = int(raw_class_id)
        if class_id not in names:
            raise RuntimeError(f"Model emitted unknown class ID {class_id}")
        x0, y0, x1, y1 = (float(value) for value in xyxy)
        normalized_box = [
            normalized_coordinate(x0, width),
            normalized_coordinate(y0, height),
            normalized_coordinate(x1, width),
            normalized_coordinate(y1, height),
        ]
        polygon: list[list[float]] = []
        if index < len(polygons):
            polygon = [
                [normalized_coordinate(float(point[0]), width), normalized_coordinate(float(point[1]), height)]
                for point in polygons[index]
            ]
        confidence = float(raw_confidence)
        if not math.isfinite(confidence):
            raise RuntimeError("Model emitted a non-finite confidence score")
        detections.append(
            {
                "box_xyxy": normalized_box,
                "class_id": class_id,
                "class_name": names[class_id],
                "confidence": round(confidence, 8),
                "polygon": polygon,
            }
        )

    detections.sort(
        key=lambda item: (
            -item["confidence"],
            item["class_id"],
            item["box_xyxy"],
            item["polygon"],
        )
    )
    return detections


def onnx_static_shape(path: Path, imgsz: int) -> None:
    import onnx

    graph = onnx.load(str(path), load_external_data=False)
    onnx.checker.check_model(graph)
    if len(graph.graph.input) != 1:
        raise RuntimeError(f"ONNX model must have exactly one input; got {len(graph.graph.input)}")
    dimensions = graph.graph.input[0].type.tensor_type.shape.dim
    shape = [int(dimension.dim_value) if dimension.HasField("dim_value") else None for dimension in dimensions]
    if shape != [1, 3, imgsz, imgsz]:
        raise RuntimeError(f"ONNX input must be static batch-1 RGB {imgsz}x{imgsz}; got {shape}")
    if graph.graph.input[0].type.tensor_type.elem_type != onnx.TensorProto.FLOAT:
        raise RuntimeError("ONNX input must use FP32")


def run_model(
    model_path: Path,
    image_path: Path,
    imgsz: int,
    confidence: float,
    iou: float,
    max_det: int,
    label: str,
) -> tuple[dict[str, Any], dict[int, str]]:
    from ultralytics import YOLO

    load_started = time.perf_counter()
    model = YOLO(str(model_path), verbose=False)
    load_ms = (time.perf_counter() - load_started) * 1000
    names = require_segmentation_model(model, label)
    predict_kwargs = {
        "source": str(image_path),
        "imgsz": imgsz,
        "conf": confidence,
        "iou": iou,
        "max_det": max_det,
        "device": "cpu",
        "half": False,
        "batch": 1,
        "rect": False,
        "verbose": False,
    }
    started = time.perf_counter()
    results = model.predict(**predict_kwargs)
    inference_ms = (time.perf_counter() - started) * 1000
    if len(results) != 1:
        raise RuntimeError(f"Expected one result for one image from {label}; got {len(results)}")
    return (
        {
            "model_path": str(model_path),
            "model_sha256": sha256_file(model_path),
            "task": model.task,
            "class_count": len(names),
            "load_ms": round(load_ms, 3),
            "predict_ms": round(inference_ms, 3),
            "detections": detections_from_result(results[0], names),
        },
        names,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--onnx", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.7)
    parser.add_argument("--max-det", type=int, default=300)
    parser.add_argument("--output-json", type=Path, help="Write JSON here; omit to print to stdout")
    return parser.parse_args()


def run_comparison(args: argparse.Namespace) -> dict[str, Any]:
    checkpoint = args.checkpoint.expanduser().resolve()
    onnx_path = args.onnx.expanduser().resolve()
    image = args.image.expanduser().resolve()
    if not checkpoint.is_file() or not onnx_path.is_file() or not image.is_file():
        raise RuntimeError("Checkpoint, ONNX model, and input image must all exist locally")
    if args.imgsz <= 0 or args.max_det <= 0:
        raise RuntimeError("imgsz and max-det must be positive")
    if not 0 <= args.conf <= 1 or not 0 <= args.iou <= 1:
        raise RuntimeError("conf and iou must be between 0 and 1")

    versions = installed_versions()
    manifest_path = onnx_path.with_suffix(onnx_path.suffix + ".json")
    if not manifest_path.is_file():
        raise RuntimeError(f"Export manifest must exist beside ONNX model: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Cannot read export manifest {manifest_path}: {error}") from error
    if not isinstance(manifest, dict):
        raise RuntimeError("Export manifest root must be a JSON object")
    source_metadata = manifest.get("source_checkpoint")
    onnx_metadata = manifest.get("onnx_model")
    if not isinstance(source_metadata, dict) or not isinstance(onnx_metadata, dict):
        raise RuntimeError("Export manifest is missing checkpoint or ONNX metadata")
    if source_metadata.get("sha256") != sha256_file(checkpoint):
        raise RuntimeError("Export manifest source checkpoint SHA-256 does not match --checkpoint")
    if onnx_metadata.get("sha256") != sha256_file(onnx_path):
        raise RuntimeError("Export manifest ONNX SHA-256 does not match --onnx")
    export_settings = manifest.get("export_settings", {})
    if not isinstance(export_settings, dict):
        raise RuntimeError("Export manifest export_settings must be a JSON object")
    if (
        manifest.get("task") != "segment"
        or export_settings.get("batch") != 1
        or export_settings.get("device") != "cpu"
        or export_settings.get("precision") != "FP32"
        or export_settings.get("dynamic") is not False
        or export_settings.get("simplify") is not False
        or export_settings.get("imgsz") != args.imgsz
    ):
        raise RuntimeError("Export manifest task/settings do not match this static CPU FP32 comparison")
    onnx_static_shape(onnx_path, args.imgsz)
    pt_result, pt_names = run_model(
        checkpoint, image, args.imgsz, args.conf, args.iou, args.max_det, "Source checkpoint"
    )
    onnx_result, onnx_names = run_model(
        onnx_path, image, args.imgsz, args.conf, args.iou, args.max_det, "ONNX model"
    )
    if pt_names != onnx_names:
        raise RuntimeError("Source checkpoint and ONNX model class maps differ")
    manifest_classes = manifest.get("classes")
    expected_classes = [{"id": class_id, "name": name} for class_id, name in pt_names.items()]
    if manifest_classes != expected_classes:
        raise RuntimeError("Export manifest class map does not match the source checkpoint")

    from PIL import Image

    with Image.open(image) as source_image:
        image_width, image_height = source_image.size
    return {
        "schema_version": 1,
        "model_scope": MODEL_SCOPE,
        "input": {
            "path": str(image),
            "sha256": sha256_file(image),
            "bytes": image.stat().st_size,
            "width": image_width,
            "height": image_height,
        },
        "export_manifest": {
            "path": str(manifest_path),
            "sha256": sha256_file(manifest_path),
        },
        "settings": {
            "imgsz": args.imgsz,
            "conf": args.conf,
            "iou": args.iou,
            "max_det": args.max_det,
            "batch": 1,
            "device": "cpu",
            "precision": "FP32",
            "half": False,
            "rect": False,
        },
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "packages": versions,
        },
        "results": {"source_pt": pt_result, "exported_onnx": onnx_result},
        "timing_note": (
            "load_ms times YOLO wrapper construction; predict_ms times the first predict call and may include "
            "backend initialization. Wall-clock timings vary by run."
        ),
        "determinism_note": "Detection ordering and numeric precision are normalized for stable JSON structure.",
    }


def main() -> int:
    args = parse_args()
    try:
        result = run_comparison(args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"reference inference failed: {error}", file=sys.stderr)
        return 2
    rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output_json:
        output = args.output_json.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
