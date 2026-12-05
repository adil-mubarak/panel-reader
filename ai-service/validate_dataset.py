from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError as error:  # pragma: no cover - depends on the environment
    raise SystemExit(
        "PyYAML is required to read YOLO dataset files. Install requirements-local.txt."
    ) from error


SPLIT_MANIFEST = "split-manifest.json"
CLASS_POLICY = "panel-only/v1"
IMAGE_EXTENSIONS = {".bmp", ".dng", ".jpeg", ".jpg", ".mpo", ".png", ".tif", ".tiff", ".webp"}


@dataclass
class SplitSummary:
    images: int = 0
    negatives: int = 0
    polygons: int = 0


def _label_directory(image_directory: Path) -> Path:
    parts = list(image_directory.parts)
    indices = [index for index, part in enumerate(parts) if part == "images"]
    if not indices:
        raise ValueError(f"image directory must contain an 'images' path component: {image_directory}")
    parts[indices[-1]] = "labels"
    return Path(*parts)


def _names(value: object) -> dict[int, str]:
    if isinstance(value, list):
        return {index: str(name) for index, name in enumerate(value)}
    if isinstance(value, dict):
        try:
            return {int(index): str(name) for index, name in value.items()}
        except (TypeError, ValueError) as error:
            raise ValueError("names keys must be integer class IDs") from error
    raise ValueError("names must be a list or mapping")


def _polygon_error(tokens: list[str], names: dict[int, str]) -> str | None:
    if len(tokens) == 5:
        return "object-detection label has 5 tokens; export YOLO segmentation labels"
    if len(tokens) < 7 or len(tokens) % 2 == 0:
        return "segmentation label requires a class and at least 3 XY point pairs"
    try:
        class_id = int(tokens[0])
    except ValueError:
        return "class ID must be an integer"
    if class_id not in names:
        return f"unknown class ID {class_id}"
    try:
        coordinates = [float(value) for value in tokens[1:]]
    except ValueError:
        return "coordinates must be numbers"
    if any(not math.isfinite(value) for value in coordinates):
        return "coordinates must be finite"
    if any(value < 0 or value > 1 for value in coordinates):
        return "coordinates must be normalized to the range 0..1"
    points = list(zip(coordinates[::2], coordinates[1::2]))
    if len(set(points)) != len(points):
        return "polygon contains duplicate points"
    area = abs(sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])
    )) / 2
    if area <= 1e-12:
        return "polygon has zero area (degenerate or collinear points)"
    return None


def validate_dataset(data_path: str | Path) -> tuple[dict[str, SplitSummary], list[str]]:
    source = Path(data_path).expanduser().resolve()
    errors: list[str] = []
    summaries: dict[str, SplitSummary] = {}
    if not source.is_file():
        return summaries, [f"dataset YAML not found: {source}"]
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        return summaries, [f"cannot read dataset YAML: {error}"]
    if not isinstance(document, dict):
        return summaries, ["dataset YAML must contain a mapping"]
    try:
        names = _names(document.get("names"))
    except ValueError as error:
        names = {}
        errors.append(str(error))
    if names.get(0) != "panel":
        errors.append("class 0 must be named 'panel'")
    if names and names != {0: "panel"}:
        errors.append("dataset must contain exactly one class: 0: panel")

    configured_root = document.get("path", ".")
    if not isinstance(configured_root, str) or not configured_root.strip():
        errors.append("path must be a non-empty string")
        root = source.parent
    else:
        root = Path(configured_root).expanduser()
        if not root.is_absolute():
            root = source.parent / root
        root = root.resolve()
    if not root.is_dir():
        errors.append(f"dataset path does not exist: {root}")

    split_images: dict[str, list[Path]] = {}
    for split in ("train", "val", "test"):
        configured = document.get(split)
        if configured is None:
            if split in {"train", "val"}:
                errors.append(f"missing required split: {split}")
            continue
        if not isinstance(configured, str) or not configured.strip():
            errors.append(f"{split} must be a non-empty image directory path")
            continue
        image_directory = Path(configured)
        if not image_directory.is_absolute():
            image_directory = root / image_directory
        image_directory = image_directory.resolve()
        summary = summaries.setdefault(split, SplitSummary())
        if not image_directory.is_dir():
            errors.append(f"{split} image directory does not exist: {image_directory}")
            continue
        try:
            label_directory = _label_directory(image_directory)
        except ValueError as error:
            errors.append(f"{split}: {error}")
            continue
        images = sorted(path for path in image_directory.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS)
        summary.images = len(images)
        split_images[split] = images
        if not images:
            errors.append(f"{split} contains no supported images: {image_directory}")
        for image in images:
            relative = image.relative_to(image_directory).with_suffix(".txt")
            label = label_directory / relative
            if not label.exists():
                summary.negatives += 1
                continue
            if not label.is_file():
                errors.append(f"{split}: label is not a file: {label}")
                continue
            try:
                contents = label.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                errors.append(f"{split}: cannot read {label}: {error}")
                continue
            if not contents.strip():
                summary.negatives += 1
                continue
            lines = contents.splitlines()
            for line_number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                problem = _polygon_error(line.split(), names)
                if problem:
                    errors.append(f"{split}: {label}:{line_number}: {problem}")
                else:
                    summary.polygons += 1
        if label_directory.is_dir():
            image_stems = {image.relative_to(image_directory).with_suffix("") for image in images}
            for label in label_directory.rglob("*.txt"):
                relative = label.relative_to(label_directory).with_suffix("")
                if relative not in image_stems:
                    errors.append(f"{split}: label has no matching image: {label}")
    errors.extend(leakage_errors(root, split_images))
    return summaries, errors


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def leakage_errors(root: Path, split_images: dict[str, list[Path]]) -> list[str]:
    """Report cross-split leakage.

    Always: byte-identical image files in more than one split (any dataset, any source).
    When the dataset root holds a split-manifest.json from prepare_approved_export.py: every
    image must be recorded, no group (comic or mapped series) may appear in two splits, every
    source export must use classPolicy panel-only/v1 with panel-only label provenance, and with a
    frozen holdout no holdout page may be in train/val and the test groups must equal the pinned
    groups. Re-encoded or resized near-duplicates are not detected.
    """
    errors: list[str] = []
    by_digest: dict[str, list[tuple[str, Path]]] = {}
    digest_of: dict[Path, str] = {}
    for split, images in split_images.items():
        for image in images:
            try:
                digest_of[image] = _sha256_file(image)
                by_digest.setdefault(digest_of[image], []).append((split, image))
            except OSError as error:
                errors.append(f"{split}: cannot read {image}: {error}")
    for digest, entries in sorted(by_digest.items()):
        splits = sorted({split for split, _ in entries})
        if len(splits) > 1:
            paths = ", ".join(f"{split}:{image.name}" for split, image in entries)
            errors.append(f"leakage: byte-identical image (sha256 {digest[:12]}) in splits {', '.join(splits)}: {paths}")

    manifest_path = root / SPLIT_MANIFEST
    if not manifest_path.is_file():
        return errors
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return errors + [f"leakage: cannot read {manifest_path}: {error}"]
    if not isinstance(manifest, dict):
        return errors + [f"leakage: {manifest_path} must contain a JSON object"]
    records = manifest.get("images")
    if manifest.get("splitLevel") != "group":
        return errors + [
            f"leakage: {manifest_path} records a page-level (legacy) split, which can put pages of one "
            "comic in several splits; re-run prepare_approved_export.py to make a group split"
        ]
    if not isinstance(records, dict):
        return errors + [f"leakage: {manifest_path} has no per-image group records"]
    sources = manifest.get("sourceExports")
    if not isinstance(sources, list) or not sources or any(
        not isinstance(source, dict) or source.get("classPolicy") != CLASS_POLICY for source in sources
    ):
        errors.append(
            f"labels: {manifest_path} was built from an export without classPolicy {CLASS_POLICY} "
            "(pre-v2 exports label non-panel frames as panels); re-export and re-run prepare_approved_export.py"
        )
    holdout = manifest.get("holdout")
    blocked: set[str] = set()
    pinned: set[str] | None = None
    if holdout is not None:
        if not isinstance(holdout, dict) or not isinstance(holdout.get("pageSha256"), list) \
                or not isinstance(holdout.get("testGroups"), list):
            errors.append(f"leakage: {manifest_path} has a malformed holdout record")
        else:
            blocked = {str(digest) for digest in holdout["pageSha256"]}
            pinned = {str(group) for group in holdout["testGroups"]}
    group_splits: dict[str, set[str]] = {}
    for split, images in split_images.items():
        for image in images:
            try:
                key = image.relative_to(root).as_posix()
            except ValueError:
                key = image.as_posix()
            if split != "test" and digest_of.get(image) in blocked:
                errors.append(f"leakage: {split} image {key} is a holdout page ({holdout.get('name')} v{holdout.get('version')})")
            record = records.get(key)
            group = record.get("group") if isinstance(record, dict) else None
            if not isinstance(group, str) or not group:
                errors.append(f"leakage: {split} image is not recorded with a group in {SPLIT_MANIFEST}: {key}")
                continue
            labels = record.get("labels")
            if not isinstance(labels, list) or any(
                not isinstance(label, dict) or label.get("frameType") != "panel" for label in labels
            ):
                errors.append(f"labels: {key} has missing or non-panel label provenance in {SPLIT_MANIFEST}")
            group_splits.setdefault(group, set()).add(split)
    for group, splits in sorted(group_splits.items()):
        if len(splits) > 1:
            errors.append(f"leakage: group {group} has images in splits {', '.join(sorted(splits))}")
    if pinned is not None:
        test_groups = {group for group, splits in group_splits.items() if "test" in splits}
        if test_groups != pinned:
            errors.append(
                f"leakage: test groups {sorted(test_groups)} differ from the frozen holdout testGroups {sorted(pinned)}"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a YOLO instance-segmentation dataset")
    parser.add_argument("--data", required=True, help="path to the YOLO dataset YAML")
    arguments = parser.parse_args(argv)
    summaries, errors = validate_dataset(arguments.data)
    for split in ("train", "val", "test"):
        if split in summaries:
            value = summaries[split]
            print(f"{split}: images={value.images} negative_images={value.negatives} polygons={value.polygons}")
    print(f"errors={len(errors)}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
