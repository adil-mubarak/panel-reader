"""Split Panel Reader approved-page YOLO exports into a leakage-free training dataset.

Pages are assigned to train/valid/test by *group* (a series key, a caller-defined group via
--group-map, or the comic export as a fallback), never page by page, so no group contributes
pages to more than one split. A --holdout file pins a frozen test set and blocks known
evaluation pages from train/valid. Only export manifest v2 (classPolicy panel-only/v1) is
accepted. See docs/phases/phase-3/DATASET_SPLIT_SPEC.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import sys
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

import yaml

SPLIT_MANIFEST = "split-manifest.json"
SPLIT_MANIFEST_SCHEMA_VERSION = 3
SPLIT_ALGORITHM = "sorted-groups/seeded-shuffle/greedy-fill-valid-then-test/v1"
SPLITS = ("train", "valid", "test")
MIN_EXPORT_SCHEMA_VERSION = 2
CLASS_POLICY = "panel-only/v1"
HOLDOUT_SCHEMA_VERSION = 1
GROUP_KEY_WARNING = "comicId is not a title key; multi-volume titles may leak"
# Limits for untrusted export ZIPs; per-file and total limits mirror the Go importer.
MAX_ZIP_ENTRIES = 20_000
MAX_ENTRY_BYTES = 100 << 20
MAX_TOTAL_BYTES = 4 << 30
MAX_HOLDOUT_BYTES = 64 << 20
GROUP_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_group_id(value: object, origin: str) -> str:
    if not isinstance(value, str) or not GROUP_ID_PATTERN.fullmatch(value) or ".." in value:
        raise ValueError(f"{origin} must be 1-128 characters of letters, digits, '_', '-', or '.': {value!r}")
    return value


def _check_sha256(value: object, origin: str) -> str:
    if not isinstance(value, str) or not SHA256_PATTERN.fullmatch(value):
        raise ValueError(f"{origin} must be a lowercase hex SHA-256: {value!r}")
    return value


def _load_group_map(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read group map {path}: {error}") from error
    if not isinstance(document, dict) or not document:
        raise ValueError("group map must be a non-empty JSON object of comicId -> group ID")
    return {
        _check_group_id(comic, "group map comicId"): _check_group_id(group, f"group for {comic}")
        for comic, group in document.items()
    }


def load_holdout(path: Path | None) -> dict | None:
    """Read a frozen-holdout file.

    Format (schemaVersion 1):
      {"schemaVersion": 1, "name": "BJ-v1", "version": "1",
       "testGroups": [group IDs pinned to test], "pageSha256": [page hashes never allowed in train/valid]}
    """
    if path is None:
        return None
    path = Path(path).expanduser().resolve()
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ValueError(f"cannot read holdout file {path}: {error}") from error
    if len(raw) > MAX_HOLDOUT_BYTES:
        raise ValueError(f"holdout file exceeds {MAX_HOLDOUT_BYTES} bytes: {path}")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"holdout file is not valid JSON: {error}") from error
    if not isinstance(document, dict) or document.get("schemaVersion") != HOLDOUT_SCHEMA_VERSION:
        raise ValueError(f"holdout file must be a JSON object with schemaVersion {HOLDOUT_SCHEMA_VERSION}")
    name, version = document.get("name"), document.get("version")
    if not isinstance(name, str) or not name.strip() or not isinstance(version, str) or not version.strip():
        raise ValueError("holdout file needs non-empty string 'name' and 'version' (a versioned frozen set)")
    groups, hashes = document.get("testGroups", []), document.get("pageSha256", [])
    if not isinstance(groups, list) or not isinstance(hashes, list):
        raise ValueError("holdout testGroups and pageSha256 must be lists")
    groups = [_check_group_id(group, "holdout test group") for group in groups]
    hashes = [_check_sha256(digest, "holdout pageSha256 entry") for digest in hashes]
    if len(set(groups)) != len(groups) or len(set(hashes)) != len(hashes):
        raise ValueError("holdout testGroups and pageSha256 must not contain duplicates")
    if not groups and not hashes:
        raise ValueError("holdout file must list testGroups and/or pageSha256")
    return {
        "path": str(path),
        "sha256": _sha256(raw),
        "name": name,
        "version": version,
        "testGroups": sorted(groups),
        "pageSha256": sorted(hashes),
    }


def _manifest_pages(source: Path, manifest: dict) -> dict[str, dict]:
    """Validate manifest v2 page entries (defense in depth on top of the Go export)."""
    pages = manifest.get("pages")
    if not isinstance(pages, list):
        raise ValueError(f"{source.name}: manifest pages must be a list")
    by_image: dict[str, dict] = {}
    for entry in pages:
        if not isinstance(entry, dict) or not isinstance(entry.get("image"), str):
            raise ValueError(f"{source.name}: every manifest page needs an 'image' path")
        image = entry["image"]
        if image in by_image:
            raise ValueError(f"{source.name}: manifest lists {image} twice")
        if entry.get("reviewStatus") != "approved":
            raise ValueError(f"{source.name}: {image} has reviewStatus {entry.get('reviewStatus')!r}; only approved pages may be used")
        orientation = entry.get("orientation")
        if isinstance(orientation, bool) or orientation != 1:
            raise ValueError(f"{source.name}: {image} has orientation {orientation!r}; only orientation 1 is accepted")
        _check_sha256(entry.get("sha256"), f"{source.name}: {image} sha256")
        labels = entry.get("labels")
        if not isinstance(labels, list) or not all(isinstance(label, dict) for label in labels):
            raise ValueError(f"{source.name}: {image} needs a 'labels' provenance list")
        for label in labels:
            if label.get("frameType") != "panel":
                raise ValueError(
                    f"{source.name}: {image} has a label with frameType {label.get('frameType')!r}; "
                    f"classPolicy {CLASS_POLICY} allows only panel"
                )
        by_image[image] = entry
    return by_image


def _read_export(source: Path) -> dict:
    """Read one export ZIP (untrusted): identity, page digests, and label provenance."""
    if not source.is_file():
        raise ValueError(f"export ZIP not found: {source}")
    zip_digest = hashlib.sha256()
    with source.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            zip_digest.update(block)
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"{source.name}: too many ZIP entries ({len(infos)} > {MAX_ZIP_ENTRIES})")
        total = 0
        for info in infos:
            parts = PurePosixPath(info.filename).parts
            if info.filename.startswith("/") or ".." in parts or "\\" in info.filename:
                raise ValueError(f"{source.name}: unsafe ZIP entry name {info.filename!r}")
            if info.file_size > MAX_ENTRY_BYTES:
                raise ValueError(f"{source.name}: entry {info.filename!r} exceeds {MAX_ENTRY_BYTES} bytes")
            total += info.file_size
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"{source.name}: export expands beyond {MAX_TOTAL_BYTES} bytes")
        names = {info.filename for info in infos}
        if "manifest.json" not in names:
            raise ValueError(f"{source.name}: export has no manifest.json (truncated export, or no comic identity)")
        manifest = json.loads(archive.read("manifest.json"))
        if not isinstance(manifest, dict):
            raise ValueError(f"{source.name}: manifest.json must be a JSON object")
        version = manifest.get("schemaVersion")
        if isinstance(version, bool) or not isinstance(version, int) or version < MIN_EXPORT_SCHEMA_VERSION:
            raise ValueError(
                f"{source.name}: export manifest schemaVersion {version!r} is not supported; re-export with "
                f"schemaVersion >= {MIN_EXPORT_SCHEMA_VERSION} (older exports label non-panel frames as panels)"
            )
        if manifest.get("classPolicy") != CLASS_POLICY:
            raise ValueError(f"{source.name}: export classPolicy {manifest.get('classPolicy')!r} is not {CLASS_POLICY!r}")
        if manifest.get("format") != "yolo":
            raise ValueError(f"{source.name}: expected a YOLO export, got format {manifest.get('format')!r}")
        comic_id = _check_group_id(manifest.get("comicId"), f"{source.name}: manifest comicId")
        content_sha = _check_sha256(manifest.get("contentSha256"), f"{source.name}: manifest contentSha256")
        series_key = manifest.get("seriesKey")
        if series_key is not None:
            series_key = _check_group_id(series_key, f"{source.name}: manifest seriesKey (use --group-map to override)")
        entries = _manifest_pages(source, manifest)
        images = sorted(name for name in names if name.startswith("images/") and not name.endswith("/"))
        if not images and entries:
            raise ValueError(f"{source.name}: export contains no images")
        if set(images) != set(entries):
            missing = sorted(set(entries) - set(images))
            unlisted = sorted(set(images) - set(entries))
            raise ValueError(f"{source.name}: images and manifest pages differ (missing: {missing}, unlisted: {unlisted})")
        pages = []
        seen_stems: set[str] = set()
        for image in images:
            path = PurePosixPath(image)
            if len(path.parts) != 2:
                raise ValueError(f"{source.name}: nested image path is not supported: {image}")
            if path.stem in seen_stems:
                raise ValueError(f"{source.name}: two images share the label stem {path.stem!r}")
            seen_stems.add(path.stem)
            label = f"labels/{path.stem}.txt"
            if label not in names:
                raise ValueError(f"{source.name}: missing label for {image}")
            entry = entries[image]
            digest = _sha256(archive.read(image))
            if digest != entry["sha256"]:
                raise ValueError(f"{source.name}: {image} bytes do not match its manifest sha256")
            line_numbers = [
                number for number, line in enumerate(archive.read(label).decode("utf-8").splitlines(), 1) if line.strip()
            ]
            if len(line_numbers) != len(entry["labels"]):
                raise ValueError(
                    f"{source.name}: {label} has {len(line_numbers)} label lines but the manifest lists "
                    f"{len(entry['labels'])} provenance entries"
                )
            for number, provenance in zip(line_numbers, entry["labels"]):
                line = provenance.get("line")
                if isinstance(line, bool) or line != number:
                    raise ValueError(
                        f"{source.name}: {label} provenance line {line!r} does not match label line {number} (1-based)"
                    )
            pages.append({"image": image, "label": label, "sha256": digest, "entry": entry})
    return {
        "path": source,
        "sha256": zip_digest.hexdigest(),
        "comicId": comic_id,
        "contentSha256": content_sha,
        "seriesKey": series_key,
        "manifest": manifest,
        "pages": pages,
    }


def assign_groups(
    group_pages: dict[str, int],
    seed: int,
    val_fraction: float,
    test_fraction: float,
    pinned_test: Sequence[str] | None = None,
) -> dict[str, list[str]]:
    """Deterministically assign whole groups to splits.

    Without pinned_test: groups are sorted by ID, shuffled with random.Random(seed), then valid is
    filled until it holds at least round(total * val_fraction) pages (minimum one group), then
    test likewise (skipped when test_fraction is 0); every remaining group is train.

    With pinned_test (a frozen holdout): those groups are the test split and are never shuffled;
    only the remaining groups are shuffled, and they fill valid and train only.
    """
    if not 0 < val_fraction < 1 or not 0 <= test_fraction < 1 or val_fraction + test_fraction >= 1:
        raise ValueError("fractions must satisfy 0 < val < 1, 0 <= test < 1, and val + test < 1")
    pinned = sorted(set(pinned_test or ()))
    if pinned and test_fraction > 0:
        raise ValueError("with a frozen holdout the test split is the pinned groups; use test_fraction 0")
    missing = sorted(set(pinned) - set(group_pages))
    if missing:
        raise ValueError(
            f"holdout test group(s) not among the given exports: {', '.join(missing)}; "
            "a frozen test set must be supplied in full"
        )
    held_out = ("valid", "test") if test_fraction > 0 else ("valid",)
    required = len(held_out) + 1
    groups = sorted(set(group_pages) - set(pinned))
    if len(groups) < required:
        pinned_note = f" (not counting {len(pinned)} pinned holdout group(s))" if pinned else ""
        raise ValueError(
            f"a group split needs at least {required} distinct groups (comics) for "
            f"{' + '.join(('train',) + held_out)}{pinned_note}; found {len(groups)}: {', '.join(groups) or 'none'}. "
            "Export approved pages from more comics"
            + (", or pass --test-fraction 0 to omit the test split." if test_fraction > 0 else ".")
        )
    order = list(groups)
    random.Random(seed).shuffle(order)
    total = sum(group_pages[group] for group in groups)
    assignment: dict[str, list[str]] = {split: [] for split in SPLITS}
    cursor = 0
    for split, fraction in (("valid", val_fraction), ("test", test_fraction)):
        if split not in held_out:
            continue
        target = max(1, round(total * fraction))
        pages = 0
        while cursor < len(order) and (not assignment[split] or pages < target):
            # Always leave at least one group for each later split.
            if assignment[split] and len(order) - cursor <= required - 1 - held_out.index(split):
                break
            assignment[split].append(order[cursor])
            pages += group_pages[order[cursor]]
            cursor += 1
    assignment["train"] = order[cursor:]
    if not assignment["train"]:
        raise ValueError("group split left no groups for training; add more comics or lower the held-out fractions")
    result = {split: sorted(assignment[split]) for split in ("train",) + held_out}
    if pinned:
        result["test"] = pinned
    return result


def _prepare_output(output: Path) -> None:
    """Refuse to delete anything that is not a previously prepared dataset."""
    if not output.exists():
        return
    if not output.is_dir():
        raise ValueError(f"output exists and is not a directory: {output}")
    if any(output.iterdir()):
        if not (output / SPLIT_MANIFEST).is_file():
            raise ValueError(
                f"output directory is not empty and is not a prepared dataset (no {SPLIT_MANIFEST}): {output}"
            )
        shutil.rmtree(output)


def prepare(
    source: Path | Sequence[Path],
    output: Path,
    seed: int = 42,
    val_fraction: float = 0.1,
    test_fraction: float = 0.1,
    group_map: Path | None = None,
    holdout: Path | None = None,
) -> dict[str, int]:
    sources = [source] if isinstance(source, (str, Path)) else list(source)
    if not sources:
        raise ValueError("at least one export ZIP is required")
    sources = [Path(path).expanduser().resolve() for path in sources]
    output = Path(output).expanduser().resolve()
    mapping = _load_group_map(group_map)
    frozen = load_holdout(holdout)
    if frozen and test_fraction > 0:
        raise ValueError(
            "with --holdout the test split is fixed by the holdout testGroups; pass --test-fraction 0"
        )

    exports = [_read_export(path) for path in sources]
    seen_zip: dict[str, Path] = {}
    seen_comic: dict[str, Path] = {}
    for export in exports:
        if export["sha256"] in seen_zip:
            raise ValueError(f"the same export ZIP was given twice: {seen_zip[export['sha256']]} and {export['path']}")
        if export["comicId"] in seen_comic:
            raise ValueError(f"two exports have comicId {export['comicId']}: {seen_comic[export['comicId']]} and {export['path']}")
        seen_zip[export["sha256"]] = export["path"]
        seen_comic[export["comicId"]] = export["path"]
        if export["comicId"] in mapping:
            export["group"], export["groupSource"] = mapping[export["comicId"]], "group-map"
        elif export["seriesKey"] is not None:
            export["group"], export["groupSource"] = export["seriesKey"], "seriesKey"
        else:
            export["group"], export["groupSource"] = export["comicId"], "comicId"
    unused = sorted(set(mapping) - set(seen_comic))
    if unused:
        raise ValueError(f"group map names comicIds that are not in the given exports: {', '.join(unused)}")

    # The same comic content (e.g. one archive imported twice) must stay in one group.
    content_groups: dict[str, set[str]] = {}
    for export in exports:
        content_groups.setdefault(export["contentSha256"], set()).add(export["group"])
    for digest, groups in sorted(content_groups.items()):
        if len(groups) > 1:
            raise ValueError(
                f"exports with the same contentSha256 ({digest[:12]}) are in different groups "
                f"({' & '.join(sorted(groups))}); merge them into one group with --group-map"
            )
    # Byte-identical pages in different groups would leak.
    image_groups: dict[str, set[str]] = {}
    for export in exports:
        for page in export["pages"]:
            image_groups.setdefault(page["sha256"], set()).add(export["group"])
    shared = {digest: groups for digest, groups in image_groups.items() if len(groups) > 1}
    if shared:
        pairs = sorted({" & ".join(sorted(groups)) for groups in shared.values()})
        raise ValueError(
            f"{len(shared)} byte-identical page image(s) appear in different groups ({'; '.join(pairs)}); "
            "merge those comics into one group with --group-map"
        )

    warnings: list[str] = []
    for export in exports:
        if not export["pages"]:
            reasons = sorted({str(item.get("reason")) for item in export["manifest"].get("skippedPages", []) if isinstance(item, dict)})
            warnings.append(
                f"export {export['comicId']} has no exported pages (skipped: {', '.join(reasons) or 'none listed'}); "
                "it contributes nothing to any split"
            )
    group_pages: dict[str, int] = {}
    for export in exports:
        if export["pages"]:
            group_pages[export["group"]] = group_pages.get(export["group"], 0) + len(export["pages"])
    assignment = assign_groups(
        group_pages, seed, val_fraction, test_fraction, frozen["testGroups"] if frozen else None
    )
    split_of = {group: split for split, groups in assignment.items() for group in groups}

    if frozen and frozen["pageSha256"]:
        blocked = set(frozen["pageSha256"])
        leaks = sorted(
            f"{split_of[export['group']]}:{export['comicId']}:{PurePosixPath(page['image']).name}"
            for export in exports
            for page in export["pages"]
            if page["sha256"] in blocked and split_of[export["group"]] != "test"
        )
        if leaks:
            raise ValueError(
                f"{len(leaks)} page(s) listed in holdout {frozen['name']} v{frozen['version']} would enter "
                f"train/valid: {', '.join(leaks[:10])}{' …' if len(leaks) > 10 else ''}"
            )

    comic_grouped = sorted(
        export["comicId"] for export in exports if export["groupSource"] == "comicId" and export["pages"]
    )
    if comic_grouped:
        warnings.append(f"{GROUP_KEY_WARNING} (grouped by comicId: {', '.join(comic_grouped)})")

    _prepare_output(output)
    images_record: dict[str, dict[str, object]] = {}
    used_splits = tuple(split for split in SPLITS if split in assignment)
    counts = {split: 0 for split in used_splits}
    for split in used_splits:
        (output / split / "images").mkdir(parents=True, exist_ok=True)
        (output / split / "labels").mkdir(parents=True, exist_ok=True)
    for export in exports:
        if not export["pages"]:
            continue
        split = split_of[export["group"]]
        with zipfile.ZipFile(export["path"]) as archive:
            for page in export["pages"]:
                image = PurePosixPath(page["image"])
                # Prefix with the comicId so pages from different comics never collide.
                image_name = f"{export['comicId']}__{image.name}"
                label_name = f"{export['comicId']}__{image.stem}.txt"
                (output / split / "images" / image_name).write_bytes(archive.read(page["image"]))
                (output / split / "labels" / label_name).write_bytes(archive.read(page["label"]))
                entry = page["entry"]
                images_record[f"{split}/images/{image_name}"] = {
                    "group": export["group"],
                    "comicId": export["comicId"],
                    "sourceImage": page["image"],
                    "sha256": page["sha256"],
                    "page": entry.get("page"),
                    "reviewStatus": entry.get("reviewStatus"),
                    "orientation": entry.get("orientation"),
                    "revision": entry.get("revision"),
                    "mediaType": entry.get("mediaType"),
                    "excludedFrames": entry.get("excludedFrames"),
                    "labels": entry["labels"],
                }
                counts[split] += 1

    data: dict[str, object] = {"path": str(output), "train": "train/images", "val": "valid/images"}
    if "test" in assignment:
        data["test"] = "test/images"
    data["names"] = {0: "panel"}
    (output / "data.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    total = sum(counts.values())
    group_sources = sorted({export["groupSource"] for export in exports if export["pages"]})
    provenance = {
        "schemaVersion": SPLIT_MANIFEST_SCHEMA_VERSION,
        "splitLevel": "group",
        "groupKey": group_sources[0] if len(group_sources) == 1 else "mixed",
        "groupKeyWarning": GROUP_KEY_WARNING if comic_grouped else None,
        "warnings": warnings,
        "algorithm": SPLIT_ALGORITHM,
        "seed": seed,
        "requestedFractions": {"valid": val_fraction, "test": test_fraction},
        "actualFractions": {split: round(count / total, 6) for split, count in counts.items()},
        "counts": counts,
        "groups": assignment,
        "groupPageCounts": dict(sorted(group_pages.items())),
        "groupMap": mapping,
        "holdout": frozen,
        "sourceExports": [
            {
                "path": str(export["path"]),
                "sha256": export["sha256"],
                "comicId": export["comicId"],
                "group": export["group"] if export["pages"] else None,
                "groupSource": export["groupSource"],
                "pages": len(export["pages"]),
                "schemaVersion": export["manifest"]["schemaVersion"],
                "classPolicy": export["manifest"]["classPolicy"],
                "contentSha256": export["contentSha256"],
                "seriesKey": export["seriesKey"],
                "title": export["manifest"].get("title"),
                "contentType": export["manifest"].get("contentType"),
                "readingDirection": export["manifest"].get("readingDirection"),
                "skippedPages": export["manifest"].get("skippedPages", []),
                "exportManifest": export["manifest"],
            }
            for export in exports
        ],
        "images": dict(sorted(images_record.items())),
    }
    (output / SPLIT_MANIFEST).write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Split Panel Reader YOLO exports (manifest v2) into a training dataset by group, never by page"
    )
    parser.add_argument("--source", required=True, type=Path, action="append",
                        help="export ZIP; repeat once per comic (at least 3 groups, or 2 with --test-fraction 0)")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--val-fraction", type=float, default=0.1)
    parser.add_argument("--test-fraction", type=float, default=0.1)
    parser.add_argument("--group-map", type=Path,
                        help="JSON object mapping comicId to a group ID (e.g. a series) kept in one split")
    parser.add_argument("--holdout", type=Path,
                        help="frozen holdout JSON: testGroups pinned to test and pageSha256 never allowed in "
                             "train/valid (requires --test-fraction 0)")
    arguments = parser.parse_args(argv)
    try:
        counts = prepare(arguments.source, arguments.output, arguments.seed,
                         arguments.val_fraction, arguments.test_fraction, arguments.group_map, arguments.holdout)
    except (OSError, ValueError, zipfile.BadZipFile, json.JSONDecodeError, UnicodeDecodeError) as error:
        parser.error(str(error))
    print(" ".join(f"{split}={count}" for split, count in counts.items()))
    print(f"dataset={arguments.output.expanduser().resolve() / 'data.yaml'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
