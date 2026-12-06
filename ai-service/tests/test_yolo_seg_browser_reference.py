"""Tests for the C1 product-path parity reference and its fixture generators (synthetic data only).

No model file is loaded: sessions are fakes. Images are generated in temporary directories; no comic
page bytes are used.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import numpy as np
    from PIL import Image

    HAVE_NUMPY = True
except ImportError:  # the slim CI requirements do not include numpy
    HAVE_NUMPY = False

try:
    import cv2

    HAVE_CV2 = True
    LOCKED_CV2 = cv2.__version__ == "5.1.0"  # opencv-python 5.1.0.95 (C1 lock record)
except ImportError:
    HAVE_CV2 = LOCKED_CV2 = False

REPO = Path(__file__).resolve().parents[2]
SCRIPT_DIRECTORY = REPO / "ai-service" / "scripts"
FIXTURES = REPO / "frontend" / "tests" / "fixtures"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

if HAVE_NUMPY:
    import panel_predict_common as common  # noqa: E402
    import predict_yolo_seg_onnx as locked  # noqa: E402
    import yolo_seg_browser_reference as wrapper  # noqa: E402


def load_generator(name: str):
    spec = importlib.util.spec_from_file_location(f"fixture_generator_{name.replace('-', '_')}",
                                                  FIXTURES / name / "generate.py")
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ under frontend/
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def node(name, shape):
    return SimpleNamespace(name=name, shape=shape, type="tensor(float)")


class FakeSession:
    def __init__(self, output0, anchors=21504):
        self.output0, self.feeds = output0, []
        self._outputs = [node("output0", [1, 37, anchors]), node("output1", [1, 32, 256, 256])]

    def get_inputs(self):
        return [node("images", [1, 3, 1024, 1024])]

    def get_outputs(self):
        return self._outputs

    def run(self, names, feed):
        self.feeds.append(feed["images"])
        results = {"output0": self.output0, "output1": np.zeros((1, 32, 256, 256), dtype=np.float32)}
        return [results[name] for name in names]


def synthetic_output0(boxes_scores) -> "np.ndarray":
    data = np.zeros((1, 37, 21504), dtype=np.float32)
    for index, (x1, y1, x2, y2, score) in enumerate(boxes_scores):
        data[0, 0:5, 100 + index] = [(x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1, score]
    return data


def synthetic_rgb(width: int, height: int, seed: int = 7) -> "np.ndarray":
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 256, size=(height // 8 + 1, width // 8 + 1, 3), dtype=np.uint8)
    smooth = np.kron(base, np.ones((8, 8, 1), dtype=np.uint8))[:height, :width]
    return np.ascontiguousarray(smooth)


def jpeg_with_orientation(rgb: "np.ndarray", orientation: int) -> bytes:
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, format="JPEG", quality=92, exif=exif.tobytes())
    return buffer.getvalue()


@unittest.skipUnless(HAVE_NUMPY, "numpy/Pillow not installed")
class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = wrapper.load_manifest()

    def test_real_manifest_matches_pins_and_registry(self):
        registry = json.loads((REPO / "models" / "registry.json").read_text(encoding="utf-8"))
        entry = next(e for e in registry["entries"] if e["key"] == "comic-c1")
        pinned = wrapper.PINNED
        self.assertEqual((entry["modelId"], entry["revision"], entry["sha256"], entry["sizeBytes"],
                          entry["minConfidence"], entry["maxCandidates"]),
                         (pinned["model_id"], pinned["revision"], pinned["sha256"], pinned["size_bytes"],
                          pinned["threshold"], pinned["max_det"]))
        self.assertEqual(Path(wrapper.MANIFEST_PATH).name, Path(entry["manifest"]).name)

    def test_each_pinned_field_change_is_rejected(self):
        mutations = {
            "schema_version": lambda m: m.__setitem__("schema_version", 1),
            "model_id": lambda m: m.__setitem__("model_id", "other/model"),
            "family": lambda m: m.__setitem__("family", "rfdetr-box"),
            "content_types": lambda m: m.__setitem__("content_types", ["comic", "manga"]),
            "output_geometry": lambda m: m.__setitem__("output_geometry", "polygon"),
            "sha256": lambda m: m["source"].__setitem__("sha256", "0" * 64),
            "size": lambda m: m["source"].__setitem__("size_bytes", 1),
            "revision": lambda m: m["source"].__setitem__("file_commit", "0f3e11d"),
            "download_url": lambda m: m["source"].__setitem__("download_url", "https://example.invalid/x.onnx"),
            "input shape": lambda m: m["input"].__setitem__("shape", [1, 3, 640, 640]),
            "mean": lambda m: m["input"].__setitem__("mean", [0.485, 0.456, 0.406]),
            "resample": lambda m: m["input"]["preprocessing"].__setitem__("resample", "bilinear"),
            "rounding": lambda m: m["input"]["preprocessing"].__setitem__("rounding", "half_up"),
            "pad": lambda m: m["input"]["preprocessing"].__setitem__("pad_value", 0),
            "threshold": lambda m: m["decoding"].__setitem__("threshold", 0.4),
            "threshold_rule": lambda m: m["decoding"].__setitem__("threshold_rule", "score >= threshold"),
            "nms iou": lambda m: m["decoding"]["nms"].__setitem__("iou", 0.5),
            "max_det": lambda m: m["decoding"]["nms"].__setitem__("max_det", 1000),
            "outputs": lambda m: m["outputs"][0].__setitem__("shape", [1, 37, 8400]),
        }
        for name, mutate in mutations.items():
            with self.subTest(field=name):
                document = copy.deepcopy(self.manifest)
                mutate(document)
                with self.assertRaises(wrapper.BrowserReferenceError):
                    wrapper.validate_manifest(document)

    def test_v1_manifest_is_rejected(self):
        v1 = json.loads((REPO / "frontend" / "public" / "models" / "manga-panel-rfdetr.v1.json").read_text())
        with self.assertRaises(wrapper.BrowserReferenceError):
            wrapper.validate_manifest(v1)

    def test_verify_model_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.onnx"
            path.write_bytes(b"not a model")
            with self.assertRaisesRegex(wrapper.BrowserReferenceError, "size"):
                wrapper.verify_model(path, self.manifest)
            altered = copy.deepcopy(self.manifest)
            altered["source"]["size_bytes"] = path.stat().st_size
            with self.assertRaisesRegex(wrapper.BrowserReferenceError, "sha256"):
                wrapper.verify_model(path, altered)
            with self.assertRaisesRegex(wrapper.BrowserReferenceError, "exist"):
                wrapper.verify_model(Path(tmp) / "missing.onnx", self.manifest)

    def test_check_layout_requires_pinned_anchor_count(self):
        self.assertEqual(wrapper.check_layout(FakeSession(None))["anchors"], 21504)
        with self.assertRaises(wrapper.BrowserReferenceError):
            wrapper.check_layout(FakeSession(None, anchors=8400))


@unittest.skipUnless(HAVE_NUMPY, "numpy/Pillow not installed")
class DecodeBoxesTests(unittest.TestCase):
    def test_float32_threshold_semantics(self):
        above = float(np.nextafter(np.float32(0.6), np.float32(1)))
        output0 = synthetic_output0([(0, 0, 100, 100, 0.6), (200, 0, 300, 100, above), (400, 0, 500, 100, 0.59)])
        detections, stats = wrapper.decode_boxes(output0, 1024, 1024)
        self.assertEqual(stats["candidates"], 1)
        self.assertEqual([round(d["x"], 6) for d in detections], [round(200 / 1024, 6)])

    def test_box_mapping_matches_locked_scale_boxes(self):
        output0 = synthetic_output0([(300, 200, 600, 700, 0.9)])
        detections, _ = wrapper.decode_boxes(output0, 1988, 3057)
        source = locked.scale_boxes(np.array([[300, 200, 600, 700]], dtype=np.float64), (1024, 1024), (3057, 1988))[0]
        expected = [source[0] / 1988, source[1] / 3057, source[2] / 1988, source[3] / 3057]
        self.assertEqual(detections[0]["box"], expected)
        self.assertEqual(detections[0]["width"], expected[2] - expected[0])

    def test_rejects_untrusted_output_shapes_and_values(self):
        good = synthetic_output0([(0, 0, 10, 10, 0.9)])
        bad = {
            "channels": np.zeros((1, 36, 21504), dtype=np.float32),
            "batch": np.zeros((2, 37, 21504), dtype=np.float32),
            "dtype": good.astype(np.float64),
        }
        nan = good.copy()
        nan[0, 0, 5] = np.nan
        inf = good.copy()
        inf[0, 4, 5] = np.inf
        bad.update({"nan": nan, "inf": inf})
        for name, array in bad.items():
            with self.subTest(case=name), self.assertRaises(wrapper.BrowserReferenceError):
                wrapper.decode_boxes(array, 1024, 1024)
        with self.assertRaises(wrapper.BrowserReferenceError):
            wrapper.decode_boxes(good, 0, 1024)


@unittest.skipUnless(HAVE_NUMPY and HAVE_CV2, "numpy/Pillow/OpenCV not installed")
class ProductPathTests(unittest.TestCase):
    OUTPUT = [(200, 100, 600, 500, 0.95), (620, 100, 900, 500, 0.8), (50, 600, 800, 1000, 0.7)]

    def locked_and_wrapper(self, data: bytes, suffix: str, width: int, height: int):
        """Run the locked predict_page and the wrapper on the same file; return both results and both tensors."""
        output0 = synthetic_output0(self.OUTPUT)
        locked_session, wrapper_session = FakeSession(output0), FakeSession(output0)
        layout = locked.check_session(locked_session)
        settings = {"conf": 0.6, "iou": 0.7, "maxDet": 300, "polygons": False, "polygonEpsilon": 0.004}
        page = {"key": "synthetic", "width": width, "height": height}
        locked_detections, _ = locked.predict_page(locked_session, layout, settings, page, data)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"page{suffix}"
            path.write_bytes(data)
            result = wrapper.predict_image(lambda t: wrapper_session.run(["output0", "output1"], {"images": t}), path)
        return locked_detections, result, locked_session.feeds[0], wrapper_session.feeds[0]

    def assert_box_identity(self, locked_detections, result):
        ours = [{"box": [round(v, common.COORD_DECIMALS) for v in d["box"]],
                 "score": round(d["confidence"], common.SCORE_DECIMALS)} for d in result["detections"]]
        self.assertEqual(ours, locked_detections)
        self.assertEqual(len(ours), 3)

    def test_opaque_png_matches_locked_script(self):
        rgb = synthetic_rgb(1200, 1700)
        buffer = io.BytesIO()
        Image.fromarray(rgb).save(buffer, format="PNG")
        locked_detections, result, locked_tensor, wrapper_tensor = self.locked_and_wrapper(
            buffer.getvalue(), ".png", 1200, 1700)
        self.assertTrue(np.array_equal(locked_tensor, wrapper_tensor))
        self.assert_box_identity(locked_detections, result)

    def test_opaque_8bit_jpeg_matches_locked_script(self):
        """Design §3.2: Pillow and OpenCV bundle their own libjpeg; sample equality is measured here."""
        data = jpeg_with_orientation(synthetic_rgb(1000, 1500, seed=11), 1)
        locked_rgb = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)[..., ::-1]
        with Image.open(io.BytesIO(data)) as image:
            pillow_rgb = np.asarray(image.convert("RGB"))
        self.assertTrue(np.array_equal(locked_rgb, pillow_rgb), "Pillow and OpenCV JPEG decodes differ")
        locked_detections, result, locked_tensor, wrapper_tensor = self.locked_and_wrapper(data, ".jpg", 1000, 1500)
        self.assertTrue(np.array_equal(locked_tensor, wrapper_tensor))
        self.assert_box_identity(locked_detections, result)

    def test_alpha_is_composited_onto_white_not_dropped(self):
        rgba = np.zeros((40, 30, 4), dtype=np.uint8)
        rgba[..., 0] = 10
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alpha.png"
            Image.fromarray(rgba, mode="RGBA").save(path)
            rgb = wrapper.decode_page(path)
            dropped = cv2.imread(str(path), cv2.IMREAD_COLOR)[..., ::-1]
        self.assertTrue(np.all(rgb == 255))
        self.assertTrue(np.all(dropped[..., 0] == 10))  # the locked decoder would see the hidden colour

    def test_sixteen_bit_gray_uses_high_byte(self):
        gray = np.full((20, 30), 0xABCD, dtype=np.uint16)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gray16.png"
            Image.fromarray(gray).save(path)
            rgb = wrapper.decode_page(path)
        self.assertTrue(np.all(rgb == 0xAB))
        self.assertEqual(rgb.shape, (20, 30, 3))

    def test_edge_rule_rejects_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rotated = root / "rotated.jpg"
            rotated.write_bytes(jpeg_with_orientation(synthetic_rgb(40, 60), 6))
            cmyk = root / "cmyk.jpg"
            Image.new("CMYK", (40, 60), (0, 0, 0, 0)).save(cmyk)
            wide = root / "wide.png"
            Image.new("RGB", (250, 100)).save(wide)
            corrupt = root / "corrupt.png"
            corrupt.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + b"\x00" * 4)
            for path, message in ((rotated, "unsupported_orientation"), (cmyk, "unsupported_color_model"),
                                  (wide, "unsupported_aspect"), (corrupt, "")):
                with self.subTest(path=path.name), self.assertRaisesRegex(wrapper.BrowserReferenceError, message):
                    wrapper.decode_page(path)

    def test_test_split_is_refused(self):
        args = SimpleNamespace(image=None, split_manifest="unused.json", split="test", limit=None)
        with self.assertRaisesRegex(wrapper.BrowserReferenceError, "test split"):
            wrapper.image_paths(args)

    def test_run_writes_reference_json_with_fake_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / "model.onnx"
            model.write_bytes(b"fake")
            manifest = json.loads(wrapper.MANIFEST_PATH.read_text(encoding="utf-8"))
            manifest["source"]["size_bytes"] = 4
            manifest["source"]["sha256"] = hashlib.sha256(b"fake").hexdigest()
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            page = root / "page.png"
            Image.fromarray(synthetic_rgb(800, 1200)).save(page)
            args = wrapper.parse_args(["--model", str(model), "--manifest", str(manifest_path), "--image", str(page),
                                       "--output", str(root / "out.json")])
            pinned = dict(wrapper.PINNED)
            try:  # the fake manifest has another identity; pin it for this run only
                wrapper.PINNED.update(sha256=manifest["source"]["sha256"], size_bytes=4)
                summary = wrapper.run(args, session_factory=lambda path, threads: (
                    FakeSession(synthetic_output0(self.OUTPUT)), {"name": "fake"}))
            finally:
                wrapper.PINNED.clear()
                wrapper.PINNED.update(pinned)
            written = json.loads((root / "out.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["pages"], 1)
        self.assertEqual(written["coordinateSpace"], "normalized_page")
        self.assertEqual(len(written["pages"][0]["detections"]), 3)
        self.assertEqual(written["pages"][0]["letterbox"]["left"], 170)  # 800x1200 -> 683 wide; round(170.5 - 0.1)

    def test_locked_scripts_are_unchanged(self):
        self.assertEqual(common.sha256_file(Path(locked.__file__)),
                         "ba2e024f7225f1935d2c8fd5005e5d0dc4a42244d110584fd98ea04ee27388d7")
        self.assertEqual(common.sha256_file(Path(common.__file__)),
                         "d1273784389bf70f16c7daa41c471f97134e345416b89c71af40f85910e33133")


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed")
class DecoderFixtureTests(unittest.TestCase):
    def test_committed_decoder_fixtures_regenerate_identically(self):
        generator = load_generator("yolo-decoder")
        committed = json.loads((FIXTURES / "yolo-decoder" / "fixtures.json").read_text(encoding="utf-8"))
        fresh = json.loads(json.dumps(generator.build()))
        fresh.pop("numpyVersion")
        committed.pop("numpyVersion")
        self.assertEqual(fresh, committed)

    def test_decoder_fixture_cases_cover_the_contract(self):
        committed = json.loads((FIXTURES / "yolo-decoder" / "fixtures.json").read_text(encoding="utf-8"))
        cases = {case["name"]: case for case in committed["cases"]}
        self.assertEqual(len(cases["threshold-strict-float32"]["expected"]), 2)
        self.assertEqual(cases["max-det-cap"]["stats"]["kept"], 300)
        self.assertEqual(cases["empty"]["expected"], [])
        self.assertGreater(cases["scale-clip-portrait-1988x3057"]["stats"]["droppedEmpty"], 0)
        for case in committed["cases"]:
            for anchor in case["anchors"]:
                for key in ("cx", "cy", "w", "h", "score"):
                    self.assertEqual(anchor[key], float(np.float32(anchor[key])))


@unittest.skipUnless(HAVE_NUMPY and LOCKED_CV2, "needs the locked OpenCV 5.1.0 (opencv-python 5.1.0.95)")
class LetterboxFixtureTests(unittest.TestCase):
    def test_committed_letterbox_fixtures_regenerate_identically(self):
        generator = load_generator("opencv-letterbox")
        committed = json.loads((FIXTURES / "opencv-letterbox" / "fixtures.json").read_text(encoding="utf-8"))
        fresh = json.loads(json.dumps(generator.build()))
        self.assertEqual(fresh, committed)

    def test_pattern_matches_pil_resample_formula(self):
        generator = load_generator("opencv-letterbox")
        pil = load_generator("pil-resample")
        for width, height in ((7, 5), (40, 31)):
            self.assertEqual(generator.pattern_rgb(width, height).tobytes(), pil.pattern_bytes(width, height))

    def test_params_cover_round_ties_and_pad_difference(self):
        committed = json.loads((FIXTURES / "opencv-letterbox" / "fixtures.json").read_text(encoding="utf-8"))
        self.assertTrue(any(p["mathRoundDiffers"] for p in committed["params"]))
        self.assertTrue(any(p["scaleBoxesPadDiffersFromLetterbox"] for p in committed["params"]))
        names = {case["name"] for case in committed["letterboxPattern"]}
        self.assertTrue({"landscape-1500x1000", "upscale-300x450", "round-tie-1025x2048"} <= names)


if __name__ == "__main__":
    unittest.main()
