#!/usr/bin/env python3
"""Choose a candidate's operating score threshold on the VALIDATION split (pre-registration §2.3).

Input: one harness JSONL written by ``predict_yolo_seg_onnx.py`` or ``predict_rfdetr_onnx.py`` on the
valid split at an emission cut-off at or below the lowest grid threshold (C1: ``--conf 0.001``; C2:
``--threshold 0``), and the DCM772 ``split-manifest.json`` whose ``split == "valid"`` entries carry the
panel boxes (``labels[].pixels``, source-image pixels).

Procedure (frozen in ``docs/phases/phase-3/CANDIDATE_DECISION_PREREGISTRATION.md`` §2.3):

* grid: score thresholds 0.05, 0.06, ..., 0.95 (91 values);
* at each threshold the detections that the predictor itself would keep are retained (C1 keeps
  ``score > conf``, strict; C2 keeps ``score >= threshold``; the rule is read from the predictions
  header and may be given explicitly), then every valid page is matched with the harness's IoU 0.5
  one-to-one greedy matcher (``evaluate_detections.page_row`` / ``aggregate`` / ``prf``, imported
  unchanged, so the test harness hash stays as frozen);
* choice: highest F1@0.5; ties go to the lower false positives per page, then to the HIGHER
  threshold. Ties are decided on exact integer counts (F1 = 2TP / (2TP + FP + FN) as a fraction,
  FP per page = FP / pages with a fixed page count), so float rounding cannot break or create a tie;
* a choice of 0.05 or 0.95 is flagged as a boundary choice and still used (the grid is not widened).

Filtering a low-cut-off run is exactly equivalent to running the predictor at the chosen threshold
because both predictors are monotone in the cut-off: RF-DETR has no NMS, and YOLO's greedy NMS keeps
a box only if no higher-scoring box suppresses it, which no cut-off at or below that box's score can
change. Two caps could break this and are checked: YOLO's ``max_det`` (a page that hit the cap with
its lowest kept score above the lowest grid threshold is refused) and the 30,000 pre-NMS candidates
(above the anchor count of the C1 export, so it never binds; reported, not assumed). Scores in the
file are rounded to 8 decimals; scores within 1e-8 of a grid threshold are counted and reported so
a rounding-sensitive choice is visible.

The script also reports COCO-style mAP50 / mAP50:95 (``evaluate_detections.coco_map``) of the
unfiltered file, which is the pipeline sanity check of §2.2 against the trainer's valid mAP50.

The test split is refused unconditionally: there is no flag to read it. Output is one JSON document.
No network access, no model inference.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

import evaluate_detections as harness  # noqa: E402  (imported, never modified)

TOOL_VERSION = 1
ALLOWED_SPLITS = ("train", "valid")
GRID = tuple(round(0.05 + 0.01 * step, 2) for step in range(91))  # 0.05 .. 0.95
SCORE_RULES = {"gt": "score > threshold", "ge": "score >= threshold"}
FAMILY_RULES = {"ultralytics-yolo-seg-onnx": ("gt", "conf"), "rfdetr-onnx": ("ge", "threshold")}
ROUNDING_WINDOW = 1e-8
YOLO_MAX_NMS = 30_000


class ThresholdError(ValueError):
    """Invalid input; the message names the item."""


def load_split_ground_truth(manifest_path: Path, split: str = "valid") -> tuple[list[dict], dict]:
    """Pages of a non-test split as harness page dicts (``gt`` in normalized page coordinates)."""
    if split not in ALLOWED_SPLITS:
        raise ThresholdError(f"split must be one of {ALLOWED_SPLITS}; the test split is never read by this tool")
    manifest_path = Path(manifest_path).expanduser().resolve()
    manifest = harness._load_json(manifest_path)
    images = manifest.get("images") if isinstance(manifest, dict) else None
    if not isinstance(images, dict):
        raise ThresholdError(f"{manifest_path}: expected a split manifest with an 'images' object")
    pages = []
    seen = set()
    for key in sorted(images):
        entry = images[key]
        if not isinstance(entry, dict) or entry.get("split") != split:
            continue
        sha = entry.get("sha256")
        if not isinstance(sha, str) or not harness.SHA_RE.match(sha) or sha in seen:
            raise ThresholdError(f"{manifest_path}: {key}: invalid or duplicate sha256")
        seen.add(sha)
        width, height = entry.get("width"), entry.get("height")
        if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in (width, height)):
            raise ThresholdError(f"{manifest_path}: {key}: width/height must be positive integers")
        boxes = []
        for index, label in enumerate(entry.get("labels") or []):
            pixels = label.get("pixels") if isinstance(label, dict) else None
            if not (isinstance(pixels, list) and len(pixels) == 4 and all(harness.is_number(v) for v in pixels)):
                raise ThresholdError(f"{manifest_path}: {key}: label {index + 1}: pixels must be [x1, y1, x2, y2]")
            x1, y1, x2, y2 = pixels
            if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
                raise ThresholdError(f"{manifest_path}: {key}: label {index + 1}: box outside the {width}x{height} page")
            boxes.append((x1 / width, y1 / height, x2 / width, y2 / height))
        pages.append({"sha256": sha, "key": key, "alias": harness.page_alias(key), "group": entry.get("group") or entry.get("book"),
                      "stratum": split, "width": width, "height": height, "gt": boxes, "gt_polygons": [None] * len(boxes)})
    if not pages:
        raise ThresholdError(f"{manifest_path}: no pages in split {split!r}")
    return pages, {"path": str(manifest_path), "sha256": harness.sha256_file(manifest_path), "split": split}


def load_predictions(path: Path, pages: list[dict], manifest_info: dict) -> dict:
    """Validate a predictor JSONL against the split's pages; boxes are returned normalized."""
    path = Path(path).expanduser().resolve()
    if path.stat().st_size > harness.MAX_PREDICTIONS_BYTES:
        raise ThresholdError(f"{path}: larger than {harness.MAX_PREDICTIONS_BYTES} bytes")
    by_sha = {page["sha256"]: page for page in pages}
    header, found, meta = None, {}, {}
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            where = f"{path}:{number}"
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ThresholdError(f"{where}: invalid JSON ({error})") from error
            if header is None:
                try:
                    header = harness._check_header(row, where)
                except harness.InputError as error:
                    raise ThresholdError(str(error)) from error
                continue
            if not isinstance(row, dict) or set(row) - {"page", "detections", "meta"} or "page" not in row or "detections" not in row:
                raise ThresholdError(f"{where}: a page line needs 'page' and 'detections' (and optional 'meta')")
            sha = row["page"]
            if sha not in by_sha:
                raise ThresholdError(f"{where}: page {sha!r} is not a page of the {manifest_info['split']} split")
            if sha in found:
                raise ThresholdError(f"{where}: page {sha!r} appears twice")
            detections = row["detections"]
            if not isinstance(detections, list) or len(detections) > harness.MAX_DETECTIONS_PER_PAGE:
                raise ThresholdError(f"{where}: detections must be a list of at most {harness.MAX_DETECTIONS_PER_PAGE}")
            page, parsed = by_sha[sha], []
            for index, det in enumerate(detections):
                dwhere = f"{where}: detection {index + 1}"
                if not isinstance(det, dict) or det.get("box") is None:
                    raise ThresholdError(f"{dwhere}: needs a box")
                score = det.get("score")
                if not harness.is_number(score) or not 0 <= score <= 1:
                    raise ThresholdError(f"{dwhere}: score must be a number in [0, 1]")
                try:
                    box = harness._check_box(det["box"], page["width"], page["height"], header["coordinateSpace"], dwhere)
                except harness.InputError as error:
                    raise ThresholdError(str(error)) from error
                parsed.append({"score": float(score), "box": box, "polygon": None})
            found[sha] = parsed
            meta[sha] = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    if header is None:
        raise ThresholdError(f"{path}: empty file (no header)")
    missing = sorted(set(by_sha) - set(found))
    if missing:
        raise ThresholdError(f"{path}: covers {len(found)} of {len(by_sha)} {manifest_info['split']} pages; "
                             f"missing e.g. {by_sha[missing[0]]['key']}")
    recorded = (header.get("detector") or {}).get("splitManifest") or {}
    if recorded.get("split") not in (None, manifest_info["split"]):
        raise ThresholdError(f"{path}: written for split {recorded.get('split')!r}, not {manifest_info['split']!r}")
    if recorded.get("sha256") not in (None, manifest_info["sha256"]):
        raise ThresholdError(f"{path}: written from split manifest {recorded.get('sha256')}, not {manifest_info['sha256']}")
    return {"path": str(path), "sha256": harness.sha256_file(path), "header": header, "pages": found, "meta": meta}


def resolve_rule(header: dict, explicit: str | None) -> tuple[str, float | None, dict]:
    """Return (score rule, emission cut-off of the file or None, predictor settings)."""
    detector = header.get("detector") or {}
    settings = detector.get("settings") or {}
    family_rule, cutoff_key = FAMILY_RULES.get(detector.get("family"), (None, None))
    rule = explicit or family_rule
    if rule not in SCORE_RULES:
        raise ThresholdError(f"unknown predictor family {detector.get('family')!r}: pass --score-rule gt|ge")
    if explicit and family_rule and explicit != family_rule:
        raise ThresholdError(f"--score-rule {explicit} contradicts the {detector.get('family')} predictor ({family_rule})")
    cutoff = settings.get(cutoff_key) if cutoff_key else None
    return rule, (float(cutoff) if harness.is_number(cutoff) else None), settings


def check_monotone(predictions: dict, rule: str, cutoff: float | None, settings: dict) -> dict:
    """Refuse a file whose low-cut-off run could differ from a run at a grid threshold."""
    lowest = GRID[0]
    if cutoff is None:
        raise ThresholdError("the predictions header records no emission cut-off; it must be <= the lowest grid threshold")
    if cutoff > lowest:
        raise ThresholdError(f"the predictions were cut at {cutoff} > {lowest}; rerun the predictor below the grid")
    max_det = settings.get("maxDet")
    capped = []
    if isinstance(max_det, int) and max_det > 0:
        for sha, dets in predictions["pages"].items():
            if len(dets) >= max_det and min(d["score"] for d in dets) > lowest:
                capped.append(sha)
    if capped:
        raise ThresholdError(f"{len(capped)} page(s) hit max_det={max_det} above score {lowest}; filtering would differ "
                             "from a direct run at the chosen threshold")
    candidates = [m.get("candidates") for m in predictions["meta"].values() if isinstance(m.get("candidates"), int)]
    if candidates and max(candidates) > YOLO_MAX_NMS:
        raise ThresholdError(f"a page had {max(candidates)} pre-NMS candidates > {YOLO_MAX_NMS}; the cap could bind")
    return {"emissionCutoff": cutoff, "maxDet": max_det, "maxDetCappedPages": 0,
            "maxPreNmsCandidates": max(candidates) if candidates else None}


def keep(score: float, threshold: float, rule: str) -> bool:
    return score > threshold if rule == "gt" else score >= threshold


def evaluate_at(pages: list[dict], predictions: dict, threshold: float, rule: str) -> dict:
    rows = [harness.page_row(page, [d for d in predictions[page["sha256"]] if keep(d["score"], threshold, rule)])
            for page in pages]
    result = harness.aggregate(rows)
    tp, fp, fn = result["tp"], result["fp"], result["fn"]
    exact_f1 = Fraction(2 * tp, 2 * tp + fp + fn) if 2 * tp + fp + fn else Fraction(0)
    return {"threshold": threshold, "tp": tp, "fp": fp, "fn": fn, "precision": result["precision"],
            "recall": result["recall"], "f1": result["f1"], "f1Exact": f"{exact_f1.numerator}/{exact_f1.denominator}",
            "fpPerPage": result["fp_per_page"], "meanIoUMatched": result["mean_iou_matched"],
            "noEditRate": result["no_edit_rate"], "nonpanelPages": result["nonpanel_pages"],
            "nonpanelPredPerPage": result["nonpanel_pred_per_page"], "_f1": exact_f1}


def choose(table: list[dict]) -> dict:
    """Highest exact F1; ties -> fewer FP (same page count, so lower FP per page); then higher threshold."""
    return max(table, key=lambda row: (row["_f1"], -row["fp"], row["threshold"]))


def near_grid(predictions: dict) -> int:
    return sum(1 for dets in predictions.values() for d in dets
               if any(abs(d["score"] - t) <= ROUNDING_WINDOW for t in GRID))


def select(pages: list[dict], predictions: dict, manifest_info: dict, explicit_rule: str | None = None) -> dict:
    rule, cutoff, settings = resolve_rule(predictions["header"], explicit_rule)
    monotone = check_monotone(predictions, rule, cutoff, settings)
    table = [evaluate_at(pages, predictions["pages"], t, rule) for t in GRID]
    best = choose(table)
    tied = [row["threshold"] for row in table if row["_f1"] == best["_f1"]]
    chosen = {k: v for k, v in best.items() if not k.startswith("_")}
    unfiltered = harness.coco_map(pages, predictions["pages"])
    at_choice = harness.coco_map(pages, {sha: [d for d in dets if keep(d["score"], best["threshold"], rule)]
                                         for sha, dets in predictions["pages"].items()})
    detector = predictions["header"].get("detector") or {}
    return {
        "tool": {"name": "select_valid_threshold.py", "version": TOOL_VERSION,
                 "sha256": harness.sha256_file(Path(__file__)),
                 "harness": {"name": "evaluate_detections.py", "version": harness.TOOL_VERSION,
                             "sha256": harness.sha256_file(Path(harness.__file__))},
                 "runUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        "inputs": {"splitManifest": manifest_info, "pages": len(pages), "gtBoxes": sum(len(p["gt"]) for p in pages),
                   "predictions": {"path": predictions["path"], "sha256": predictions["sha256"],
                                   "detectorId": detector.get("id"), "family": detector.get("family"),
                                   "modelSha256": detector.get("modelSha256"), "settings": settings}},
        "protocol": {"grid": [GRID[0], GRID[-1], 0.01], "gridSize": len(GRID), "scoreRule": SCORE_RULES[rule],
                     "matching": "evaluate_detections.page_row (IoU >= 0.5, one-to-one greedy), imported unchanged",
                     "choice": "max F1@0.5 (exact counts); ties -> lower FP per page; then higher threshold",
                     "boundary": "0.05 or 0.95 is recorded as a boundary choice and still used",
                     "monotoneFilterChecks": monotone, "scoresWithin1e-8OfGrid": near_grid(predictions["pages"])},
        "choice": chosen | {"boundary": best["threshold"] in (GRID[0], GRID[-1]), "f1TiedThresholds": tied},
        "mapUnfiltered": unfiltered,
        "mapAtChoice": at_choice,
        "grid": [{k: v for k, v in row.items() if not k.startswith("_")} for row in table],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--predictions", type=Path, required=True, help="predictor JSONL on the valid split")
    parser.add_argument("--split-manifest", type=Path, required=True)
    parser.add_argument("--split", choices=ALLOWED_SPLITS, default="valid", help="never test (default valid)")
    parser.add_argument("--score-rule", choices=sorted(SCORE_RULES), help="override; default from the predictor family")
    parser.add_argument("--output", type=Path, help="write the JSON here as well as to stdout")
    args = parser.parse_args(argv)
    try:
        pages, manifest_info = load_split_ground_truth(args.split_manifest, args.split)
        predictions = load_predictions(args.predictions, pages, manifest_info)
        result = select(pages, predictions, manifest_info, args.score_rule)
    except (OSError, ThresholdError, harness.InputError) as error:
        print(f"select_valid_threshold failed: {error}", file=sys.stderr)
        return 2
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        args.output.expanduser().resolve().write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
