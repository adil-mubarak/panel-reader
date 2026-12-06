"""Score panel-detector predictions against a frozen Phase 3 test set (one harness for every detector).

Ground truth: a frozen ``holdout.json`` (``testPageStrata``: page SHA-256 -> ``clear`` | ``ambiguous``)
and the ``split-manifest.json`` written with it, whose ``split == "test"`` images carry the panel boxes
(``labels[].pixels`` = ``[x1, y1, x2, y2]`` in source-image pixels; optional ``labels[].polygon`` =
``[[x, y], ...]`` pixels). The manifest must record the holdout's SHA-256, and its test pages must equal
the strata exactly.

Predictions: JSONL. Line 1 is a header, every further line is one page::

    {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "normalized_page" | "pixels",
     "detector": {"id": "...", ...}}
    {"page": "<page sha256 or image stem>", "detections": [
        {"box": [x1, y1, x2, y2], "score": 0.93},
        {"polygon": [[x, y], ...], "score": 0.88, "meta": {...}}]}

``normalized_page`` = fractions of the page width/height, origin top-left; ``pixels`` = source-image
pixels (the manifest's width/height). A polygon without ``box`` is matched by its bounding box. All
geometry is converted to normalized page coordinates before scoring (IoU is invariant to the per-axis
scaling). Pages listed in ``holdout.pageSha256`` but not scored (excluded or without ground truth) are
accepted and ignored; any other page is an error. A file that does not cover every scored page is
refused unless ``--allow-partial`` is given, in which case missing pages count as pages with no
detections and the output is marked partial.

Metrics (EVALUATION_METHODOLOGY_PROPOSAL §4.1), per stratum (``clear`` = primary, ``ambiguous``), over
all kept pages, and per test group (book, series-merged) within the primary stratum:

* precision / recall / F1 at IoU >= 0.5: one-to-one, predictions in descending score order (stable),
  each takes its best still-unmatched ground-truth box (first one on ties), accepted when IoU >= 0.5.
  Ported unchanged from the Phase 2 gate 3 scorer (``work/lead/gate3_eval.py``);
* page-bootstrap 95% CI of F1: ``--resamples`` (10,000) resamples of pages with replacement,
  ``random.Random(seed)``, percentile interval ``[v[int(.025 n)], v[int(.975 n) - 1]]`` (as gate 3);
* mAP50 and mAP50:95: COCO-style AP with 101-point interpolated precision, single class, area "all",
  maxDets 100, IoU thresholds 0.50:0.05:0.95, ported from pycocotools ``COCOeval``
  (``evaluateImg`` + ``accumulate``; tie-breaking as COCOeval). Not cross-checked against pycocotools
  unless it is installed (``--cross-check-pycocotools``);
* mean IoU of matched pairs; no-edit page rate (equal count, every box matched, every matched IoU >=
  0.75); false positives per page; missed-panel rate (= 1 - recall) and pages with a missed panel;
  non-panel pages: predicted boxes per page and the share of those pages with any prediction;
* polygon IoU (exact intersection of simple polygons) of matched pairs where both sides are polygons.

``compare`` computes the paired page-bootstrap ΔF1 (candidate - baseline) for decision rule §4.3: the
same page indices are drawn for both files, and the per-group ΔF1 for clause 4.

Reading order is not scored: DCM772 boxes are stored in annotation order, not reading order.

The output records the SHA-256 of this script, the holdout, the ground-truth manifest (and of the
canonical test ground truth) and every predictions file. No network access, no model inference.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

TOOL_VERSION = 1
DEFAULT_SEED = 20261205  # the Phase 2 gate 3 seed; pre-register a new one per decision if wanted
DEFAULT_RESAMPLES = 10_000
IOU_THRESHOLD = 0.5
NO_EDIT_IOU = 0.75
COORD_TOLERANCE = 0.01  # fraction of the page a coordinate may lie outside [0, 1] before rejection
MAX_DETECTIONS_PER_PAGE = 1000
MAX_POLYGON_POINTS = 512
MAX_PREDICTIONS_BYTES = 256 << 20
MIN_PAGES_FOR_CI = 10
MAP_MAX_DETS = 100
MAP_IOU_THRESHOLDS = np.linspace(0.5, 0.95, 10)
MAP_RECALL_THRESHOLDS = np.linspace(0.0, 1.0, 101)
NON_INFERIORITY_MARGIN = -0.01
SWITCH_DELTA_F1 = 0.02
STRATUM_MIN_PAGES = 10
STRATUM_MAX_DROP = 0.05
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
STRATA = ("clear", "ambiguous")
PRIMARY = "clear"


class InputError(ValueError):
    """Invalid evaluation input; the message names the file and the offending item."""


# ---------------------------------------------------------------------------------------------
# hashing and small helpers


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def page_alias(image_key: str) -> str:
    name = image_key.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


# ---------------------------------------------------------------------------------------------
# ground truth


class GroundTruth:
    """Scored test pages keyed by SHA-256; boxes and polygons in normalized page coordinates."""

    def __init__(self, holdout_path: Path, manifest_path: Path):
        self.holdout_path, self.manifest_path = Path(holdout_path), Path(manifest_path)
        self.holdout_sha256 = sha256_file(self.holdout_path)
        self.manifest_sha256 = sha256_file(self.manifest_path)
        holdout = _load_json(self.holdout_path)
        manifest = _load_json(self.manifest_path)
        self.holdout_meta = self._check_holdout(holdout)
        self.pages = self._load_pages(holdout, manifest)
        self.aliases = {}
        for sha, page in self.pages.items():
            if page["alias"] in self.aliases:
                raise InputError(f"{self.manifest_path}: duplicate test image stem {page['alias']!r}")
            self.aliases[page["alias"]] = sha
        self.known_unscored = set(holdout["pageSha256"]) - set(self.pages)
        canonical = json.dumps({sha: {k: p[k] for k in ("stratum", "group", "width", "height", "gt_pixels", "gt_polygons_pixels")}
                                for sha, p in sorted(self.pages.items())}, sort_keys=True, separators=(",", ":"))
        self.canonical_sha256 = hashlib.sha256(canonical.encode()).hexdigest()

    def _check_holdout(self, holdout) -> dict:
        path = self.holdout_path
        if not isinstance(holdout, dict) or holdout.get("schemaVersion") != 1:
            raise InputError(f"{path}: expected a holdout object with schemaVersion 1")
        for key in ("name", "version", "pageSha256", "testPageStrata"):
            if key not in holdout:
                raise InputError(f"{path}: missing {key!r}")
        hashes = holdout["pageSha256"]
        if not isinstance(hashes, list) or not all(isinstance(h, str) and SHA_RE.match(h) for h in hashes):
            raise InputError(f"{path}: pageSha256 must be a list of lowercase SHA-256 hex strings")
        if len(set(hashes)) != len(hashes):
            raise InputError(f"{path}: pageSha256 has duplicates")
        strata = holdout["testPageStrata"]
        if not isinstance(strata, dict) or set(strata) != set(STRATA):
            raise InputError(f"{path}: testPageStrata must have exactly the keys {list(STRATA)}")
        seen = set()
        for name in STRATA:
            values = strata[name]
            if not isinstance(values, list) or not all(isinstance(h, str) and SHA_RE.match(h) for h in values):
                raise InputError(f"{path}: testPageStrata.{name} must be a list of SHA-256 hex strings")
            if seen & set(values) or len(set(values)) != len(values):
                raise InputError(f"{path}: a page appears twice in testPageStrata")
            seen |= set(values)
        if not seen <= set(hashes):
            raise InputError(f"{path}: testPageStrata lists pages that are not in pageSha256")
        if not strata[PRIMARY]:
            raise InputError(f"{path}: the primary stratum {PRIMARY!r} is empty")
        sidecar = path.with_name(path.name + ".sha256")
        if sidecar.exists():
            recorded = sidecar.read_text().split()[0] if sidecar.read_text().split() else ""
            if recorded != self.holdout_sha256:
                raise InputError(f"{sidecar}: records {recorded!r}, but {path.name} hashes to {self.holdout_sha256}")
        return {"name": holdout["name"], "version": holdout["version"], "testGroups": holdout.get("testGroups"),
                "stratumRule": holdout.get("stratumRule"), "sidecarChecked": sidecar.exists()}

    def _load_pages(self, holdout, manifest) -> dict:
        path = self.manifest_path
        if not isinstance(manifest, dict) or not isinstance(manifest.get("images"), dict):
            raise InputError(f"{path}: expected a split manifest with an 'images' object")
        record = manifest.get("holdout")
        if not isinstance(record, dict) or record.get("sha256") != self.holdout_sha256:
            raise InputError(f"{path}: holdout.sha256 does not match {self.holdout_path.name} ({self.holdout_sha256}); "
                             "the ground truth was not produced with this frozen test set")
        stratum_of = {sha: name for name in STRATA for sha in holdout["testPageStrata"][name]}
        pages = {}
        for key, entry in manifest["images"].items():
            if not isinstance(entry, dict) or entry.get("split") != "test":
                continue
            sha = entry.get("sha256")
            if not isinstance(sha, str) or not SHA_RE.match(sha):
                raise InputError(f"{path}: {key}: invalid sha256")
            if sha in pages:
                raise InputError(f"{path}: test page sha256 {sha} appears twice")
            if sha not in stratum_of:
                raise InputError(f"{path}: test page {key} ({sha}) has no stratum in the holdout")
            width, height = entry.get("width"), entry.get("height")
            if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0) or isinstance(width, bool):
                raise InputError(f"{path}: {key}: width/height must be positive integers")
            if entry.get("stratum") not in (None, stratum_of[sha]):
                raise InputError(f"{path}: {key}: stratum {entry.get('stratum')!r} disagrees with the holdout ({stratum_of[sha]!r})")
            labels = entry.get("labels")
            if not isinstance(labels, list):
                raise InputError(f"{path}: {key}: labels must be a list")
            boxes, polygons, boxes_px, polys_px = [], [], [], []
            for index, label in enumerate(labels):
                where = f"{path}: {key}: label {index + 1}"
                if not isinstance(label, dict) or label.get("frameType", "panel") != "panel":
                    raise InputError(f"{where}: only panel labels are allowed")
                pixels = label.get("pixels")
                if not (isinstance(pixels, list) and len(pixels) == 4 and all(is_number(v) for v in pixels)):
                    raise InputError(f"{where}: pixels must be [x1, y1, x2, y2]")
                x1, y1, x2, y2 = pixels
                if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                    raise InputError(f"{where}: box {pixels} is empty or outside the {width}x{height} page")
                boxes.append((x1 / width, y1 / height, x2 / width, y2 / height))
                boxes_px.append([x1, y1, x2, y2])
                polygon = label.get("polygon")
                if polygon is None:
                    polygons.append(None)
                    polys_px.append(None)
                else:
                    polygons.append(_check_polygon(polygon, width, height, "pixels", where, tolerance=0.0))
                    polys_px.append(polygon)
            pages[sha] = {"sha256": sha, "key": key, "alias": page_alias(key), "group": entry.get("group") or entry.get("book"),
                          "book": entry.get("book"), "stratum": stratum_of[sha], "width": width, "height": height,
                          "gt": boxes, "gt_polygons": polygons, "gt_pixels": boxes_px, "gt_polygons_pixels": polys_px}
        missing = set(stratum_of) - set(pages)
        if missing:
            raise InputError(f"{path}: {len(missing)} stratified holdout pages have no test entry, e.g. {sorted(missing)[0]}")
        if not all(isinstance(p["group"], str) and p["group"] for p in pages.values()):
            raise InputError(f"{path}: every test page needs a group or book")
        return pages


def _load_json(path: Path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise InputError(f"{path}: cannot read JSON ({error})") from error


# ---------------------------------------------------------------------------------------------
# predictions


def _check_polygon(points, width, height, space, where, tolerance=COORD_TOLERANCE):
    if not isinstance(points, list) or not 3 <= len(points) <= MAX_POLYGON_POINTS:
        raise InputError(f"{where}: polygon must have 3..{MAX_POLYGON_POINTS} points")
    out = []
    for point in points:
        if not (isinstance(point, list) and len(point) == 2 and all(is_number(v) for v in point)):
            raise InputError(f"{where}: polygon points must be [x, y] numbers")
        x, y = point
        if space == "pixels":
            x, y = x / width, y / height
        if not (-tolerance <= x <= 1 + tolerance and -tolerance <= y <= 1 + tolerance):
            raise InputError(f"{where}: polygon point {point} lies outside the page")
        out.append((min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)))
    if abs(polygon_area(out)) < 1e-12:
        raise InputError(f"{where}: polygon has zero area")
    if not polygon_is_simple(out):
        raise InputError(f"{where}: polygon is self-intersecting")
    return out


def _check_box(box, width, height, space, where):
    if not (isinstance(box, list) and len(box) == 4 and all(is_number(v) for v in box)):
        raise InputError(f"{where}: box must be [x1, y1, x2, y2] numbers")
    x1, y1, x2, y2 = box
    if space == "pixels":
        x1, x2, y1, y2 = x1 / width, x2 / width, y1 / height, y2 / height
    lo, hi = -COORD_TOLERANCE, 1 + COORD_TOLERANCE
    if not all(lo <= v <= hi for v in (x1, y1, x2, y2)):
        raise InputError(f"{where}: box {box} lies outside the page")
    x1, y1, x2, y2 = (min(max(v, 0.0), 1.0) for v in (x1, y1, x2, y2))
    if not (x2 > x1 and y2 > y1):
        raise InputError(f"{where}: box {box} is empty or inverted")
    return (x1, y1, x2, y2)


def load_predictions(path: Path, gt: GroundTruth, allow_partial: bool = False) -> dict:
    """Validate a predictions JSONL file; return {"pages": {sha: [det...]}, header info, coverage}."""
    path = Path(path)
    if path.stat().st_size > MAX_PREDICTIONS_BYTES:
        raise InputError(f"{path}: larger than {MAX_PREDICTIONS_BYTES} bytes")
    pages, ignored = {}, set()
    header = None
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            where = f"{path}:{number}"
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise InputError(f"{where}: invalid JSON ({error})") from error
            if header is None:
                header = _check_header(row, where)
                continue
            if not isinstance(row, dict) or set(row) - {"page", "detections", "meta"} or "page" not in row or "detections" not in row:
                raise InputError(f"{where}: a page line needs exactly 'page' and 'detections' (and optional 'meta')")
            ref = row["page"]
            if not isinstance(ref, str):
                raise InputError(f"{where}: page must be a string")
            sha = ref if ref in gt.pages or ref in gt.known_unscored else gt.aliases.get(ref)
            if sha is None:
                raise InputError(f"{where}: page {ref!r} is not part of the test set")
            if sha in pages or sha in ignored:
                raise InputError(f"{where}: page {ref!r} appears twice")
            detections = row["detections"]
            if not isinstance(detections, list) or len(detections) > MAX_DETECTIONS_PER_PAGE:
                raise InputError(f"{where}: detections must be a list of at most {MAX_DETECTIONS_PER_PAGE}")
            if sha in gt.known_unscored:
                ignored.add(sha)
                continue
            page = gt.pages[sha]
            parsed = []
            for index, det in enumerate(detections):
                dwhere = f"{where}: detection {index + 1}"
                if not isinstance(det, dict) or set(det) - {"box", "polygon", "score", "meta"}:
                    raise InputError(f"{dwhere}: allowed keys are box, polygon, score, meta")
                score = det.get("score")
                if not is_number(score) or not 0 <= score <= 1:
                    raise InputError(f"{dwhere}: score must be a number in [0, 1]")
                polygon = None
                if det.get("polygon") is not None:
                    polygon = _check_polygon(det["polygon"], page["width"], page["height"], header["coordinateSpace"], dwhere)
                if det.get("box") is not None:
                    box = _check_box(det["box"], page["width"], page["height"], header["coordinateSpace"], dwhere)
                elif polygon is not None:
                    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
                    box = (min(xs), min(ys), max(xs), max(ys))
                    if not (box[2] > box[0] and box[3] > box[1]):
                        raise InputError(f"{dwhere}: polygon has an empty bounding box")
                else:
                    raise InputError(f"{dwhere}: needs a box or a polygon")
                parsed.append({"score": float(score), "box": box, "polygon": polygon})
            pages[sha] = parsed
    if header is None:
        raise InputError(f"{path}: empty file (no header)")
    missing = sorted(set(gt.pages) - set(pages))
    if missing and not allow_partial:
        raise InputError(f"{path}: covers {len(pages)} of {len(gt.pages)} scored test pages; {len(missing)} missing "
                         f"(e.g. {gt.pages[missing[0]]['alias']}). Pass --allow-partial to score missing pages as empty.")
    for sha in missing:
        pages[sha] = []
    return {"path": str(path), "sha256": sha256_file(path), "detector": header["detector"],
            "coordinateSpace": header["coordinateSpace"], "pages": pages, "missingPages": missing,
            "ignoredUnscoredPages": len(ignored), "partial": bool(missing)}


def _check_header(row, where) -> dict:
    if not isinstance(row, dict) or row.get("kind") != "panel-detections" or row.get("schemaVersion") != 1:
        raise InputError(f"{where}: line 1 must be the header {{\"kind\": \"panel-detections\", \"schemaVersion\": 1, ...}}")
    if row.get("coordinateSpace") not in ("normalized_page", "pixels"):
        raise InputError(f"{where}: coordinateSpace must be 'normalized_page' or 'pixels' (it is never assumed)")
    detector = row.get("detector")
    if not isinstance(detector, dict) or not isinstance(detector.get("id"), str) or not detector["id"]:
        raise InputError(f"{where}: detector must be an object with a non-empty 'id'")
    return row


# ---------------------------------------------------------------------------------------------
# geometry


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def polygon_area(points) -> float:
    """Signed shoelace area (positive = counter-clockwise in a y-up frame)."""
    return 0.5 * sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
                     for i in range(len(points)))


def _segments_cross(p1, p2, p3, p4) -> bool:
    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-15 else (1 if v > 0 else -1)

    def on_segment(a, b, c):
        return min(a[0], b[0]) - 1e-15 <= c[0] <= max(a[0], b[0]) + 1e-15 and min(a[1], b[1]) - 1e-15 <= c[1] <= max(a[1], b[1]) + 1e-15

    o1, o2, o3, o4 = orient(p1, p2, p3), orient(p1, p2, p4), orient(p3, p4, p1), orient(p3, p4, p2)
    if o1 != o2 and o3 != o4 and 0 not in (o1, o2, o3, o4):
        return True
    return any(o == 0 and on_segment(a, b, c) for o, a, b, c in ((o1, p1, p2, p3), (o2, p1, p2, p4), (o3, p3, p4, p1), (o4, p3, p4, p2)))


def polygon_is_simple(points) -> bool:
    n = len(points)
    edges = [(points[i], points[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue  # adjacent edges share a vertex
            if _segments_cross(*edges[i], *edges[j]):
                return False
    return True


def _triangulate(points):
    """Ear clipping of a simple polygon; returns counter-clockwise triangles."""
    pts = [tuple(p) for p in points]
    if polygon_area(pts) < 0:
        pts.reverse()
    idx = list(range(len(pts)))
    tris = []

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def inside(p, a, b, c):
        return cross(a, b, p) >= -1e-18 and cross(b, c, p) >= -1e-18 and cross(c, a, p) >= -1e-18

    guard = 0
    while len(idx) > 3 and guard < 10 * len(pts) * len(pts):
        guard += 1
        n = len(idx)
        for k in range(n):
            ia, ib, ic = idx[(k - 1) % n], idx[k], idx[(k + 1) % n]
            a, b, c = pts[ia], pts[ib], pts[ic]
            turn = cross(a, b, c)
            if turn <= 1e-18:
                if abs(turn) <= 1e-18:  # collinear vertex: drop it
                    idx.pop(k)
                    break
                continue
            if any(inside(pts[m], a, b, c) for m in idx if m not in (ia, ib, ic) and pts[m] not in (a, b, c)):
                continue
            tris.append((a, b, c))
            idx.pop(k)
            break
        else:
            break  # numerically degenerate remainder; ignore it
    if len(idx) == 3:
        a, b, c = (pts[i] for i in idx)
        if cross(a, b, c) > 1e-18:
            tris.append((a, b, c))
    return tris


def _clip_convex(subject, clip):
    """Sutherland-Hodgman: intersection of convex CCW polygons."""
    output = list(subject)
    for i in range(len(clip)):
        a, b = clip[i], clip[(i + 1) % len(clip)]
        if not output:
            break
        inp, output = output, []

        def side(p):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

        for j in range(len(inp)):
            cur, prev = inp[j], inp[j - 1]
            sc, sp = side(cur), side(prev)
            if sc >= 0:
                if sp < 0:
                    t = sp / (sp - sc)
                    output.append((prev[0] + t * (cur[0] - prev[0]), prev[1] + t * (cur[1] - prev[1])))
                output.append(cur)
            elif sp >= 0:
                t = sp / (sp - sc)
                output.append((prev[0] + t * (cur[0] - prev[0]), prev[1] + t * (cur[1] - prev[1])))
    return output


def polygon_iou(p, q) -> float:
    """Exact IoU of two simple polygons: sum of convex triangle-pair intersections."""
    area_p, area_q = abs(polygon_area(p)), abs(polygon_area(q))
    if area_p <= 0 or area_q <= 0:
        return 0.0
    tp, tq = _triangulate(p), _triangulate(q)
    inter = 0.0
    for t in tp:
        tb = (min(v[0] for v in t), min(v[1] for v in t), max(v[0] for v in t), max(v[1] for v in t))
        for u in tq:
            if max(v[0] for v in u) < tb[0] or min(v[0] for v in u) > tb[2] or max(v[1] for v in u) < tb[1] or min(v[1] for v in u) > tb[3]:
                continue
            clipped = _clip_convex(t, u)
            if len(clipped) >= 3:
                inter += abs(polygon_area(clipped))
    union = area_p + area_q - inter
    return max(0.0, min(1.0, inter / union)) if union > 0 else 0.0


# ---------------------------------------------------------------------------------------------
# operating-point matching (ported from work/lead/gate3_eval.py; keep identical)


def match(gt_boxes, predictions, threshold=IOU_THRESHOLD):
    """COCO-style one-to-one: predictions in descending score, each takes its best unmatched GT.

    Returns (matched IoUs, matched (prediction index, gt index) pairs). Stable sort; first GT wins ties.
    """
    used, ious, pairs = set(), [], []
    order = sorted(range(len(predictions)), key=lambda i: -predictions[i]["score"])
    for i in order:
        best, best_j = 0.0, None
        for j, g in enumerate(gt_boxes):
            if j in used:
                continue
            value = iou(predictions[i]["box"], g)
            if value > best:
                best, best_j = value, j
        if best_j is not None and best >= threshold:
            used.add(best_j)
            ious.append(best)
            pairs.append((i, best_j))
    return ious, pairs


def page_row(page: dict, predictions: list) -> dict:
    gt_boxes = page["gt"]
    ious, pairs = match(gt_boxes, predictions)
    tp = len(ious)
    poly = [polygon_iou(predictions[i]["polygon"], page["gt_polygons"][j]) for i, j in pairs
            if predictions[i]["polygon"] is not None and page["gt_polygons"][j] is not None]
    return {"sha256": page["sha256"], "alias": page["alias"], "group": page["group"], "stratum": page["stratum"],
            "tp": tp, "fp": len(predictions) - tp, "fn": len(gt_boxes) - tp, "n_gt": len(gt_boxes), "n_pr": len(predictions),
            "ious": ious, "polygon_ious": poly,
            "no_edit": len(gt_boxes) == len(predictions) and tp == len(gt_boxes) and all(v >= NO_EDIT_IOU for v in ious)}


def prf(tp: int, fp: int, fn: int):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def aggregate(rows: list) -> dict:
    tp, fp, fn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn"))
    precision, recall, f1 = prf(tp, fp, fn)
    ious = [v for r in rows for v in r["ious"]]
    poly = [v for r in rows for v in r["polygon_ious"]]
    negatives = [r for r in rows if r["n_gt"] == 0]
    return {"pages": len(rows), "gt": tp + fn, "pred": tp + fp, "tp": tp, "fp": fp, "fn": fn,
            "precision": precision, "recall": recall, "f1": f1,
            "mean_iou_matched": float(np.mean(ious)) if ious else None,
            "no_edit_rate": sum(r["no_edit"] for r in rows) / len(rows) if rows else None,
            "fp_per_page": fp / len(rows) if rows else None,
            "missed_panel_rate": fn / (tp + fn) if tp + fn else None,
            "pages_with_missed_panel": sum(r["fn"] > 0 for r in rows),
            "nonpanel_pages": len(negatives),
            "nonpanel_pred_per_page": sum(r["n_pr"] for r in negatives) / len(negatives) if negatives else None,
            "nonpanel_pages_with_any_pred": (sum(r["n_pr"] > 0 for r in negatives) / len(negatives)) if negatives else None,
            "polygon_iou_matched": float(np.mean(poly)) if poly else None,
            "polygon_pairs": len(poly)}


def _counts(rows):
    return (np.array([r["tp"] for r in rows], dtype=np.int64), np.array([r["fp"] for r in rows], dtype=np.int64),
            np.array([r["fn"] for r in rows], dtype=np.int64))


def _f1_from_sums(tp, fp, fn):
    precision = np.divide(tp, tp + fp, out=np.zeros(tp.shape), where=(tp + fp) > 0)
    recall = np.divide(tp, tp + fn, out=np.zeros(tp.shape), where=(tp + fn) > 0)
    return np.divide(2 * precision * recall, precision + recall, out=np.zeros(tp.shape), where=(precision + recall) > 0)


def _draw(n_pages: int, resamples: int, seed: int) -> np.ndarray:
    """Resample page indices exactly as gate3_eval (random.Random(seed).randrange, row by row)."""
    rng = random.Random(seed)
    return np.array([[rng.randrange(n_pages) for _ in range(n_pages)] for _ in range(resamples)], dtype=np.int64)


def _percentile_ci(values: np.ndarray):
    values = np.sort(values)
    n = len(values)
    return [float(values[int(0.025 * n)]), float(values[int(0.975 * n) - 1])]


def bootstrap_f1_ci(rows: list, resamples: int, seed: int):
    tp, fp, fn = _counts(rows)
    idx = _draw(len(rows), resamples, seed)
    return _percentile_ci(_f1_from_sums(tp[idx].sum(1), fp[idx].sum(1), fn[idx].sum(1)))


def bootstrap_delta_f1(rows_a: list, rows_b: list, resamples: int, seed: int):
    """Paired page bootstrap of F1(b) - F1(a): the same page indices for both (gate3 boot_diff)."""
    if [r["sha256"] for r in rows_a] != [r["sha256"] for r in rows_b]:
        raise InputError("paired bootstrap needs the same pages in the same order")
    idx = _draw(len(rows_a), resamples, seed)
    (ta, fa, na), (tb, fb, nb) = _counts(rows_a), _counts(rows_b)
    diff = _f1_from_sums(tb[idx].sum(1), fb[idx].sum(1), nb[idx].sum(1)) - _f1_from_sums(ta[idx].sum(1), fa[idx].sum(1), na[idx].sum(1))
    return _percentile_ci(diff)


# ---------------------------------------------------------------------------------------------
# COCO-style mAP (ported from pycocotools COCOeval.evaluateImg/accumulate; one class, area "all")


def coco_map(pages: list, predictions: dict) -> dict:
    n_thr = len(MAP_IOU_THRESHOLDS)
    scores, matched, total_gt = [], [], 0
    for page in pages:  # COCOeval iterates images in sorted id order; we use sorted SHA-256
        gt_boxes = page["gt"]
        total_gt += len(gt_boxes)
        dets = predictions[page["sha256"]]
        order = np.argsort([-d["score"] for d in dets], kind="mergesort")[:MAP_MAX_DETS]
        dets = [dets[i] for i in order]
        if not dets:
            continue
        ious = np.array([[iou(d["box"], g) for g in gt_boxes] for d in dets]).reshape(len(dets), len(gt_boxes))
        dtm = np.zeros((n_thr, len(dets)), dtype=bool)
        for t, thr in enumerate(MAP_IOU_THRESHOLDS):
            gtm = np.zeros(len(gt_boxes), dtype=bool)
            for d in range(len(dets)):
                best, m = min(thr, 1 - 1e-10), -1
                for g in range(len(gt_boxes)):
                    if gtm[g] or ious[d, g] < best:
                        continue
                    best, m = ious[d, g], g
                if m >= 0:
                    gtm[m] = True
                    dtm[t, d] = True
        scores.extend(d["score"] for d in dets)
        matched.append(dtm)
    if total_gt == 0:
        return {"mAP50": None, "mAP50_95": None, "ap_per_iou": None, "note": "no ground-truth boxes"}
    if not scores:
        ap = [0.0] * n_thr
    else:
        order = np.argsort(-np.array(scores), kind="mergesort")
        dtm = np.concatenate(matched, axis=1)[:, order]
        tps, fps = np.cumsum(dtm, axis=1).astype(float), np.cumsum(~dtm, axis=1).astype(float)
        ap = []
        for t in range(n_thr):
            tp, fp = tps[t], fps[t]
            recall = tp / total_gt
            precision = (tp / (fp + tp + np.spacing(1))).tolist()
            for i in range(len(precision) - 1, 0, -1):
                if precision[i] > precision[i - 1]:
                    precision[i - 1] = precision[i]
            q = np.zeros(len(MAP_RECALL_THRESHOLDS))
            for ri, pi in enumerate(np.searchsorted(recall, MAP_RECALL_THRESHOLDS, side="left")):
                if pi < len(precision):
                    q[ri] = precision[pi]
            ap.append(float(q.mean()))
    return {"mAP50": ap[0], "mAP50_95": float(np.mean(ap)), "ap_per_iou": dict(zip([f"{t:.2f}" for t in MAP_IOU_THRESHOLDS], ap))}


def pycocotools_map(pages: list, predictions: dict):
    """Optional cross-check with pycocotools, only if it is already installed (never installed here)."""
    try:
        from pycocotools.coco import COCO
        from pycocotools.cocoeval import COCOeval
    except ImportError:
        return {"available": False}
    import contextlib
    import io

    images, anns, dets = [], [], []
    for image_id, page in enumerate(pages, 1):
        images.append({"id": image_id, "width": 1, "height": 1})
        for g in page["gt"]:
            anns.append({"id": len(anns) + 1, "image_id": image_id, "category_id": 1, "iscrowd": 0,
                         "bbox": [g[0], g[1], g[2] - g[0], g[3] - g[1]], "area": (g[2] - g[0]) * (g[3] - g[1])})
        for d in predictions[page["sha256"]]:
            b = d["box"]
            dets.append({"image_id": image_id, "category_id": 1, "score": d["score"], "bbox": [b[0], b[1], b[2] - b[0], b[3] - b[1]]})
    with contextlib.redirect_stdout(io.StringIO()):
        coco = COCO()
        coco.dataset = {"images": images, "annotations": anns, "categories": [{"id": 1, "name": "panel"}]}
        coco.createIndex()
        if not dets:
            return {"available": True, "mAP50": 0.0, "mAP50_95": 0.0}
        evaluator = COCOeval(coco, coco.loadRes(dets), "bbox")
        evaluator.params.areaRng = [[0, 1e10]]
        evaluator.params.areaRngLbl = ["all"]
        evaluator.evaluate()
        evaluator.accumulate()
    precision = evaluator.eval["precision"][:, :, 0, 0, -1]
    per_thr = [float(np.mean(p[p > -1])) if (p > -1).any() else None for p in precision]
    return {"available": True, "mAP50": per_thr[0], "mAP50_95": float(np.mean([v for v in per_thr if v is not None]))}


# ---------------------------------------------------------------------------------------------
# scoring and comparison


def _rows(gt: GroundTruth, preds: dict, shas) -> list:
    return [page_row(gt.pages[sha], preds["pages"][sha]) for sha in sorted(shas)]


def _subsets(gt: GroundTruth) -> dict:
    subsets = {name: sorted(sha for sha, p in gt.pages.items() if p["stratum"] == name) for name in STRATA}
    subsets["all_kept"] = sorted(gt.pages)
    return subsets


def _summary(gt, preds, shas, resamples, seed, with_map=True) -> dict:
    rows = _rows(gt, preds, shas)
    result = aggregate(rows)
    if len(rows) >= MIN_PAGES_FOR_CI:
        result["f1_ci95"] = bootstrap_f1_ci(rows, resamples, seed)
    else:
        result["f1_ci95"] = None
        result["f1_ci95_note"] = f"not computed: fewer than {MIN_PAGES_FOR_CI} pages"
    if with_map:
        result.update(coco_map([gt.pages[s] for s in sorted(shas)], preds["pages"]))
    return result


def _protocol(seed, resamples) -> dict:
    return {
        "coordinateSpace": "normalized_page (all geometry converted before scoring; IoU is invariant to per-axis scaling)",
        "operatingPoint": {"iouThreshold": IOU_THRESHOLD, "matching": "one-to-one greedy: predictions by descending score "
                           "(stable), each takes its best unmatched GT (first on ties) if IoU >= 0.5; ported from gate3_eval.py"},
        "noEdit": f"equal count, all boxes matched, every matched IoU >= {NO_EDIT_IOU}",
        "bootstrap": {"unit": "page", "resamples": resamples, "seed": seed, "rng": "python random.Random(seed).randrange",
                      "interval": "percentile [v[int(.025n)], v[int(.975n)-1]] (gate3)", "minPages": MIN_PAGES_FOR_CI},
        "map": {"style": "COCO 101-point interpolated AP (pycocotools COCOeval port)", "iouThresholds": "0.50:0.05:0.95",
                "maxDets": MAP_MAX_DETS, "area": "all", "classes": ["panel"], "imageOrder": "sorted page sha256"},
        "polygonIoU": "exact intersection of simple polygons (ear clipping + convex clipping), matched pairs where both sides are polygons",
        "readingOrder": "not measured: DCM772 boxes are stored in annotation order, not reading order",
        "strata": {"primary": PRIMARY, "reported": list(STRATA) + ["all_kept"], "perGroup": "within the primary stratum"},
    }


def _inputs(gt: GroundTruth) -> dict:
    return {"holdout": {"path": str(gt.holdout_path), "sha256": gt.holdout_sha256, **gt.holdout_meta},
            "groundTruth": {"path": str(gt.manifest_path), "sha256": gt.manifest_sha256, "canonicalTestSha256": gt.canonical_sha256,
                            "scoredPages": len(gt.pages), "pagesPerStratum": {s: sum(p["stratum"] == s for p in gt.pages.values()) for s in STRATA},
                            "unscoredHoldoutPages": len(gt.known_unscored)}}


def _tool() -> dict:
    return {"name": "evaluate_detections.py", "version": TOOL_VERSION, "sha256": sha256_file(Path(__file__)),
            "runUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def _pred_info(preds) -> dict:
    return {k: preds[k] for k in ("path", "sha256", "detector", "coordinateSpace", "partial", "ignoredUnscoredPages")} | {
        "missingPages": len(preds["missingPages"])}


def score(gt: GroundTruth, preds: dict, resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED, cross_check: bool = False) -> dict:
    subsets = _subsets(gt)
    results = {name: _summary(gt, preds, shas, resamples, seed) for name, shas in subsets.items() if shas}
    per_group = {}
    for group in sorted({gt.pages[s]["group"] for s in subsets[PRIMARY]}):
        shas = [s for s in subsets[PRIMARY] if gt.pages[s]["group"] == group]
        per_group[group] = _summary(gt, preds, shas, resamples, seed)
    warnings = []
    all_scores = {d["score"] for dets in preds["pages"].values() for d in dets}
    if len(all_scores) <= 1:
        warnings.append("all predictions share one score: mAP depends on page order and is not meaningful")
    if preds["partial"]:
        warnings.append(f"partial predictions: {len(preds['missingPages'])} scored pages missing, counted as empty")
    output = {"tool": _tool(), "inputs": _inputs(gt) | {"predictions": _pred_info(preds)}, "protocol": _protocol(seed, resamples),
              "results": {"primary": PRIMARY, "strata": results, "perGroupPrimary": per_group}, "warnings": warnings}
    if cross_check:
        output["pycocotools"] = {name: pycocotools_map([gt.pages[s] for s in shas], preds["pages"]) for name, shas in subsets.items() if shas}
    return output


def compare(gt: GroundTruth, baseline: dict, candidate: dict, resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED) -> dict:
    """Paired ΔF1 (candidate - baseline) for decision rule §4.3 clauses 2-4 (F1 parts only)."""
    subsets = _subsets(gt)
    out = {}
    for name, shas in subsets.items():
        if not shas:
            continue
        ra, rb = _rows(gt, baseline, shas), _rows(gt, candidate, shas)
        fa, fb = aggregate(ra)["f1"], aggregate(rb)["f1"]
        entry = {"pages": len(shas), "f1_baseline": fa, "f1_candidate": fb, "delta_f1": fb - fa}
        if len(shas) >= MIN_PAGES_FOR_CI:
            lo, hi = bootstrap_delta_f1(ra, rb, resamples, seed)
            entry |= {"delta_f1_ci95": [lo, hi], "non_inferior": lo >= NON_INFERIORITY_MARGIN,
                      "f1_reason_to_switch": (fb - fa) >= SWITCH_DELTA_F1 and lo > 0}
        else:
            entry["delta_f1_ci95"] = None
        out[name] = entry
    groups = {}
    for group in sorted({gt.pages[s]["group"] for s in subsets[PRIMARY]}):
        shas = [s for s in subsets[PRIMARY] if gt.pages[s]["group"] == group]
        fa, fb = aggregate(_rows(gt, baseline, shas))["f1"], aggregate(_rows(gt, candidate, shas))["f1"]
        groups[group] = {"pages": len(shas), "f1_baseline": fa, "f1_candidate": fb, "delta_f1": fb - fa,
                         "regression": len(shas) >= STRATUM_MIN_PAGES and (fb - fa) < -STRATUM_MAX_DROP}
    primary = out[PRIMARY]
    return {"tool": _tool(), "inputs": _inputs(gt) | {"baseline": _pred_info(baseline), "candidate": _pred_info(candidate)},
            "protocol": _protocol(seed, resamples) | {"decisionRule": {
                "nonInferiority": f"ΔF1 CI lower bound >= {NON_INFERIORITY_MARGIN}", "reasonToSwitchF1": f"ΔF1 >= {SWITCH_DELTA_F1} and CI lower bound > 0",
                "groupRegression": f"no group with >= {STRATUM_MIN_PAGES} pages drops by more than {STRATUM_MAX_DROP} F1",
                "notCovered": "hard gates, polygon, operational and coverage clauses are evaluated elsewhere"}},
            "results": {"primary": PRIMARY, "strata": out, "perGroupPrimary": groups,
                        "summary": {"non_inferior": primary.get("non_inferior"), "f1_reason_to_switch": primary.get("f1_reason_to_switch"),
                                    "group_regressions": sorted(g for g, v in groups.items() if v["regression"])}},
            "warnings": [w for w in (f"baseline partial ({len(baseline['missingPages'])} missing)" if baseline["partial"] else None,
                                     f"candidate partial ({len(candidate['missingPages'])} missing)" if candidate["partial"] else None) if w]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("score", "compare"):
        p = sub.add_parser(name)
        p.add_argument("--holdout", required=True, type=Path, help="frozen holdout.json with testPageStrata")
        p.add_argument("--ground-truth", required=True, type=Path, help="split-manifest.json written with the holdout")
        p.add_argument("--seed", type=int, default=DEFAULT_SEED)
        p.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
        p.add_argument("--allow-partial", action="store_true", help="score missing pages as empty instead of refusing")
        p.add_argument("--output", required=True, type=Path)
    sub.choices["score"].add_argument("--predictions", required=True, type=Path)
    sub.choices["score"].add_argument("--cross-check-pycocotools", action="store_true", help="only if pycocotools is already installed")
    sub.choices["compare"].add_argument("--baseline", required=True, type=Path)
    sub.choices["compare"].add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.resamples < 100:
        parser.error("--resamples must be at least 100")
    try:
        gt = GroundTruth(args.holdout, args.ground_truth)
        if args.command == "score":
            result = score(gt, load_predictions(args.predictions, gt, args.allow_partial), args.resamples, args.seed, args.cross_check_pycocotools)
        else:
            result = compare(gt, load_predictions(args.baseline, gt, args.allow_partial),
                             load_predictions(args.candidate, gt, args.allow_partial), args.resamples, args.seed)
    except InputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    primary = result["results"]["strata"][PRIMARY]
    print(json.dumps({k: primary.get(k) for k in ("pages", "precision", "recall", "f1", "f1_ci95", "mAP50", "mAP50_95",
                                                  "f1_baseline", "f1_candidate", "delta_f1", "delta_f1_ci95") if k in primary}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
