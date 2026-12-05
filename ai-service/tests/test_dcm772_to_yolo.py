from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

SCRIPT_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

import dcm772_to_yolo as dcm  # noqa: E402
import prepare_approved_export  # noqa: E402
from validate_dataset import validate_dataset  # noqa: E402

W, H = 100, 200


def write_image(path: Path, seed: int, size: tuple[int, int] = (W, H), exif_orientation: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, (seed * 37 % 256, seed * 91 % 256, seed * 53 % 256))
    image.putpixel((seed % size[0], (seed // size[0]) % size[1]), (255, 255, 255))
    kwargs = {}
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs["exif"] = exif
    image.save(path, "PNG" if path.suffix == ".png" else "JPEG", **kwargs)


class Library:
    """A tiny DCM772-shaped tree: annotations/<book>/<page>.txt and images/<book>/<page>.jpg."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.annotations = root / "groundtruth"
        self.images = root / "images"
        self.seed = 0

    def page(self, book: str, stem: str, rows: list[tuple[int, int, int, int, int]], ext: str = ".jpg") -> Path:
        self.seed += 1
        annotation = self.annotations / book / f"{stem}.txt"
        annotation.parent.mkdir(parents=True, exist_ok=True)
        annotation.write_text("".join(" ".join(map(str, row)) + "\n" for row in rows), encoding="utf-8")
        image = self.images / book / f"{stem}{ext}"
        write_image(image, self.seed)
        return image

    def book(self, name: str, pages: int, panels: int) -> None:
        for index in range(pages):
            rows = [(8, 5, 5 + 20 * k, 95, 20 + 20 * k) for k in range(panels)] + [(1, 10, 10, 20, 20)]
            self.page(name, f"p{index:02d}", rows)


def standard_library(root: Path, extra_books: int = 0) -> Library:
    """12 eligible books with distinct densities, one tiny book, and a two-folder series."""
    library = Library(root)
    for index in range(12 + extra_books):
        library.book(f"Book {index:02d}", pages=3, panels=1 + index % 8)
    library.book("Tiny", pages=1, panels=2)
    library.book("Wash_Tubbs_19430802_19431002", pages=2, panels=4)
    library.book("Wash_Tubbs_19440127_19440401", pages=2, panels=4)
    return library


@contextlib.contextmanager
def small_v2_limits(min_pages: int = 6):
    """Scale the v2 page floor (100 for DCM772) down to the tiny fixtures."""
    saved = dcm.V2_MIN_TEST_PAGES
    dcm.V2_MIN_TEST_PAGES = min_pages
    try:
        yield
    finally:
        dcm.V2_MIN_TEST_PAGES = saved


def write_prereg(directory: Path) -> Path:
    path = directory / "PREREGISTRATION.md"
    path.write_text(f"procedure v2\nconverter-sha256: {dcm._sha256_file(Path(dcm.__file__))}\n")
    return path


def run(library: Library, output: Path, **kwargs) -> dict:
    options = {"test_groups": 3, "val_groups": 3, "min_eval_pages": 3, "audit_fraction": 0.2}
    options.update(kwargs)
    return dcm.convert(library.annotations, library.images, output, **options)


class ParseAndMatchTests(unittest.TestCase):
    def test_parse_annotation_is_strict(self) -> None:
        self.assertEqual(dcm.parse_annotation("8 1 2 3 4\n\n7 0 0 5 5\n"), [(8, 1, 2, 3, 4), (7, 0, 0, 5, 5)])
        for bad in ("8 1 2 3\n", "8 1 2 3 4 5\n", "8 1.5 2 3 4\n", "panel 1 2 3 4\n"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "expected 'class_id x1 y1 x2 y2'"):
                dcm.parse_annotation(bad, "b/p.txt")

    def test_jpg_wins_over_its_4x_png_and_dotted_names_match(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            book = Path(directory)
            write_image(book / "Webster_F-01.jpg", 1, (100, 200))
            write_image(book / "Webster_F-01.png", 2, (400, 800))
            path, width, height = dcm.find_image(book, "Webster_F-01", [(8, 0, 0, 98, 199)])
            self.assertEqual((path.name, width, height), ("Webster_F-01.jpg", 100, 200))
            # Boxes that only fit the large image select it.
            path, _, _ = dcm.find_image(book, "Webster_F-01", [(8, 0, 0, 300, 700)])
            self.assertEqual(path.name, "Webster_F-01.png")
            with self.assertRaisesRegex(ValueError, "outside every candidate image"):
                dcm.find_image(book, "Webster_F-01", [(8, 0, 0, 500, 10)])
            write_image(book / "Atomic_Attack_no.5_pg01.jpg", 3)
            path, _, _ = dcm.find_image(book, "Atomic_Attack_no5_pg01", [])
            self.assertEqual(path.name, "Atomic_Attack_no.5_pg01.jpg")
            with self.assertRaisesRegex(ValueError, "no page image"):
                dcm.find_image(book, "missing", [])

    def test_panel_boxes_keep_class_8_only_and_reject_bad_geometry(self) -> None:
        rows = [(8, 10, 20, 60, 120), (1, 0, 0, 5, 5), (7, 1, 1, 2, 2), (0, 1, 1, 2, 2), (3, 1, 1, 2, 2)]
        boxes = dcm.panel_boxes(rows, W, H, "b/p")
        self.assertEqual([box["normalized"] for box in boxes], [[0.1, 0.1, 0.6, 0.6]])
        self.assertEqual(dcm.detect_line(boxes[0]["normalized"]), "0 0.350000 0.350000 0.500000 0.500000")
        self.assertEqual(dcm.seg_line(boxes[0]["normalized"]),
                         "0 0.100000 0.100000 0.600000 0.100000 0.600000 0.600000 0.100000 0.600000")
        for bad in ((8, 60, 20, 10, 120), (8, 10, 20, 10, 120), (8, 10, 20, 101, 120), (8, -1, 20, 50, 120)):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "inverted, empty or outside"):
                dcm.panel_boxes([bad], W, H, "b/p")

    def test_rotated_pages_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = Library(Path(directory))
            library.page("Book", "p01", [(8, 0, 0, 10, 10)])
            write_image(library.images / "Book" / "p01.jpg", 9, exif_orientation=6)
            with self.assertRaisesRegex(ValueError, "EXIF orientation 6"):
                dcm.scan(library.annotations, library.images)

    def test_cross_group_duplicate_pages_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = Library(Path(directory))
            library.page("A", "p01", [(8, 0, 0, 10, 10)])
            library.page("B", "p01", [(8, 0, 0, 10, 10)])
            shutil.copyfile(library.images / "A" / "p01.jpg", library.images / "B" / "p01.jpg")
            with self.assertRaisesRegex(ValueError, "byte-identical pages in different groups"):
                dcm.scan(library.annotations, library.images)


class ConvertTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = standard_library(self.directory / "dcm")
        self.output = self.directory / "splits" / "v1"

    def test_outputs_both_formats_with_identical_panels(self) -> None:
        manifest = run(self.library, self.output)
        record_key, record = next((k, v) for k, v in manifest["images"].items() if v["book"] == "Book 02")
        stem = Path(record_key).stem
        split = record["split"]
        detect = (self.output / "detect" / split / "labels" / f"{stem}.txt").read_text().splitlines()
        seg = (self.output / "seg" / split / "labels" / f"{stem}.txt").read_text().splitlines()
        # Book 02 has 3 panels (class 8) and one character box (class 1, dropped).
        self.assertEqual(len(detect), 3)
        self.assertEqual(detect[0], "0 0.500000 0.062500 0.900000 0.075000")
        self.assertEqual(seg[0], "0 0.050000 0.025000 0.950000 0.025000 0.950000 0.100000 0.050000 0.100000")
        self.assertEqual([label["pixels"] for label in record["labels"]][0], [5, 5, 95, 20])
        for fmt in ("detect", "seg"):
            self.assertTrue((self.output / fmt / split / "images" / Path(record_key).name).is_file())
            self.assertIn("names:\n  0: panel", (self.output / fmt / "data.yaml").read_text())

    def test_groups_never_straddle_splits_and_series_are_merged(self) -> None:
        manifest = run(self.library, self.output)
        splits_of: dict[str, set[str]] = {}
        for record in manifest["images"].values():
            splits_of.setdefault(record["group"], set()).add(record["split"])
        self.assertTrue(all(len(splits) == 1 for splits in splits_of.values()))
        self.assertIn("Wash_Tubbs", splits_of)
        self.assertEqual({r["group"] for r in manifest["images"].values() if r["book"].startswith("Wash_Tubbs")}, {"Wash_Tubbs"})
        self.assertEqual(manifest["groupTable"]["Wash_Tubbs"]["pages"], 4)

    def test_selection_is_seeded_stratified_and_keeps_small_groups_in_train(self) -> None:
        first = run(self.library, self.output)
        second = run(self.library, self.directory / "again")
        other = run(self.library, self.directory / "other", seed=7)
        self.assertEqual(first["groups"], second["groups"])
        self.assertNotEqual(first["groups"]["test"], other["groups"]["test"])
        strata = first["selection"]["strata"]
        for split in ("test", "valid"):
            self.assertEqual([len(set(stratum) & set(first["groups"][split])) for stratum in strata], [1, 1, 1])
        for small in ("Tiny",):
            self.assertIn(small, first["groups"]["train"])
            self.assertNotIn(small, first["selection"]["eligible"])

    def test_holdout_is_compatible_with_prepare_approved_export(self) -> None:
        manifest = run(self.library, self.output)
        holdout = prepare_approved_export.load_holdout(self.output / "holdout.json")
        self.assertEqual(holdout["testGroups"], manifest["groups"]["test"])
        self.assertEqual(holdout["sha256"], (self.output / "holdout.json.sha256").read_text().split()[0])
        self.assertEqual(holdout["sha256"], manifest["holdout"]["sha256"])
        test_hashes = {r["sha256"] for r in manifest["images"].values() if r["split"] == "test"}
        self.assertTrue(test_hashes <= set(holdout["pageSha256"]))
        hash_only = prepare_approved_export.load_holdout(self.output / "holdout-hashonly.json")
        self.assertEqual((hash_only["testGroups"], hash_only["pageSha256"]), ([], holdout["pageSha256"]))
        document = json.loads((self.output / "holdout.json").read_text())
        self.assertEqual(document["testGroundTruthPages"], len(test_hashes))

    def test_holdout_includes_unannotated_images_of_test_books(self) -> None:
        manifest = run(self.library, self.output)
        book = next(r["book"] for r in manifest["images"].values() if r["split"] == "test")
        extra = self.library.images / book / "unlabelled.jpg"
        write_image(extra, 999)
        shutil.rmtree(self.output)
        run(self.library, self.output)
        digest = dcm._sha256_file(extra)
        self.assertIn(digest, json.loads((self.output / "holdout.json").read_text())["pageSha256"])

    def test_frozen_test_set_survives_a_new_book_and_cannot_be_redrawn(self) -> None:
        first = run(self.library, self.output)
        frozen = self.directory / "frozen-holdout.json"
        shutil.copyfile(self.output / "holdout.json", frozen)
        test_files = sorted(p.name for p in (self.output / "seg" / "test" / "images").iterdir())
        with self.assertRaisesRegex(ValueError, "already has a frozen holdout.json"):
            run(self.library, self.output)
        self.library.book("Book New", pages=3, panels=2)
        second = run(self.library, self.output, holdout=frozen, seed=99)
        self.assertEqual(second["groups"]["test"], first["groups"]["test"])
        self.assertEqual(sorted(p.name for p in (self.output / "seg" / "test" / "images").iterdir()), test_files)
        self.assertEqual(second["holdout"]["sha256"], first["holdout"]["sha256"])
        # A different holdout file cannot replace the recorded one.
        changed = json.loads(frozen.read_text())
        changed["version"] = "2"
        other = self.directory / "other-holdout.json"
        other.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "refusing to replace a frozen test set"):
            run(self.library, self.output, holdout=other)

    def test_changed_test_pages_and_leaks_are_refused(self) -> None:
        first = run(self.library, self.output)
        frozen = self.directory / "frozen-holdout.json"
        shutil.copyfile(self.output / "holdout.json", frozen)
        test_record = next(r for r in first["images"].values() if r["split"] == "test")
        source = self.library.images / test_record["sourceImage"]
        write_image(source, 4242)
        with self.assertRaisesRegex(ValueError, "the test set changed"):
            run(self.library, self.directory / "changed", holdout=frozen)
        # A holdout that also lists a training page (here: the changed test page is accepted by
        # listing its new hash, plus one train page) is a leak.
        document = json.loads(frozen.read_text())
        train_record = next(r for r in first["images"].values() if r["split"] == "train")
        document["pageSha256"] = sorted(set(document["pageSha256"]) | {train_record["sha256"], dcm._sha256_file(source)})
        leaky = self.directory / "leaky-holdout.json"
        leaky.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, "would enter train/valid"):
            run(self.library, self.directory / "leaky", holdout=leaky)

    def test_seg_output_passes_the_training_validator_and_leaks_are_caught(self) -> None:
        run(self.library, self.output)
        summaries, errors = validate_dataset(self.output / "seg" / "data.yaml")
        self.assertEqual(errors, [])
        self.assertGreater(summaries["test"].images, 0)
        # The detection format is not accepted by the segmentation trainer's validator.
        _, detect_errors = validate_dataset(self.output / "detect" / "data.yaml")
        self.assertTrue(any("5 tokens" in error for error in detect_errors))
        test_image = next((self.output / "seg" / "test" / "images").iterdir())
        shutil.copyfile(test_image, self.output / "seg" / "train" / "images" / "leak.jpg")
        _, errors = validate_dataset(self.output / "seg" / "data.yaml")
        self.assertTrue(any("holdout page" in error for error in errors), errors)
        self.assertTrue(any("byte-identical" in error for error in errors), errors)

    def test_refuses_to_replace_unrelated_directories(self) -> None:
        self.output.mkdir(parents=True)
        (self.output / "keep.txt").write_text("user data")
        with self.assertRaisesRegex(ValueError, "refusing to replace"):
            run(self.library, self.output)
        self.assertTrue((self.output / "keep.txt").is_file())


class PageReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = standard_library(self.directory / "dcm")
        self.library.page("Book 00", "cover", [(1, 1, 1, 9, 9)])
        self.library.page("Book 00", "ad", [])
        self.library.page("Book 01", "unboxed", [(1, 1, 1, 9, 9)])
        self.review = self.directory / "review.json"

    def write_review(self, entries: list[dict]) -> Path:
        self.review.write_text(json.dumps({"schemaVersion": 1, "pages": entries}))
        return self.review

    def test_panel_less_pages_must_be_reviewed(self) -> None:
        with self.assertRaisesRegex(ValueError, "not in the page review"):
            run(self.library, self.directory / "out", page_review=self.write_review([
                {"book": "Book 00", "page": "cover", "category": "negative"}]))

    def test_review_rejects_unknown_pages_categories_and_panelled_negatives(self) -> None:
        for entries, message in (
            ([{"book": "Book 00", "page": "nope", "category": "negative"}], "unknown page"),
            ([{"book": "Book 00", "page": "cover", "category": "maybe"}], "needs a category"),
            ([{"book": "Book 00", "page": "p00", "category": "negative"}], "has panel boxes"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                run(self.library, self.directory / "out", page_review=self.write_review(entries))

    def test_negatives_are_kept_and_other_categories_excluded(self) -> None:
        manifest = run(self.library, self.directory / "out", page_review=self.write_review([
            {"book": "Book 00", "page": "cover", "category": "negative", "note": "cover"},
            {"book": "Book 00", "page": "ad", "category": "negative"},
            {"book": "Book 01", "page": "unboxed", "category": "missing_panels", "note": "panels not boxed"},
        ]))
        kept = {(r["book"], r["page"]): r for r in manifest["images"].values()}
        self.assertIn(("Book 00", "cover"), kept)
        self.assertEqual(kept[("Book 00", "cover")]["labels"], [])
        self.assertIn("no_panel_boxes", kept[("Book 00", "cover")]["flags"])
        self.assertIn("empty_annotation", kept[("Book 00", "ad")]["flags"])
        self.assertNotIn(("Book 01", "unboxed"), kept)
        self.assertEqual([(e["page"], e["category"]) for e in manifest["excludedPages"]], [("unboxed", "missing_panels")])
        self.assertIsNotNone(manifest["pageReviewSha256"])
        record = kept[("Book 00", "cover")]
        label = Path(self.directory / "out" / "seg" / record["split"] / "labels" / Path(record["sourceImage"]).name)
        self.assertEqual((label.parent / f"Book_00__cover.txt").read_text(), "")


class AuditTests(unittest.TestCase):
    def test_audit_takes_about_a_fifth_of_test_pages_from_every_test_group(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = standard_library(Path(directory) / "dcm")
            output = Path(directory) / "out"
            manifest = run(library, output)
            audit = json.loads((output / "audit" / "audit-selection.json").read_text())
            test_pages = sum(1 for r in manifest["images"].values() if r["split"] == "test")
            self.assertEqual(audit["testPages"], test_pages)
            self.assertEqual({row["group"] for row in audit["pages"]}, set(manifest["groups"]["test"]))
            self.assertGreaterEqual(len(audit["pages"]), round(0.2 * test_pages))
            for row in audit["pages"]:
                with Image.open(output / "audit" / row["overlay"]) as overlay:
                    self.assertEqual(overlay.format, "PNG")
            again = dcm.audit_selection(
                [p for p in dcm.scan(library.annotations, library.images) if p.group in manifest["groups"]["test"]], 0.2, dcm.DEFAULT_SEED)
            self.assertEqual([p.key for p in again], [f"{r['book']}/{r['page']}" for r in audit["pages"]])

    def test_audit_allocation_by_largest_remainder(self) -> None:
        pages = [dcm.Page(book, f"p{i:02d}", book, Path("x.jpg"), f"{book}{i}", 1, 1, [], 0)
                 for book, count in (("A", 10), ("B", 9), ("C", 6)) for i in range(count)]
        # 25 pages x 0.2 = 5: floors give A2 B1 C1 and the largest remainder (B, 0.8) gets the fifth.
        chosen = dcm.audit_selection(pages, 0.2, 1)
        by_group = {g: sum(1 for p in chosen if p.group == g) for g in "ABC"}
        self.assertEqual(by_group, {"A": 2, "B": 2, "C": 1})
        self.assertEqual(chosen, dcm.audit_selection(list(reversed(pages)), 0.2, 1))


def table_of(pages: dict[str, int], density: dict[str, float] | None = None) -> dict[str, dict]:
    return {g: {"pages": n, "density": (density or {}).get(g, 1.0), "panels": n, "books": [g], "excluded": 0}
            for g, n in pages.items()}


class V2DrawTests(unittest.TestCase):
    def setUp(self) -> None:
        # 12 eligible groups in 3 tertiles; 200 kept pages in all -> bounds [40, 60] at min_pages 30.
        sizes = {"a1": 10, "a2": 12, "a3": 14, "a4": 30, "b1": 10, "b2": 12, "b3": 14, "b4": 30,
                 "c1": 10, "c2": 12, "c3": 14, "c4": 32}
        self.table = table_of(sizes)
        self.strata = [["a1", "a2", "a3", "a4"], ["b1", "b2", "b3", "b4"], ["c1", "c2", "c3", "c4"]]

    def test_draw_meets_every_rule_and_is_seeded(self) -> None:
        for seed in range(20):
            test, record = dcm.draw_test_v2(self.table, self.strata, seed, min_pages=30)
            pages = sum(self.table[g]["pages"] for g in test)
            self.assertTrue(40 <= pages <= 60, (seed, test, pages))
            self.assertGreaterEqual(len(test), 5)
            per = [len(set(test) & set(s)) for s in self.strata]
            self.assertTrue(all(1 <= n <= 2 for n in per), per)
            self.assertEqual(record["testPages"], pages)
            self.assertEqual(dcm.draw_test_v2(self.table, self.strata, seed, min_pages=30), (test, record))
        self.assertNotEqual(dcm.draw_test_v2(self.table, self.strata, 1, min_pages=30)[0],
                            dcm.draw_test_v2(self.table, self.strata, 2, min_pages=30)[0])

    def test_share_floor_binds_when_the_page_floor_is_lower(self) -> None:
        for seed in range(10):
            test, record = dcm.draw_test_v2(self.table, self.strata, seed, min_pages=1)
            self.assertEqual(record["pageBounds"], [40, 60])  # ceil(0.20*200), floor(0.30*200)
            self.assertGreaterEqual(sum(self.table[g]["pages"] for g in test), 40)

    def test_walk_is_round_robin_with_documented_skips(self) -> None:
        _, record = dcm.draw_test_v2(self.table, self.strata, 3, min_pages=30)
        order = record["candidateOrder"]
        tertile = {g: i for i, s in enumerate(self.strata) for g in s}
        self.assertEqual([tertile[g] for g in order], [0, 1, 2] * 4)
        accepted = 0
        for group, decision in record["steps"]:
            self.assertIn(decision, {"accept", "skip: tertile cap", "skip: page cap"})
            accepted += decision == "accept"
        self.assertEqual(accepted, len(dcm.draw_test_v2(self.table, self.strata, 3, min_pages=30)[0]))
        rng = __import__("random").Random(f"3:test:attempt{record['attempt']}")
        self.assertEqual([rng.sample(sorted(s), len(s)) for s in self.strata][0], [g for g in order if tertile[g] == 0])

    def test_page_cap_skips_large_groups_and_infeasible_draws_fail(self) -> None:
        test, record = dcm.draw_test_v2(self.table, self.strata, 0, min_pages=30)
        self.assertTrue(all(self.table[g]["pages"] + 0 <= 60 for g in test))
        with self.assertRaisesRegex(ValueError, "no feasible v2 test draw"):
            dcm.draw_test_v2(self.table, self.strata, 0, min_pages=61)
        with self.assertRaisesRegex(ValueError, "no feasible v2 test draw"):
            dcm.draw_test_v2(self.table, self.strata, 0, min_pages=30, min_groups=7)


class V2ConvertTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(small_v2_limits())
        # 18 books x 4 pages + 5 small-group pages = 77 kept pages -> v2 bounds 16-23 test pages.
        self.library = standard_library(self.directory / "dcm", extra_books=6)
        for index in range(18):  # one D3 page (character outside every panel) per book
            self.library.page(f"Book {index:02d}", "vignette", [(8, 5, 100, 95, 190), (1, 5, 5, 30, 30)])
        self.output = self.directory / "v2"

    def convert(self, **kwargs) -> dict:
        options = {"procedure": "v2", "seed": 20261207, "val_groups": 3, "min_eval_pages": 3, "version": "2"}
        options.update(kwargs)
        return dcm.convert(self.library.annotations, self.library.images, self.output, **options)

    def test_fresh_v2_draw_requires_a_preregistration_naming_this_converter(self) -> None:
        with self.assertRaisesRegex(ValueError, "requires --preregistration"):
            self.convert()
        stale = self.directory / "stale.md"
        stale.write_text("converter-sha256: " + "0" * 64)
        with self.assertRaisesRegex(ValueError, "does not name this converter"):
            self.convert(preregistration=stale)
        self.assertFalse(self.output.exists())

    def test_v2_records_strata_bounds_and_prereg_and_audits_clear_pages_only(self) -> None:
        prereg = write_prereg(self.directory)
        manifest = self.convert(preregistration=prereg)
        draw = manifest["selection"]["testDraw"]
        lower, upper = draw["pageBounds"]
        test_pages = manifest["counts"]["test"]["pages"]
        self.assertTrue(lower <= test_pages <= upper and len(manifest["groups"]["test"]) >= 5)
        self.assertEqual(manifest["preregistration"]["sha256"], dcm._sha256_file(prereg))
        records = manifest["images"].values()
        self.assertEqual({r["stratum"] for r in records if r["page"] == "vignette"}, {"ambiguous"})
        self.assertEqual({r["stratum"] for r in records if r["page"] != "vignette"}, {"clear"})
        holdout = json.loads((self.output / "holdout.json").read_text())
        strata = holdout["testPageStrata"]
        test_records = [r for r in records if r["split"] == "test"]
        self.assertEqual(sorted(strata["ambiguous"]), sorted(r["sha256"] for r in test_records if r["stratum"] == "ambiguous"))
        self.assertEqual(sorted(strata["clear"]), sorted(r["sha256"] for r in test_records if r["stratum"] == "clear"))
        self.assertEqual(manifest["counts"]["test"]["clear"] + manifest["counts"]["test"]["ambiguous"], test_pages)
        audit = json.loads((self.output / "audit" / "audit-selection.json").read_text())
        self.assertEqual(audit["population"], "clear kept test pages")
        self.assertEqual(audit["testPages"], manifest["counts"]["test"]["clear"])
        self.assertEqual({row["stratum"] for row in audit["pages"]}, {"clear"})
        self.assertEqual(validate_dataset(self.output / "seg" / "data.yaml")[1], [])
        prepare_approved_export.load_holdout(self.output / "holdout.json")

    def test_frozen_v2_rerun_needs_no_new_preregistration(self) -> None:
        first = self.convert(preregistration=write_prereg(self.directory))
        frozen = self.directory / "frozen.json"
        shutil.copyfile(self.output / "holdout.json", frozen)
        second = self.convert(holdout=frozen)
        self.assertEqual(second["groups"]["test"], first["groups"]["test"])

    def test_superseded_outputs_are_never_rewritten(self) -> None:
        self.output.mkdir()
        (self.output / dcm.SUPERSEDED_MARKER).write_text("{}")
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.convert(preregistration=write_prereg(self.directory))


class CommandLineTests(unittest.TestCase):
    def test_cli_prints_counts_and_holdout_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = standard_library(Path(directory) / "dcm")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = dcm.main(["--annotations", str(library.annotations), "--images", str(library.images),
                                 "--output", str(Path(directory) / "out"), "--procedure", "v1", "--test-groups", "3",
                                 "--val-groups", "3", "--min-eval-pages", "3"])
            self.assertEqual(code, 0)
            self.assertRegex(stdout.getvalue(), r"holdout sha256: [0-9a-f]{64}")
            self.assertEqual(json.loads((Path(directory) / "out" / "holdout.json").read_text())["seed"], 20261206)

    def test_cli_v2_needs_a_preregistration_and_reports_the_draw(self) -> None:
        with tempfile.TemporaryDirectory() as directory, small_v2_limits():
            library = standard_library(Path(directory) / "dcm", extra_books=8)  # 65 pages -> bounds 13-19
            base = ["--annotations", str(library.annotations), "--images", str(library.images),
                    "--output", str(Path(directory) / "out"), "--min-eval-pages", "3"]
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                dcm.main(base)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(dcm.main(base + ["--preregistration", str(write_prereg(Path(directory)))]), 0)
            self.assertRegex(stdout.getvalue(), r"v2 draw: attempt \d+, \d+ test pages")
            holdout = json.loads((Path(directory) / "out" / "holdout.json").read_text())
            self.assertEqual((holdout["seed"], holdout["version"]), (20261207, "2"))


if __name__ == "__main__":
    unittest.main()
