#!/usr/bin/env python3
"""Run deterministic CPU reference inference for forkger/manga-panel-rfdetr.

The model is a manga-oriented detector fine-tuned on Manga109-s. Retain its
NOTICE and the required Manga109-s attribution when redistributing converted
weights or publishing results. This runner never downloads model files.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


MANIFEST_PATH = (
    Path(__file__).resolve().parents[2]
    / "frontend"
    / "public"
    / "models"
    / "manga-panel-rfdetr.v1.json"
)
IMAGE_SIZE = 576


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Cannot read model manifest {path}: {error}") from error
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise RuntimeError("Model manifest must be a schema_version 1 JSON object")
    if manifest.get("model_id") != "forkger/manga-panel-rfdetr":
        raise RuntimeError("Unexpected model_id in manifest")
    return manifest


def verify_model(model_path: Path, manifest: dict[str, Any]) -> str:
    if not model_path.is_file():
        raise RuntimeError(f"Model file must exist locally: {model_path}")
    expected = manifest.get("source", {}).get("sha256")
    if not isinstance(expected, str) or len(expected) != 64:
        raise RuntimeError("Manifest does not contain a valid model SHA-256")
    actual = sha256_file(model_path)
    if actual.lower() != expected.lower():
        raise RuntimeError(f"Model SHA-256 mismatch: expected {expected}, got {actual}")
    return actual


def preprocess_image(image_path: Path, manifest: dict[str, Any]) -> tuple[np.ndarray, tuple[int, int]]:
    input_spec = manifest.get("input", {})
    preprocessing = input_spec.get("preprocessing", {})
    if (
        input_spec.get("shape") != [1, 3, IMAGE_SIZE, IMAGE_SIZE]
        or input_spec.get("name") != "input"
        or input_spec.get("dtype") != "float32"
        or input_spec.get("color_space") != "RGB"
        or preprocessing.get("resize") != [IMAGE_SIZE, IMAGE_SIZE]
        or preprocessing.get("resize_mode") != "stretch"
        or preprocessing.get("letterbox") is not False
    ):
        raise RuntimeError("Manifest input/preprocessing contract is unsupported")

    try:
        with Image.open(image_path) as image:
            original_width, original_height = image.size
            if original_width <= 0 or original_height <= 0:
                raise RuntimeError("Input image has invalid dimensions")
            resized = image.convert("RGB").resize(
                (IMAGE_SIZE, IMAGE_SIZE),
                resample=Image.Resampling.BILINEAR,
            )
            pixels = np.asarray(resized, dtype=np.float32) / np.float32(255.0)
    except OSError as error:
        raise RuntimeError(f"Cannot decode image {image_path}: {error}") from error

    mean = np.asarray(preprocessing.get("mean"), dtype=np.float32).reshape(1, 1, 3)
    std = np.asarray(preprocessing.get("std"), dtype=np.float32).reshape(1, 1, 3)
    if mean.shape != (1, 1, 3) or std.shape != (1, 1, 3) or np.any(std <= 0):
        raise RuntimeError("Manifest ImageNet mean/std must each have three finite values")
    if not np.all(np.isfinite(mean)) or not np.all(np.isfinite(std)):
        raise RuntimeError("Manifest ImageNet mean/std values must be finite")
    chw = np.transpose((pixels - mean) / std, (2, 0, 1))
    tensor = np.ascontiguousarray(chw[np.newaxis, ...], dtype=np.float32)
    if tensor.shape != (1, 3, IMAGE_SIZE, IMAGE_SIZE):
        raise RuntimeError(f"Preprocessed tensor has unexpected shape {tensor.shape}")
    return tensor, (original_width, original_height)


def validate_session_contract(session: Any, manifest: dict[str, Any]) -> None:
    input_spec = manifest["input"]
    inputs = session.get_inputs()
    if len(inputs) != 1:
        raise RuntimeError(f"Expected exactly one ONNX input, found {len(inputs)}")
    node = inputs[0]
    if node.name != input_spec["name"] or list(node.shape) != input_spec["shape"] or node.type != "tensor(float)":
        raise RuntimeError(
            f"ONNX input mismatch: got name={node.name!r}, shape={node.shape!r}, type={node.type!r}"
        )

    expected_outputs = manifest["outputs"]
    outputs = session.get_outputs()
    actual_by_name = {node.name: node for node in outputs}
    expected_names = [output["name"] for output in expected_outputs]
    if set(actual_by_name) != set(expected_names):
        raise RuntimeError(f"ONNX output names mismatch: expected {expected_names}, got {sorted(actual_by_name)}")
    for expected in expected_outputs:
        node = actual_by_name[expected["name"]]
        if list(node.shape) != expected["shape"] or node.type != "tensor(float)":
            raise RuntimeError(
                f"ONNX output mismatch for {node.name}: got shape={node.shape!r}, type={node.type!r}"
            )


def stable_sigmoid(value: float) -> float:
    if value >= 0:
        exp_value = math.exp(-value)
        return 1.0 / (1.0 + exp_value)
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def decode_panel_detections(
    boxes: np.ndarray,
    logits: np.ndarray,
    manifest: dict[str, Any],
) -> list[dict[str, Any]]:
    box_spec = next((item for item in manifest["outputs"] if item["name"] == "dets"), None)
    label_spec = next((item for item in manifest["outputs"] if item["name"] == "labels"), None)
    if box_spec is None or label_spec is None:
        raise RuntimeError("Manifest must define dets and labels outputs")
    expected_boxes = box_spec["shape"][1:]
    expected_logits = label_spec["shape"][1:]
    if boxes.shape != tuple(expected_boxes) or logits.shape != tuple(expected_logits):
        raise RuntimeError(f"Unexpected output shapes: dets={boxes.shape}, labels={logits.shape}")
    if not np.all(np.isfinite(boxes)) or not np.all(np.isfinite(logits)):
        raise RuntimeError("Model outputs contain non-finite values")

    decoding = manifest.get("decoding", {})
    class_id = decoding.get("target_class_id")
    threshold = decoding.get("threshold")
    if class_id != 1 or not isinstance(threshold, (float, int)) or not 0 <= threshold <= 1:
        raise RuntimeError("Manifest panel decoding must define class channel 1 and a [0, 1] threshold")
    class_specs = {item["id"]: item for item in manifest.get("classes", [])}
    if class_id not in class_specs or class_specs[class_id].get("name") != "panel":
        raise RuntimeError("Manifest class channel 1 must be named panel")

    detections: list[dict[str, Any]] = []
    for query_index, raw_box in enumerate(boxes):
        cx, cy, width, height = (float(value) for value in raw_box)
        score = stable_sigmoid(float(logits[query_index, class_id]))
        if score < float(threshold) or width <= 0 or height <= 0:
            continue
        x0 = min(1.0, max(0.0, float(cx - width / 2)))
        y0 = min(1.0, max(0.0, float(cy - height / 2)))
        x1 = min(1.0, max(0.0, float(cx + width / 2)))
        y1 = min(1.0, max(0.0, float(cy + height / 2)))
        if x1 <= x0 or y1 <= y0:
            continue
        detections.append(
            {
                "query_index": query_index,
                "class_id": class_id,
                "class_name": "panel",
                "score": round(score, 8),
                "box_xyxy": [round(x0, 8), round(y0, 8), round(x1, 8), round(y1, 8)],
            }
        )
    detections.sort(key=lambda detection: (-detection["score"], detection["query_index"]))
    return detections


def create_cpu_session(model_path: Path, manifest: dict[str, Any]) -> Any:
    import onnxruntime as ort

    runtime_spec = manifest.get("runtime", {})
    if runtime_spec.get("execution_provider") != "CPUExecutionProvider":
        raise RuntimeError("Only CPUExecutionProvider is supported by this reference runner")
    if runtime_spec.get("execution_mode") != "ORT_SEQUENTIAL":
        raise RuntimeError("Only ORT_SEQUENTIAL execution is supported by this reference runner")
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = int(runtime_spec.get("intra_op_num_threads", 1))
    options.inter_op_num_threads = int(runtime_spec.get("inter_op_num_threads", 1))
    return ort.InferenceSession(
        str(model_path),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )


def run_reference(
    model_path: Path,
    image_path: Path,
    manifest_path: Path = MANIFEST_PATH,
    session_factory: Any = None,
) -> dict[str, Any]:
    model_path = model_path.expanduser().resolve()
    image_path = image_path.expanduser().resolve()
    if not image_path.is_file():
        raise RuntimeError(f"Image must exist locally: {image_path}")
    manifest = load_manifest(manifest_path)
    model_hash = verify_model(model_path, manifest)
    tensor, (original_width, original_height) = preprocess_image(image_path, manifest)
    session = (session_factory or create_cpu_session)(model_path, manifest)
    validate_session_contract(session, manifest)

    output_names = [output["name"] for output in manifest["outputs"]]
    outputs = session.run(output_names, {manifest["input"]["name"]: tensor})
    if len(outputs) != 2:
        raise RuntimeError(f"Expected two ONNX outputs, got {len(outputs)}")
    output_map = dict(zip(output_names, outputs))
    boxes = np.asarray(output_map["dets"], dtype=np.float32)
    logits = np.asarray(output_map["labels"], dtype=np.float32)
    if boxes.shape != (1, 300, 4) or logits.shape != (1, 300, 5):
        raise RuntimeError(f"Unexpected batched ONNX outputs: dets={boxes.shape}, labels={logits.shape}")

    detections = decode_panel_detections(boxes[0], logits[0], manifest)
    return {
        "schema_version": 1,
        "model": {
            "id": manifest["model_id"],
            "sha256": model_hash,
            "file_commit": manifest["source"]["file_commit"],
        },
        "input_image": {
            "name": image_path.name,
            "sha256": sha256_file(image_path),
            "width": original_width,
            "height": original_height,
        },
        "settings": {
            "input_name": manifest["input"]["name"],
            "input_shape": manifest["input"]["shape"],
            "resize_mode": "stretch",
            "resize_resample": "bilinear",
            "panel_threshold": manifest["decoding"]["threshold"],
            "nms": False,
            "execution_provider": manifest["runtime"]["execution_provider"],
            "execution_mode": manifest["runtime"]["execution_mode"],
            "intra_op_num_threads": manifest["runtime"]["intra_op_num_threads"],
            "inter_op_num_threads": manifest["runtime"]["inter_op_num_threads"],
        },
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "pillow": importlib.metadata.version("Pillow"),
            "onnxruntime": importlib.metadata.version("onnxruntime"),
        },
        "detections": detections,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Local ONNX file; no download is attempted")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--output", type=Path, help="Write JSON here; otherwise print to stdout")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = run_reference(args.model, args.image, args.manifest)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"reference inference failed: {error}", file=sys.stderr)
        return 2
    rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
