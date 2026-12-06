#!/usr/bin/env python3
"""Run a fine-tuned RF-DETR ONNX export (candidate C2) on one split and write harness JSONL.

Export contract (``rfdetr`` ``model.export(format="onnx")``, checked against the session):

* input ``input`` float32 [1, 3, R, R] (R = 576 for RF-DETR Medium), RGB, ImageNet mean/std;
* ``dets`` [1, Q, 4]: cx, cy, w, h as fractions of the (stretched) input;
* ``labels`` [1, Q, C]: per-query class logits (sigmoid, not softmax).

Decoding reuses ``manga_panel_reference`` semantics: stretch resize to R x R with Pillow BILINEAR,
the same page-to-RGB edge rules and EXIF/eXIf orientation checks (orientation != 1 fails closed),
score = sigmoid(logit of the class channel), keep score >= threshold, box clamped to [0, 1] and
dropped when empty, no NMS, sorted by (-score, query index). Because the resize is a per-axis
stretch, the model's normalized boxes are already normalized page coordinates.

Differences from the reference, which is pinned to forkger/manga-panel-rfdetr: the class channel
(``--class-index``) and threshold are arguments, R and Q/C are read from the export, and the
reference's 2:1 aspect limit (a browser-route policy) is not applied, so wide strips are predicted
rather than skipped; the Go size limits still apply.

Class layout: ``--class-index`` is required; there is no default, because the panel channel depends
on the export. The DCM772 C2 export (rfdetr 1.13.0, ``num_classes: 1``, COCO category ``{"id": 1,
"name": "panel"}``) has C = 2 label channels and the panel is **channel 0**, measured on the
validation split (task p3w8, 122 pages, threshold 0): channel 0 mean page-max score 0.916 and argmax
of 32,720 queries; channel 1 mean page-max 0.020 and no score >= 0.05 on any page. Channel 0 at
threshold 0 reproduces the trainer's valid mAP50 (0.9790 vs 0.9788). The Phase 2 Manga export
(forkger/manga-panel-rfdetr) uses channel 1, so the id-equals-channel rule does not hold across
exports. The run summary reports per-channel score statistics (``channelStats``) so the choice can
be checked on the validation split before any test read.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

import manga_panel_reference as reference  # noqa: E402
import panel_predict_common as common  # noqa: E402

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
DEFAULT_THRESHOLD = 0.5
INPUT_NAME, BOX_OUTPUT, LOGIT_OUTPUT = "input", "dets", "labels"


def check_session(session: Any) -> dict:
    """Validate the export layout; return {"resolution", "queries", "channels"}."""
    inputs = session.get_inputs()
    if len(inputs) != 1 or inputs[0].name != INPUT_NAME or inputs[0].type != "tensor(float)":
        raise common.PredictorError(f"expected one float input {INPUT_NAME!r}, got {common.describe_session(session)}")
    shape = list(inputs[0].shape)
    if len(shape) != 4 or shape[:2] != [1, 3] or not all(isinstance(v, int) for v in shape[2:]) or shape[2] != shape[3]:
        raise common.PredictorError(f"input must be a static square [1, 3, R, R], got {shape}")
    by_name = {node.name: list(node.shape) for node in session.get_outputs()}
    if set(by_name) != {BOX_OUTPUT, LOGIT_OUTPUT}:
        raise common.PredictorError(f"outputs must be {BOX_OUTPUT}/{LOGIT_OUTPUT}, got {sorted(by_name)}")
    dets, labels = by_name[BOX_OUTPUT], by_name[LOGIT_OUTPUT]
    if len(dets) != 3 or dets[0] != 1 or dets[2] != 4 or len(labels) != 3 or labels[:2] != dets[:2]:
        raise common.PredictorError(f"unexpected output shapes {by_name}")
    return {"resolution": shape[2], "queries": dets[1], "channels": labels[2]}


def preprocess(data: bytes, page: dict, resolution: int) -> np.ndarray:
    """Page bytes -> [1, 3, R, R] float32 (reference edge rules, stretch, ImageNet normalization)."""
    if data.startswith(reference.PNG_SIGNATURE):
        try:
            orientation = reference.png_orientation(data[:reference.MAX_ORIENTATION_SCAN_BYTES])
        except reference.OrientationUnverifiable as error:
            raise common.PredictorError(f"{page['key']}: unsupported_orientation ({error})") from error
        if orientation != 1:
            raise common.PredictorError(f"{page['key']}: unsupported_orientation {orientation}")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.size != (page["width"], page["height"]):
                raise common.PredictorError(f"{page['key']}: decoded {image.size}, manifest says "
                                            f"{page['width']}x{page['height']}")
            reference.check_orientation(image)
            rgb = reference.page_to_rgb(image)
            resized = rgb.resize((resolution, resolution), resample=Image.Resampling.BILINEAR)
            pixels = np.asarray(resized, dtype=np.float32) / np.float32(255.0)
    except (OSError, Image.DecompressionBombError) as error:
        raise common.PredictorError(f"{page['key']}: cannot decode image ({error})") from error
    except RuntimeError as error:  # reference edge-rule refusals
        raise common.PredictorError(f"{page['key']}: {error}") from error
    mean = np.asarray(IMAGENET_MEAN, dtype=np.float32).reshape(1, 1, 3)
    std = np.asarray(IMAGENET_STD, dtype=np.float32).reshape(1, 1, 3)
    chw = np.transpose((pixels - mean) / std, (2, 0, 1))
    return np.ascontiguousarray(chw[np.newaxis], dtype=np.float32)


def sigmoid(values: np.ndarray) -> np.ndarray:
    """Numerically stable logistic, elementwise (matches reference.stable_sigmoid)."""
    values = np.asarray(values, dtype=np.float64)
    out = np.empty_like(values)
    positive = values >= 0
    out[positive] = 1.0 / (1.0 + np.exp(-values[positive]))
    exp = np.exp(values[~positive])
    out[~positive] = exp / (1.0 + exp)
    return out


def decode(boxes: np.ndarray, logits: np.ndarray, class_index: int, threshold: float) -> list[dict]:
    """``dets[0]`` [Q, 4] cxcywh and ``labels[0]`` [Q, C] -> normalized detections, best first."""
    if boxes.ndim != 2 or boxes.shape[1] != 4 or logits.ndim != 2 or logits.shape[0] != boxes.shape[0]:
        raise common.PredictorError(f"unexpected output shapes dets={boxes.shape}, labels={logits.shape}")
    if not 0 <= class_index < logits.shape[1]:
        raise common.PredictorError(f"class index {class_index} outside the {logits.shape[1]} label channels")
    if not (np.all(np.isfinite(boxes)) and np.all(np.isfinite(logits))):
        raise common.PredictorError("model outputs contain non-finite values")
    scores = sigmoid(logits[:, class_index])
    found = []
    for query in range(boxes.shape[0]):
        cx, cy, w, h = (float(v) for v in boxes[query])
        score = float(scores[query])
        if score < threshold or w <= 0 or h <= 0:
            continue
        x0, y0 = common.clamp_unit(cx - w / 2), common.clamp_unit(cy - h / 2)
        x1, y1 = common.clamp_unit(cx + w / 2), common.clamp_unit(cy + h / 2)
        if x1 <= x0 or y1 <= y0:
            continue
        found.append((score, query, [x0, y0, x1, y1]))
    found.sort(key=lambda item: (-item[0], item[1]))
    return [{"box": [round(v, common.COORD_DECIMALS) for v in box], "score": round(score, common.SCORE_DECIMALS)}
            for score, _, box in found]


def channel_stats(logits: np.ndarray) -> dict:
    """Per-channel max sigmoid and the number of queries whose argmax is that channel (one page)."""
    probabilities = sigmoid(logits)
    winners = np.bincount(np.argmax(logits, axis=1), minlength=logits.shape[1])
    return {"max": [round(float(v), 6) for v in probabilities.max(axis=0)], "argmaxQueries": winners.tolist()}


def predict_page(session: Any, layout: dict, settings: dict, page: dict, data: bytes) -> tuple[list, dict]:
    tensor = preprocess(data, page, layout["resolution"])
    started = time.perf_counter()
    dets, labels = session.run([BOX_OUTPUT, LOGIT_OUTPUT], {INPUT_NAME: tensor})
    model_ms = (time.perf_counter() - started) * 1000.0
    dets, labels = np.asarray(dets, dtype=np.float32), np.asarray(labels, dtype=np.float32)
    expected = (1, layout["queries"])
    if dets.shape != expected + (4,) or labels.shape != expected + (layout["channels"],):
        raise common.PredictorError(f"{page['key']}: unexpected outputs dets={dets.shape}, labels={labels.shape}")
    detections = decode(dets[0], labels[0], settings["classIndex"], settings["threshold"])
    return detections, {"modelMs": round(model_ms, 1), "kept": len(detections), "channels": channel_stats(labels[0])}


def summarize_channels(rows: list[dict], class_index: int) -> dict:
    """Mean over pages of each channel's per-page max score; total argmax wins per channel."""
    per_page = [row["meta"]["channels"] for row in rows]
    maxima = np.asarray([p["max"] for p in per_page], dtype=np.float64)
    wins = np.asarray([p["argmaxQueries"] for p in per_page], dtype=np.int64).sum(axis=0)
    return {"classIndex": class_index, "meanPageMax": [round(float(v), 4) for v in maxima.mean(axis=0)],
            "argmaxQueries": wins.tolist(), "pages": len(per_page)}


def build_header(args, model_sha: str, runtime: dict, session: Any, layout: dict, settings: dict,
                 manifest_info: dict) -> dict:
    detector_id = args.detector_id or (f"C2 rf-detr onnx {model_sha[:12]} class{settings['classIndex']} "
                                       f"score>={settings['threshold']}")
    return {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "normalized_page",
            "detector": {"id": detector_id, "family": "rfdetr-onnx", "model": str(args.model), "modelSha256": model_sha,
                         "layout": layout, "settings": settings, "runtime": runtime,
                         "session": common.describe_session(session), "splitManifest": manifest_info,
                         "scriptSha256": common.sha256_file(Path(__file__)),
                         "commonSha256": common.sha256_file(Path(common.__file__)),
                         "referenceSha256": common.sha256_file(Path(reference.__file__)),
                         "versions": common.package_versions(("numpy", "Pillow", "onnxruntime")),
                         "createdUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}}


def run(args, session_factory=common.create_cpu_session) -> dict:
    if not 0 <= args.threshold <= 1 or args.class_index < 0:
        raise common.PredictorError("need 0 <= threshold <= 1 and class-index >= 0")
    if args.score and args.split == "test":
        raise common.PredictorError("--score is refused on the test split")
    settings = {"classIndex": args.class_index, "threshold": args.threshold, "nms": False,
                "resize": "stretch, Pillow BILINEAR", "normalize": {"mean": IMAGENET_MEAN, "std": IMAGENET_STD},
                "scoreRule": "sigmoid(labels[:, classIndex]) >= threshold"}
    pages, manifest_info = common.load_split_pages(args.split_manifest, args.split, args.confirm_test_read, args.limit)
    model = Path(args.model).expanduser().resolve()
    if not model.is_file():
        raise common.PredictorError(f"model must exist locally: {model}")
    model_sha = common.sha256_file(model)
    session, runtime = session_factory(model, args.threads)
    layout = check_session(session)
    if args.class_index >= layout["channels"]:
        raise common.PredictorError(f"class index {args.class_index} outside the {layout['channels']} label channels")
    header = build_header(args, model_sha, runtime, session, layout, settings, manifest_info)
    rows, timing = common.run_pages(pages, lambda page, data: predict_page(session, layout, settings, page, data),
                                    progress=not args.quiet)
    summary = common.finish(args, header, rows, pages, timing)
    summary["channelStats"] = summarize_channels(rows, args.class_index)
    return summary


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common.add_common_arguments(parser)
    parser.add_argument("--class-index", type=int, required=True,
                        help="label channel of the panel class (required; DCM772 C2 export: 0, Manga B1: 1)")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help="keep score >= threshold")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        summary = run(args)
    except (OSError, common.PredictorError, ValueError) as error:
        print(f"predict_rfdetr_onnx failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
