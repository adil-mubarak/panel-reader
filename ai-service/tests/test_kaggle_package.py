"""Tests for the Kaggle packaging leak check, package verification, and kernel staging (synthetic temp data only)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from PIL import Image

KAGGLE_DIRECTORY = Path(__file__).resolve().parents[1] / "kaggle"
sys.path.insert(0, str(KAGGLE_DIRECTORY))

import kaggle_runtime as runtime  # noqa: E402
import package_dataset as package  # noqa: E402
import stage_kernel  # noqa: E402
from validate_dataset import CLASS_POLICY  # noqa: E402

W, H = 100, 200


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_image(path: Path, seed: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (W, H), (seed * 37 % 256, seed * 91 % 256, seed * 53 % 256))
    image.putpixel((seed % W, seed % H), (255, 255, 255))
    image.save(path, format="PNG")


def make_split(root: Path, pages: dict[str, int] | None = None, holdout_extra: list[str] | None = None) -> Path:
    """A miniature splits/v2 directory: seg/{train,valid,test}, split-manifest.json, holdout.json(+.sha256)."""
    pages = pages or {"train": 4, "valid": 2, "test": 3}
    seg = root / "seg"
    records, test_hashes = {}, []
    seed = 1
    for split, count in pages.items():
        (seg / split / "labels").mkdir(parents=True, exist_ok=True)
        for index in range(count):
            name = f"Book_{split}__{index:02d}.png"
            write_image(seg / split / "images" / name, seed)
            seed += 1
            (seg / split / "labels" / f"Book_{split}__{index:02d}.txt").write_text(
                "0 0.1 0.1 0.9 0.1 0.9 0.5 0.1 0.5\n", encoding="utf-8")
            digest = sha(seg / split / "images" / name)
            records[f"{split}/images/{name}"] = {
                "group": f"Book_{split}", "split": split, "sha256": digest, "width": W, "height": H,
                "stratum": "clear", "labels": [{"line": 1, "frameType": "panel", "pixels": [10, 20, 90, 100]}]}
            if split == "test":
                test_hashes.append(digest)
    (seg / "data.yaml").write_text(f"path: {json.dumps(str(seg))}\ntrain: train/images\nval: valid/images\n"
                                   "test: test/images\nnames:\n  0: panel\n", encoding="utf-8")
    manifest = {"splitLevel": "group", "sourceExports": [{"classPolicy": CLASS_POLICY}], "algorithm": "synthetic", "preregistration": {"sha256": "x"}, "pageReviewSha256": "y", "images": records}
    (seg / "split-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    write_holdout(root, test_hashes + (holdout_extra or []))
    return root


def write_holdout(root: Path, hashes: list[str]) -> None:
    holdout = {"name": "synthetic-test", "version": "2", "testGroups": ["Book_test"], "pageSha256": hashes,
               "testPageStrata": {"clear": hashes, "ambiguous": []}}
    (root / "holdout.json").write_text(json.dumps(holdout), encoding="utf-8")
    (root / "holdout.json.sha256").write_text(f"{sha(root / 'holdout.json')}  holdout.json\n", encoding="utf-8")


class PackageTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="kaggle-package-test-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.output = self.temp / "out"

    def build(self, split_root: Path) -> dict:
        return package.build_package(split_root, self.output, "owner-name")


class LeakCheckTests(PackageTestCase):
    def test_clean_split_packages_train_and_valid_only(self) -> None:
        split_root = make_split(self.temp / "v2")
        result = self.build(split_root)
        self.assertEqual(result["leakCheck"]["result"], "passed")
        self.assertEqual(result["counts"]["train"]["images"], 4)
        self.assertEqual(result["counts"]["valid"]["images"], 2)
        self.assertEqual(sorted(p.name for p in self.output.iterdir()),
                         ["PACKAGE_MANIFEST.json", "dataset-metadata.json", "dcm772-v2-trainval.zip"])
        with zipfile.ZipFile(self.output / "dcm772-v2-trainval.zip") as bundle:
            names = bundle.namelist()
            data_yaml = bundle.read("dcm772-v2-trainval/data.yaml").decode()
            coco = json.loads(bundle.read("dcm772-v2-trainval/train/_annotations.coco.json"))
        self.assertFalse([n for n in names if "/test/" in n or "Book_test" in n])
        self.assertEqual({n.split("/")[1] for n in names}, {"data.yaml", "train", "valid"})
        self.assertNotIn("test", data_yaml)
        self.assertEqual(coco["annotations"][0]["bbox"], [10, 20, 80, 80])
        self.assertEqual(coco["categories"], [{"id": 1, "name": "panel", "supercategory": "panel"}])
        self.assertTrue(all(i["file_name"].startswith("images/") for i in coco["images"]))
        metadata = json.loads((self.output / "dataset-metadata.json").read_text())
        self.assertEqual(metadata["id"], "owner-name/dcm772-v2-trainval")
        self.assertIs(metadata["isPrivate"], True)
        manifest = json.loads((self.output / "PACKAGE_MANIFEST.json").read_text())
        self.assertEqual(manifest["archiveSha256"], sha(self.output / "dcm772-v2-trainval.zip"))
        self.assertGreaterEqual(manifest["leakCheck"]["blockedHashes"], 3)

    def test_test_page_copied_into_train_fails_closed(self) -> None:
        split_root = make_split(self.temp / "v2")
        manifest_path = split_root / "seg" / "split-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        leaked = split_root / "seg" / "test" / "images" / "Book_test__00.png"
        shutil.copyfile(leaked, split_root / "seg" / "train" / "images" / "Leaked__00.png")
        shutil.copyfile(split_root / "seg" / "test" / "labels" / "Book_test__00.txt",
                        split_root / "seg" / "train" / "labels" / "Leaked__00.txt")
        record = dict(manifest["images"]["test/images/Book_test__00.png"], split="train", group="Leaked")
        manifest["images"]["train/images/Leaked__00.png"] = record
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(package.LeakError, "Leaked__00.png is a frozen holdout/test page"):
            self.build(split_root)
        self.assertFalse(self.output.exists(), "partial output must be deleted")

    def test_holdout_hash_without_test_files_still_blocks(self) -> None:
        split_root = make_split(self.temp / "v2")
        train_image = split_root / "seg" / "train" / "images" / "Book_train__01.png"
        write_holdout(split_root, [sha(train_image)])  # holdout only; manifest/test files do not mention it
        with self.assertRaises(package.LeakError):
            self.build(split_root)
        self.assertFalse(self.output.exists())

    def test_test_file_on_disk_blocks_even_if_manifests_omit_it(self) -> None:
        split_root = make_split(self.temp / "v2")
        write_holdout(split_root, ["0" * 64])
        manifest_path = split_root / "seg" / "split-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        test_record = manifest["images"].pop("test/images/Book_test__01.png")
        manifest["images"]["train/images/Book_train__00.png"]["sha256"] = test_record["sha256"]
        manifest_path.write_text(json.dumps(manifest))
        shutil.copyfile(split_root / "seg" / "test" / "images" / "Book_test__01.png",
                        split_root / "seg" / "train" / "images" / "Book_train__00.png")
        with self.assertRaisesRegex(package.LeakError, "frozen holdout/test page"):
            self.build(split_root)

    def test_tampered_holdout_is_refused(self) -> None:
        split_root = make_split(self.temp / "v2")
        holdout = json.loads((split_root / "holdout.json").read_text())
        holdout["pageSha256"] = []
        (split_root / "holdout.json").write_text(json.dumps(holdout))
        with self.assertRaisesRegex(package.LeakError, "does not match holdout.json.sha256"):
            self.build(split_root)

    def test_manifest_hash_mismatch_is_refused(self) -> None:
        split_root = make_split(self.temp / "v2")
        write_image(split_root / "seg" / "valid" / "images" / "Book_valid__00.png", 999)
        with self.assertRaisesRegex(package.LeakError, "do not match the split manifest"):
            self.build(split_root)
        self.assertFalse(self.output.exists())

    def test_superseded_split_and_bad_user_are_refused(self) -> None:
        split_root = make_split(self.temp / "v2")
        with self.assertRaisesRegex(ValueError, "Kaggle username"):
            package.build_package(split_root, self.output, "Bad/User")
        (split_root / "SUPERSEDED.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.build(split_root)

    def test_cli_exit_code_on_leak(self) -> None:
        split_root = make_split(self.temp / "v2")
        write_holdout(split_root, [sha(split_root / "seg" / "valid" / "images" / "Book_valid__01.png")])
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            code = package.main(["--split", str(split_root), "--output", str(self.output), "--kaggle-user", "owner"])
        self.assertEqual(code, 2)
        self.assertIn("frozen holdout/test page", stderr.getvalue())
        self.assertFalse(self.output.exists())

    def test_verify_archive_rejects_test_paths_and_blocked_members(self) -> None:
        archive = self.temp / "a.zip"
        for member, payload, blocked, pattern in (
            ("dcm772-v2-trainval/test/images/x.png", b"a", set(), "outside train/valid"),
            ("dcm772-v2-trainval/train/test/x.png", b"a", set(), "test path"),
            ("dcm772-v2-trainval/train/images/x.png", b"secret", {hashlib.sha256(b"secret").hexdigest()},
             "holdout/test page"),
            ("other/train/images/x.png", b"a", set(), "unexpected archive member"),
        ):
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr(member, payload)
            with self.subTest(member=member), self.assertRaisesRegex(package.LeakError, pattern):
                package.verify_archive(archive, blocked, {})


class RuntimeTests(PackageTestCase):
    def built_input(self) -> Path:
        self.build(make_split(self.temp / "v2"))
        kaggle_input = self.temp / "input" / "owner-dataset"
        shutil.copytree(self.output, kaggle_input)
        return kaggle_input

    def test_materialize_from_zip_verifies_and_round_trips(self) -> None:
        kaggle_input = self.built_input()
        manifest_path = runtime.find_package_manifest(self.temp / "input")
        root = runtime.materialize_package(manifest_path, self.temp / "data")
        self.assertTrue((root / "train" / "_annotations.coco.json").is_file())
        self.assertFalse((root / "test").exists())
        subset = runtime.make_subset(root, self.temp / "smoke", train=2, valid=1)
        coco = json.loads((subset / "train" / "_annotations.coco.json").read_text())
        self.assertEqual(len(coco["images"]), 2)
        self.assertEqual({a["image_id"] for a in coco["annotations"]}, {i["id"] for i in coco["images"]})
        data_yaml = runtime.runtime_data_yaml(root).read_text()
        self.assertIn(str(root.resolve()), data_yaml)
        self.assertNotIn("test:", data_yaml)
        self.assertTrue(kaggle_input.is_dir())

    def test_materialize_rejects_tampered_archive_and_unpacked_files(self) -> None:
        kaggle_input = self.built_input()
        manifest_path = kaggle_input / "PACKAGE_MANIFEST.json"
        unpacked = runtime.materialize_package(manifest_path, kaggle_input)  # simulate Kaggle unpacking
        copy = runtime.materialize_package(manifest_path, self.temp / "data")  # unpacked dir is copied, not used
        self.assertEqual(copy, self.temp / "data" / "dcm772-v2-trainval")
        (unpacked / "train" / "labels" / "Book_train__00.txt").write_text("0 0 0 1 0 1 1 0 1\n")
        with self.assertRaisesRegex(runtime.PackageError, "does not match its SHA-256"):
            runtime.materialize_package(manifest_path, self.temp / "data")
        shutil.copyfile(unpacked / "train" / "images" / "Book_train__00.png", unpacked / "valid" / "images" / "extra.png")
        with self.assertRaisesRegex(runtime.PackageError, "differ from the manifest"):
            runtime.materialize_package(manifest_path, self.temp / "data")
        shutil.rmtree(unpacked)
        with (kaggle_input / "dcm772-v2-trainval.zip").open("ab") as stream:
            stream.write(b"tamper")
        with self.assertRaisesRegex(runtime.PackageError, "archiveSha256"):
            runtime.materialize_package(manifest_path, self.temp / "data")

    def test_manifest_listing_a_test_path_is_rejected(self) -> None:
        kaggle_input = self.built_input()
        manifest_path = kaggle_input / "PACKAGE_MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        for bad in ("test/images/x.png", "../x.png", "/etc/passwd"):
            manifest["files"] = {bad: "0" * 64}
            manifest_path.write_text(json.dumps(manifest))
            with self.subTest(bad=bad), self.assertRaises(runtime.PackageError):
                runtime.materialize_package(manifest_path, self.temp / "data")

    def test_find_package_manifest_requires_exactly_one(self) -> None:
        with self.assertRaises(runtime.PackageError):
            runtime.find_package_manifest(self.temp)
        for name in ("a", "b/c/d"):
            (self.temp / name).mkdir(parents=True)
            (self.temp / name / "PACKAGE_MANIFEST.json").write_text("{}")
        with self.assertRaisesRegex(runtime.PackageError, "found 2"):
            runtime.find_package_manifest(self.temp)

    def test_find_resume_dir(self) -> None:
        marker = self.temp / "input" / "owner" / "kernel" / "c1" / "train" / "weights" / "last.pt"
        marker.parent.mkdir(parents=True)
        marker.write_bytes(b"x")
        self.assertEqual(runtime.find_resume_dir(self.temp / "input", "c1", "train/weights/last.pt"),
                         marker.parents[2])
        with self.assertRaises(runtime.PackageError):
            runtime.find_resume_dir(self.temp / "input", "c2", "train/last.ckpt")

    def test_deadline_and_time_limited_child(self) -> None:
        now = [0.0]
        deadline = runtime.Deadline(1.0, 10, clock=lambda: now[0])
        self.assertEqual(deadline.training_seconds_left(), 3000)
        now[0] = 3000
        self.assertLessEqual(deadline.training_seconds_left(), 0)
        self.assertEqual(runtime.run_with_deadline(["true"], 0, self.temp / "log")["status"], "time_limited")
        started = time.monotonic()
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO())):
            outcome = runtime.run_with_deadline([sys.executable, "-c", "import time; print('go', flush=True); "
                                                 "time.sleep(60)"], 1.0, self.temp / "log", grace_seconds=5)
        self.assertEqual(outcome["status"], "time_limited")
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn(b"go", (self.temp / "log").read_bytes())
        with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO())):
            failed = runtime.run_with_deadline([sys.executable, "-c", "raise SystemExit(3)"], 30, self.temp / "log")
        self.assertEqual((failed["status"], failed["returncode"]), ("failed", 3))

    def test_csv_to_jsonl_and_pip_pins(self) -> None:
        source = self.temp / "results.csv"
        source.write_text("  epoch, metrics/mAP50(B),note\n1,0.5,\n2,0.75,ok\n")
        rows = runtime.csv_to_jsonl(source, self.temp / "m.jsonl")
        self.assertEqual(rows, [{"epoch": 1.0, "metrics/mAP50(B)": 0.5}, {"epoch": 2.0, "metrics/mAP50(B)": 0.75,
                                                                          "note": "ok"}])
        self.assertEqual(len((self.temp / "m.jsonl").read_text().splitlines()), 2)
        with self.assertRaisesRegex(ValueError, "not pinned"):
            runtime.pip_install(["ultralytics>=8"], self.temp / "pip.log")


class StageKernelTests(PackageTestCase):
    def test_stage_inlines_runtime_and_renders_private_gpu_metadata(self) -> None:
        for candidate, script in (("c1", "c1_yolo11_seg.py"), ("c2", "c2_rfdetr.py")):
            output = self.temp / candidate
            record = stage_kernel.stage(candidate, "owner-name", output, "full", ["epochs=3", "budget_hours=2"], False)
            source = (output / script).read_text()
            self.assertNotIn(stage_kernel.IMPORT_LINE, source)
            self.assertIn("def materialize_package", source)
            self.assertEqual(source.count("from __future__ import annotations"), 1)
            compile(source, script, "exec")
            self.assertIn("'epochs': 3", source)
            self.assertEqual(record["overrides"], {"mode": "full", "epochs": 3, "budget_hours": 2})
            metadata = json.loads((output / "kernel-metadata.json").read_text())
            self.assertEqual(metadata["code_file"], script)
            self.assertIs(metadata["is_private"], True)
            self.assertIs(metadata["enable_gpu"], True)
            self.assertEqual(metadata["dataset_sources"], ["owner-name/dcm772-v2-trainval"])
            self.assertEqual(metadata["kernel_sources"], [])
            self.assertEqual(metadata["id"].split("/")[1], metadata["title"].replace(" ", "-"))

    def test_resume_attaches_previous_kernel(self) -> None:
        record = stage_kernel.stage("c2", "owner-name", self.temp / "k", "full", [], True)
        metadata = json.loads((self.temp / "k" / "kernel-metadata.json").read_text())
        self.assertEqual(metadata["kernel_sources"], ["owner-name/panel-reader-c2-rfdetr"])
        self.assertEqual(record["overrides"]["resume_from"], "auto")

    def test_invalid_overrides_are_refused(self) -> None:
        for pairs, pattern in ((["lr0=1"], "unknown override"), (["epochs=many"], "must be int"),
                               (["allow_cpu=true"], "GPU"), (["size=xlarge"], "unknown override")):
            with self.subTest(pairs=pairs), self.assertRaisesRegex(ValueError, pattern):
                stage_kernel.stage("c1", "owner-name", self.temp / "x", "full", pairs, False)
        with self.assertRaisesRegex(ValueError, "Apache-2.0 sizes"):
            stage_kernel.stage("c2", "owner-name", self.temp / "z", "full", ["size=large"], False)
        with self.assertRaisesRegex(ValueError, "Kaggle username"):
            stage_kernel.stage("c1", "Owner Name", self.temp / "y", "full", [], False)



class StagedKernelFlowTests(PackageTestCase):
    """Run each staged kernel's parent flow with installs, GPU and training faked (no network, no weights)."""

    def run_kernel(self, candidate: str, resume: bool = False) -> tuple[int, Path]:
        import importlib.metadata
        import importlib.util
        from unittest import mock

        if not (self.temp / "input").exists():
            self.build(make_split(self.temp / "v2"))
            shutil.copytree(self.output, self.temp / "input" / "owner" / "dcm772-v2-trainval")
        staged = self.temp / f"kernel-{candidate}-{resume}"
        stage_kernel.stage(candidate, "owner-name", staged, "full", [], resume)
        script = staged / stage_kernel.CANDIDATES[candidate]["script"]
        spec = importlib.util.spec_from_file_location(f"staged_{candidate}_{resume}", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        work = self.temp / f"working-{resume}" / candidate
        module.RUN_CONFIG_OVERRIDES.update(input_root=str(self.temp / "input"), work_root=str(work),
                                           data_root=str(self.temp / f"data-{candidate}-{resume}"),
                                           weights_dir=str(self.temp / "weights"))
        calls = []

        def fake_train(command, seconds, log_path, cwd=None):
            calls.append((command, seconds, cwd))
            payload = json.loads(Path(command[-1]).read_text())
            run_dir = Path(payload["config"]["work_root"]) / "train"
            checkpoint = run_dir / ("weights/last.pt" if candidate == "c1" else "last.ckpt")
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            checkpoint.write_bytes(b"checkpoint")
            (run_dir / ("results.csv" if candidate == "c1" else "metrics.csv")).write_text("epoch,score\n0,0.5\n")
            return {"status": "time_limited", "returncode": -2, "seconds": 1.0}

        with mock.patch.object(module, "pip_install"), mock.patch.object(module, "pip_freeze"), \
                mock.patch.object(module, "require_gpu", return_value={"available": True}), \
                mock.patch.object(module, "gpu_report", return_value={"available": True}), \
                mock.patch.object(module, "run_with_deadline", side_effect=fake_train), \
                mock.patch.object(importlib.metadata, "version", return_value="0.0-test"), \
                contextlib.redirect_stdout(io.StringIO()):
            code = module.main([])
        self.assertEqual(len(calls), 1)
        self.assertGreater(calls[0][1], 0)
        self.assertEqual(calls[0][2], Path(self.temp / "weights"))
        return code, work

    def test_parent_flow_writes_config_metrics_and_provenance(self) -> None:
        for candidate in ("c1", "c2"):
            with self.subTest(candidate=candidate):
                code, work = self.run_kernel(candidate)
                self.assertEqual(code, 1, "no best checkpoint, so the run reports failure")
                run_config = json.loads((work / "run-config.json").read_text())
                self.assertEqual(run_config["config"]["seed"], 20261206)
                self.assertEqual(run_config["config"]["mode"], "full")
                provenance = json.loads((work / "provenance.json").read_text())
                self.assertEqual(provenance["status"], "time_limited")
                self.assertEqual(provenance["dataset"]["leakCheck"], "passed")
                self.assertEqual(provenance["dataset"]["splits"], ["train", "valid"])
                self.assertIsNone(provenance["onnx"])
                self.assertEqual([c["sha256"] for c in provenance["checkpoints"]],
                                 [hashlib.sha256(b"checkpoint").hexdigest()])
                self.assertEqual(len((work / "metrics.jsonl").read_text().splitlines()), 1)
                self.assertTrue((work / "input-package-manifest.json").is_file())
                self.assertFalse((work / "PACKAGE_MANIFEST.json").exists())

    def test_resume_picks_up_previous_kernel_output(self) -> None:
        _, first = self.run_kernel("c2")
        shutil.copytree(first, self.temp / "input" / "owner" / "panel-reader-c2-rfdetr" / "c2")
        code, work = self.run_kernel("c2", resume=True)
        provenance = json.loads((work / "provenance.json").read_text())
        self.assertTrue(provenance["resumedFrom"].endswith("panel-reader-c2-rfdetr/c2"))
        self.assertTrue((work / "train" / "last.ckpt").is_file())



if __name__ == "__main__":
    unittest.main()
