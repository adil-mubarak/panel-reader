"""Shared plumbing for the Phase 3 candidate predictors (``predict_yolo_seg_onnx.py``, ``predict_rfdetr_onnx.py``).

A predictor reads the pages of one split from a DCM772 ``split-manifest.json`` (image keys are paths
relative to the manifest's directory; ``sha256``, ``width`` and ``height`` are the source image's),
runs a local ONNX model on the CPU and writes harness JSONL for ``evaluate_detections.py``::

    {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "normalized_page", "detector": {...}}
    {"page": "<page sha256>", "detections": [{"box": [x1, y1, x2, y2], "score": s, "polygon": [[x, y], ...]}],
     "meta": {...}}

Coordinates: ``box`` and ``polygon`` are fractions of the source page width/height (origin top-left,
x right, y down), i.e. source-image pixels divided by the manifest width/height. Model-input
(letterboxed or stretched) coordinates never leave a predictor.

The test split is refused unless ``--confirm-test-read`` is given: the frozen test set is read once
per candidate, by the lead, after pre-registration. ``--score`` (valid/train only) prints a quick
P/R/F1 at IoU >= 0.5 with the harness's matcher, for threshold tuning on the validation split.
No network access; model files are never downloaded.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

import evaluate_detections as harness  # noqa: E402  (same directory; geometry checks and the matcher)

SPLITS = ("train", "valid", "test")
MAX_PAGE_SIDE = 65_535  # mirrors the Go import limits and manga_panel_reference
MAX_PAGE_PIXELS = 60_000_000
MAX_POLYGON_POINTS = harness.MAX_POLYGON_POINTS
SCORE_DECIMALS = 8
COORD_DECIMALS = 7


class PredictorError(RuntimeError):
    """A page, manifest or model failed validation; the message names the item."""


def sha256_file(path: Path) -> str:
    return harness.sha256_file(Path(path))


def load_split_pages(manifest_path: Path, split: str, confirm_test_read: bool = False,
                     limit: int | None = None) -> tuple[list[dict], dict]:
    """Return the manifest's pages of ``split`` in key order, plus manifest identity.

    Every page carries its absolute image path, sha256, width, height and the panel boxes in pixels.
    """
    if split not in SPLITS:
        raise PredictorError(f"split must be one of {SPLITS}")
    if split == "test" and not confirm_test_read:
        raise PredictorError("the test split is read once per candidate by the lead after pre-registration; "
                             "pass --confirm-test-read only for that run")
    manifest_path = Path(manifest_path).expanduser().resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PredictorError(f"{manifest_path}: cannot read JSON ({error})") from error
    images = manifest.get("images") if isinstance(manifest, dict) else None
    if not isinstance(images, dict):
        raise PredictorError(f"{manifest_path}: expected a split manifest with an 'images' object")
    root = manifest_path.parent
    pages, seen = [], set()
    for key in sorted(images):
        entry = images[key]
        if not isinstance(entry, dict) or entry.get("split") != split:
            continue
        sha = entry.get("sha256")
        if not isinstance(sha, str) or not harness.SHA_RE.match(sha):
            raise PredictorError(f"{manifest_path}: {key}: invalid sha256")
        if sha in seen:
            raise PredictorError(f"{manifest_path}: {key}: duplicate page sha256 {sha}")
        seen.add(sha)
        width, height = entry.get("width"), entry.get("height")
        if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in (width, height)):
            raise PredictorError(f"{manifest_path}: {key}: width/height must be positive integers")
        if width > MAX_PAGE_SIDE or height > MAX_PAGE_SIDE or width * height > MAX_PAGE_PIXELS:
            raise PredictorError(f"{manifest_path}: {key}: page {width}x{height} exceeds the size limits")
        path = (root / key).resolve()
        if root not in path.parents:
            raise PredictorError(f"{manifest_path}: {key}: image path escapes the manifest directory")
        boxes = []
        for label in entry.get("labels") or []:
            pixels = label.get("pixels") if isinstance(label, dict) else None
            if isinstance(pixels, list) and len(pixels) == 4 and all(harness.is_number(v) for v in pixels):
                boxes.append([float(v) for v in pixels])
        pages.append({"key": key, "path": path, "sha256": sha, "width": width, "height": height,
                      "gt_pixels": boxes, "stratum": entry.get("stratum")})
        if limit is not None and len(pages) >= limit:
            break
    if not pages:
        raise PredictorError(f"{manifest_path}: no pages in split {split!r}")
    return pages, {"path": str(manifest_path), "sha256": sha256_file(manifest_path), "split": split}


def read_page_bytes(page: dict) -> bytes:
    """Read the image file and verify it is the manifest's page (sha256)."""
    try:
        data = page["path"].read_bytes()
    except OSError as error:
        raise PredictorError(f"{page['key']}: cannot read image ({error})") from error
    if hashlib.sha256(data).hexdigest() != page["sha256"]:
        raise PredictorError(f"{page['key']}: image sha256 differs from the manifest")
    return data


def create_cpu_session(model_path: Path, threads: int = 1) -> tuple[Any, dict]:
    """ONNX Runtime CPU session, sequential execution; ``threads`` intra-op threads (1 = deterministic)."""
    try:
        import onnxruntime as ort
    except ImportError as error:  # never installed or downloaded by this script
        raise PredictorError("onnxruntime is not installed (see requirements-browser-reference.txt)") from error
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = int(threads)
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model_path), sess_options=options, providers=["CPUExecutionProvider"])
    return session, {"name": "onnxruntime", "version": ort.__version__, "provider": "CPUExecutionProvider",
                     "executionMode": "ORT_SEQUENTIAL", "intraOpThreads": int(threads), "interOpThreads": 1}


def describe_session(session: Any) -> dict:
    return {"inputs": [[n.name, list(n.shape), n.type] for n in session.get_inputs()],
            "outputs": [[n.name, list(n.shape), n.type] for n in session.get_outputs()]}


def package_versions(names: tuple[str, ...]) -> dict:
    versions = {"python": sys.version.split()[0]}
    for name in names:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def clamp_unit(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def harness_detection(box_px: tuple[float, float, float, float], score: float, width: int, height: int,
                      polygon_px: list | None = None, meta: dict | None = None) -> dict | None:
    """Source-pixel box (and optional polygon) -> normalized harness detection; None if empty."""
    x1, y1, x2, y2 = (clamp_unit(box_px[0] / width), clamp_unit(box_px[1] / height),
                      clamp_unit(box_px[2] / width), clamp_unit(box_px[3] / height))
    if not (x2 > x1 and y2 > y1):
        return None
    detection = {"box": [round(v, COORD_DECIMALS) for v in (x1, y1, x2, y2)],
                 "score": round(min(1.0, max(0.0, float(score))), SCORE_DECIMALS)}
    if polygon_px is not None:
        points = [[round(clamp_unit(x / width), COORD_DECIMALS), round(clamp_unit(y / height), COORD_DECIMALS)]
                  for x, y in polygon_px]
        if valid_polygon(points):
            detection["polygon"] = points
    if meta:
        detection["meta"] = meta
    return detection


def valid_polygon(points: list) -> bool:
    """The harness's own acceptance rule: 3..512 points, non-zero area, simple (no self-intersection)."""
    if not 3 <= len(points) <= MAX_POLYGON_POINTS:
        return False
    tuples = [tuple(p) for p in points]
    return abs(harness.polygon_area(tuples)) >= 1e-12 and harness.polygon_is_simple(tuples)


def score_split(pages: list[dict], predictions: dict[str, list]) -> dict:
    """P/R/F1 at IoU >= 0.5 (harness matcher) over non-test pages; for validation-split tuning only."""
    tp = fp = fn = 0
    for page in pages:
        width, height = page["width"], page["height"]
        gt = [(b[0] / width, b[1] / height, b[2] / width, b[3] / height) for b in page["gt_pixels"]]
        preds = [{"score": d["score"], "box": tuple(d["box"])} for d in predictions.get(page["sha256"], [])]
        ious, _ = harness.match(gt, preds)
        tp += len(ious)
        fp += len(preds) - len(ious)
        fn += len(gt) - len(ious)
    precision, recall, f1 = harness.prf(tp, fp, fn)
    return {"pages": len(pages), "tp": tp, "fp": fp, "fn": fn, "precision": round(precision, 4),
            "recall": round(recall, 4), "f1": round(f1, 4), "iouThreshold": harness.IOU_THRESHOLD}


def write_predictions(output: Path, header: dict, rows: list[dict]) -> None:
    """Write the JSONL atomically (temporary file + rename)."""
    output = Path(output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(header, sort_keys=True, allow_nan=False) + "\n")
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
    os.replace(temporary, output)


def run_pages(pages: list[dict], predict_page: Callable[[dict, bytes], tuple[list, dict]],
              progress: bool = True) -> tuple[list[dict], dict]:
    """Run ``predict_page(page, image_bytes) -> (detections, meta)`` over the pages; collect timing."""
    rows, model_ms, total_ms = [], [], []
    for index, page in enumerate(pages, 1):
        started = time.perf_counter()
        data = read_page_bytes(page)
        detections, meta = predict_page(page, data)
        elapsed = (time.perf_counter() - started) * 1000.0
        total_ms.append(elapsed)
        if "modelMs" in meta:
            model_ms.append(meta["modelMs"])
        rows.append({"page": page["sha256"], "detections": detections,
                     "meta": {"key": page["key"], "width": page["width"], "height": page["height"],
                              "pageMs": round(elapsed, 1), **meta}})
        if progress:
            print(f"[{index}/{len(pages)}] {page['key']}: {len(detections)} detections, {elapsed:.0f} ms",
                  file=sys.stderr, flush=True)
    timing = {"pages": len(pages), "pageMsMedian": _median(total_ms), "pageMsMax": round(max(total_ms), 1),
              "modelMsMedian": _median(model_ms) if model_ms else None}
    return rows, timing


def _median(values: list[float]) -> float:
    return round(float(np.median(np.asarray(values, dtype=np.float64))), 1)


def add_common_arguments(parser) -> None:
    parser.add_argument("--model", type=Path, required=True, help="local ONNX file; never downloaded")
    parser.add_argument("--split-manifest", type=Path, required=True,
                        help="split-manifest.json; image keys are relative to its directory")
    parser.add_argument("--split", choices=SPLITS, required=True)
    parser.add_argument("--confirm-test-read", action="store_true",
                        help="required for --split test (the lead's single pre-registered test read)")
    parser.add_argument("--output", type=Path, required=True, help="harness JSONL to write")
    parser.add_argument("--detector-id", help="detector.id in the header (default: derived from the model)")
    parser.add_argument("--threads", type=int, default=1, help="ONNX Runtime intra-op threads (default 1)")
    parser.add_argument("--limit", type=int, help="only the first N pages of the split (smoke runs)")
    parser.add_argument("--score", action="store_true",
                        help="print P/R/F1 at IoU 0.5 against the split's labels (refused for test)")
    parser.add_argument("--quiet", action="store_true")


def finish(args, header: dict, rows: list[dict], pages: list[dict], timing: dict) -> dict:
    """Write the predictions and return the run summary (printed by the caller)."""
    if args.score and args.split == "test":
        raise PredictorError("--score is refused on the test split; score test pages with evaluate_detections.py")
    write_predictions(args.output, header, rows)
    summary = {"output": str(Path(args.output).expanduser().resolve()), "modelSha256": header["detector"]["modelSha256"],
               "split": args.split, "timing": timing,
               "detections": sum(len(r["detections"]) for r in rows),
               "polygons": sum(1 for r in rows for d in r["detections"] if "polygon" in d)}
    if args.score:
        summary["score"] = score_split(pages, {r["page"]: r["detections"] for r in rows})
    return summary
