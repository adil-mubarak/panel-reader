"""Offline tests for scripts/fetch_browser_panel_model.py (no network access)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "fetch_browser_panel_model.py"
_spec = importlib.util.spec_from_file_location("fetch_browser_panel_model", SCRIPT)
fetcher = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fetcher  # dataclasses resolve annotations via sys.modules
_spec.loader.exec_module(fetcher)


class CopyVerifiedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def pin(self, filename: str, payload: bytes, max_bytes: int = 64):
        spec = fetcher.ArtifactSpec(max_bytes, hashlib.sha256(payload).hexdigest())
        return mock.patch.dict(fetcher.ARTIFACTS, {filename: spec})

    def test_accepts_matching_payload(self) -> None:
        payload = b"Apache License\n"
        with self.pin("NOTICE", payload):
            fetcher.copy_verified("NOTICE", io.BytesIO(payload), self.dir / "NOTICE")
        self.assertEqual((self.dir / "NOTICE").read_bytes(), payload)

    def test_rejects_digest_mismatch(self) -> None:
        with self.pin("NOTICE", b"expected"):
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                fetcher.copy_verified("NOTICE", io.BytesIO(b"tampered"), self.dir / "NOTICE")

    def test_rejects_oversized_payload_before_reading_all(self) -> None:
        payload = b"x" * 65
        with self.pin("LICENSE", payload, max_bytes=64):
            with self.assertRaisesRegex(ValueError, "64-byte limit"):
                fetcher.copy_verified("LICENSE", io.BytesIO(payload), self.dir / "LICENSE")

    def test_rejects_empty_payload(self) -> None:
        with self.pin("NOTICE", b""):
            with self.assertRaisesRegex(ValueError, "empty"):
                fetcher.copy_verified("NOTICE", io.BytesIO(b""), self.dir / "NOTICE")

    def test_rejects_unpinned_filename(self) -> None:
        with self.assertRaisesRegex(ValueError, "No pinned"):
            fetcher.copy_verified("README.md", io.BytesIO(b"hi"), self.dir / "README.md")


class PinnedArtifactTests(unittest.TestCase):
    def test_every_installed_file_is_pinned_and_capped(self) -> None:
        installed = (fetcher.MODEL_FILENAME, *fetcher.ATTRIBUTION_FILENAMES)
        self.assertEqual(set(installed), set(fetcher.ARTIFACTS))
        for name in fetcher.ATTRIBUTION_FILENAMES:
            self.assertEqual(fetcher.ARTIFACTS[name].max_bytes, 1024 * 1024)

    def test_attribution_pins_match_tracked_files(self) -> None:
        for name in fetcher.ATTRIBUTION_FILENAMES:
            path = fetcher.OUTPUT_DIR / name
            with self.subTest(name=name):
                data = path.read_bytes()
                self.assertLessEqual(len(data), fetcher.ARTIFACTS[name].max_bytes)
                self.assertEqual(hashlib.sha256(data).hexdigest(), fetcher.ARTIFACTS[name].sha256)

    def test_tracked_attribution_files_pass_copy_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in fetcher.ATTRIBUTION_FILENAMES:
                with (fetcher.OUTPUT_DIR / name).open("rb") as source:
                    fetcher.copy_verified(name, source, Path(tmp) / name)


if __name__ == "__main__":
    unittest.main()
