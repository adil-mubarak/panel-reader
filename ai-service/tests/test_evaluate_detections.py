from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import evaluate_detections as ev  # noqa: E402

W, H = 1000, 2000


def sha(n: int) -> str:
    return hashlib.sha256(f"page-{n}".encode()).hexdigest()


class Fixture:
    """A frozen test set in a temporary directory: holdout.json (+ .sha256) and split-manifest.json."""

    def __init__(self, root: Path, pages: list[dict], extra_unscored: int = 1, sidecar: bool = True):
        self.root = root
        self.pages = pages
        strata = {"clear": [p["sha"] for p in pages if p.get("stratum", "clear") == "clear"],
                  "ambiguous": [p["sha"] for p in pages if p.get("stratum") == "ambiguous"]}
        unscored = [sha(10_000 + i) for i in range(extra_unscored)]
        self.unscored = unscored
        holdout = {"schemaVersion": 1, "name": "T", "version": "1", "testGroups": sorted({p["group"] for p in pages}),
                   "pageSha256": sorted([p["sha"] for p in pages] + unscored), "testPageStrata": strata}
        self.holdout = root / "holdout.json"
        self.holdout.write_text(json.dumps(holdout))
        digest = hashlib.sha256(self.holdout.read_bytes()).hexdigest()
        if sidecar:
            (root / "holdout.json.sha256").write_text(f"{digest}  holdout.json\n")
        images = {}
        for p in pages:
            images[f"test/images/{p['group']}__{p['name']}.jpg"] = {
                "group": p["group"], "book": p["group"], "split": "test", "sha256": p["sha"], "width": W, "height": H,
                "stratum": p.get("stratum", "clear"),
                "labels": [{"line": i + 1, "frameType": "panel", "sourceClass": 8, "pixels": list(b), **({"polygon": p["polys"][i]} if p.get("polys") else {})}
                           for i, b in enumerate(p["boxes"])]}
        images["train/images/x.jpg"] = {"group": "other", "split": "train", "sha256": sha(99_999), "width": W, "height": H, "labels": []}
        self.manifest = root / "split-manifest.json"
        self.manifest.write_text(json.dumps({"images": images, "holdout": {"sha256": digest}}))

    def gt(self) -> ev.GroundTruth:
        return ev.GroundTruth(self.holdout, self.manifest)

    def predictions(self, name: str, by_page: dict, space: str = "pixels", header: dict | None = None) -> Path:
        path = self.root / name
        lines = [json.dumps(header or {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": space, "detector": {"id": name}})]
        lines += [json.dumps({"page": page, "detections": dets}) for page, dets in by_page.items()]
        path.write_text("\n".join(lines) + "\n")
        return path


def page(n, group="g1", boxes=((100, 100, 500, 900), (500, 100, 900, 900)), **kw):
    return {"sha": sha(n), "name": f"p{n:03d}", "group": group, "boxes": [tuple(b) for b in boxes], **kw}


def oracle(fixture: Fixture) -> dict:
    return {p["sha"]: [{"box": list(b), "score": 0.9} for b in p["boxes"]] for p in fixture.pages}


class EvaluateDetectionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def fixture(self, pages=None, **kw) -> Fixture:
        pages = pages if pages is not None else [page(i, group="g1" if i < 6 else "g2") for i in range(12)]
        return Fixture(self.root, pages, **kw)

    # --- metrics -----------------------------------------------------------------------------

    def test_oracle_scores_perfectly_and_records_hashes(self):
        fx = self.fixture()
        gt = fx.gt()
        result = ev.score(gt, ev.load_predictions(fx.predictions("o.jsonl", oracle(fx)), gt), resamples=200)
        primary = result["results"]["strata"]["clear"]
        self.assertEqual((primary["precision"], primary["recall"], primary["f1"]), (1.0, 1.0, 1.0))
        self.assertEqual((primary["mAP50"], primary["mAP50_95"], primary["no_edit_rate"]), (1.0, 1.0, 1.0))
        self.assertEqual(primary["f1_ci95"], [1.0, 1.0])
        self.assertEqual(result["tool"]["sha256"], ev.sha256_file(Path(ev.__file__)))
        self.assertEqual(result["inputs"]["holdout"]["sha256"], ev.sha256_file(fx.holdout))
        self.assertEqual(result["inputs"]["groundTruth"]["sha256"], ev.sha256_file(fx.manifest))
        self.assertEqual(result["inputs"]["predictions"]["sha256"], ev.sha256_file(self.root / "o.jsonl"))
        self.assertEqual(set(result["results"]["perGroupPrimary"]), {"g1", "g2"})
        self.assertIn("not measured", result["protocol"]["readingOrder"])

    def test_hand_computed_operating_point(self):
        fx = self.fixture([page(0), page(1, boxes=())])  # page 1 is a non-panel (negative) page
        gt = fx.gt()
        preds = {sha(0): [{"box": [100, 100, 500, 900], "score": 0.9}, {"box": [0, 1000, 50, 1100], "score": 0.8}],
                 sha(1): [{"box": [0, 0, 100, 100], "score": 0.7}, {"box": [200, 200, 300, 300], "score": 0.6}]}
        rows = [ev.page_row(gt.pages[s], ev.load_predictions(fx.predictions("p.jsonl", preds), gt)["pages"][s]) for s in sorted(gt.pages)]
        agg = ev.aggregate(rows)
        self.assertEqual((agg["tp"], agg["fp"], agg["fn"]), (1, 3, 1))
        self.assertAlmostEqual(agg["precision"], 0.25)
        self.assertAlmostEqual(agg["recall"], 0.5)
        self.assertAlmostEqual(agg["f1"], 2 * 0.25 * 0.5 / 0.75)
        self.assertAlmostEqual(agg["fp_per_page"], 1.5)
        self.assertAlmostEqual(agg["missed_panel_rate"], 0.5)
        self.assertEqual(agg["pages_with_missed_panel"], 1)
        self.assertEqual((agg["nonpanel_pages"], agg["nonpanel_pred_per_page"], agg["nonpanel_pages_with_any_pred"]), (1, 2.0, 1.0))
        self.assertEqual(agg["no_edit_rate"], 0.0)

    def test_greedy_matching_is_by_score_not_iou(self):
        # A high-score loose box claims the GT first; the tighter low-score box becomes a false positive.
        gt = [(0.0, 0.0, 1.0, 1.0)]
        loose = {"box": (0.0, 0.0, 1.0, 0.6), "score": 0.9, "polygon": None}
        tight = {"box": (0.0, 0.0, 1.0, 0.99), "score": 0.5, "polygon": None}
        ious, pairs = ev.match(gt, [tight, loose])
        self.assertEqual(pairs, [(1, 0)])
        self.assertAlmostEqual(ious[0], 0.6)

    def test_no_edit_requires_iou_075(self):
        p = {"sha256": "x", "alias": "x", "group": "g", "stratum": "clear", "gt": [(0, 0, 1, 1)], "gt_polygons": [None]}
        self.assertFalse(ev.page_row(p, [{"box": (0, 0, 1, 0.7), "score": 1, "polygon": None}])["no_edit"])
        self.assertTrue(ev.page_row(p, [{"box": (0, 0, 1, 0.8), "score": 1, "polygon": None}])["no_edit"])

    def test_map_hand_computed_101_point(self):
        p = {"sha256": "x", "gt": [(0, 0, .4, .4), (.5, .5, .9, .9)]}
        preds = {"x": [{"box": (0, 0, .4, .4), "score": .9}, {"box": (.1, .6, .2, .7), "score": .8}, {"box": (.5, .5, .9, .9), "score": .7}]}
        # precision envelope [1, 2/3, 2/3] at recall [.5, .5, 1]: 51 thresholds at 1.0, 50 at 2/3.
        expected = (51 * 1.0 + 50 * (2 / 3)) / 101
        result = ev.coco_map([p], preds)
        self.assertAlmostEqual(result["mAP50"], expected)
        self.assertAlmostEqual(result["mAP50_95"], expected)

    def test_map_iou_thresholds_and_no_detections(self):
        p = {"sha256": "x", "gt": [(0, 0, 1, 1)]}
        result = ev.coco_map([p], {"x": [{"box": (0, 0, 1, 0.72), "score": .5}]})  # IoU 0.72
        self.assertAlmostEqual(result["ap_per_iou"]["0.70"], 1.0)  # COCOeval divides by tp + fp + eps
        self.assertEqual(result["ap_per_iou"]["0.75"], 0.0)
        self.assertAlmostEqual(result["mAP50_95"], 0.5)
        self.assertEqual(ev.coco_map([p], {"x": []})["mAP50"], 0.0)

    @unittest.skipUnless(ev.pycocotools_map([], {}).get("available"), "pycocotools not installed (never installed by this repo)")
    def test_map_matches_pycocotools_when_installed(self):
        p = {"sha256": "x", "gt": [(0, 0, .4, .4), (.5, .5, .9, .9)]}
        preds = {"x": [{"box": (0, 0, .4, .38), "score": .9}, {"box": (.1, .6, .2, .7), "score": .8}, {"box": (.5, .52, .9, .9), "score": .7}]}
        ours, theirs = ev.coco_map([p], preds), ev.pycocotools_map([p], preds)
        self.assertAlmostEqual(ours["mAP50"], theirs["mAP50"], places=6)
        self.assertAlmostEqual(ours["mAP50_95"], theirs["mAP50_95"], places=6)

    def test_pixels_and_normalized_inputs_agree(self):
        fx = self.fixture()
        gt = fx.gt()
        px = {s: [{"box": [b[0] + 13, b[1] - 40, b[2], b[3] + 7], "score": 0.8}] for s, b in ((p["sha"], p["boxes"][0]) for p in fx.pages)}
        nz = {s: [{"box": [d["box"][0] / W, d["box"][1] / H, d["box"][2] / W, d["box"][3] / H], "score": 0.8} for d in dets] for s, dets in px.items()}
        a = ev.score(gt, ev.load_predictions(fx.predictions("px.jsonl", px), gt), resamples=200)
        b = ev.score(gt, ev.load_predictions(fx.predictions("nz.jsonl", nz, space="normalized_page"), gt), resamples=200)
        for key in ("f1", "mean_iou_matched", "mAP50_95", "f1_ci95"):
            self.assertEqual(a["results"]["strata"]["clear"][key], b["results"]["strata"]["clear"][key])

    def test_strata_and_groups_are_reported_separately(self):
        pages = [page(i, group="g1" if i < 10 else "g2") for i in range(14)] + [page(20, stratum="ambiguous")]
        fx = self.fixture(pages)
        gt = fx.gt()
        preds = oracle(fx)
        preds[sha(20)] = []
        result = ev.score(gt, ev.load_predictions(fx.predictions("p.jsonl", preds), gt), resamples=200)
        strata = result["results"]["strata"]
        self.assertEqual((strata["clear"]["pages"], strata["clear"]["f1"]), (14, 1.0))
        self.assertEqual((strata["ambiguous"]["pages"], strata["ambiguous"]["f1"]), (1, 0.0))
        self.assertIsNone(strata["ambiguous"]["f1_ci95"])
        self.assertEqual(strata["all_kept"]["pages"], 15)
        self.assertEqual(result["results"]["perGroupPrimary"]["g1"]["pages"], 10)
        self.assertIsNone(result["results"]["perGroupPrimary"]["g2"]["f1_ci95"])  # 4 pages < MIN_PAGES_FOR_CI

    def test_bootstrap_is_seeded_and_reproducible(self):
        fx = self.fixture()
        gt = fx.gt()
        preds = oracle(fx)
        for s in list(preds)[:4]:
            preds[s] = preds[s][:1]
        loaded = ev.load_predictions(fx.predictions("p.jsonl", preds), gt)
        rows = ev._rows(gt, loaded, sorted(gt.pages))
        self.assertEqual(ev.bootstrap_f1_ci(rows, 500, 1), ev.bootstrap_f1_ci(rows, 500, 1))
        self.assertFalse((ev._draw(len(rows), 50, 1) == ev._draw(len(rows), 50, 2)).all())
        lo, hi = ev.bootstrap_f1_ci(rows, 500, 1)
        self.assertLessEqual(lo, ev.aggregate(rows)["f1"])
        self.assertGreaterEqual(hi, ev.aggregate(rows)["f1"])

    def test_compare_paired_delta_and_group_regression(self):
        pages = [page(i, group="g1" if i < 10 else "g2") for i in range(20)]
        fx = self.fixture(pages)
        gt = fx.gt()
        base = ev.load_predictions(fx.predictions("a.jsonl", oracle(fx)), gt)
        same = ev.compare(gt, base, ev.load_predictions(fx.predictions("b.jsonl", oracle(fx)), gt), resamples=300)
        clear = same["results"]["strata"]["clear"]
        self.assertEqual((clear["delta_f1"], clear["delta_f1_ci95"], clear["non_inferior"], clear["f1_reason_to_switch"]), (0.0, [0.0, 0.0], True, False))
        worse = oracle(fx)
        for p in pages[:10]:
            worse[p["sha"]] = []
        result = ev.compare(gt, base, ev.load_predictions(fx.predictions("c.jsonl", worse), gt), resamples=300)
        self.assertEqual(result["results"]["summary"]["group_regressions"], ["g1"])
        self.assertFalse(result["results"]["summary"]["non_inferior"])
        self.assertLess(result["results"]["strata"]["clear"]["delta_f1_ci95"][1], 0)

    def test_polygon_iou_exact(self):
        square = [(0, 0), (1, 0), (1, 1), (0, 1)]
        shifted = [(0.5, 0), (1.5, 0), (1.5, 1), (0.5, 1)]
        self.assertAlmostEqual(ev.polygon_iou(square, shifted), 0.5 / 1.5)
        ell = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]  # non-convex, area 3
        self.assertAlmostEqual(ev.polygon_iou(ell, [(0, 0), (2, 0), (2, 2), (0, 2)]), 3 / 4)
        self.assertAlmostEqual(ev.polygon_iou(ell, list(reversed(ell))), 1.0)
        self.assertEqual(ev.polygon_iou(square, [(2, 2), (3, 2), (3, 3)]), 0.0)

    def test_polygon_iou_reported_only_when_both_sides_are_polygons(self):
        poly = [[100, 100], [500, 100], [500, 900], [100, 900]]
        fx = self.fixture([page(0, boxes=((100, 100, 500, 900),), polys=[poly])])
        gt = fx.gt()
        preds = {sha(0): [{"polygon": [[100, 100], [500, 100], [300, 900]], "score": .9}]}
        loaded = ev.load_predictions(fx.predictions("p.jsonl", preds), gt)
        row = ev.page_row(gt.pages[sha(0)], loaded["pages"][sha(0)])
        self.assertEqual(row["tp"], 1)  # matched by bounding box
        self.assertAlmostEqual(row["polygon_ious"][0], 0.5)
        boxes_only = ev.load_predictions(fx.predictions("q.jsonl", {sha(0): [{"box": [100, 100, 500, 900], "score": .9}]}), gt)
        self.assertEqual(ev.aggregate([ev.page_row(gt.pages[sha(0)], boxes_only["pages"][sha(0)])])["polygon_pairs"], 0)

    # --- input validation --------------------------------------------------------------------

    def test_partial_coverage_refused_unless_flagged(self):
        fx = self.fixture()
        gt = fx.gt()
        preds = oracle(fx)
        preds.pop(sha(0))
        path = fx.predictions("p.jsonl", preds)
        with self.assertRaisesRegex(ev.InputError, "--allow-partial"):
            ev.load_predictions(path, gt)
        loaded = ev.load_predictions(path, gt, allow_partial=True)
        self.assertTrue(loaded["partial"])
        self.assertEqual(loaded["pages"][sha(0)], [])
        self.assertTrue(any("partial" in w for w in ev.score(gt, loaded, resamples=200)["warnings"]))

    def test_aliases_and_unscored_holdout_pages(self):
        fx = self.fixture()
        gt = fx.gt()
        by_alias = {f"{p['group']}__{p['name']}": [{"box": list(p["boxes"][0]), "score": .5}] for p in fx.pages}
        by_alias[fx.unscored[0]] = [{"box": [0, 0, 10, 10], "score": .5}]
        loaded = ev.load_predictions(fx.predictions("p.jsonl", by_alias), gt)
        self.assertEqual(loaded["ignoredUnscoredPages"], 1)
        self.assertEqual(len(loaded["pages"]), 12)

    def test_rejects_bad_prediction_files(self):
        fx = self.fixture()
        gt = fx.gt()
        good = oracle(fx)
        cases = {
            "not part of the test set": ({**good, sha(5555): []}, None),
            "score must be": ({**good, sha(0): [{"box": [1, 1, 5, 5], "score": 1.5}]}, None),
            r"score must be a number": ({**good, sha(1): [{"box": [1, 1, 5, 5], "score": True}]}, None),
            "outside the page": ({**good, sha(0): [{"box": [1, 1, 5, 2500], "score": .5}]}, None),
            "inverted": ({**good, sha(0): [{"box": [50, 1, 5, 20], "score": .5}]}, None),
            "box or a polygon": ({**good, sha(0): [{"score": .5}]}, None),
            "allowed keys": ({**good, sha(0): [{"box": [1, 1, 5, 5], "score": .5, "label": "x"}]}, None),
            "self-intersecting": ({**good, sha(0): [{"polygon": [[0, 0], [10, 10], [10, 0], [0, 20]], "score": .5}]}, None),
            "coordinateSpace": (good, {"kind": "panel-detections", "schemaVersion": 1, "detector": {"id": "x"}}),
            "header": (good, {"kind": "other", "schemaVersion": 1, "coordinateSpace": "pixels", "detector": {"id": "x"}}),
            "detector": (good, {"kind": "panel-detections", "schemaVersion": 1, "coordinateSpace": "pixels", "detector": {}}),
        }
        for message, (preds, header) in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ev.InputError, message):
                ev.load_predictions(fx.predictions("bad.jsonl", preds, header=header), gt)
        path = fx.predictions("dup.jsonl", good)
        path.write_text(path.read_text() + json.dumps({"page": sha(0), "detections": []}) + "\n")
        with self.assertRaisesRegex(ev.InputError, "twice"):
            ev.load_predictions(path, gt)

    def test_rejects_inconsistent_ground_truth(self):
        fx = self.fixture()
        manifest = json.loads(fx.manifest.read_text())
        manifest["holdout"]["sha256"] = "0" * 64
        fx.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ev.InputError, "holdout.sha256 does not match"):
            fx.gt()

    def test_rejects_stale_sidecar_and_bad_strata(self):
        fx = self.fixture()
        (self.root / "holdout.json.sha256").write_text("f" * 64 + "  holdout.json\n")
        with self.assertRaisesRegex(ev.InputError, "records"):
            fx.gt()
        fx = self.fixture()
        holdout = json.loads(fx.holdout.read_text())
        holdout["testPageStrata"]["ambiguous"] = [holdout["testPageStrata"]["clear"][0]]
        fx.holdout.write_text(json.dumps(holdout))
        (self.root / "holdout.json.sha256").unlink()
        with self.assertRaisesRegex(ev.InputError, "twice"):
            fx.gt()

    def test_rejects_invalid_ground_truth_box_and_missing_pages(self):
        fx = self.fixture([page(0, boxes=((500, 100, 100, 900),))])
        with self.assertRaisesRegex(ev.InputError, "empty or outside"):
            fx.gt()
        fx = self.fixture()
        manifest = json.loads(fx.manifest.read_text())
        manifest["images"].pop(next(k for k in manifest["images"] if k.startswith("test/")))
        fx.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ev.InputError, "no test entry"):
            fx.gt()

    def test_cli_writes_output_and_exits_2_on_bad_input(self):
        fx = self.fixture()
        out = self.root / "out.json"
        args = ["score", "--holdout", str(fx.holdout), "--ground-truth", str(fx.manifest), "--resamples", "200", "--output", str(out)]
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ev.main(args + ["--predictions", str(fx.predictions("o.jsonl", oracle(fx)))]), 0)
        self.assertEqual(json.loads(out.read_text())["results"]["strata"]["clear"]["f1"], 1.0)
        preds = oracle(fx)
        preds.pop(sha(1))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ev.main(args + ["--predictions", str(fx.predictions("p.jsonl", preds))]), 2)


if __name__ == "__main__":
    unittest.main()
