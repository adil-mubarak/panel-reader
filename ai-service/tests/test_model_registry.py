"""Consistency tests for models/registry.json and the browser model manifests (MODEL_REGISTRY_DESIGN §1).

Standard library only. The registry is the build-time source of truth; the Go and TypeScript pinned
tables have their own equality tests in their packages.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REGISTRY_PATH = REPO / "models" / "registry.json"
PUBLIC = REPO / "frontend" / "public"
LOCK_RECORD = Path.home() / "panel-reader-eval" / "work" / "lead" / "p3" / "candidate-lock-c1.json"
CONTENT_TYPES = {"comic", "manga", "webtoon"}
STATUSES = {"active", "deprecated", "revoked"}
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class RegistryShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = load(REGISTRY_PATH)  # strict JSON: comments would fail here
        cls.entries = {entry["key"]: entry for entry in cls.registry["entries"]}

    def test_version_and_unique_keys_and_triples(self):
        self.assertEqual(self.registry["registryVersion"], 1)
        keys = [entry["key"] for entry in self.registry["entries"]]
        self.assertEqual(len(keys), len(set(keys)))
        triples = [(e["modelId"], e["revision"], e["sha256"]) for e in self.registry["entries"]]
        self.assertEqual(len(triples), len(set(triples)))

    def test_entry_fields(self):
        for entry in self.registry["entries"]:
            with self.subTest(entry=entry["key"]):
                self.assertIn(entry["status"], STATUSES)
                self.assertRegex(entry["sha256"], SHA_RE)
                self.assertRegex(entry["revision"], r"^[a-f0-9]{7,40}$")
                self.assertIsInstance(entry["sizeBytes"], int)
                self.assertGreater(entry["sizeBytes"], 0)
                self.assertTrue(set(entry["contentTypes"]) <= CONTENT_TYPES and entry["contentTypes"])
                self.assertEqual(entry["outputGeometry"], "box")
                self.assertTrue(0 < entry["minConfidence"] < 1)
                self.assertEqual(entry["maxCandidates"], 300)
                self.assertTrue(entry["manifest"].startswith("/models/") and ".." not in entry["manifest"])
                self.assertNotIn("/", entry["file"])
                self.assertTrue(entry["licence"]["spdx"] and entry["licence"]["attribution"])

    def test_defaults_rule(self):
        defaults = self.registry["defaults"]
        self.assertEqual(set(defaults), CONTENT_TYPES)
        for content_type, target in defaults.items():
            with self.subTest(content_type=content_type):
                if target == "server":
                    continue
                entry = self.entries[target]
                self.assertEqual(entry["status"], "active")
                self.assertIn(content_type, entry["contentTypes"])
        # Owner decisions 30/31: comic -> C1, manga -> B1, webtoon stays on the server (never evaluated).
        self.assertEqual(defaults, {"comic": "comic-c1", "manga": "manga-b1", "webtoon": "server"})

    def test_no_entry_lists_webtoon_and_b1_is_not_comic(self):
        for entry in self.registry["entries"]:
            self.assertNotIn("webtoon", entry["contentTypes"])
        # Rollback comic -> B1 is not available (OWNER_DECISIONS 31, design §7 Q2).
        self.assertEqual(self.entries["manga-b1"]["contentTypes"], ["manga"])
        self.assertEqual(self.entries["comic-c1"]["contentTypes"], ["comic"])


class RegistryManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registry = load(REGISTRY_PATH)
        cls.entries = {entry["key"]: entry for entry in registry["entries"]}

    def manifest(self, key):
        return load(PUBLIC / self.entries[key]["manifest"].lstrip("/"))

    def test_every_entry_matches_its_manifest_identity(self):
        for key, entry in self.entries.items():
            with self.subTest(entry=key):
                manifest = self.manifest(key)
                self.assertEqual(manifest["schema_version"], entry["manifestSchema"])
                self.assertEqual(manifest["model_id"], entry["modelId"])
                self.assertEqual(manifest["source"]["file_commit"], entry["revision"])
                self.assertEqual(manifest["source"]["sha256"], entry["sha256"])
                self.assertEqual(manifest["source"]["size_bytes"], entry["sizeBytes"])
                self.assertEqual(manifest["source"]["file"], entry["file"])
                self.assertEqual(manifest["decoding"]["threshold"], entry["minConfidence"])

    def test_b1_identity_unchanged(self):
        entry = self.entries["manga-b1"]
        self.assertEqual((entry["modelId"], entry["revision"], entry["sha256"], entry["sizeBytes"]),
                         ("forkger/manga-panel-rfdetr", "0f3e11d",
                          "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29", 120592688))
        self.assertEqual(entry["family"], "rfdetr-box")
        self.assertEqual(entry["minConfidence"], 0.4)
        for name in entry["licence"]["files"]:
            self.assertTrue((PUBLIC / "models" / name).is_file(), name)

    def test_c1_manifest_v2_fields(self):
        entry, manifest = self.entries["comic-c1"], self.manifest("comic-c1")
        self.assertEqual(entry["family"], "yolo-seg")
        self.assertEqual(manifest["family"], entry["family"])
        self.assertEqual(manifest["content_types"], entry["contentTypes"])
        self.assertEqual(manifest["output_geometry"], entry["outputGeometry"])
        self.assertEqual(manifest["source"]["kind"], "local")
        self.assertNotIn("download_url", manifest["source"])
        self.assertEqual(manifest["source"]["provenance_sha256"], entry["source"]["provenanceSha256"])
        self.assertEqual(manifest["source"]["checkpoint_sha256"], entry["source"]["checkpointSha256"])
        # Revision = first 7 hex digits of the provenance sha256 (design §1.3, OWNER_DECISIONS 31).
        self.assertEqual(entry["revision"], entry["source"]["provenanceSha256"][:7])
        self.assertEqual(manifest["licence"]["spdx"], entry["licence"]["spdx"])
        self.assertEqual(manifest["licence"]["files"], entry["licence"]["files"])
        self.assertEqual(manifest["licence"]["usage"], "personal-only")
        self.assertEqual(manifest["attribution"], entry["licence"]["attribution"])
        self.assertEqual(manifest["input"]["shape"], [1, 3, 1024, 1024])
        self.assertEqual({o["name"]: o["shape"] for o in manifest["outputs"]},
                         {"output0": [1, 37, 21504], "output1": [1, 32, 256, 256]})
        self.assertEqual(21504, 128 ** 2 + 64 ** 2 + 32 ** 2)
        self.assertEqual(manifest["decoding"]["nms"]["max_det"], entry["maxCandidates"])
        self.assertFalse(manifest["verification"]["browser_parity_verified"])

    def test_v1_manifest_has_no_v2_fields(self):
        manifest = self.manifest("manga-b1")
        self.assertEqual(manifest["schema_version"], 1)
        for field in ("family", "content_types", "output_geometry"):
            self.assertNotIn(field, manifest)

    @unittest.skipUnless(LOCK_RECORD.is_file(), "C1 lock record not available on this machine")
    def test_c1_entry_matches_lock_record(self):
        lock, entry = load(LOCK_RECORD), self.entries["comic-c1"]
        self.assertEqual(entry["sha256"], lock["onnx"]["sha256"])
        self.assertEqual(entry["sizeBytes"], lock["onnx"]["bytes"])
        self.assertEqual(entry["source"]["provenanceSha256"], lock["provenance"]["sha256"])
        self.assertEqual(entry["source"]["checkpointSha256"], lock["checkpoint"]["sha256"])
        self.assertEqual(entry["minConfidence"], lock["threshold"]["value"])
        settings = lock["inference"]["settings"]
        manifest = self.manifest("comic-c1")
        self.assertEqual(manifest["input"]["preprocessing"]["size"], settings["imgsz"])
        self.assertEqual(manifest["decoding"]["nms"]["iou"], settings["iou"])
        self.assertEqual(manifest["decoding"]["nms"]["max_det"], settings["maxDet"])
        self.assertEqual(manifest["source"]["opset"], lock["onnx"]["opset"])
        self.assertEqual({name: shape for name, shape in lock["onnx"]["outputs"]},
                         {o["name"]: o["shape"] for o in manifest["outputs"]})


if __name__ == "__main__":
    unittest.main()
