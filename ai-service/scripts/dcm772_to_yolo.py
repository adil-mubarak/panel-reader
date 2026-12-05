"""Convert DCM772 panel ground truth to YOLO (class 0 = panel) with a frozen, book-grouped split.

DCM772 (Nguyen, Rigaud, Burie, J. Imaging 4(7):89, 2018) ships one ``groundtruth/<book>/<page>.txt``
per page, one ``class_id x1 y1 x2 y2`` line per axis-aligned box, in absolute pixels of the page
image (the authors' annotation tool stores ``int(canvas / ratio)`` corner coordinates, top-left
origin). Class 8 is ``panel``; every other class (characters, faces, undocumented 0 and 3) is
ignored. Page images come from a separate tree ``images/<book>/<page>.<ext>``.

Outputs, under ``--output``:

* ``detect/``: Ultralytics detection labels ``0 cx cy w h`` (normalized).
* ``seg/``: Ultralytics segmentation labels, one 4-point rectangle polygon per panel, which is what
  ``validate_dataset.py`` and ``train.py`` consume.
* ``holdout.json`` (+ ``.sha256``): the frozen test set, compatible with
  ``prepare_approved_export.py --holdout``; ``holdout-hashonly.json`` is the same blocklist with no
  pinned groups, for app exports that must never contain DCM772 test pages.
* ``split-manifest.json`` in the output root and in each format root, plus ``audit/`` overlays.

The split is by group (a book, or a series of books, see ``DEFAULT_GROUP_MAP``). The test set is
chosen once, by a seeded and stratified procedure, before any model is run, and is then frozen:
re-running into an existing output requires ``--holdout`` with the recorded file, which pins the
same test groups and refuses changed test pages. No network access, no model inference.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DCM_PANEL_CLASS = 8
DEFAULT_SEEDS = {"v1": 20261206, "v2": 20261207}
DEFAULT_SEED = DEFAULT_SEEDS["v1"]
SPLIT_ALGORITHMS = {
    "v1": "dcm772/eligible-groups/density-tertiles/seeded-sample/v1",
    "v2": "dcm772/eligible-groups/density-tertiles/seeded-round-robin-accept-skip/v2",
}
SPLIT_ALGORITHM = SPLIT_ALGORITHMS["v1"]
# v2 test-set constraints (owner decision 18)
V2_TEST_SHARE = (0.20, 0.30)
V2_MIN_TEST_GROUPS = 5
V2_MIN_TEST_PAGES = 100
V2_TERTILE_CAP = 2
V2_MAX_ATTEMPTS = 100
AMBIGUOUS_FLAGS = {"characters_outside_panels"}  # owner decision 19
SUPERSEDED_MARKER = "SUPERSEDED.json"
MANIFEST_SCHEMA_VERSION = 1
HOLDOUT_SCHEMA_VERSION = 1
CLASS_POLICY = "panel-only/v1"
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")  # preference order on equal fit
MAX_ANNOTATION_BYTES = 1 << 20
MAX_PAGE_PIXELS = 60_000_000
EXIF_ORIENTATION_TAG = 0x0112
REVIEW_CATEGORIES = {"negative", "missing_panels", "unboxed_splash", "ambiguous"}
EXCLUDED_CATEGORIES = REVIEW_CATEGORIES - {"negative"}
SPLITS = ("train", "valid", "test")
# Several DCM772 folders are parts of one newspaper strip; splitting them apart would leak.
DEFAULT_GROUP_MAP = {
    "Wash_Tubbs_19430802_19431002": "Wash_Tubbs",
    "Wash_Tubbs_19440127_19440401": "Wash_Tubbs",
    "Wash_Tubbs_19440904_19441208": "Wash_Tubbs",
    "Ben_Webster_Sunday_F_story_1936_7": "Ben_Webster_Sunday",
    "Ben_Webster_Sunday_G_story_1937": "Ben_Webster_Sunday",
}
GROUP_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def slug(value: str) -> str:
    """File-system and group-ID safe form of a DCM book or page name."""
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.")
    text = re.sub(r"\.{2,}", ".", text)
    if not text or not GROUP_ID_PATTERN.match(text):
        raise ValueError(f"cannot derive a safe identifier from {value!r}")
    return text


def parse_annotation(text: str, source: str = "<annotation>") -> list[tuple[int, int, int, int, int]]:
    """Parse ``class_id x1 y1 x2 y2`` lines (integers); blank lines are ignored."""
    rows = []
    for number, line in enumerate(text.splitlines(), 1):
        tokens = line.split()
        if not tokens:
            continue
        if len(tokens) != 5 or not all(re.fullmatch(r"-?\d+", token) for token in tokens):
            raise ValueError(f"{source}:{number}: expected 'class_id x1 y1 x2 y2' integers, got {line.strip()!r}")
        class_id, x1, y1, x2, y2 = (int(token) for token in tokens)
        rows.append((class_id, x1, y1, x2, y2))
    return rows


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _image_header(path: Path) -> tuple[int, int, str]:
    """Size and format without decoding pixels; rejects rotated or oversized pages."""
    with Image.open(path) as image:
        width, height = image.size
        orientation = image.getexif().get(EXIF_ORIENTATION_TAG, 1)
        image_format = image.format or ""
    if orientation != 1:
        raise ValueError(f"{path}: EXIF orientation {orientation} is not supported (labels are in stored pixels)")
    if width <= 0 or height <= 0 or width * height > MAX_PAGE_PIXELS:
        raise ValueError(f"{path}: unsupported page size {width}x{height}")
    return width, height, image_format


def find_image(book_directory: Path, stem: str, rows: list[tuple[int, int, int, int, int]]) -> tuple[Path, int, int]:
    """Pick the page image the ground truth was drawn on.

    Candidates share the stem (or, if none does, the stem with dots removed, e.g. image
    ``no.5_`` for GT ``no5_``). When several exist (Ben Webster ships a ``.jpg`` and a 4x ``.png``),
    the smallest image that contains every box wins: a 4x upscale also contains the boxes, but the
    annotation tool wrote coordinates of the image it displayed, and boxes reach the far edges of
    only that one.
    """
    files = [path for path in sorted(book_directory.iterdir()) if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS]
    candidates = [path for path in files if path.stem == stem]
    if not candidates:
        candidates = [path for path in files if path.stem.replace(".", "") == stem]
        if len({path.stem for path in candidates}) > 1:
            raise ValueError(f"{book_directory.name}/{stem}: ambiguous image match {[path.name for path in candidates]}")
    if not candidates:
        raise ValueError(f"{book_directory.name}/{stem}: no page image found")
    max_x = max((row[3] for row in rows), default=0)
    max_y = max((row[4] for row in rows), default=0)
    fitting = []
    for path in candidates:
        width, height, _ = _image_header(path)
        if max_x <= width and max_y <= height:
            fitting.append((width * height, IMAGE_EXTENSIONS.index(path.suffix.lower()), path, width, height))
    if not fitting:
        raise ValueError(f"{book_directory.name}/{stem}: boxes reach {max_x}x{max_y}, outside every candidate image")
    _, _, path, width, height = min(fitting)
    return path, width, height


def panel_boxes(rows: list[tuple[int, int, int, int, int]], width: int, height: int, source: str) -> list[dict]:
    """Class-8 boxes, validated and normalized to [0, 1]; other classes are dropped."""
    boxes = []
    for class_id, x1, y1, x2, y2 in rows:
        if class_id != DCM_PANEL_CLASS:
            continue
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            raise ValueError(f"{source}: panel box {x1} {y1} {x2} {y2} is inverted, empty or outside {width}x{height}")
        boxes.append({
            "pixels": [x1, y1, x2, y2],
            "normalized": [round(x1 / width, 6), round(y1 / height, 6), round(x2 / width, 6), round(y2 / height, 6)],
        })
    return boxes


def detect_line(box: list[float]) -> str:
    x1, y1, x2, y2 = box
    return f"0 {(x1 + x2) / 2:.6f} {(y1 + y2) / 2:.6f} {x2 - x1:.6f} {y2 - y1:.6f}"


def seg_line(box: list[float]) -> str:
    x1, y1, x2, y2 = box
    return f"0 {x1:.6f} {y1:.6f} {x2:.6f} {y1:.6f} {x2:.6f} {y2:.6f} {x1:.6f} {y2:.6f}"


@dataclass
class Page:
    book: str
    stem: str
    group: str
    image: Path
    sha256: str
    width: int
    height: int
    panels: list[dict]
    other_boxes: int
    flags: list[str] = field(default_factory=list)
    review: dict | None = None

    @property
    def key(self) -> str:
        return f"{self.book}/{self.stem}"

    @property
    def output_name(self) -> str:
        return f"{slug(self.book)}__{slug(self.stem)}{self.image.suffix.lower()}"

    @property
    def stratum(self) -> str:
        """``ambiguous`` for pages with unboxed unframed art (D3), else ``clear`` (decision 19)."""
        return "ambiguous" if AMBIGUOUS_FLAGS & set(self.flags) else "clear"

    @property
    def excluded(self) -> bool:
        return bool(self.review and self.review["category"] in EXCLUDED_CATEGORIES)


def _characters_outside_panels(rows: list[tuple[int, int, int, int, int]]) -> bool:
    panels = [row[1:] for row in rows if row[0] == DCM_PANEL_CLASS]
    characters = [row[1:] for row in rows if row[0] in (1, 4, 5, 6)]
    if not panels:
        return False
    for x1, y1, x2, y2 in characters:
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        if not any(p[0] <= cx <= p[2] and p[1] <= cy <= p[3] for p in panels):
            return True
    return False


def scan(annotations: Path, images: Path, group_map: dict[str, str] | None = None) -> list[Page]:
    """Read every GT page and match its image. Groups default to the book, merged by ``group_map``."""
    group_map = DEFAULT_GROUP_MAP if group_map is None else group_map
    pages = []
    for book_directory in sorted(path for path in annotations.iterdir() if path.is_dir()):
        book = book_directory.name
        image_directory = images / book
        if not image_directory.is_dir():
            raise ValueError(f"no image directory for book {book!r}")
        group = slug(group_map.get(book, book))
        for annotation in sorted(book_directory.iterdir()):
            if annotation.suffix != ".txt" or not annotation.is_file():
                continue
            if annotation.stat().st_size > MAX_ANNOTATION_BYTES:
                raise ValueError(f"{annotation}: annotation file is too large")
            source = f"{book}/{annotation.name}"
            rows = parse_annotation(annotation.read_text(encoding="utf-8"), source)
            image, width, height = find_image(image_directory, annotation.stem, rows)
            panels = panel_boxes(rows, width, height, source)
            page = Page(book, annotation.stem, group, image, _sha256_file(image), width, height, panels,
                        sum(1 for row in rows if row[0] != DCM_PANEL_CLASS))
            if not rows:
                page.flags.append("empty_annotation")
            elif not panels:
                page.flags.append("no_panel_boxes")
            if _characters_outside_panels(rows):
                page.flags.append("characters_outside_panels")
            pages.append(page)
    if not pages:
        raise ValueError(f"no annotation files under {annotations}")
    names = [page.output_name for page in pages]
    if len(set(names)) != len(names):
        raise ValueError("page names collide after slugging")
    owners: dict[str, set[str]] = {}
    for page in pages:
        owners.setdefault(page.sha256, set()).add(page.group)
    shared = {digest: groups for digest, groups in owners.items() if len(groups) > 1}
    if shared:
        raise ValueError(f"byte-identical pages in different groups: {sorted(sorted(g) for g in shared.values())}")
    return pages


def load_page_review(path: Path, pages: list[Page]) -> str:
    """Attach the manual review of panel-less pages; return the review file's sha256.

    Format: {"schemaVersion": 1, "pages": [{"book", "page", "category", "note"}]}. Every page with no
    panel box must be reviewed, because DCM772 also has pages whose panels were never annotated;
    only ``negative`` pages are kept (as background images).
    """
    raw = Path(path).read_bytes()
    document = json.loads(raw)
    if not isinstance(document, dict) or document.get("schemaVersion") != 1 or not isinstance(document.get("pages"), list):
        raise ValueError("page review must be {'schemaVersion': 1, 'pages': [...]}")
    by_key = {page.key: page for page in pages}
    seen = set()
    for entry in document["pages"]:
        if not isinstance(entry, dict) or entry.get("category") not in REVIEW_CATEGORIES:
            raise ValueError(f"page review entry needs a category in {sorted(REVIEW_CATEGORIES)}: {entry!r}")
        key = f"{entry.get('book')}/{entry.get('page')}"
        if key not in by_key:
            raise ValueError(f"page review names an unknown page: {key}")
        if key in seen:
            raise ValueError(f"page review lists {key} twice")
        if entry["category"] == "negative" and by_key[key].panels:
            raise ValueError(f"page review marks {key} negative but it has panel boxes")
        seen.add(key)
        by_key[key].review = {"category": entry["category"], "note": str(entry.get("note", ""))}
    unreviewed = sorted(page.key for page in pages if not page.panels and page.review is None)
    if unreviewed:
        raise ValueError(f"{len(unreviewed)} panel-less page(s) are not in the page review: {unreviewed[:5]}")
    return hashlib.sha256(raw).hexdigest()


def group_table(pages: list[Page]) -> dict[str, dict]:
    table: dict[str, dict] = {}
    for page in pages:
        row = table.setdefault(page.group, {"books": set(), "pages": 0, "panels": 0, "excluded": 0})
        row["books"].add(page.book)
        if page.excluded:
            row["excluded"] += 1
            continue
        row["pages"] += 1
        row["panels"] += len(page.panels)
    for row in table.values():
        row["books"] = sorted(row["books"])
        row["density"] = round(row["panels"] / row["pages"], 4) if row["pages"] else 0.0
    return table


def _tertiles(groups: list[str], table: dict[str, dict]) -> list[list[str]]:
    ordered = sorted(groups, key=lambda group: (table[group]["density"], group))
    size, extra = divmod(len(ordered), 3)
    strata, start = [], 0
    for index in range(3):
        end = start + size + (1 if index < extra else 0)
        strata.append(ordered[start:end])
        start = end
    return strata


def _allocate(total: int, strata: list[list[str]]) -> list[int]:
    counts = [total // 3 + (1 if index < total % 3 else 0) for index in range(3)]
    if any(count > len(stratum) for count, stratum in zip(counts, strata)):
        raise ValueError(f"cannot draw {counts} groups from strata of sizes {[len(s) for s in strata]}")
    return counts


def select_split(table: dict[str, dict], seed: int, test_groups: int, val_groups: int, min_eval_pages: int,
                 pinned_test: list[str] | None = None, procedure: str = "v1") -> tuple[dict[str, list[str]], dict]:
    """Assign whole groups to splits.

    Groups with fewer than ``min_eval_pages`` kept pages always train. The eligible groups are sorted
    by panel density (panels per kept page, ties by ID) and cut into three tertiles; test draws
    ``test_groups`` split as evenly as possible over the tertiles with ``random.Random(seed)``, then
    valid draws ``val_groups`` the same way from what is left. With ``pinned_test`` (a frozen holdout)
    the test groups are taken as given and only valid is drawn. ``procedure="v2"`` replaces the test
    draw by ``draw_test_v2`` (page-share bounds); valid is drawn the same way in both. Test and valid use separate seeded
    generators, so a frozen re-run on the same data draws the same valid groups.
    """
    test_rng, valid_rng = random.Random(f"{seed}:test"), random.Random(f"{seed}:valid")
    eligible = sorted(group for group, row in table.items() if row["pages"] >= min_eval_pages)
    strata = _tertiles(eligible, table)
    record = {"eligible": eligible, "strata": strata, "minEvalPages": min_eval_pages}
    if pinned_test is not None:
        missing = sorted(set(pinned_test) - set(table))
        if missing:
            raise ValueError(f"frozen test groups are not in the data: {missing}")
        test = sorted(pinned_test)
        record["testSource"] = "frozen holdout"
    elif procedure == "v2":
        test, record["testDraw"] = draw_test_v2(table, strata, seed)
        record["testSource"] = "pre-registered v2 accept/skip draw"
    else:
        test = []
        for stratum, count in zip(strata, _allocate(test_groups, strata)):
            test.extend(test_rng.sample(sorted(stratum), count))
        test.sort()
        record["testSource"] = "seeded stratified draw"
    remaining = [[group for group in stratum if group not in test] for stratum in strata]
    valid = []
    for stratum, count in zip(remaining, _allocate(val_groups, remaining)):
        valid.extend(valid_rng.sample(sorted(stratum), count))
    valid.sort()
    train = sorted(group for group in table if group not in test and group not in valid)
    return {"train": train, "valid": valid, "test": test}, record


def draw_test_v2(table: dict[str, dict], strata: list[list[str]], seed: int, *,
                 share: tuple[float, float] | None = None, min_groups: int | None = None,
                 min_pages: int | None = None, tertile_cap: int | None = None,
                 max_attempts: int | None = None) -> tuple[list[str], dict]:
    """Pre-registered v2 test draw (owner decision 18).

    K = kept pages over all groups; the test set must hold between ``max(min_pages, ceil(share[0]*K))``
    and ``floor(share[1]*K)`` kept pages and at least ``min_groups`` groups. Attempt a = 1, 2, ...:
      1. shuffle each density tertile (low, mid, high) with ``random.Random(f"{seed}:test:attempt{a}")``;
      2. interleave them round-robin (low[0], mid[0], high[0], low[1], ...) into one candidate order;
      3. walk the order: SKIP a group whose tertile already has ``tertile_cap`` test groups or whose pages
         would push the total above the upper bound; otherwise ACCEPT it; STOP as soon as the test set
         has at least ``min_groups`` groups and at least the lower bound of pages.
    The first attempt that stops is the draw; if none of ``max_attempts`` does, nothing is drawn. With
    ``min_groups`` 5 and a cap of 2, every tertile contributes at least one group.
    """
    share = V2_TEST_SHARE if share is None else share
    min_groups = V2_MIN_TEST_GROUPS if min_groups is None else min_groups
    min_pages = V2_MIN_TEST_PAGES if min_pages is None else min_pages
    tertile_cap = V2_TERTILE_CAP if tertile_cap is None else tertile_cap
    max_attempts = V2_MAX_ATTEMPTS if max_attempts is None else max_attempts
    total = sum(row["pages"] for row in table.values())
    lower = max(min_pages, math.ceil(share[0] * total))
    upper = math.floor(share[1] * total)
    tertile_of = {group: index for index, stratum in enumerate(strata) for group in stratum}
    for attempt in range(1, max_attempts + 1):
        rng = random.Random(f"{seed}:test:attempt{attempt}")
        orders = [rng.sample(sorted(stratum), len(stratum)) for stratum in strata]
        sequence = [order[i] for i in range(max(map(len, orders), default=0)) for order in orders if i < len(order)]
        chosen, pages, per_tertile, steps = [], 0, [0, 0, 0], []
        for group in sequence:
            if per_tertile[tertile_of[group]] >= tertile_cap:
                steps.append([group, "skip: tertile cap"])
                continue
            if pages + table[group]["pages"] > upper:
                steps.append([group, "skip: page cap"])
                continue
            chosen.append(group)
            pages += table[group]["pages"]
            per_tertile[tertile_of[group]] += 1
            steps.append([group, "accept"])
            if len(chosen) >= min_groups and pages >= lower:
                record = {"attempt": attempt, "candidateOrder": sequence, "steps": steps, "keptPagesTotal": total,
                          "pageBounds": [lower, upper], "testPages": pages, "testShare": round(pages / total, 4),
                          "perTertile": per_tertile, "rules": {"share": list(share), "minGroups": min_groups,
                          "minPages": min_pages, "tertileCap": tertile_cap, "maxAttempts": max_attempts}}
                return sorted(chosen), record
    raise ValueError(f"no feasible v2 test draw in {max_attempts} attempts (bounds {lower}-{upper} pages)")


def _check_holdout(path: Path) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    document = json.loads(raw)
    if not isinstance(document, dict) or document.get("schemaVersion") != HOLDOUT_SCHEMA_VERSION:
        raise ValueError(f"holdout must have schemaVersion {HOLDOUT_SCHEMA_VERSION}")
    groups, hashes = document.get("testGroups"), document.get("pageSha256")
    if not isinstance(groups, list) or not groups or not all(isinstance(g, str) and GROUP_ID_PATTERN.match(g) for g in groups):
        raise ValueError("a DCM772 holdout needs a non-empty testGroups list of group IDs")
    if not isinstance(hashes, list) or not all(isinstance(h, str) and SHA256_PATTERN.match(h) for h in hashes):
        raise ValueError("holdout pageSha256 must be a list of lowercase SHA-256 hex strings")
    return document, hashlib.sha256(raw).hexdigest()


def audit_selection(pages: list[Page], fraction: float, seed: int) -> list[Page]:
    """About ``fraction`` of the kept test pages, allocated to groups by largest remainder (each
    group at least one page), sampled with ``random.Random(seed)``."""
    by_group: dict[str, list[Page]] = {}
    for page in pages:
        by_group.setdefault(page.group, []).append(page)
    if not by_group:
        return []
    total = max(len(by_group), round(fraction * len(pages)))
    quotas = {group: fraction * len(items) for group, items in by_group.items()}
    counts = {group: max(1, math.floor(quota)) for group, quota in quotas.items()}
    for group in sorted(by_group, key=lambda g: (-(quotas[g] - math.floor(quotas[g])), g)):
        if sum(counts.values()) >= total:
            break
        if counts[group] < len(by_group[group]):
            counts[group] += 1
    rng = random.Random(seed)
    chosen = []
    for group in sorted(by_group):
        items = sorted(by_group[group], key=lambda page: page.key)
        chosen.extend(rng.sample(items, min(counts[group], len(items))))
    return sorted(chosen, key=lambda page: page.key)


def render_overlay(page: Page, destination: Path, label: str, height: int = 1400) -> None:
    """Page with numbered panel boxes (number = label line) and a header naming the page."""
    with Image.open(page.image) as source:
        source.draft("RGB", (round(page.width * height / page.height), height))
        image = source.convert("RGB")
    scale = height / page.height
    image = image.resize((max(1, round(page.width * scale)), height))
    header = 34
    canvas = Image.new("RGB", (image.width, height + header), "white")
    canvas.paste(image, (0, header))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=22)
    draw.text((6, 5), f"{label}  {page.key}  panels={len(page.panels)}", fill=(0, 0, 0), font=font)
    for number, box in enumerate(page.panels, 1):
        x1, y1, x2, y2 = (value * scale for value in box["pixels"])
        draw.rectangle([x1, y1 + header, x2, y2 + header], outline=(230, 0, 0), width=3)
        text = str(number)
        left, top, right, bottom = draw.textbbox((x1 + 4, y1 + header + 4), text, font=font)
        draw.rectangle([left - 3, top - 2, right + 3, bottom + 2], fill=(230, 0, 0))
        draw.text((x1 + 4, y1 + header + 4), text, fill=(255, 255, 255), font=font)
    canvas.save(destination, "PNG", optimize=True)


def _prepare_output(output: Path) -> None:
    if output.exists():
        if not output.is_dir():
            raise ValueError(f"output is not a directory: {output}")
        prepared = (output / "split-manifest.json").is_file() or (output / "holdout.json").is_file()
        if any(output.iterdir()) and not prepared:
            raise ValueError(f"refusing to replace non-empty {output}: it is not a prepared DCM772 split")
        for name in ("detect", "seg", "audit"):
            if (output / name).exists():
                shutil.rmtree(output / name)
    output.mkdir(parents=True, exist_ok=True)


def convert(annotations: Path, images: Path, output: Path, *, seed: int = DEFAULT_SEED, test_groups: int = 6,
            val_groups: int = 3, min_eval_pages: int = 10, page_review: Path | None = None,
            holdout: Path | None = None, audit_fraction: float = 0.2, name: str = "DCM772-test",
            version: str = "1", group_map: dict[str, str] | None = None, procedure: str = "v1",
            preregistration: Path | None = None) -> dict:
    annotations, images, output = (Path(p).expanduser().resolve() for p in (annotations, images, output))
    if procedure not in SPLIT_ALGORITHMS:
        raise ValueError(f"unknown procedure {procedure!r}")
    if (output / SUPERSEDED_MARKER).exists():
        raise ValueError(f"{output} is superseded ({SUPERSEDED_MARKER}); it is kept on record and never rewritten")
    prereg = None
    if preregistration is not None:
        raw = Path(preregistration).read_bytes()
        converter_sha = _sha256_file(Path(__file__).resolve())
        if f"converter-sha256: {converter_sha}" not in raw.decode("utf-8", "replace"):
            raise ValueError(f"pre-registration does not name this converter (converter-sha256: {converter_sha})")
        prereg = {"path": str(Path(preregistration).resolve()), "sha256": hashlib.sha256(raw).hexdigest(),
                  "converterSha256": converter_sha}
    elif procedure == "v2" and holdout is None:
        raise ValueError("a fresh v2 draw requires --preregistration (written before the draw)")
    pages = scan(annotations, images, group_map)
    review_sha = load_page_review(page_review, pages) if page_review else None
    table = group_table(pages)

    frozen = None
    existing = output / "holdout.json"
    if holdout is not None:
        frozen, _ = _check_holdout(holdout)
        if existing.is_file() and existing.read_bytes() != Path(holdout).read_bytes():
            raise ValueError(f"{existing} differs from --holdout {holdout}; refusing to replace a frozen test set")
    elif existing.is_file():
        raise ValueError(f"{output} already has a frozen holdout.json; re-run with --holdout {existing}")
    splits, selection = select_split(table, seed, test_groups, val_groups, min_eval_pages,
                                     frozen["testGroups"] if frozen else None, procedure)
    split_of = {group: split for split, groups in splits.items() for group in groups}

    test_hashes = sorted({page.sha256 for page in pages if split_of[page.group] == "test"})
    if frozen:
        blocked = set(frozen["pageSha256"])
        changed = sorted(set(test_hashes) - blocked)
        if changed:
            raise ValueError(f"{len(changed)} test page(s) are not in the frozen holdout; the test set changed")
        leaks = sorted(page.key for page in pages if split_of[page.group] != "test" and page.sha256 in blocked)
        if leaks:
            raise ValueError(f"holdout page(s) would enter train/valid: {leaks[:5]}")

    _prepare_output(output)
    if frozen:
        holdout_document = frozen
        if not existing.is_file():
            existing.write_bytes(Path(holdout).read_bytes())
    else:
        test_books = sorted({page.book for page in pages if split_of[page.group] == "test"})
        extra_hashes = set()  # every image of a test book, including pages without ground truth
        for book in test_books:
            for path in sorted((images / book).iterdir()):
                if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                    extra_hashes.add(_sha256_file(path))
        holdout_document = {
            "schemaVersion": HOLDOUT_SCHEMA_VERSION,
            "name": name,
            "version": version,
            "testGroups": splits["test"],
            "pageSha256": sorted(set(test_hashes) | extra_hashes),
            "dataset": "DCM772",
            "createdUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seed": seed,
            "algorithm": SPLIT_ALGORITHMS[procedure],
            "preregistration": prereg,
            "testBooks": test_books,
            "testGroundTruthPages": sum(1 for page in pages if split_of[page.group] == "test"),
            "testKeptPages": sum(1 for page in pages if split_of[page.group] == "test" and not page.excluded),
            "note": "pageSha256 covers every image of the test books, with or without ground truth",
        }
        if procedure != "v1":
            kept_test = [page for page in pages if split_of[page.group] == "test" and not page.excluded]
            holdout_document["testPageStrata"] = {
                stratum: sorted(page.sha256 for page in kept_test if page.stratum == stratum)
                for stratum in ("clear", "ambiguous")}
            holdout_document["stratumRule"] = "ambiguous = DCM772 page with a character box outside every panel box (decision 19)"
        existing.write_text(json.dumps(holdout_document, indent=2) + "\n", encoding="utf-8")
    holdout_sha = _sha256_file(existing)
    (output / "holdout.json.sha256").write_text(f"{holdout_sha}  holdout.json\n", encoding="utf-8")
    hash_only = {"schemaVersion": HOLDOUT_SCHEMA_VERSION, "name": f"{holdout_document['name']}-hashonly",
                 "version": holdout_document["version"], "testGroups": [],
                 "pageSha256": holdout_document["pageSha256"], "derivedFrom": f"holdout.json sha256 {holdout_sha}"}
    (output / "holdout-hashonly.json").write_text(json.dumps(hash_only, indent=2) + "\n", encoding="utf-8")
    holdout_record = {"path": str(existing), "sha256": holdout_sha, "name": holdout_document["name"],
                      "version": holdout_document["version"], "testGroups": holdout_document["testGroups"],
                      "pageSha256": holdout_document["pageSha256"]}

    records: dict[str, dict] = {}
    counts = {split: {"pages": 0, "negatives": 0, "panels": 0, "clear": 0, "ambiguous": 0} for split in SPLITS}
    for page in pages:
        if page.excluded:
            continue
        split = split_of[page.group]
        counts[split]["pages"] += 1
        counts[split]["panels"] += len(page.panels)
        counts[split]["negatives"] += not page.panels
        counts[split][page.stratum] += 1
        for fmt, line in (("detect", detect_line), ("seg", seg_line)):
            image_directory = output / fmt / split / "images"
            label_directory = output / fmt / split / "labels"
            image_directory.mkdir(parents=True, exist_ok=True)
            label_directory.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(page.image, image_directory / page.output_name)
            text = "".join(line(box["normalized"]) + "\n" for box in page.panels)
            (label_directory / Path(page.output_name).with_suffix(".txt")).write_text(text, encoding="utf-8")
        records[f"{split}/images/{page.output_name}"] = {
            "group": page.group, "book": page.book, "page": page.stem, "split": split,
            "sourceImage": str(page.image.relative_to(images)), "sha256": page.sha256,
            "width": page.width, "height": page.height, "flags": page.flags, "stratum": page.stratum,
            "review": page.review,
            "labels": [{"line": number, "frameType": "panel", "sourceClass": DCM_PANEL_CLASS, "pixels": box["pixels"]}
                       for number, box in enumerate(page.panels, 1)],
        }
    excluded = [{"book": page.book, "page": page.stem, "group": page.group, "split": split_of[page.group],
                 "sha256": page.sha256, **(page.review or {})} for page in pages if page.excluded]
    manifest = {
        "schemaVersion": MANIFEST_SCHEMA_VERSION,
        "kind": "dcm772-split",
        "dataset": "DCM772",
        "splitLevel": "group",
        "groupKey": "book (series-merged)",
        "algorithm": SPLIT_ALGORITHMS[procedure],
        "procedure": procedure,
        "seed": seed,
        "preregistration": prereg,
        "stratumRule": "ambiguous = page flag characters_outside_panels (decision 19); clear otherwise",
        "selection": selection,
        "groups": splits,
        "groupTable": table,
        "groupMap": dict(DEFAULT_GROUP_MAP if group_map is None else group_map),
        "counts": counts,
        "holdout": holdout_record,
        "pageReviewSha256": review_sha,
        "excludedPages": excluded,
        "sourceExports": [{
            "kind": "dcm772", "classPolicy": CLASS_POLICY, "sourceClass": DCM_PANEL_CLASS,
            "annotations": str(annotations), "images": str(images),
            "coordinateSpace": "normalized_page", "boxSource": "axis-aligned pixel boxes from the DCM772 ground truth",
        }],
        "images": records,
    }
    for fmt in ("detect", "seg"):
        root = output / fmt
        (root / "data.yaml").write_text(
            f"path: {json.dumps(str(root))}\ntrain: train/images\nval: valid/images\ntest: test/images\n"
            "names:\n  0: panel\n", encoding="utf-8")
        (root / "split-manifest.json").write_text(json.dumps({**manifest, "format": fmt}, indent=1) + "\n", encoding="utf-8")
    (output / "split-manifest.json").write_text(json.dumps({**manifest, "format": "detect+seg"}, indent=1) + "\n", encoding="utf-8")

    # v2 audits CLEAR test pages only (decision 20); v1 audited all kept test pages.
    audit_population = [page for page in pages if split_of[page.group] == "test" and not page.excluded
                        and (procedure == "v1" or page.stratum == "clear")]
    audit_pages = audit_selection(audit_population, audit_fraction, seed)
    audit_directory = output / "audit"
    audit_directory.mkdir(exist_ok=True)
    audit_rows = []
    for index, page in enumerate(audit_pages, 1):
        label = f"A{index:03d}"
        file_name = f"{label}__{Path(page.output_name).stem}.png"
        render_overlay(page, audit_directory / file_name, label)
        audit_rows.append({"id": label, "overlay": file_name, "group": page.group, "book": page.book,
                           "page": page.stem, "sha256": page.sha256, "panels": len(page.panels), "flags": page.flags,
                           "stratum": page.stratum})
    (audit_directory / "audit-selection.json").write_text(json.dumps({
        "fraction": audit_fraction, "seed": seed, "population": "kept test pages" if procedure == "v1" else "clear kept test pages",
        "testPages": len(audit_population), "pages": audit_rows}, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--annotations", required=True, type=Path, help="DCM772 groundtruth/ directory")
    parser.add_argument("--images", required=True, type=Path, help="page image directory with one folder per book")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--page-review", type=Path, help="manual review of panel-less pages (JSON)")
    parser.add_argument("--holdout", type=Path, help="frozen holdout.json from an earlier run")
    parser.add_argument("--procedure", choices=sorted(SPLIT_ALGORITHMS), default="v2")
    parser.add_argument("--preregistration", type=Path, help="pre-registration file naming converter-sha256 (v2 draws)")
    parser.add_argument("--seed", type=int, help="default: 20261206 for v1, 20261207 for v2")
    parser.add_argument("--test-groups", type=int, default=6)
    parser.add_argument("--val-groups", type=int, default=3)
    parser.add_argument("--min-eval-pages", type=int, default=10)
    parser.add_argument("--audit-fraction", type=float, default=0.2)
    parser.add_argument("--name", default="DCM772-test")
    parser.add_argument("--version", help="holdout version (default: the procedure number)")
    arguments = parser.parse_args(argv)
    seed = DEFAULT_SEEDS[arguments.procedure] if arguments.seed is None else arguments.seed
    version = arguments.version or arguments.procedure.lstrip("v")
    try:
        manifest = convert(arguments.annotations, arguments.images, arguments.output, seed=seed,
                           test_groups=arguments.test_groups, val_groups=arguments.val_groups,
                           min_eval_pages=arguments.min_eval_pages, page_review=arguments.page_review,
                           holdout=arguments.holdout, audit_fraction=arguments.audit_fraction,
                           name=arguments.name, version=version, procedure=arguments.procedure,
                           preregistration=arguments.preregistration)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    counts = manifest["counts"]
    print(" ".join(f"{split}={counts[split]['pages']}p/{counts[split]['panels']}panels" for split in SPLITS))
    print(f"test groups: {', '.join(manifest['groups']['test'])}")
    print(f"holdout sha256: {manifest['holdout']['sha256']}")
    draw = manifest["selection"].get("testDraw")
    if draw:
        print(f"v2 draw: attempt {draw['attempt']}, {draw['testPages']} test pages ({draw['testShare']:.1%}), bounds {draw['pageBounds']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
