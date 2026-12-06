"""Unit tests for the valid-split threshold tool (pre-registration §2.3); synthetic manifests only."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path

SCRIPT_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import evaluate_detections as harness  # noqa: E402
import select_valid_threshold as tool  # noqa: E402

SHA_A, SHA_B, SHA_C = ("a" * 64), ("b" * 64), ("c" * 64)


def manifest(pages: dict, split: str = "valid") -> dict:
    """pages: sha -> list of pixel boxes on a 100x200 page."""
    images = {f"{split}/images/{sha[:4]}.png": {"split": split, "sha256": sha, "width": 100, "height": 200,
                                                "labels": [{"pixels": box} for box in boxes]}
              for sha, boxes in pages.items()}
    images["test/images/zzzz.png"] = {"split": "test", "sha256": "f" * 64, "width": 100, "height": 200,
                                      "labels": [{"pixels": [0, 0, 50, 50]}]}
    return {"images": images}


def header(family="rfdetr-onnx", settings=None, split_manifest=None):
    detector = {"id": "synthetic", "family": family, "modelSha256": "0" * 64,
                "settings": settings if settings is not None else {"threshold": 0.0}}
    if split_manifest is not None:
        detector["splitManifest"] = split_manifest
    return {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "normalized_page", "detector": detector}


class Workspace:
    def __init__(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def write_manifest(self, data) -> Path:
        path = self.root / "split-manifest.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def write_predictions(self, head, rows) -> Path:
        path = self.root / "predictions.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in [head, *rows]) + "\n", encoding="utf-8")
        return path

    def load(self, data, head, rows, split="valid"):
        pages, info = tool.load_split_ground_truth(self.write_manifest(data), split)
        return pages, info, tool.load_predictions(self.write_predictions(head, rows), pages, info)


GT_BOX = [10, 20, 60, 120]  # pixels on 100x200 -> normalized (0.1, 0.1, 0.6, 0.6)
HIT = [0.1, 0.1, 0.6, 0.6]
MISS = [0.7, 0.7, 0.9, 0.9]


class GridAndRules(unittest.TestCase):
    def test_grid_is_005_to_095_in_001_steps(self):
        self.assertEqual(len(tool.GRID), 91)
        self.assertEqual(tool.GRID[0], 0.05)
        self.assertEqual(tool.GRID[-1], 0.95)
        self.assertTrue(all(abs(b - a - 0.01) < 1e-9 for a, b in zip(tool.GRID, tool.GRID[1:])))
        self.assertIn(0.5, tool.GRID)

    def test_keep_rules_match_the_predictors(self):
        self.assertFalse(tool.keep(0.5, 0.5, "gt"))  # YOLO: score > conf
        self.assertTrue(tool.keep(0.5, 0.5, "ge"))  # RF-DETR: score >= threshold
        self.assertTrue(tool.keep(0.51, 0.5, "gt"))

    def test_rule_from_family_and_conflicting_override(self):
        self.assertEqual(tool.resolve_rule(header("ultralytics-yolo-seg-onnx", {"conf": 0.001}), None)[:2], ("gt", 0.001))
        self.assertEqual(tool.resolve_rule(header("rfdetr-onnx", {"threshold": 0}), None)[:2], ("ge", 0.0))
        with self.assertRaises(tool.ThresholdError):
            tool.resolve_rule(header("rfdetr-onnx"), "gt")
        with self.assertRaises(tool.ThresholdError):
            tool.resolve_rule(header("unknown"), None)
        self.assertEqual(tool.resolve_rule(header("unknown", {}), "ge")[0], "ge")


class Choice(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.addCleanup(self.ws.directory.cleanup)

    def test_harness_matcher_counts_and_higher_threshold_on_full_tie(self):
        data = manifest({SHA_A: [GT_BOX], SHA_B: []})
        rows = [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.9}, {"box": MISS, "score": 0.03}]},
                {"page": SHA_B, "detections": []}]
        pages, info, preds = self.ws.load(data, header(), rows)
        result = tool.select(pages, preds, info)
        # 0.05..0.90 all give TP 1 FP 0 FN 0: full tie -> the HIGHEST of them (0.90); 0.91+ lose the hit.
        self.assertEqual(result["choice"]["threshold"], 0.9)
        self.assertEqual((result["choice"]["tp"], result["choice"]["fp"], result["choice"]["fn"]), (1, 0, 0))
        self.assertEqual(result["choice"]["f1TiedThresholds"][0], 0.05)
        self.assertFalse(result["choice"]["boundary"])
        self.assertEqual(result["inputs"]["pages"], 2)  # the test entry is never loaded

    def test_ge_rule_keeps_a_score_equal_to_the_threshold(self):
        data = manifest({SHA_A: [GT_BOX]})
        pages, info, preds = self.ws.load(data, header(), [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.95}]}])
        self.assertEqual(tool.select(pages, preds, info)["choice"]["threshold"], 0.95)  # >= keeps it at 0.95

    def test_gt_rule_drops_a_score_equal_to_the_threshold(self):
        data = manifest({SHA_A: [GT_BOX]})
        head = header("ultralytics-yolo-seg-onnx", {"conf": 0.001, "maxDet": 300})
        pages, info, preds = self.ws.load(data, head, [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.95}]}])
        result = tool.select(pages, preds, info)
        self.assertEqual(result["choice"]["threshold"], 0.94)  # strict >: 0.95 is dropped at 0.95
        self.assertEqual(result["grid"][-1]["tp"], 0)

    def test_boundary_choice_is_flagged(self):
        data = manifest({SHA_A: [GT_BOX]})
        pages, info, preds = self.ws.load(data, header(), [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.05}]}])
        result = tool.select(pages, preds, info)
        self.assertEqual(result["choice"]["threshold"], 0.05)
        self.assertTrue(result["choice"]["boundary"])

    def test_tie_on_f1_goes_to_lower_fp_before_threshold(self):
        # Exact F1 ties with different FP: (tp=1, fp=2, fn=0) -> 2/4 = 1/2 and (tp=1, fp=0, fn=2) -> 2/4 = 1/2.
        low = {"_f1": Fraction(1, 2), "fp": 2, "threshold": 0.9}
        high = {"_f1": Fraction(1, 2), "fp": 0, "threshold": 0.1}
        self.assertIs(tool.choose([low, high]), high)
        same_fp = [{"_f1": Fraction(1, 2), "fp": 1, "threshold": t} for t in (0.2, 0.7, 0.4)]
        self.assertEqual(tool.choose(same_fp)["threshold"], 0.7)
        better = {"_f1": Fraction(2, 3), "fp": 9, "threshold": 0.05}
        self.assertIs(tool.choose([low, high, better]), better)

    def test_end_to_end_tie_resolved_by_fp(self):
        # 2 GT. F1 = 2TP / (2TP + FP + FN). At t <= 0.60: TP 2, FP 2, FN 0 -> 4/6 = 2/3; at 0.61..0.80:
        # TP 1, FP 0, FN 1 -> 2/3.
        # Exact tie: the lower-FP side wins, then its highest threshold (0.80).
        boxes = [[0, 0, 50, 60], [50, 0, 100, 60]]
        dets = [{"box": [0.0, 0.0, 0.5, 0.3], "score": 0.8}, {"box": [0.5, 0.0, 1.0, 0.3], "score": 0.6},
                {"box": [0.0, 0.7, 0.2, 0.8], "score": 0.6}, {"box": [0.3, 0.7, 0.5, 0.8], "score": 0.6}]
        pages, info, preds = self.ws.load(manifest({SHA_A: boxes}), header(), [{"page": SHA_A, "detections": dets}])
        result = tool.select(pages, preds, info)
        by_t = {row["threshold"]: row for row in result["grid"]}
        self.assertEqual((by_t[0.6]["tp"], by_t[0.6]["fp"], by_t[0.6]["fn"]), (2, 2, 0))
        self.assertEqual((by_t[0.61]["tp"], by_t[0.61]["fp"], by_t[0.61]["fn"]), (1, 0, 1))
        self.assertEqual(by_t[0.6]["f1Exact"], by_t[0.61]["f1Exact"])
        self.assertEqual(result["choice"]["f1Exact"], "2/3")
        self.assertEqual(result["choice"]["fp"], 0)
        self.assertEqual(result["choice"]["threshold"], 0.8)
        self.assertIn(0.05, result["choice"]["f1TiedThresholds"])

    def test_metrics_equal_the_harness_aggregate(self):
        data = manifest({SHA_A: [GT_BOX, [60, 120, 100, 200]], SHA_B: [], SHA_C: [GT_BOX]})
        rows = [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.7}, {"box": MISS, "score": 0.6}]},
                {"page": SHA_B, "detections": [{"box": MISS, "score": 0.4}]},
                {"page": SHA_C, "detections": [{"box": [0.1, 0.1, 0.55, 0.6], "score": 0.3}]}]
        pages, info, preds = self.ws.load(data, header(), rows)
        row = tool.evaluate_at(pages, preds["pages"], 0.5, "ge")
        kept = {sha: [d for d in dets if d["score"] >= 0.5] for sha, dets in preds["pages"].items()}
        expected = harness.aggregate([harness.page_row(p, kept[p["sha256"]]) for p in pages])
        self.assertEqual((row["tp"], row["fp"], row["fn"]), (expected["tp"], expected["fp"], expected["fn"]))
        self.assertEqual(row["f1"], expected["f1"])
        self.assertEqual(row["nonpanelPredPerPage"], 0.0)
        self.assertEqual(tool.evaluate_at(pages, preds["pages"], 0.3, "ge")["nonpanelPredPerPage"], 1.0)

    def test_output_records_tool_and_unchanged_harness_hashes(self):
        pages, info, preds = self.ws.load(manifest({SHA_A: [GT_BOX]}), header(),
                                          [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.9}]}])
        result = tool.select(pages, preds, info)
        harness_bytes = (SCRIPT_DIRECTORY / "evaluate_detections.py").read_bytes()
        self.assertEqual(result["tool"]["harness"]["sha256"], hashlib.sha256(harness_bytes).hexdigest())
        self.assertAlmostEqual(result["mapUnfiltered"]["mAP50"], 1.0, places=12)


class Refusals(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.addCleanup(self.ws.directory.cleanup)

    def test_test_split_is_refused_without_any_override(self):
        path = self.ws.write_manifest(manifest({SHA_A: [GT_BOX]}))
        with self.assertRaises(tool.ThresholdError):
            tool.load_split_ground_truth(path, "test")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            tool.main(["--predictions", str(path), "--split-manifest", str(path), "--split", "test"])

    def test_test_page_in_predictions_is_refused(self):
        rows = [{"page": SHA_A, "detections": []}, {"page": "f" * 64, "detections": []}]
        with self.assertRaisesRegex(tool.ThresholdError, "not a page of the valid split"):
            self.ws.load(manifest({SHA_A: [GT_BOX]}), header(), rows)

    def test_missing_and_duplicate_pages_are_refused(self):
        data = manifest({SHA_A: [GT_BOX], SHA_B: []})
        with self.assertRaisesRegex(tool.ThresholdError, "covers 1 of 2"):
            self.ws.load(data, header(), [{"page": SHA_A, "detections": []}])
        with self.assertRaisesRegex(tool.ThresholdError, "twice"):
            self.ws.load(data, header(), [{"page": SHA_A, "detections": []}] * 2)

    def test_split_manifest_mismatch_is_refused(self):
        data = manifest({SHA_A: [GT_BOX]})
        with self.assertRaisesRegex(tool.ThresholdError, "written for split"):
            self.ws.load(data, header(split_manifest={"split": "train"}), [{"page": SHA_A, "detections": []}])
        with self.assertRaisesRegex(tool.ThresholdError, "split manifest"):
            self.ws.load(data, header(split_manifest={"split": "valid", "sha256": "1" * 64}), [{"page": SHA_A, "detections": []}])

    def test_cutoff_above_the_grid_is_refused(self):
        pages, info, preds = self.ws.load(manifest({SHA_A: [GT_BOX]}), header(settings={"threshold": 0.25}),
                                          [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.9}]}])
        with self.assertRaisesRegex(tool.ThresholdError, "rerun the predictor below the grid"):
            tool.select(pages, preds, info)

    def test_missing_cutoff_is_refused(self):
        pages, info, preds = self.ws.load(manifest({SHA_A: [GT_BOX]}), header(settings={}),
                                          [{"page": SHA_A, "detections": []}])
        with self.assertRaisesRegex(tool.ThresholdError, "no emission cut-off"):
            tool.select(pages, preds, info)

    def test_max_det_cap_above_the_grid_is_refused(self):
        head = header("ultralytics-yolo-seg-onnx", {"conf": 0.001, "maxDet": 2})
        dets = [{"box": HIT, "score": 0.9}, {"box": MISS, "score": 0.2}]
        pages, info, preds = self.ws.load(manifest({SHA_A: [GT_BOX]}), head, [{"page": SHA_A, "detections": dets}])
        with self.assertRaisesRegex(tool.ThresholdError, "max_det"):
            tool.select(pages, preds, info)
        # The same cap is harmless when the lowest kept score is at or below the lowest grid threshold.
        dets[1]["score"] = 0.04
        pages, info, preds = self.ws.load(manifest({SHA_A: [GT_BOX]}), head, [{"page": SHA_A, "detections": dets}])
        self.assertEqual(tool.select(pages, preds, info)["choice"]["tp"], 1)

    def test_bad_score_and_box_are_refused(self):
        data = manifest({SHA_A: [GT_BOX]})
        with self.assertRaisesRegex(tool.ThresholdError, "score"):
            self.ws.load(data, header(), [{"page": SHA_A, "detections": [{"box": HIT, "score": 1.5}]}])
        with self.assertRaisesRegex(tool.ThresholdError, "empty or inverted"):
            self.ws.load(data, header(), [{"page": SHA_A, "detections": [{"box": [0.5, 0.5, 0.4, 0.6], "score": 0.5}]}])

    def test_cli_writes_json(self):
        manifest_path = self.ws.write_manifest(manifest({SHA_A: [GT_BOX]}))
        predictions = self.ws.write_predictions(header(), [{"page": SHA_A, "detections": [{"box": HIT, "score": 0.9}]}])
        output = self.ws.root / "out.json"
        with redirect_stdout(io.StringIO()):
            code = tool.main(["--predictions", str(predictions), "--split-manifest", str(manifest_path), "--output", str(output)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.read_text())["choice"]["threshold"], 0.9)


if __name__ == "__main__":
    unittest.main()
