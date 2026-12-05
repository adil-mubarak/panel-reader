import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

import prepare_approved_export as prep
from validate_dataset import validate_dataset

LABEL = "0 0.100000 0.100000 0.900000 0.100000 0.900000 0.900000 0.100000 0.900000\n"
ABSENT = object()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def provenance(line: int, frame_type: str = "panel") -> dict:
    return {"line": line, "frameId": 100 + line, "frameType": frame_type, "shapeType": "rectangle",
            "source": "manual", "confidence": 1.0, "modelVersion": ""}


def write_export(path: Path, comic_id: str, pages: int, *, image_bytes=None, extra=None, manifest=True,
                 schema=2, class_policy=prep.CLASS_POLICY, fmt="yolo", page_update=None,
                 series_key=ABSENT, content_sha=None, skipped=None, label_text=None) -> Path:
    """Write a ZIP shaped like the Go training export manifest v2 (proposal A2, confirmed by Backend).

    page_update(number, entry) may mutate a page entry; label_text(number) overrides a label file.
    """
    entries, hashes = [], []
    with zipfile.ZipFile(path, "w") as archive:
        for number in range(1, pages + 1):
            image = f"images/page-{number:04d}.jpg"
            data = image_bytes(number) if image_bytes else f"{comic_id}-page-{number}".encode()
            text = label_text(number) if label_text else LABEL
            archive.writestr(image, data)
            archive.writestr(f"labels/page-{number:04d}.txt", text)
            lines = [line for line in text.splitlines() if line.strip()]
            entry = {"page": number, "image": image, "width": 100, "height": 150, "sha256": sha(data),
                     "reviewStatus": "approved", "revision": 3, "mediaType": "image/jpeg", "orientation": 1,
                     "excludedFrames": {}, "labels": [provenance(i) for i in range(1, len(lines) + 1)]}
            if page_update:
                page_update(number, entry)
            entries.append(entry)
            hashes.append(f"{number}:{sha(data)}\n")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
        if manifest:
            document = {"format": fmt, "comicId": comic_id, "normalization": "coordinates are normalized to [0,1]",
                        "pages": entries, "title": f"Title {comic_id}", "contentType": "manga",
                        "readingDirection": "rtl", "coordinateSpace": "normalized_page",
                        "classes": {"0": "panel"}, "skippedPages": skipped or [],
                        "contentSha256": content_sha or sha("".join(hashes).encode() + comic_id.encode())}
            if schema is not None:
                document["schemaVersion"] = schema
            if class_policy is not None:
                document["classPolicy"] = class_policy
            if series_key is not ABSENT:
                document["seriesKey"] = series_key
            archive.writestr("manifest.json", json.dumps(document))
    return path


class PrepareTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.output = self.root / "dataset"
        self.stderr = io.StringIO()
        self.enterContext(contextlib.redirect_stderr(self.stderr))

    def tearDown(self):
        self.temp_dir.cleanup()

    def exports(self, sizes: dict[str, int], **options) -> list[Path]:
        return [write_export(self.root / f"{comic}.zip", comic, pages, **options) for comic, pages in sizes.items()]

    def manifest(self) -> dict:
        return json.loads((self.output / prep.SPLIT_MANIFEST).read_text(encoding="utf-8"))

    def holdout(self, name="holdout.json", **document) -> Path:
        path = self.root / name
        path.write_text(json.dumps({"schemaVersion": 1, "name": "frozen", "version": "1", **document}), encoding="utf-8")
        return path


class GroupSplitTests(PrepareTestCase):
    def test_group_split_keeps_each_comic_in_one_split_and_validates(self):
        sizes = {"comic_a": 12, "comic_b": 7, "comic_c": 3, "comic_d": 9, "comic_e": 5}
        counts = prep.prepare(self.exports(sizes), self.output, seed=7)
        manifest = self.manifest()
        self.assertEqual(manifest["schemaVersion"], 3)
        self.assertEqual(manifest["splitLevel"], "group")
        self.assertEqual(manifest["seed"], 7)
        self.assertEqual(sum(counts.values()), sum(sizes.values()))
        assigned = [group for groups in manifest["groups"].values() for group in groups]
        self.assertEqual(sorted(assigned), sorted(sizes))
        for split, groups in manifest["groups"].items():
            self.assertTrue(groups, f"{split} has no groups")
            files = sorted(p.name for p in (self.output / split / "images").iterdir())
            self.assertEqual(len(files), sum(sizes[g] for g in groups))
            self.assertTrue(all(name.split("__")[0] in groups for name in files))
        for key, record in manifest["images"].items():
            self.assertIn(record["group"], manifest["groups"][key.split("/")[0]])
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_split_is_deterministic_for_a_seed_and_recorded(self):
        sources = self.exports({f"comic_{i}": i + 2 for i in range(8)})
        prep.prepare(sources, self.output, seed=3)
        first = self.manifest()
        prep.prepare(sources, self.output, seed=3)
        second = self.manifest()
        self.assertEqual(first["groups"], second["groups"])
        self.assertEqual(first["images"], second["images"])
        self.assertEqual(first["algorithm"], prep.SPLIT_ALGORITHM)
        assignments = set()
        for seed in range(6):
            prep.prepare(sources, self.output, seed=seed)
            assignments.add(json.dumps(self.manifest()["groups"], sort_keys=True))
        self.assertGreater(len(assignments), 1, "different seeds should be able to give different splits")

    def test_too_few_groups_fails_clearly(self):
        with self.assertRaisesRegex(ValueError, r"at least 3 distinct groups.*found 1: comic_a"):
            prep.prepare(self.exports({"comic_a": 30}), self.output)
        with self.assertRaisesRegex(ValueError, r"at least 3 distinct groups.*--test-fraction 0"):
            prep.prepare(self.exports({"comic_a": 5, "comic_b": 5}), self.output)
        self.assertFalse(self.output.exists(), "nothing is written when the split is impossible")

    def test_two_groups_without_test_split(self):
        counts = prep.prepare(self.exports({"comic_a": 5, "comic_b": 4}), self.output, test_fraction=0)
        self.assertEqual(set(counts), {"train", "valid"})
        self.assertFalse((self.output / "test").exists())
        data = yaml.safe_load((self.output / "data.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("test", data)
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_every_held_out_split_gets_a_group_even_with_one_huge_group(self):
        sources = self.exports({"big": 60, "small_1": 1, "small_2": 1})
        for seed in range(10):
            prep.prepare(sources, self.output, seed=seed)
            groups = self.manifest()["groups"]
            self.assertEqual(sorted(len(groups[s]) for s in ("train", "valid", "test")), [1, 1, 1])

    def test_fraction_arguments_are_validated(self):
        sources = self.exports({"a1": 2, "b1": 2, "c1": 2})
        for val, test in ((0, 0.1), (0.6, 0.5), (1.0, 0)):
            with self.subTest(val=val, test=test), self.assertRaisesRegex(ValueError, "fractions"):
                prep.prepare(sources, self.output, val_fraction=val, test_fraction=test)

    def test_group_map_keeps_a_series_together(self):
        sources = self.exports({"vol_1": 4, "vol_2": 4, "other_a": 4, "other_b": 4})
        group_map = self.root / "groups.json"
        group_map.write_text(json.dumps({"vol_1": "series_x", "vol_2": "series_x"}), encoding="utf-8")
        prep.prepare(sources, self.output, seed=1, group_map=group_map)
        manifest = self.manifest()
        self.assertEqual(manifest["groupKey"], "mixed")
        split_of = {g: s for s, groups in manifest["groups"].items() for g in groups}
        self.assertIn("series_x", split_of)
        vol_splits = {key.split("/")[0] for key, r in manifest["images"].items() if r["comicId"] in {"vol_1", "vol_2"}}
        self.assertEqual(vol_splits, {split_of["series_x"]})
        group_map.write_text(json.dumps({"missing_comic": "series_y"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not in the given exports: missing_comic"):
            prep.prepare(sources, self.output, group_map=group_map)

    def test_duplicate_exports_and_shared_content_are_rejected(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        with self.assertRaisesRegex(ValueError, "same export ZIP was given twice"):
            prep.prepare(sources + [sources[0]], self.output)
        copy = write_export(self.root / "again.zip", "comic_a", 2)
        with self.assertRaisesRegex(ValueError, "two exports have comicId comic_a"):
            prep.prepare(sources + [copy], self.output)
        reimport = write_export(self.root / "reimport.zip", "comic_z", 3,
                                image_bytes=lambda n: f"comic_a-page-{n}".encode())
        with self.assertRaisesRegex(ValueError, r"byte-identical page image\(s\) appear in different groups \(comic_a & comic_z\)"):
            prep.prepare(sources + [reimport], self.output)
        same_content = json.loads(zipfile.ZipFile(sources[1]).read("manifest.json"))["contentSha256"]
        twin = write_export(self.root / "twin.zip", "comic_y", 2, content_sha=same_content)
        with self.assertRaisesRegex(ValueError, r"same contentSha256 .* different groups \(comic_b & comic_y\)"):
            prep.prepare(sources + [twin], self.output)
        group_map = self.root / "merge.json"
        group_map.write_text(json.dumps({"comic_a": "comic_a", "comic_z": "comic_a"}), encoding="utf-8")
        prep.prepare(sources + [reimport], self.output, group_map=group_map)
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_same_page_names_from_different_comics_do_not_collide(self):
        prep.prepare(self.exports({"comic_a": 2, "comic_b": 2, "comic_c": 2}), self.output)
        names = [p.name for p in self.output.glob("*/images/*")]
        self.assertEqual(len(names), 6)
        self.assertIn("comic_a__page-0001.jpg", names)
        self.assertIn("comic_b__page-0001.jpg", names)

    def test_output_safety(self):
        sources = self.exports({"comic_a": 2, "comic_b": 2, "comic_c": 2})
        self.output.mkdir()
        keep = self.output / "unrelated.txt"
        keep.write_text("user data", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not a prepared dataset"):
            prep.prepare(sources, self.output)
        self.assertEqual(keep.read_text(encoding="utf-8"), "user data")
        keep.unlink()
        prep.prepare(sources, self.output)
        (self.output / "train" / "images" / "stale.jpg").write_bytes(b"stale")
        prep.prepare(sources, self.output)
        self.assertFalse((self.output / "train" / "images" / "stale.jpg").exists())

    def test_malformed_zips_fail_closed(self):
        good = self.exports({"comic_b": 2, "comic_c": 2})
        cases = {
            "unsafe ZIP entry": (write_export(self.root / "evil.zip", "comic_a", 2, extra={"../evil.txt": "x"}), "unsafe ZIP entry"),
            "no manifest": (write_export(self.root / "nomani.zip", "comic_a", 2, manifest=False), "no manifest.json"),
            "coco export": (write_export(self.root / "coco.zip", "comic_a", 2, fmt="coco"), "expected a YOLO export"),
            "bad comicId": (write_export(self.root / "badid.zip", "../x", 2), "comicId must be"),
            "missing label": (write_export(self.root / "nolabel.zip", "comic_a", 2, extra={"images/page-0009.jpg": b"x"}),
                              "images and manifest pages differ"),
        }
        for name, (source, message) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                prep.prepare(good + [source], self.output)
        with self.assertRaisesRegex(ValueError, "export ZIP not found"):
            prep.prepare(good + [self.root / "absent.zip"], self.output)

    def test_cli_accepts_repeated_sources_and_reports_errors(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        argv = [arg for source in sources for arg in ("--source", str(source))] + ["--output", str(self.output), "--seed", "5"]
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(prep.main(argv), 0)
        self.assertIn("train=", stdout.getvalue())
        self.assertEqual(self.manifest()["seed"], 5)
        shutil.rmtree(self.output)
        with self.assertRaises(SystemExit) as raised:
            prep.main(["--source", str(sources[0]), "--output", str(self.output)])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("at least 3 distinct groups", self.stderr.getvalue())


class ExportManifestV2Tests(PrepareTestCase):
    """S2: only manifest v2 / panel-only/v1 exports are consumed, defensively re-checked."""

    def good(self):
        return self.exports({"comic_b": 2, "comic_c": 2, "comic_d": 2})

    def assert_rejected(self, source: Path, message: str):
        with self.assertRaisesRegex(ValueError, message):
            prep.prepare(self.good() + [source], self.output)
        self.assertFalse(self.output.exists())

    def test_v1_and_unversioned_exports_are_rejected(self):
        for name, schema in (("absent", None), ("v1", 1), ("string", "2"), ("bool", True)):
            with self.subTest(name):
                self.assert_rejected(write_export(self.root / f"{name}.zip", "comic_a", 2, schema=schema),
                                     "schemaVersion .* is not supported")

    def test_class_policy_must_be_panel_only(self):
        for policy in (None, "all-frames/v0", "panel-only/v2"):
            with self.subTest(policy):
                self.assert_rejected(write_export(self.root / "policy.zip", "comic_a", 2, class_policy=policy),
                                     "classPolicy")

    def test_pages_must_be_approved_with_orientation_one(self):
        cases = {
            "manually_corrected": (lambda n, e: e.update(reviewStatus="manually_corrected"), "reviewStatus 'manually_corrected'"),
            "orientation 6": (lambda n, e: e.update(orientation=6), "orientation 6"),
            "orientation 0 (unreadable)": (lambda n, e: e.update(orientation=0), "orientation 0"),
            "orientation missing": (lambda n, e: e.pop("orientation"), "orientation None"),
        }
        for name, (update, message) in cases.items():
            with self.subTest(name):
                self.assert_rejected(write_export(self.root / "page.zip", "comic_a", 2, page_update=update), message)

    def test_label_provenance_must_match_the_label_file(self):
        cases = {
            "non-panel frame": (dict(page_update=lambda n, e: e["labels"][0].update(frameType="full_page")), "frameType 'full_page'"),
            "count mismatch": (dict(page_update=lambda n, e: e["labels"].append(provenance(2))), "1 label lines but the manifest lists 2"),
            "line mismatch": (dict(page_update=lambda n, e: e["labels"][0].update(line=0)), "provenance line 0 does not match label line 1"),
            "image hash mismatch": (dict(page_update=lambda n, e: e.update(sha256="0" * 64)), "do not match its manifest sha256"),
            "labels missing": (dict(page_update=lambda n, e: e.pop("labels")), "provenance list"),
        }
        for name, (options, message) in cases.items():
            with self.subTest(name):
                self.assert_rejected(write_export(self.root / "prov.zip", "comic_a", 2, **options), message)

    def test_negative_page_and_provenance_are_copied(self):
        sources = self.exports({"comic_b": 2, "comic_c": 2, "comic_d": 2})
        negative = write_export(self.root / "neg.zip", "comic_a", 2, label_text=lambda n: "\n" if n == 2 else LABEL,
                                skipped=[{"page": 3, "reason": "no_panel_frames", "excludedFrames": {"full_page": 1}}])
        prep.prepare(sources + [negative], self.output)
        manifest = self.manifest()
        record = next(r for r in manifest["images"].values() if r["comicId"] == "comic_a" and r["page"] == 1)
        self.assertEqual(record["labels"][0]["frameType"], "panel")
        self.assertEqual(record["labels"][0]["line"], 1)
        self.assertEqual((record["reviewStatus"], record["orientation"]), ("approved", 1))
        empty = next(r for r in manifest["images"].values() if r["comicId"] == "comic_a" and r["page"] == 2)
        self.assertEqual(empty["labels"], [])
        source = next(s for s in manifest["sourceExports"] if s["comicId"] == "comic_a")
        self.assertRegex(source["contentSha256"], "^[0-9a-f]{64}$")
        self.assertEqual(source["classPolicy"], prep.CLASS_POLICY)
        self.assertEqual(source["skippedPages"][0]["reason"], "no_panel_frames")
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_export_with_every_page_skipped_contributes_nothing(self):
        sources = self.exports({"comic_b": 2, "comic_c": 2, "comic_d": 2})
        empty = write_export(self.root / "empty.zip", "comic_a", 0,
                             skipped=[{"page": 1, "reason": "exif_orientation", "orientation": 6}])
        prep.prepare(sources + [empty], self.output)
        manifest = self.manifest()
        self.assertNotIn("comic_a", [g for groups in manifest["groups"].values() for g in groups])
        self.assertTrue(any("comic_a has no exported pages (skipped: exif_orientation)" in w for w in manifest["warnings"]))


class GroupKeyTests(PrepareTestCase):
    """S3: series key by default when exported; comicId grouping warns."""

    def test_comic_id_grouping_warns_and_records_group_key_warning(self):
        sources = self.exports({"comic_a": 2, "comic_b": 2, "comic_c": 2})
        argv = [arg for source in sources for arg in ("--source", str(source))] + ["--output", str(self.output)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(prep.main(argv), 0)
        manifest = self.manifest()
        self.assertEqual(manifest["groupKey"], "comicId")
        self.assertEqual(manifest["groupKeyWarning"], prep.GROUP_KEY_WARNING)
        self.assertIn(f"WARNING: {prep.GROUP_KEY_WARNING}", self.stderr.getvalue())

    def test_series_key_groups_by_default_without_warning(self):
        sources = [write_export(self.root / f"{c}.zip", c, 2, series_key=s) for c, s in
                   (("vol_1", "title_x"), ("vol_2", "title_x"), ("c3", "title_y"), ("c4", "title_z"))]
        prep.prepare(sources, self.output)
        manifest = self.manifest()
        self.assertEqual(manifest["groupKey"], "seriesKey")
        self.assertIsNone(manifest["groupKeyWarning"])
        self.assertEqual(sorted(g for groups in manifest["groups"].values() for g in groups), ["title_x", "title_y", "title_z"])
        self.assertNotIn("WARNING", self.stderr.getvalue())

    def test_group_map_overrides_series_key_and_null_series_key_falls_back(self):
        sources = [write_export(self.root / "a.zip", "comic_a", 2, series_key="title_x"),
                   write_export(self.root / "b.zip", "comic_b", 2, series_key=None),
                   write_export(self.root / "c.zip", "comic_c", 2, series_key="title_z")]
        group_map = self.root / "map.json"
        group_map.write_text(json.dumps({"comic_a": "mapped_a"}), encoding="utf-8")
        prep.prepare(sources, self.output, group_map=group_map)
        by_comic = {s["comicId"]: (s["group"], s["groupSource"]) for s in self.manifest()["sourceExports"]}
        self.assertEqual(by_comic, {"comic_a": ("mapped_a", "group-map"), "comic_b": ("comic_b", "comicId"),
                                    "comic_c": ("title_z", "seriesKey")})
        self.assertEqual(self.manifest()["groupKeyWarning"], prep.GROUP_KEY_WARNING)


class FrozenHoldoutTests(PrepareTestCase):
    """S1: pinned test groups and a page-hash blocklist."""

    def test_frozen_test_split_survives_adding_a_comic(self):
        sizes = {"comic_a": 4, "comic_b": 5, "comic_c": 3, "comic_d": 6, "comic_e": 2}
        holdout = self.holdout(testGroups=["comic_c"])
        prep.prepare(self.exports(sizes), self.output, test_fraction=0, holdout=holdout)
        before = self.manifest()
        self.assertEqual(before["groups"]["test"], ["comic_c"])
        self.assertEqual(before["holdout"]["sha256"], sha(holdout.read_bytes()))
        self.assertEqual((before["holdout"]["name"], before["holdout"]["version"]), ("frozen", "1"))
        test_files = sorted(p.name for p in (self.output / "test" / "images").iterdir())
        prep.prepare(self.exports({**sizes, "comic_f": 7}), self.output, test_fraction=0, holdout=holdout)
        after = self.manifest()
        self.assertEqual(after["groups"]["test"], ["comic_c"])
        self.assertEqual(sorted(p.name for p in (self.output / "test" / "images").iterdir()), test_files)
        self.assertIn("comic_f", after["groups"]["train"] + after["groups"]["valid"])
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_pinned_test_groups_are_not_reshuffled_across_seeds(self):
        sources = self.exports({f"comic_{i}": 3 for i in range(6)})
        holdout = self.holdout(testGroups=["comic_2", "comic_4"])
        for seed in range(5):
            prep.prepare(sources, self.output, seed=seed, test_fraction=0, holdout=holdout)
            self.assertEqual(self.manifest()["groups"]["test"], ["comic_2", "comic_4"])

    def test_holdout_page_hash_in_train_or_valid_is_rejected(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        leaked = sha(b"comic_b-page-2")
        holdout = self.holdout(pageSha256=[leaked])
        with self.assertRaisesRegex(ValueError, r"1 page\(s\) listed in holdout frozen v1 would enter train/valid: .*comic_b:page-0002.jpg"):
            prep.prepare(sources, self.output, test_fraction=0, holdout=holdout)
        self.assertFalse(self.output.exists())

    def test_external_holdout_with_hashes_only_and_no_test_split(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3})
        holdout = self.holdout(pageSha256=[sha(b"an external evaluation page")])
        counts = prep.prepare(sources, self.output, test_fraction=0, holdout=holdout)
        self.assertEqual(set(counts), {"train", "valid"})
        self.assertEqual(self.manifest()["holdout"]["testGroups"], [])
        self.assertEqual(validate_dataset(self.output / "data.yaml")[1], [])

    def test_holdout_pages_inside_pinned_test_groups_are_allowed(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        holdout = self.holdout(testGroups=["comic_b"], pageSha256=[sha(b"comic_b-page-1")])
        prep.prepare(sources, self.output, test_fraction=0, holdout=holdout)
        self.assertEqual(self.manifest()["groups"]["test"], ["comic_b"])

    def test_holdout_misuse_fails_clearly(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        with self.assertRaisesRegex(ValueError, "pass --test-fraction 0"):
            prep.prepare(sources, self.output, holdout=self.holdout(testGroups=["comic_a"]))
        with self.assertRaisesRegex(ValueError, "not among the given exports: comic_x"):
            prep.prepare(sources, self.output, test_fraction=0, holdout=self.holdout(testGroups=["comic_x"]))
        with self.assertRaisesRegex(ValueError, r"at least 2 distinct groups .*not counting 2 pinned"):
            prep.prepare(sources, self.output, test_fraction=0, holdout=self.holdout(testGroups=["comic_a", "comic_b"]))
        bad_files = {
            "wrong schema": {"schemaVersion": 2, "name": "x", "version": "1", "testGroups": ["comic_a"]},
            "unversioned": {"schemaVersion": 1, "name": "x", "testGroups": ["comic_a"]},
            "bad hash": {"schemaVersion": 1, "name": "x", "version": "1", "pageSha256": ["ABC"]},
            "empty": {"schemaVersion": 1, "name": "x", "version": "1"},
            "duplicate": {"schemaVersion": 1, "name": "x", "version": "1", "testGroups": ["comic_a", "comic_a"]},
        }
        for name, document in bad_files.items():
            path = self.root / "bad.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.subTest(name), self.assertRaises(ValueError):
                prep.prepare(sources, self.output, test_fraction=0, holdout=path)
        (self.root / "garbage.json").write_text("{nope", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            prep.prepare(sources, self.output, test_fraction=0, holdout=self.root / "garbage.json")

    def test_cli_holdout_flag(self):
        sources = self.exports({"comic_a": 3, "comic_b": 3, "comic_c": 3})
        holdout = self.holdout(testGroups=["comic_a"])
        argv = [arg for source in sources for arg in ("--source", str(source))]
        argv += ["--output", str(self.output), "--test-fraction", "0", "--holdout", str(holdout)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(prep.main(argv), 0)
        self.assertEqual(self.manifest()["groups"]["test"], ["comic_a"])


class ValidatorLeakageTests(PrepareTestCase):
    def setUp(self):
        super().setUp()
        sources = self.exports({c: 3 for c in ("comic_a", "comic_b", "comic_c", "comic_d")})
        prep.prepare(sources, self.output, seed=2)
        self.data = self.output / "data.yaml"
        self.manifest_path = self.output / prep.SPLIT_MANIFEST

    def edit_manifest(self, change):
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        change(manifest)
        self.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_clean_group_split_has_no_errors(self):
        self.assertEqual(validate_dataset(self.data)[1], [])

    def test_byte_identical_image_across_splits_is_leakage(self):
        train_image = next((self.output / "train" / "images").iterdir())
        valid_image = next((self.output / "valid" / "images").iterdir())
        valid_image.write_bytes(train_image.read_bytes())
        errors = validate_dataset(self.data)[1]
        self.assertTrue(any(e.startswith("leakage: byte-identical image") and "train" in e and "val" in e for e in errors), errors)

    def test_byte_identity_check_also_runs_without_a_split_manifest(self):
        self.manifest_path.unlink()
        self.test_byte_identical_image_across_splits_is_leakage()

    def test_group_in_two_splits_is_leakage(self):
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        valid_group = manifest["groups"]["valid"][0]
        key = next(k for k in manifest["images"] if k.startswith("train/"))
        self.edit_manifest(lambda m: m["images"][key].update(group=valid_group))
        self.assertIn(f"leakage: group {valid_group} has images in splits train, val", validate_dataset(self.data)[1])

    def test_unrecorded_image_is_reported(self):
        (self.output / "train" / "images" / "added.jpg").write_bytes(b"new page")
        (self.output / "train" / "labels" / "added.txt").write_text(LABEL, encoding="utf-8")
        errors = validate_dataset(self.data)[1]
        self.assertTrue(any("not recorded with a group" in e and "train/images/added.jpg" in e for e in errors), errors)

    def test_legacy_page_level_manifest_is_rejected(self):
        self.manifest_path.write_text(json.dumps({"sourceExport": "x.zip", "seed": 42, "counts": {}}), encoding="utf-8")
        self.assertTrue(any("page-level (legacy) split" in e for e in validate_dataset(self.data)[1]))

    def test_unreadable_manifest_is_reported(self):
        self.manifest_path.write_text("{not json", encoding="utf-8")
        self.assertTrue(any(e.startswith("leakage: cannot read") for e in validate_dataset(self.data)[1]))

    def test_dataset_from_pre_v2_export_is_rejected(self):
        self.edit_manifest(lambda m: [s.pop("classPolicy") for s in m["sourceExports"]])
        self.assertTrue(any("without classPolicy panel-only/v1" in e for e in validate_dataset(self.data)[1]))

    def test_non_panel_label_provenance_is_rejected(self):
        key = next(iter(json.loads(self.manifest_path.read_text(encoding="utf-8"))["images"]))
        self.edit_manifest(lambda m: m["images"][key]["labels"][0].update(frameType="speech"))
        self.assertTrue(any(e.startswith(f"labels: {key}") for e in validate_dataset(self.data)[1]))

    def test_holdout_page_in_train_is_detected(self):
        train_image = next((self.output / "train" / "images").iterdir())
        self.edit_manifest(lambda m: m.update(holdout={"name": "frozen", "version": "1", "testGroups": m["groups"]["test"],
                                                       "pageSha256": [sha(train_image.read_bytes())]}))
        errors = validate_dataset(self.data)[1]
        self.assertTrue(any("is a holdout page (frozen v1)" in e and train_image.name in e for e in errors), errors)

    def test_test_groups_must_equal_pinned_holdout_groups(self):
        self.edit_manifest(lambda m: m.update(holdout={"name": "frozen", "version": "1", "testGroups": ["someone_else"],
                                                       "pageSha256": []}))
        self.assertTrue(any("differ from the frozen holdout testGroups" in e for e in validate_dataset(self.data)[1]))


if __name__ == "__main__":
    unittest.main()
