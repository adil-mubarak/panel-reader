from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

SCRIPT_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import manga_panel_reference as reference


def logit(probability: float) -> float:
    return math.log(probability / (1.0 - probability))


class FakeSession:
    def __init__(self, boxes: np.ndarray, logits: np.ndarray) -> None:
        self.boxes = boxes
        self.logits = logits

    def get_inputs(self):
        return [SimpleNamespace(name="input", shape=[1, 3, 576, 576], type="tensor(float)")]

    def get_outputs(self):
        return [
            SimpleNamespace(name="dets", shape=[1, 300, 4], type="tensor(float)"),
            SimpleNamespace(name="labels", shape=[1, 300, 5], type="tensor(float)"),
        ]

    def run(self, output_names, input_feed):
        self.output_names = output_names
        self.input_feed = input_feed
        return [self.boxes, self.logits]


class MangaPanelReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.model_path = self.root / "synthetic-model.onnx"
        self.model_path.write_bytes(b"synthetic model placeholder")
        self.image_path = self.root / "synthetic-image.png"
        Image.new("RGB", (4, 2), (128, 64, 255)).save(self.image_path)
        model_sha = hashlib.sha256(self.model_path.read_bytes()).hexdigest()
        self.manifest = json.loads(reference.MANIFEST_PATH.read_text(encoding="utf-8"))
        self.manifest["source"]["sha256"] = model_sha
        self.manifest_path = self.root / "manifest.json"
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_outputs(self):
        boxes = np.zeros((1, 300, 4), dtype=np.float32)
        logits = np.full((1, 300, 5), -10.0, dtype=np.float32)
        boxes[0, 0] = [0.5, 0.5, 0.2, 0.4]
        boxes[0, 1] = [0.5, 0.5, 0.2, 0.4]
        boxes[0, 2] = [0.25, 0.4, 0.3, 0.2]
        logits[0, 0, 1] = logit(0.9)
        logits[0, 1, 1] = logit(0.3)
        logits[0, 2, 1] = logit(0.8)
        logits[0, 2, 2] = logit(0.99)
        logits[0, 3, 2] = logit(0.99)
        logits[0, 3, 1] = logit(0.2)
        return boxes, logits

    def test_preprocess_stretches_rgb_and_normalizes_to_nchw_float32(self):
        tensor, original_size = reference.preprocess_image(self.image_path, self.manifest)
        self.assertEqual(original_size, (4, 2))
        self.assertEqual(tensor.shape, (1, 3, 576, 576))
        self.assertEqual(tensor.dtype, np.float32)
        expected = (
            np.array([128, 64, 255], dtype=np.float32) / 255.0
            - np.array([0.485, 0.456, 0.406])
        ) / np.array([0.229, 0.224, 0.225])
        np.testing.assert_allclose(tensor[0, :, 0, 0], expected, rtol=1e-6, atol=1e-6)

    def test_decode_selects_panel_channel_thresholds_without_nms(self):
        boxes, logits = self.make_outputs()
        detections = reference.decode_panel_detections(boxes[0], logits[0], self.manifest)
        self.assertEqual([item["query_index"] for item in detections], [0, 2])
        self.assertEqual(detections[0]["class_id"], 1)
        self.assertEqual(detections[0]["class_name"], "panel")
        self.assertEqual(detections[0]["box_xyxy"], [0.4, 0.3, 0.6, 0.7])
        self.assertAlmostEqual(detections[1]["score"], 0.8, places=7)

    def test_runner_checks_hash_io_and_emits_stable_detection_schema(self):
        boxes, logits = self.make_outputs()
        session = FakeSession(boxes, logits)
        with patch.object(reference, "create_cpu_session", return_value=session):
            result = reference.run_reference(self.model_path, self.image_path, self.manifest_path)
        self.assertEqual(result["model"]["sha256"], self.manifest["source"]["sha256"])
        self.assertEqual(result["settings"]["input_shape"], [1, 3, 576, 576])
        self.assertEqual(len(result["detections"]), 2)
        self.assertEqual(session.output_names, ["dets", "labels"])
        self.assertEqual(session.input_feed["input"].shape, (1, 3, 576, 576))

    def test_runner_rejects_model_hash_mismatch(self):
        self.model_path.write_bytes(b"changed synthetic model placeholder")
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            reference.run_reference(
                self.model_path,
                self.image_path,
                self.manifest_path,
                session_factory=lambda *_: self.fail("session must not be created"),
            )

    def test_runner_rejects_incompatible_onnx_io_contract(self):
        boxes, logits = self.make_outputs()
        session = FakeSession(boxes, logits)
        session.get_inputs = lambda: [SimpleNamespace(name="wrong", shape=[1, 3, 576, 576], type="tensor(float)")]
        with patch.object(reference, "create_cpu_session", return_value=session):
            with self.assertRaisesRegex(RuntimeError, "ONNX input mismatch"):
                reference.run_reference(self.model_path, self.image_path, self.manifest_path)


if __name__ == "__main__":
    unittest.main()
