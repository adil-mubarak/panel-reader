"""Unit tests for the Phase 3 candidate predictors (synthetic tensors and fake sessions; no model files)."""

from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

SCRIPT_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import evaluate_detections as harness  # noqa: E402
import manga_panel_reference as reference  # noqa: E402
import panel_predict_common as common  # noqa: E402
import predict_rfdetr_onnx as rfdetr  # noqa: E402
import predict_yolo_seg_onnx as yolo  # noqa: E402

try:
    import cv2  # noqa: F401

    HAVE_CV2 = True
except ImportError:
    HAVE_CV2 = False


def logit(probability: float) -> float:
    return math.log(probability / (1.0 - probability))


def node(name, shape):
    return SimpleNamespace(name=name, shape=shape, type="tensor(float)")


class FakeSession:
    def __init__(self, inputs, outputs, results):
        self._inputs, self._outputs, self.results, self.feeds = inputs, outputs, results, []

    def get_inputs(self):
        return self._inputs

    def get_outputs(self):
        return self._outputs

    def run(self, names, feed):
        self.feeds.append(feed)
        return [self.results[name] for name in names]


def write_split(root: Path, pages: list[tuple[str, str, int, int, list]]) -> Path:
    """pages: (split, stem, width, height, pixel boxes); writes PNGs and split-manifest.json."""
    images = {}
    for split, stem, width, height, boxes in pages:
        key = f"{split}/images/{stem}.png"
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, height), (200, 200, 200)).save(path)
        images[key] = {"split": split, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "width": width,
                       "height": height, "labels": [{"frameType": "panel", "pixels": b} for b in boxes]}
    manifest = root / "split-manifest.json"
    manifest.write_text(json.dumps({"schemaVersion": 1, "images": images}), encoding="utf-8")
    return manifest


def args_for(manifest: Path, output: Path, split="valid", **extra):
    base = dict(model=None, split_manifest=manifest, split=split, confirm_test_read=False, output=output,
                detector_id=None, threads=1, limit=None, score=True, quiet=True)
    base.update(extra)
    return SimpleNamespace(**base)


def assert_harness_accepts(case: unittest.TestCase, jsonl: Path, pages: dict):
    lines = jsonl.read_text(encoding="utf-8").splitlines()
    header = harness._check_header(json.loads(lines[0]), "header")
    case.assertEqual(header["coordinateSpace"], "normalized_page")
    for line in lines[1:]:
        row = json.loads(line)
        case.assertLessEqual(set(row), {"page", "detections", "meta"})
        width, height = pages[row["page"]]
        for det in row["detections"]:
            case.assertLessEqual(set(det), {"box", "polygon", "score", "meta"})
            harness._check_box(det["box"], width, height, "normalized_page", "det")
            if "polygon" in det:
                harness._check_polygon(det["polygon"], width, height, "normalized_page", "det")
    return [json.loads(line) for line in lines]


class CommonTests(unittest.TestCase):
    def test_test_split_needs_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = write_split(Path(tmp), [("test", "a", 20, 10, []), ("valid", "b", 20, 10, [])])
            with self.assertRaisesRegex(common.PredictorError, "read once"):
                common.load_split_pages(manifest, "test")
            pages, info = common.load_split_pages(manifest, "test", confirm_test_read=True)
            self.assertEqual([p["key"] for p in pages], ["test/images/a.png"])
            self.assertEqual(info["split"], "test")

    def test_sha_mismatch_and_path_escape_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = write_split(Path(tmp), [("valid", "a", 20, 10, [])])
            pages, _ = common.load_split_pages(manifest, "valid")
            pages[0]["path"].write_bytes(b"changed")
            with self.assertRaisesRegex(common.PredictorError, "sha256"):
                common.read_page_bytes(pages[0])
            data = json.loads(manifest.read_text())
            entry = data["images"].pop("valid/images/a.png")
            data["images"]["../outside.png"] = entry
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(common.PredictorError, "escapes"):
                common.load_split_pages(manifest, "valid")

    def test_harness_detection_normalizes_and_drops_bad_polygons(self):
        det = common.harness_detection((10, 20, 110, 70), 0.9, 200, 100,
                                       polygon_px=[[10, 20], [110, 20], [110, 70], [10, 70]])
        self.assertEqual(det["box"], [0.05, 0.2, 0.55, 0.7])
        self.assertEqual(det["polygon"][2], [0.55, 0.7])
        bowtie = common.harness_detection((0, 0, 100, 100), 0.9, 100, 100,
                                          polygon_px=[[0, 0], [100, 100], [100, 0], [0, 100]])
        self.assertNotIn("polygon", bowtie)
        self.assertIsNone(common.harness_detection((50, 0, 50, 10), 0.9, 100, 100))


class YoloLetterboxTests(unittest.TestCase):
    def test_letterbox_params_match_ultralytics_rounding(self):
        params = yolo.letterbox_params(1368, 974, 1024)  # a DCM772 page size
        self.assertEqual(params["resized"], (729, 1024))
        self.assertEqual((params["left"], params["right"], params["top"], params["bottom"]), (147, 148, 0, 0))
        wide = yolo.letterbox_params(100, 300, 640)
        self.assertEqual(wide["resized"], (640, 213))
        self.assertEqual(wide["top"] + wide["bottom"] + 213, 640)
        self.assertEqual((wide["top"], wide["bottom"]), (213, 214))

    def test_scale_boxes_inverts_the_letterbox(self):
        height, width, size = 1368, 974, 1024
        params = yolo.letterbox_params(height, width, size)
        r = params["ratio"]
        source = np.array([[0, 0, width, height], [100.0, 200.0, 500.0, 900.0]])
        forward = source * r
        forward[:, [0, 2]] += params["left"]
        forward[:, [1, 3]] += params["top"]
        back = yolo.scale_boxes(forward, (size, size), (height, width))
        np.testing.assert_allclose(back, source, atol=1e-9)
        clipped = yolo.scale_boxes(np.array([[0.0, -5.0, 1024.0, 1030.0]]), (size, size), (height, width))
        self.assertEqual(clipped[0].tolist(), [0.0, 0.0, float(width), float(height)])

    def test_scale_coords_uses_unrounded_pad(self):
        gain = 1024 / 1368
        pad_x = (1024 - 974 * gain) / 2  # 147.47..., not the rounded letterbox left (147)
        points = np.array([[pad_x, 0.0], [pad_x + 974 * gain, 1024.0]])
        back = yolo.scale_coords(points, (1024, 1024), (1368, 974))
        np.testing.assert_allclose(back, [[0.0, 0.0], [974.0, 1368.0]], atol=1e-9)

    @unittest.skipUnless(HAVE_CV2, "OpenCV not installed")
    def test_letterbox_image_and_tensor(self):
        image = np.zeros((50, 100, 3), dtype=np.uint8)
        image[..., 0] = 255  # blue in BGR
        padded, params = yolo.letterbox(image, 64)
        self.assertEqual(padded.shape, (64, 64, 3))
        self.assertEqual(padded[0, 0].tolist(), [114, 114, 114])
        self.assertEqual(padded[32, 32].tolist(), [255, 0, 0])
        tensor = yolo.to_input_tensor(padded)
        self.assertEqual(tensor.shape, (1, 3, 64, 64))
        self.assertEqual(tensor.dtype, np.float32)
        self.assertAlmostEqual(float(tensor[0, 2, 32, 32]), 1.0)  # RGB order: blue is channel 2
        self.assertAlmostEqual(float(tensor[0, 0, 32, 32]), 0.0)


class YoloDecodeTests(unittest.TestCase):
    def test_nms_suppresses_strictly_above_threshold(self):
        boxes = np.array([[0, 0, 10, 10], [0, 0, 10, 9], [0, 0, 10, 5], [20, 20, 30, 30]], dtype=np.float64)
        scores = np.array([0.9, 0.8, 0.95, 0.5])
        self.assertEqual(yolo.nms(boxes, scores, 0.7).tolist(), [2, 0, 3])  # IoU(0,1)=0.9 > 0.7 dropped
        self.assertEqual(yolo.nms(boxes, scores, 0.5).tolist(), [2, 0, 3])  # IoU(2,0)=0.5 is not > 0.5
        self.assertEqual(yolo.nms(boxes, scores, 0.49).tolist(), [2, 3])
        tied = yolo.nms(np.array([[0, 0, 1, 1], [0, 0, 1, 1]], dtype=np.float64), np.array([0.5, 0.5]), 0.7)
        self.assertEqual(tied.tolist(), [0])

    def test_decode_output0_filters_converts_and_caps(self):
        num_masks = 2
        output0 = np.zeros((4 + 1 + num_masks, 5), dtype=np.float32)
        # anchors: cx, cy, w, h, score, coefficients
        output0[:, 0] = [50, 50, 20, 40, 0.9, 1, 2]
        output0[:, 1] = [51, 50, 20, 40, 0.8, 3, 4]   # near-duplicate of 0 -> NMS
        output0[:, 2] = [200, 200, 10, 10, 0.25, 0, 0]  # == conf -> not > conf
        output0[:, 3] = [300, 100, 30, 30, 0.6, 5, 6]
        output0[:, 4] = [400, 100, 30, 30, 0.7, 7, 8]
        boxes, scores, coefficients, candidates = yolo.decode_output0(output0, num_masks, conf=0.25, iou=0.7)
        self.assertEqual(candidates, 4)
        np.testing.assert_allclose(scores, [0.9, 0.7, 0.6], rtol=1e-6)
        np.testing.assert_allclose(boxes[0], [40, 30, 60, 70])
        np.testing.assert_allclose(coefficients[1], [7, 8])
        capped = yolo.decode_output0(output0, num_masks, conf=0.25, iou=0.7, max_det=2)
        self.assertEqual(len(capped[0]), 2)
        with self.assertRaisesRegex(common.PredictorError, "channels"):
            yolo.decode_output0(output0, 3, conf=0.25, iou=0.7)

    @unittest.skipUnless(HAVE_CV2, "OpenCV not installed")
    def test_mask_is_cropped_to_box_and_traced(self):
        protos = -np.ones((1, 16, 16), dtype=np.float32)
        protos[0, 4:12, 2:10] = 1.0  # positive square at prototype resolution (input 64 -> x4)
        coefficients = np.array([1.0], dtype=np.float32)
        full = yolo.detection_mask(coefficients, protos, np.array([0.0, 0.0, 64.0, 64.0]), (64, 64))
        ys, xs = np.nonzero(full)
        self.assertTrue(8 <= xs.min() <= 9 and 38 <= xs.max() <= 40, (xs.min(), xs.max()))
        self.assertTrue(16 <= ys.min() <= 17 and 46 <= ys.max() <= 48, (ys.min(), ys.max()))
        cropped = yolo.detection_mask(coefficients, protos, np.array([0.0, 0.0, 24.0, 64.0]), (64, 64))
        self.assertLess(np.nonzero(cropped)[1].max(), 26)
        polygon = yolo.mask_polygon(full, 0.01)
        self.assertEqual(len(polygon), 4)
        self.assertTrue(common.valid_polygon((polygon / 64).tolist()))

    @unittest.skipUnless(HAVE_CV2, "OpenCV not installed")
    def test_mask_polygon_picks_largest_area_and_caps_points(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[10:60, 10:60] = True
        mask[80:83, 80:83] = True
        polygon = yolo.mask_polygon(mask, 0.01)
        self.assertGreaterEqual(polygon[:, 0].min(), 10)
        self.assertLessEqual(polygon[:, 0].max(), 59)
        yy, xx = np.mgrid[0:1200, 0:1200]
        circle = (xx - 600) ** 2 + (yy - 600) ** 2 < 590 ** 2
        self.assertLessEqual(len(yolo.mask_polygon(circle, 0.0)), common.MAX_POLYGON_POINTS)
        self.assertIsNone(yolo.mask_polygon(np.zeros((10, 10), dtype=bool), 0.01))

    def test_check_session_requires_single_class(self):
        good = FakeSession([node("images", [1, 3, 64, 64])],
                           [node("output0", [1, 37, 84]), node("output1", [1, 32, 16, 16])], {})
        self.assertEqual(yolo.check_session(good), {"size": 64, "numMasks": 32, "protoShape": [16, 16], "anchors": 84})
        two_classes = FakeSession([node("images", [1, 3, 64, 64])],
                                  [node("output0", [1, 38, 84]), node("output1", [1, 32, 16, 16])], {})
        with self.assertRaisesRegex(common.PredictorError, "2 classes"):
            yolo.check_session(two_classes)
        dynamic = FakeSession([node("images", [1, 3, "h", "w"])], good.get_outputs(), {})
        with self.assertRaisesRegex(common.PredictorError, "static"):
            yolo.check_session(dynamic)


@unittest.skipUnless(HAVE_CV2, "OpenCV not installed")
class YoloEndToEndTests(unittest.TestCase):
    def test_fake_session_run_writes_harness_jsonl(self):
        size, num_masks = 64, 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 128x64 page -> r = 0.5, resized 64x32, top pad 16; GT box (20, 10)-(100, 50) px
            manifest = write_split(root, [("valid", "p", 128, 64, [[20, 10, 100, 50]])])
            model = root / "model.onnx"
            model.write_bytes(b"fake onnx")
            output0 = np.zeros((1, 4 + 1 + num_masks, 3), dtype=np.float32)
            output0[0, :, 0] = [30, 31, 40, 20, 0.9, 1.0]  # letterboxed (10, 21)-(50, 41) -> source (20, 10)-(100, 50)
            output0[0, :, 1] = [5, 5, 4, 4, 0.1, 1.0]
            protos = -np.ones((1, num_masks, 16, 16), dtype=np.float32)
            protos[0, 0, 5:11, 2:13] = 1.0
            session = FakeSession([node("images", [1, 3, size, size])],
                                  [node("output0", [1, 6, 3]), node("output1", [1, 1, 16, 16])],
                                  {"output0": output0, "output1": protos})
            output = root / "out.jsonl"
            args = args_for(manifest, output, model=model, conf=0.25, iou=0.7, max_det=300,
                            polygon_epsilon=0.01, no_polygons=False)
            summary = yolo.run(args, session_factory=lambda path, threads: (session, {"name": "fake"}))
            self.assertEqual(session.feeds[0]["images"].shape, (1, 3, size, size))
            pages = {json.loads(output.read_text().splitlines()[1])["page"]: (128, 64)}
            rows = assert_harness_accepts(self, output, pages)
            self.assertEqual(rows[0]["detector"]["modelSha256"], hashlib.sha256(b"fake onnx").hexdigest())
            det = rows[1]["detections"]
            self.assertEqual(len(det), 1)
            np.testing.assert_allclose(det[0]["box"], [20 / 128, 10 / 64, 100 / 128, 50 / 64], atol=1e-6)
            self.assertIn("polygon", det[0])
            self.assertEqual(summary["score"]["tp"], 1)
            self.assertEqual(summary["score"]["f1"], 1.0)

    def test_test_split_and_score_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = write_split(Path(tmp), [("test", "p", 32, 32, [])])
            args = args_for(manifest, Path(tmp) / "o.jsonl", split="test", model=Path(tmp) / "m.onnx",
                            conf=0.25, iou=0.7, max_det=300, polygon_epsilon=0.01, no_polygons=False, score=False)
            with self.assertRaisesRegex(common.PredictorError, "read once"):
                yolo.run(args, session_factory=None)
            args.confirm_test_read, args.score = True, True
            with self.assertRaisesRegex(common.PredictorError, "refused"):
                yolo.run(args, session_factory=None)
            self.assertFalse((Path(tmp) / "o.jsonl").exists())


class RfdetrTests(unittest.TestCase):
    def test_decode_uses_the_configured_channel_and_threshold(self):
        boxes = np.array([[0.5, 0.5, 0.2, 0.2], [0.1, 0.1, 0.4, 0.4], [0.5, 0.5, 0.0, 0.2], [0.9, 0.9, 0.1, 0.1]],
                         dtype=np.float32)
        logits = np.array([[logit(0.1), logit(0.8)], [logit(0.9), logit(0.5)], [0, logit(0.99)],
                           [logit(0.7), logit(0.3)]], dtype=np.float32)
        panel = rfdetr.decode(boxes, logits, class_index=1, threshold=0.5)
        self.assertEqual([round(d["score"], 4) for d in panel], [0.8, 0.5])  # >= threshold, w=0 dropped
        np.testing.assert_allclose(panel[1]["box"], [0.0, 0.0, 0.3, 0.3], atol=1e-6)  # clamped
        other = rfdetr.decode(boxes, logits, class_index=0, threshold=0.5)
        self.assertEqual([round(d["score"], 4) for d in other], [0.9, 0.7])
        with self.assertRaisesRegex(common.PredictorError, "class index"):
            rfdetr.decode(boxes, logits, class_index=2, threshold=0.5)
        with self.assertRaisesRegex(common.PredictorError, "non-finite"):
            rfdetr.decode(boxes * np.nan, logits, class_index=1, threshold=0.5)

    def test_decode_matches_the_reference_runner(self):
        manifest = reference.load_manifest()
        rng = np.random.default_rng(7)
        boxes = rng.uniform(0.05, 0.6, size=(300, 4)).astype(np.float32)
        logits = rng.normal(-1.0, 2.0, size=(300, 5)).astype(np.float32)
        expected = reference.decode_panel_detections(boxes, logits, manifest)
        threshold = manifest["decoding"]["threshold"]
        actual = rfdetr.decode(boxes, logits, class_index=1, threshold=threshold)
        self.assertEqual(len(actual), len(expected))
        for mine, theirs in zip(actual, expected):
            self.assertAlmostEqual(mine["score"], theirs["score"], places=7)
            np.testing.assert_allclose(mine["box"], theirs["box_xyxy"], atol=1e-6)

    def test_check_session_reads_layout(self):
        session = FakeSession([node("input", [1, 3, 576, 576])],
                              [node("dets", [1, 300, 4]), node("labels", [1, 300, 2])], {})
        self.assertEqual(rfdetr.check_session(session), {"resolution": 576, "queries": 300, "channels": 2})
        bad = FakeSession([node("input", [1, 3, 576, 576])], [node("dets", [1, 300, 4]), node("logits", [1, 300, 2])], {})
        with self.assertRaisesRegex(common.PredictorError, "outputs"):
            rfdetr.check_session(bad)

    def test_fake_session_run_writes_harness_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = write_split(root, [("valid", "a", 120, 60, [[12, 6, 60, 30]]), ("valid", "b", 30, 90, [])])
            model = root / "model.onnx"
            model.write_bytes(b"rf")
            dets = np.zeros((1, 4, 4), dtype=np.float32)
            dets[0, 0] = [0.3, 0.3, 0.4, 0.4]  # -> (0.1, 0.1)-(0.5, 0.5) normalized
            dets[0, 1] = [0.8, 0.8, 0.1, 0.1]
            labels = np.full((1, 4, 2), -6.0, dtype=np.float32)
            labels[0, 0, 1] = logit(0.95)
            labels[0, 1, 0] = logit(0.9)  # channel 0 is not the panel channel
            session = FakeSession([node("input", [1, 3, 32, 32])],
                                  [node("dets", [1, 4, 4]), node("labels", [1, 4, 2])],
                                  {"dets": dets, "labels": labels})
            output = root / "out.jsonl"
            args = args_for(manifest, output, model=model, class_index=1, threshold=0.5)
            summary = rfdetr.run(args, session_factory=lambda path, threads: (session, {"name": "fake"}))
            feed = session.feeds[0]["input"]
            self.assertEqual(feed.shape, (1, 3, 32, 32))
            np.testing.assert_allclose(feed[0, :, 0, 0], (200 / 255 - np.array(rfdetr.IMAGENET_MEAN))
                                       / np.array(rfdetr.IMAGENET_STD), atol=1e-5)
            pages = {}
            for line in output.read_text().splitlines()[1:]:
                row = json.loads(line)
                pages[row["page"]] = (row["meta"]["width"], row["meta"]["height"])
            rows = assert_harness_accepts(self, output, pages)
            first = next(r for r in rows[1:] if r["meta"]["key"].endswith("a.png"))
            np.testing.assert_allclose(first["detections"][0]["box"], [0.1, 0.1, 0.5, 0.5], atol=1e-6)
            self.assertEqual(summary["score"]["tp"], 1)
            self.assertEqual(summary["score"]["fp"], 1)  # the same fake output on page b
            self.assertEqual(summary["channelStats"]["argmaxQueries"], [6, 2])  # ties go to channel 0
            self.assertAlmostEqual(summary["channelStats"]["meanPageMax"][1], 0.95, places=4)



class RfdetrClassIndexRequired(unittest.TestCase):
    """p3w8: the panel channel differs between exports (DCM772 C2: 0, Manga B1: 1); never default it."""

    def test_class_index_has_no_default(self):
        import contextlib
        import io

        base = ["--model", "m.onnx", "--split-manifest", "s.json", "--split", "valid", "--output", "o.jsonl"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            rfdetr.parse_args(base)
        self.assertEqual(rfdetr.parse_args(base + ["--class-index", "0"]).class_index, 0)
        self.assertFalse(hasattr(rfdetr, "DEFAULT_CLASS_INDEX"))

if __name__ == "__main__":
    unittest.main()
