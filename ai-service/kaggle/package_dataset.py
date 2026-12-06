"""Build the private Kaggle dataset folder for DCM772 split v2: train and valid ONLY.

The frozen test split never leaves this host. The package is checked against the frozen holdout
and fails closed: if any packaged image (re-hashed from the copied bytes, and again from the
finished zip) matches a holdout page SHA-256, a test-page SHA-256 from the split manifest, or a
test path, the output folder is deleted and the command exits non-zero.

Output folder (upload it with ``kaggle datasets create -p <folder>`` only after owner approval):

    dataset-metadata.json        private dataset metadata (rendered from the template)
    PACKAGE_MANIFEST.json        provenance + SHA-256 of every packaged file
    dcm772-v2-trainval.zip       dcm772-v2-trainval/{data.yaml, train/, valid/}

Inside the zip, each split has ``images/`` (page images), ``labels/`` (YOLO segmentation
rectangle polygons, class 0 = panel, for candidate C1) and ``_annotations.coco.json`` (COCO
boxes in pixels, one category ``panel``, for candidate C2; RF-DETR reads ``train/`` and
``valid/``). Run: ``python ai-service/kaggle/package_dataset.py --split <splits/v2> --output <dir>
--kaggle-user <user>``. Standard library only (plus ``validate_dataset`` from ai-service).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validate_dataset import validate_dataset  # noqa: E402

PACKAGE_KIND = "panel-reader/dcm772-trainval-package"
PACKAGE_SCHEMA_VERSION = 1
ROOT_NAME = "dcm772-v2-trainval"
SPLITS = ("train", "valid")
DATASET_SLUG = "dcm772-v2-trainval"
KAGGLE_USER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")
TEMPLATE = Path(__file__).resolve().parent / "dataset-metadata.template.json"


class LeakError(RuntimeError):
    """A frozen test/holdout page (or test path) would be packaged."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_blocklist(split_root: Path) -> tuple[set[str], dict]:
    """Every SHA-256 that must never be packaged, from the frozen holdout and the split manifest.

    The holdout file must match its recorded ``holdout.json.sha256``, so a silently edited
    holdout cannot shrink the blocklist.
    """
    holdout_path = split_root / "holdout.json"
    recorded = (split_root / "holdout.json.sha256").read_text(encoding="utf-8").split()[0]
    actual = _sha256(holdout_path)
    if actual != recorded:
        raise LeakError(f"holdout.json sha256 {actual} does not match holdout.json.sha256 {recorded}")
    holdout = json.loads(holdout_path.read_text(encoding="utf-8"))
    blocked = set(holdout.get("pageSha256", []))
    for hashes in (holdout.get("testPageStrata") or {}).values():
        blocked.update(hashes)
    for name in ("split-manifest.json", "seg/split-manifest.json", "detect/split-manifest.json"):
        if (split_root / name).is_file():
            manifest = json.loads((split_root / name).read_text(encoding="utf-8"))
            blocked.update(record["sha256"] for record in manifest["images"].values() if record["split"] == "test")
    for image in sorted(split_root.glob("*/test/images/*")):  # the test files themselves, whatever the manifests say
        if image.is_file():
            blocked.add(_sha256(image))
    if not blocked:
        raise LeakError("empty blocklist: refusing to package without a frozen holdout")
    info = {"holdoutSha256": actual, "holdoutName": holdout.get("name"), "holdoutVersion": holdout.get("version"),
            "testGroups": holdout.get("testGroups"), "blockedHashes": len(blocked)}
    return blocked, info


def _coco(records: list[tuple[str, dict]]) -> dict:
    images, annotations = [], []
    for image_id, (name, record) in enumerate(records, 1):
        images.append({"id": image_id, "file_name": f"images/{name}", "width": record["width"], "height": record["height"]})
        for label in record["labels"]:
            x1, y1, x2, y2 = label["pixels"]
            annotations.append({"id": len(annotations) + 1, "image_id": image_id, "category_id": 1,
                                "bbox": [x1, y1, x2 - x1, y2 - y1], "area": (x2 - x1) * (y2 - y1), "iscrowd": 0})
    return {"info": {"description": "DCM772 split v2 panels (class panel); personal use only"},
            "images": images, "annotations": annotations,
            "categories": [{"id": 1, "name": "panel", "supercategory": "panel"}]}


def verify_archive(archive: Path, blocked: set[str], expected: dict[str, str]) -> None:
    """Re-read the finished zip: only train/valid members, exactly the manifest files, no blocked hash."""
    seen = {}
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if member.is_dir():
                continue
            parts = Path(member.filename).parts
            if len(parts) < 2 or parts[0] != ROOT_NAME or ".." in parts:
                raise LeakError(f"unexpected archive member {member.filename!r}")
            relative = "/".join(parts[1:])
            if relative != "data.yaml" and parts[1] not in SPLITS:
                raise LeakError(f"archive member outside train/valid: {member.filename!r}")
            if "test" in parts[1:-1]:
                raise LeakError(f"test path in archive: {member.filename!r}")
            digest = hashlib.sha256(bundle.read(member)).hexdigest()
            if digest in blocked:
                raise LeakError(f"holdout/test page in archive: {member.filename}")
            seen[relative] = digest
    if seen != expected:
        raise LeakError("archive contents differ from PACKAGE_MANIFEST files")


def render_metadata(kaggle_user: str, slug: str = DATASET_SLUG) -> dict:
    if not KAGGLE_USER_PATTERN.match(kaggle_user):
        raise ValueError(f"not a Kaggle username: {kaggle_user!r}")
    document = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    document["id"] = f"{kaggle_user}/{slug}"
    if document.get("isPrivate") is not True:
        raise ValueError("dataset metadata template must keep isPrivate: true")
    return document


def build_package(split_root: Path, output: Path, kaggle_user: str) -> dict:
    split_root, output = Path(split_root).resolve(), Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"refusing to write into non-empty {output}")
    if (split_root / "SUPERSEDED.json").exists():
        raise ValueError(f"{split_root} is superseded; package the current split")
    metadata = render_metadata(kaggle_user)
    blocked, holdout_info = load_blocklist(split_root)
    manifest = json.loads((split_root / "seg" / "split-manifest.json").read_text(encoding="utf-8"))
    staging = output / ROOT_NAME
    try:
        files: dict[str, str] = {}
        counts = {}
        for split in SPLITS:
            records = sorted((key.split("/")[-1], record) for key, record in manifest["images"].items()
                             if record["split"] == split)
            (staging / split / "images").mkdir(parents=True)
            (staging / split / "labels").mkdir(parents=True)
            for name, record in records:
                source = split_root / "seg" / split / "images" / name
                target = staging / split / "images" / name
                shutil.copyfile(source, target)
                digest = _sha256(target)
                if digest != record["sha256"]:
                    raise LeakError(f"{split}/{name}: bytes do not match the split manifest sha256")
                if digest in blocked:
                    raise LeakError(f"{split}/{name} is a frozen holdout/test page")
                label = Path(name).with_suffix(".txt").name
                shutil.copyfile(split_root / "seg" / split / "labels" / label, staging / split / "labels" / label)
            (staging / split / "_annotations.coco.json").write_text(json.dumps(_coco(records)), encoding="utf-8")
            counts[split] = {"images": len(records), "panels": sum(len(r["labels"]) for _, r in records),
                             "clear": sum(r.get("stratum") == "clear" for _, r in records),
                             "ambiguous": sum(r.get("stratum") == "ambiguous" for _, r in records)}
        # The repo's dataset validator (group split, holdout, polygons) on the source, after the
        # package's own leak check so that a leak always reports as LeakError.
        _, errors = validate_dataset(split_root / "seg" / "data.yaml")
        if errors:
            raise ValueError(f"source split fails validate_dataset ({len(errors)} errors), e.g. {errors[0]}")
        (staging / "data.yaml").write_text("path: .\ntrain: train/images\nval: valid/images\nnames:\n  0: panel\n",
                                           encoding="utf-8")
        for path in sorted(p for p in staging.rglob("*") if p.is_file()):
            files[path.relative_to(staging).as_posix()] = _sha256(path)
        archive = output / f"{ROOT_NAME}.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as bundle:
            for relative in sorted(files):
                info = zipfile.ZipInfo(f"{ROOT_NAME}/{relative}", date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                bundle.writestr(info, (staging / relative).read_bytes())
        shutil.rmtree(staging)
        verify_archive(archive, blocked, files)
        package = {
            "kind": PACKAGE_KIND, "schemaVersion": PACKAGE_SCHEMA_VERSION,
            "createdUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "root": ROOT_NAME, "archive": archive.name, "archiveSha256": _sha256(archive),
            "splits": list(SPLITS), "counts": counts, "files": files,
            "source": {"split": str(split_root), "algorithm": manifest.get("algorithm"),
                       "splitManifestSha256": _sha256(split_root / "seg" / "split-manifest.json"),
                       "preregistration": manifest.get("preregistration"),
                       "pageReviewSha256": manifest.get("pageReviewSha256")},
            "leakCheck": {"result": "passed", "checkedFiles": len(files), **holdout_info,
                          "method": "sha256 of copied bytes and of every zip member vs holdout pageSha256, "
                                    "testPageStrata and test records; no test paths"},
            "labels": {"yolo": "train|valid/labels: YOLO segmentation rectangles, class 0 panel",
                       "coco": "train|valid/_annotations.coco.json: pixel boxes, category 1 panel"},
            "licence": "DCM772 images: Digital Comics Museum public-domain scans. DCM772 annotations: no licence stated; "
                       "personal use only (owner decisions 2 and 16). Private dataset; do not publish.",
        }
        (output / "PACKAGE_MANIFEST.json").write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
        (output / "dataset-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        return package
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the private DCM772 v2 train/valid Kaggle dataset folder")
    parser.add_argument("--split", required=True, type=Path, help="DCM772 split directory (splits/v2)")
    parser.add_argument("--output", required=True, type=Path, help="new, empty output folder (outside the repo)")
    parser.add_argument("--kaggle-user", required=True, help="Kaggle username that will own the private dataset")
    arguments = parser.parse_args(argv)
    try:
        package = build_package(arguments.split, arguments.output, arguments.kaggle_user)
    except (LeakError, ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"counts": package["counts"], "archiveSha256": package["archiveSha256"],
                      "leakCheck": package["leakCheck"]["result"], "blockedHashes": package["leakCheck"]["blockedHashes"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
