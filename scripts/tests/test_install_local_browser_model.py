"""Offline tests for scripts/install_local_browser_model.py."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "install_local_browser_model.py"
_spec = importlib.util.spec_from_file_location("install_local_browser_model", SCRIPT)
inst = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = inst
_spec.loader.exec_module(inst)

PAYLOAD = b"fake-onnx-bytes" * 10
NAME = "comic-test-1024.onnx"


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.out = self.dir / "out"
        self.source = self.dir / "best.onnx"
        self.source.write_bytes(PAYLOAD)
        self.registry = self.dir / "registry.json"
        self.write_registry()

    def write_registry(self, **overrides) -> None:
        entry = {
            "key": "comic-c1", "status": "active", "file": NAME,
            "sizeBytes": len(PAYLOAD), "sha256": hashlib.sha256(PAYLOAD).hexdigest(),
        }
        entry.update(overrides)
        self.registry.write_text(json.dumps({"entries": [entry]}))

    def run_install(self, source=None):
        return inst.install(source or self.source, self.registry, self.out, "comic-c1")

    def assert_refused(self, **kw):
        with self.assertRaises(inst.InstallError):
            self.run_install(**kw)
        self.assertEqual([p for p in self.out.glob("*")] if self.out.exists() else [], [])

    def test_installs_verified_file(self):
        dest = self.run_install()
        self.assertEqual(dest, self.out / NAME)
        self.assertEqual(dest.read_bytes(), PAYLOAD)
        self.assertEqual(oct(dest.stat().st_mode & 0o777), "0o644")
        self.assertEqual(list(self.out.glob(".install-*")), [])

    def test_sha_mismatch_refused_and_existing_kept(self):
        self.out.mkdir()
        (self.out / NAME).write_bytes(b"old")
        self.write_registry(sha256="0" * 64)
        with self.assertRaises(inst.InstallError):
            self.run_install()
        self.assertEqual((self.out / NAME).read_bytes(), b"old")
        self.assertEqual(list(self.out.glob(".install-*")), [])

    def test_size_mismatch_refused(self):
        self.write_registry(sizeBytes=len(PAYLOAD) + 1)
        self.assert_refused()

    def test_symlink_source_refused(self):
        link = self.dir / "link.onnx"
        link.symlink_to(self.source)
        self.assert_refused(source=link)

    def test_non_regular_source_refused(self):
        self.assert_refused(source=self.dir)

    def test_fifo_source_refused_without_hanging(self):
        fifo = self.dir / "pipe.onnx"
        os.mkfifo(fifo)
        self.assert_refused(source=fifo)

    def test_missing_licence_files_refused_then_installs_when_present(self):
        self.write_registry(licence={"files": ["LICENSE-x", "NOTICE-x"]})
        self.assert_refused()
        self.out.mkdir()
        (self.out / "LICENSE-x").write_text("l")
        with self.assertRaises(inst.InstallError):
            self.run_install()
        (self.out / "NOTICE-x").write_text("n")
        self.assertEqual(self.run_install(), self.out / NAME)

    def test_unsafe_licence_file_name_refused(self):
        self.write_registry(licence={"files": ["../etc/passwd"]})
        self.assert_refused()

    def test_missing_source_refused(self):
        self.assert_refused(source=self.dir / "nope.onnx")

    def test_symlink_destination_refused(self):
        self.out.mkdir()
        target = self.dir / "victim"
        target.write_bytes(b"keep")
        (self.out / NAME).symlink_to(target)
        with self.assertRaises(inst.InstallError):
            self.run_install()
        self.assertEqual(target.read_bytes(), b"keep")

    def test_bad_registry_entries_refused(self):
        for override in (
            {"status": "revoked"}, {"file": "../evil.onnx"}, {"file": "a/b.onnx"},
            {"file": "x.bin"}, {"sha256": "ABC"}, {"sizeBytes": 0},
            {"sizeBytes": inst.MAX_MODEL_BYTES + 1}, {"sizeBytes": True},
        ):
            with self.subTest(override=override):
                self.write_registry(**override)
                self.assert_refused()

    def test_unknown_key_refused(self):
        with self.assertRaises(inst.InstallError):
            inst.install(self.source, self.registry, self.out, "nope")

    def test_main_returns_nonzero_on_failure_and_zero_on_success(self):
        base = ["--registry", str(self.registry), "--output-dir", str(self.out)]
        self.assertEqual(inst.main(["--source", str(self.source / "x"), *base]), 1)
        self.assertEqual(inst.main(["--source", str(self.source), *base]), 0)

    def test_no_network_imports(self):
        text = SCRIPT.read_text()
        for word in ("urllib", "socket", "requests", "http.client"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
