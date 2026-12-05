from __future__ import annotations

import hashlib
import io
import json
import math
import struct
import sys
import tempfile
import unittest
import zlib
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


def write_png16_rgb(path: Path, width: int, height: int, value: int) -> None:
    """Write a uniform 16-bit/channel RGB PNG (Pillow cannot save RGB;16 itself)."""
    row = b"\x00" + struct.pack(">H", value) * (3 * width)
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 16, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def png_chunk(kind: bytes, data: bytes, crc: int | None = None) -> bytes:
    if crc is None:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def tiff_orientation(value: int, order: str = "<", tag_type: int = 3, count: int = 1, entries: int = 1) -> bytes:
    """Bare TIFF (PNG eXIf payload) with an IFD0 holding `entries` Orientation tags."""
    magic = (b"II" if order == "<" else b"MM") + struct.pack(order + "HI", 42, 8)
    ifd = struct.pack(order + "H", entries)
    for _ in range(entries):
        ifd += struct.pack(order + "HHIH", 0x0112, tag_type, count, value) + b"\x00\x00"
    return magic + ifd + struct.pack(order + "I", 0)


def png_with_chunks(before_idat: list[bytes] = (), after_idat: list[bytes] = (), size=(4, 3)) -> bytes:
    """A decodable Pillow-encoded PNG with extra raw chunks inserted after IHDR and/or before IEND."""
    buffer = io.BytesIO()
    Image.new("RGB", size, (9, 8, 7)).save(buffer, format="PNG")
    data = buffer.getvalue()
    ihdr_end = 8 + 8 + 13 + 4
    iend = data.rindex(b"IEND") - 4
    return data[:ihdr_end] + b"".join(before_idat) + data[ihdr_end:iend] + b"".join(after_idat) + data[iend:]


class PngExifOrientationTests(unittest.TestCase):
    """PNG eXIf rules mirror the Go browser-detection route (backend p2-png-exif)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.manifest = json.loads(reference.MANIFEST_PATH.read_text(encoding="utf-8"))

    def tearDown(self):
        self.temp_dir.cleanup()

    def preprocess_bytes(self, data: bytes, name: str = "page.png"):
        path = self.root / name
        path.write_bytes(data)
        return reference.preprocess_image(path, self.manifest)

    def assert_rejected(self, data: bytes):
        with self.assertRaisesRegex(RuntimeError, "unsupported_orientation"):
            self.preprocess_bytes(data)

    def test_png_without_exif_and_with_orientation_one_are_accepted(self):
        for chunks in ([], [png_chunk(b"eXIf", tiff_orientation(1))], [png_chunk(b"eXIf", tiff_orientation(1, ">"))]):
            with self.subTest(chunks=len(chunks)):
                _, size = self.preprocess_bytes(png_with_chunks(chunks))
                self.assertEqual(size, (4, 3))

    def test_png_exif_orientation_other_than_one_is_rejected(self):
        for value in range(2, 9):
            for order in ("<", ">"):
                with self.subTest(value=value, order=order):
                    self.assert_rejected(png_with_chunks([png_chunk(b"eXIf", tiff_orientation(value, order))]))

    def test_pillow_written_png_exif_is_rejected(self):
        exif = Image.Exif()
        exif[reference.EXIF_ORIENTATION_TAG] = 6
        path = self.root / "pillow-oriented.png"
        Image.new("RGB", (4, 3), (5, 6, 7)).save(path, exif=exif.tobytes())
        with self.assertRaisesRegex(RuntimeError, "unsupported_orientation"):
            reference.preprocess_image(path, self.manifest)

    def test_exif_after_idat_is_not_scanned(self):
        _, size = self.preprocess_bytes(png_with_chunks(after_idat=[png_chunk(b"eXIf", tiff_orientation(3))]))
        self.assertEqual(size, (4, 3))

    def test_exif_after_ancillary_chunks_and_large_icc_inside_window(self):
        before = [png_chunk(b"tEXt", b"k\x00v"), png_chunk(b"iCCP", b"p\x00\x00" + bytes(60_000)),
                  png_chunk(b"eXIf", tiff_orientation(6))]
        self.assert_rejected(png_with_chunks(before))
        self.assertEqual(reference.png_orientation(png_with_chunks(before[:2])), 1)

    def test_duplicate_exif_chunks_are_rejected(self):
        for first, second in ((1, 6), (6, 1), (1, 1)):
            with self.subTest(first=first, second=second):
                self.assert_rejected(png_with_chunks([
                    png_chunk(b"eXIf", tiff_orientation(first)), png_chunk(b"eXIf", tiff_orientation(second))]))

    def test_malformed_headers_fail_closed(self):
        good = tiff_orientation(1)
        cases = {
            "exif crc mismatch": [png_chunk(b"eXIf", good, crc=0)],
            "empty exif": [png_chunk(b"eXIf", b"")],
            "jpeg Exif prefix": [png_chunk(b"eXIf", b"Exif\x00\x00" + good)],
            "bad byte order": [png_chunk(b"eXIf", b"XX" + good[2:])],
            "bad magic": [png_chunk(b"eXIf", good[:2] + struct.pack("<H", 43) + good[4:])],
            "ifd offset outside": [png_chunk(b"eXIf", good[:4] + struct.pack("<I", 0xFFFFFFFF) + good[8:])],
            "orientation 0": [png_chunk(b"eXIf", tiff_orientation(0))],
            "orientation 9": [png_chunk(b"eXIf", tiff_orientation(9))],
            "wrong tag type": [png_chunk(b"eXIf", tiff_orientation(1, tag_type=4))],
            "wrong tag count": [png_chunk(b"eXIf", tiff_orientation(1, count=2))],
            "duplicate tag": [png_chunk(b"eXIf", tiff_orientation(1, entries=2))],
            "ancillary crc mismatch": [png_chunk(b"tEXt", b"k\x00v", crc=1)],
            "metadata beyond 64 KiB window": [png_chunk(b"iTXt", bytes(70_000))],
            "too many chunks": [png_chunk(b"tEXt", b"k\x00v")] * 1_025,
        }
        for name, chunks in cases.items():
            with self.subTest(name):
                self.assert_rejected(png_with_chunks(chunks))

    def test_reader_rejects_bad_layouts_and_every_truncated_prefix(self):
        valid = png_with_chunks([png_chunk(b"eXIf", tiff_orientation(3))])
        self.assertEqual(reference.png_orientation(valid), 3)
        signature = reference.PNG_SIGNATURE
        bad = {
            "bad signature": b"\x00" + valid[1:],
            "jpeg bytes": b"\xff\xd8\xff\xe0" + valid[4:],
            "signature only": signature,
            "no leading IHDR": signature + png_chunk(b"tEXt", b"k\x00v") + png_chunk(b"IDAT", b"") + png_chunk(b"IEND", b""),
            "length above 2^31-1": signature + struct.pack(">I", 0x80000000) + b"IHDR",
            "idat length above 2^31-1": valid[:33] + struct.pack(">I", 0x80000000) + b"IDAT",
        }
        for name, data in bad.items():
            with self.subTest(name):
                with self.assertRaises(reference.OrientationUnverifiable):
                    reference.png_orientation(data)
        idat = valid.index(b"IDAT") + 4
        for cut in range(idat - 8):  # every prefix that ends before the IDAT chunk header is complete
            with self.subTest(cut=cut):
                with self.assertRaises(reference.OrientationUnverifiable):
                    reference.png_orientation(valid[:cut])


class PageEdgeRuleTests(unittest.TestCase):
    """Synthetic edge fixtures for the p2-edge-rules decision; all images are generated here."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.manifest = json.loads(reference.MANIFEST_PATH.read_text(encoding="utf-8"))
        self.mean = np.array(self.manifest["input"]["preprocessing"]["mean"], dtype=np.float64)
        self.std = np.array(self.manifest["input"]["preprocessing"]["std"], dtype=np.float64)

    def tearDown(self):
        self.temp_dir.cleanup()

    def first_pixel(self, path: Path) -> list[float]:
        """Return the 0-255 RGB of tensor pixel (0, 0) for a uniform fixture."""
        tensor, _ = reference.preprocess_image(path, self.manifest)
        return ((tensor[0, :, 0, 0] * self.std + self.mean) * 255.0).round(3).tolist()

    def save(self, image: Image.Image, name: str, **options) -> Path:
        path = self.root / name
        image.save(path, **options)
        return path

    def test_16bit_grayscale_is_reduced_by_high_byte_not_clipped(self):
        # 511 >> 8 == 1, whereas round(511 / 257) == 2 and clipping gives 255.
        image = Image.frombytes("I;16", (4, 3), struct.pack("<H", 511) * 12)
        path = self.save(image, "gray16.png")
        with Image.open(path) as reopened:
            self.assertIn(reopened.mode, reference.SIXTEEN_BIT_GRAY_MODES)
        self.assertEqual(self.first_pixel(path), [1.0, 1.0, 1.0])

    def test_16bit_grayscale_midtone_is_not_blank(self):
        path = self.save(Image.frombytes("I;16", (4, 3), struct.pack("<H", 128 * 257) * 12), "gray16-mid.png")
        self.assertEqual(self.first_pixel(path), [128.0, 128.0, 128.0])

    def test_16bit_rgb_png_matches_high_byte_rule(self):
        path = self.root / "rgb16.png"
        write_png16_rgb(path, 4, 3, 511)
        self.assertEqual(self.first_pixel(path), [1.0, 1.0, 1.0])

    def test_fully_transparent_rgba_composites_to_white_not_hidden_color(self):
        path = self.save(Image.new("RGBA", (4, 3), (255, 0, 255, 0)), "transparent.png")
        self.assertEqual(self.first_pixel(path), [255.0, 255.0, 255.0])

    def test_partial_alpha_composites_over_white(self):
        path = self.save(Image.new("RGBA", (4, 3), (128, 128, 128, 128)), "half.png")
        expected = 128 * 128 / 255 + 255 * (1 - 128 / 255)  # ~191.25
        for channel in self.first_pixel(path):
            self.assertLessEqual(abs(channel - expected), 1.0)

    def test_palette_transparency_composites_to_white(self):
        image = Image.new("P", (4, 3), 1)
        image.putpalette([0, 0, 0, 255, 0, 255] + [0] * (256 * 3 - 6))
        path = self.save(image, "palette.png", transparency=1)
        self.assertEqual(self.first_pixel(path), [255.0, 255.0, 255.0])

    def test_grayscale_alpha_composites_to_white(self):
        path = self.save(Image.new("LA", (4, 3), (0, 0)), "la.png")
        self.assertEqual(self.first_pixel(path), [255.0, 255.0, 255.0])

    def test_grayscale_is_replicated_to_rgb(self):
        path = self.save(Image.new("L", (4, 3), 77), "gray.png")
        self.assertEqual(self.first_pixel(path), [77.0, 77.0, 77.0])

    def test_embedded_icc_profile_is_ignored(self):
        path = self.save(Image.new("RGB", (4, 3), (10, 200, 30)), "icc.png", icc_profile=b"synthetic-profile-bytes")
        with Image.open(path) as reopened:
            self.assertIn("icc_profile", reopened.info)
        self.assertEqual(self.first_pixel(path), [10.0, 200.0, 30.0])

    def test_cmyk_is_rejected(self):
        path = self.save(Image.new("CMYK", (4, 3), (0, 0, 0, 0)), "cmyk.jpg", quality=95)
        with self.assertRaisesRegex(RuntimeError, "unsupported_color_model"):
            reference.preprocess_image(path, self.manifest)

    def test_unsupported_mode_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "unsupported_color_model"):
            reference.page_to_rgb(Image.new("F", (4, 3), 0.5))

    def test_jpeg_exif_orientation_other_than_one_is_rejected(self):
        for orientation in (2, 3, 4, 5, 6, 7, 8):
            exif = Image.Exif()
            exif[reference.EXIF_ORIENTATION_TAG] = orientation
            path = self.save(Image.new("RGB", (4, 3), (1, 2, 3)), f"o{orientation}.jpg", exif=exif.tobytes())
            with self.subTest(orientation=orientation):
                with self.assertRaisesRegex(RuntimeError, "unsupported_orientation"):
                    reference.preprocess_image(path, self.manifest)

    def test_jpeg_orientation_one_and_untagged_are_accepted_without_transpose(self):
        exif = Image.Exif()
        exif[reference.EXIF_ORIENTATION_TAG] = 1
        tagged = self.save(Image.new("RGB", (4, 3), (0, 0, 0)), "o1.jpg", exif=exif.tobytes())
        untagged = self.save(Image.new("RGB", (4, 3), (0, 0, 0)), "plain.jpg")
        for path in (tagged, untagged):
            _, size = reference.preprocess_image(path, self.manifest)
            self.assertEqual(size, (4, 3))

    def test_page_limits_mirror_go(self):
        for width, height in ((65_536, 40_000), (40_000, 65_536), (8_000, 8_000)):
            with self.subTest(size=(width, height)):
                with self.assertRaisesRegex(RuntimeError, "page_too_large"):
                    reference.check_page_geometry(width, height)
        reference.check_page_geometry(7_745, 7_745)  # 59.98 MP, aspect 1
        for width, height in ((0, 10), (10, 0)):
            with self.assertRaisesRegex(RuntimeError, "invalid dimensions"):
                reference.check_page_geometry(width, height)

    def test_aspect_ratio_above_two_is_rejected(self):
        reference.check_page_geometry(200, 100)
        reference.check_page_geometry(100, 200)
        for width, height in ((201, 100), (100, 201), (600, 12_000)):
            with self.subTest(size=(width, height)):
                with self.assertRaisesRegex(RuntimeError, "unsupported_aspect"):
                    reference.check_page_geometry(width, height)
        path = self.save(Image.new("RGB", (5, 2), (0, 0, 0)), "wide.png")
        with self.assertRaisesRegex(RuntimeError, "unsupported_aspect"):
            reference.preprocess_image(path, self.manifest)

    def test_rejected_page_fails_before_session_creation(self):
        model_path = self.root / "model.onnx"
        model_path.write_bytes(b"synthetic model placeholder")
        manifest = json.loads(json.dumps(self.manifest))
        manifest["source"]["sha256"] = hashlib.sha256(model_path.read_bytes()).hexdigest()
        manifest_path = self.root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        path = self.save(Image.new("CMYK", (4, 3), (0, 0, 0, 0)), "cmyk-run.jpg")
        with self.assertRaisesRegex(RuntimeError, "unsupported_color_model"):
            reference.run_reference(
                model_path, path, manifest_path,
                session_factory=lambda *_: self.fail("session must not be created"),
            )


if __name__ == "__main__":
    unittest.main()
