#!/usr/bin/env python3
"""Export the local YOLO11 segmentation checkpoint to a static CPU ONNX model.

This is a browser-inference POC utility. The supplied checkpoint is a generic
COCO base with unverified provenance, not a Panel Reader comic-panel model.
Do not redistribute the checkpoint or represent its output as panel detection.
The script requires all dependencies to be preinstalled at the pinned versions;
it does not download model weights or install packages.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any


EXPECTED_VERSIONS = {
    "torch": "2.7.1+cpu",
    "torchvision": "0.22.1+cpu",
    "ultralytics": "8.3.176",
    "onnx": "1.17.0",
    "onnxruntime": "1.22.1",
}
EXPECTED_PYTHON = (3, 12)
MODEL_SCOPE = {
    "label": "generic COCO base checkpoint; not a Panel Reader comic-panel model",
    "provenance": "unverified; classification is based on local checkpoint metadata",
    "panel_accuracy_claimed": False,
    "redistribution": "do not redistribute checkpoint weights",
}
DEFAULT_CHECKPOINT = Path(__file__).resolve().parents[3] / "yolo11n-seg.pt"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "artifacts" / "yolo11n-seg.onnx"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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
        raise RuntimeError(
            "Pinned POC dependencies are required; install them before running this script. "
            "No packages were installed. " + "; ".join(mismatches)
        )
    return versions


def normalize_names(names: Any) -> dict[int, str]:
    if isinstance(names, (list, tuple)):
        normalized = {index: str(name) for index, name in enumerate(names)}
    elif isinstance(names, dict):
        try:
            normalized = {int(class_id): str(name) for class_id, name in names.items()}
        except (TypeError, ValueError) as error:
            raise RuntimeError("Model class IDs must be integers") from error
    else:
        raise RuntimeError("Model has no usable class-name mapping")

    if len(normalized) != len(names):
        raise RuntimeError("Model class IDs collide after integer normalization")
    if not normalized or sorted(normalized) != list(range(len(normalized))):
        raise RuntimeError("Model class IDs are empty, sparse, or ambiguous")
    if any(not name.strip() for name in normalized.values()):
        raise RuntimeError("Model contains an empty class name")
    folded_names = [name.casefold() for name in normalized.values()]
    if len(folded_names) != len(set(folded_names)):
        raise RuntimeError("Model class names are not unique")
    return {class_id: normalized[class_id] for class_id in sorted(normalized)}


def require_segmentation_model(model: Any, label: str) -> dict[int, str]:
    task = getattr(model, "task", None)
    if task != "segment":
        raise RuntimeError(
            f"{label} task must be explicitly identifiable as 'segment'; got {task!r}. "
            "Unknown, ambiguous, and non-segmentation tasks are rejected."
        )
    return normalize_names(getattr(model, "names", None))


def onnx_tensor_metadata(value_info: Any, onnx_module: Any) -> dict[str, Any]:
    shape: list[int | str | None] = []
    for dimension in value_info.type.tensor_type.shape.dim:
        if dimension.dim_param:
            shape.append(dimension.dim_param)
        elif dimension.HasField("dim_value"):
            shape.append(int(dimension.dim_value))
        else:
            shape.append(None)
    data_type = onnx_module.TensorProto.DataType.Name(value_info.type.tensor_type.elem_type)
    return {"name": value_info.name, "shape": shape, "dtype": data_type}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--imgsz", type=int, default=640, help="Square static input side; checkpoint metadata is 640")
    parser.add_argument("--opset", type=int, default=17)
    parser.add_argument("--overwrite", action="store_true", help="Replace existing ONNX and manifest files")
    return parser.parse_args()


def export(args: argparse.Namespace) -> Path:
    checkpoint = args.checkpoint.expanduser().resolve()
    output = args.output.expanduser().resolve()
    manifest_path = output.with_suffix(output.suffix + ".json")

    if not checkpoint.is_file():
        raise RuntimeError(f"Checkpoint must already exist locally: {checkpoint}")
    if checkpoint == output:
        raise RuntimeError("Output path must differ from the source checkpoint")
    if output.suffix.lower() != ".onnx":
        raise RuntimeError("Output path must end in .onnx")
    if args.imgsz <= 0 or args.opset <= 0:
        raise RuntimeError("imgsz and opset must be positive integers")
    if (output.exists() or manifest_path.exists()) and not args.overwrite:
        raise RuntimeError(
            f"Output already exists: {output} or {manifest_path}; pass --overwrite to replace it"
        )

    versions = installed_versions()
    source_hash = sha256_file(checkpoint)
    output.parent.mkdir(parents=True, exist_ok=True)

    # Ultralytics writes ONNX beside its input checkpoint. Export a temporary
    # copy so --output controls the final location without touching the source.
    with tempfile.TemporaryDirectory(prefix="panel-reader-onnx-", dir=output.parent) as temp_dir:
        temp_checkpoint = Path(temp_dir) / checkpoint.name
        shutil.copy2(checkpoint, temp_checkpoint)
        if sha256_file(temp_checkpoint) != source_hash:
            raise RuntimeError("Temporary checkpoint copy failed SHA-256 verification")

        from ultralytics import YOLO

        model = YOLO(str(temp_checkpoint), verbose=False)
        names = require_segmentation_model(model, "Source checkpoint")
        generated = model.export(
            format="onnx",
            imgsz=args.imgsz,
            opset=args.opset,
            batch=1,
            device="cpu",
            half=False,
            dynamic=False,
            simplify=False,
        )
        generated_path = Path(generated).resolve()
        if not generated_path.is_file():
            raise RuntimeError(f"Ultralytics did not create an ONNX file at {generated_path}")

        import onnx

        graph = onnx.load(str(generated_path), load_external_data=False)
        onnx.checker.check_model(graph)
        graph_inputs = [onnx_tensor_metadata(value, onnx) for value in graph.graph.input]
        graph_outputs = [onnx_tensor_metadata(value, onnx) for value in graph.graph.output]
        if not graph_inputs or not graph_outputs:
            raise RuntimeError("Exported ONNX graph has no declared inputs or outputs")
        if len(graph_inputs) != 1 or graph_inputs[0]["shape"] != [1, 3, args.imgsz, args.imgsz]:
            raise RuntimeError(
                "Exported ONNX graph is not a static batch-1 square image model at the requested imgsz: "
                f"{graph_inputs}"
            )
        if graph_inputs[0]["dtype"] != "FLOAT":
            raise RuntimeError(f"Expected FP32 ONNX input, got {graph_inputs[0]['dtype']}")

        shutil.copy2(generated_path, output)

    if sha256_file(checkpoint) != source_hash:
        raise RuntimeError("Source checkpoint changed during export")

    manifest = {
        "schema_version": 1,
        "model_scope": MODEL_SCOPE,
        "task": "segment",
        "classes": [{"id": class_id, "name": name} for class_id, name in names.items()],
        "source_checkpoint": {
            "path": str(checkpoint),
            "sha256": source_hash,
            "bytes": checkpoint.stat().st_size,
        },
        "onnx_model": {
            "path": str(output),
            "sha256": sha256_file(output),
            "bytes": output.stat().st_size,
        },
        "export_settings": {
            "format": "onnx",
            "imgsz": args.imgsz,
            "opset": args.opset,
            "batch": 1,
            "device": "cpu",
            "precision": "FP32",
            "half": False,
            "dynamic": False,
            "simplify": False,
        },
        "exporter_versions": {
            "ultralytics": versions["ultralytics"],
            "torch": versions["torch"],
            "torchvision": versions["torchvision"],
            "onnx": versions["onnx"],
        },
        "runtime_versions": {
            "python": sys.version.split()[0],
            "onnxruntime": versions["onnxruntime"],
        },
        "onnx_graph": {"inputs": graph_inputs, "outputs": graph_outputs},
    }
    temp_manifest = manifest_path.with_suffix(manifest_path.suffix + ".tmp")
    temp_manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp_manifest, manifest_path)
    print(f"ONNX model: {output} ({manifest['onnx_model']['bytes']} bytes)")
    print(f"Manifest: {manifest_path}")
    print(f"Model scope: {MODEL_SCOPE['label']}; do not redistribute checkpoint weights")
    return output


def main() -> int:
    args = parse_args()
    try:
        export(args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"export failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
