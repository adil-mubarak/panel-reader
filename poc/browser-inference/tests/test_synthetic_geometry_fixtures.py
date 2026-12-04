"""Contract checks for generated geometry inputs; these do not test detection accuracy."""

from __future__ import annotations

import importlib
import json
import math
import struct
import sys
import unittest
from pathlib import Path


POC_ROOT = Path(__file__).resolve().parents[1]
GENERATOR_DIR = POC_ROOT / "fixtures"
sys.path.insert(0, str(GENERATOR_DIR))
generator = importlib.import_module("generate_fixtures")

FIXTURE_DIR = POC_ROOT / "tests" / "fixtures"
MANIFEST_PATH = FIXTURE_DIR / "panel_geometry_manifest.json"
TOLERANCE = 1e-9


def close(actual: float, expected: float, tolerance: float = TOLERANCE) -> bool:
    return math.isfinite(actual) and abs(actual - expected) <= tolerance


def valid_box(box: dict[str, float], tolerance: float = TOLERANCE) -> bool:
    values = [box.get(key, math.nan) for key in ("x", "y", "width", "height")]
    if not all(math.isfinite(value) for value in values):
        return False
    x, y, width, height = values
    return (
        width > 0
        and height > 0
        and x >= -tolerance
        and y >= -tolerance
        and x + width <= 1 + tolerance
        and y + height <= 1 + tolerance
    )


def polygon_area(points: list[dict[str, float]]) -> float:
    return abs(
        sum(
            point["x"] * points[(index + 1) % len(points)]["y"]
            - points[(index + 1) % len(points)]["x"] * point["y"]
            for index, point in enumerate(points)
        )
    ) / 2


def orientation(a: dict[str, float], b: dict[str, float], c: dict[str, float]) -> float:
    return (b["x"] - a["x"]) * (c["y"] - a["y"]) - (b["y"] - a["y"]) * (c["x"] - a["x"])


def segments_cross(
    a: dict[str, float], b: dict[str, float], c: dict[str, float], d: dict[str, float]
) -> bool:
    ab_c, ab_d = orientation(a, b, c), orientation(a, b, d)
    cd_a, cd_b = orientation(c, d, a), orientation(c, d, b)
    return ab_c * ab_d < 0 and cd_a * cd_b < 0


def valid_polygon(points: list[dict[str, float]], tolerance: float = TOLERANCE) -> bool:
    if len(points) < 3 or len(points) > 100:
        return False
    if any(
        not math.isfinite(point.get(axis, math.nan))
        or point[axis] < -tolerance
        or point[axis] > 1 + tolerance
        for point in points
        for axis in ("x", "y")
    ):
        return False
    if len({(point["x"], point["y"]) for point in points}) != len(points):
        return False
    if polygon_area(points) <= tolerance:
        return False
    for index, a in enumerate(points):
        b = points[(index + 1) % len(points)]
        for other in range(index + 1, len(points)):
            if other in {index, (index + 1) % len(points)} or (other + 1) % len(points) in {
                index,
                (index + 1) % len(points),
            }:
                continue
            c, d = points[other], points[(other + 1) % len(points)]
            if segments_cross(a, b, c, d):
                return False
    return True


class SyntheticGeometryFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.fixtures = {fixture["name"]: fixture for fixture in cls.manifest["fixtures"]}

    def test_manifest_marks_inputs_as_synthetic_geometry_contracts(self) -> None:
        self.assertEqual(
            self.manifest["provenance"]["kind"], "synthetic_geometry_fixture"
        )
        self.assertIn("not real comic pages", self.manifest["provenance"]["description"])
        self.assertIn("No third-party", self.manifest["provenance"]["rights"])
        self.assertEqual(self.manifest["coordinate_contract"]["golden_comparison_tolerance"], TOLERANCE)
        self.assertEqual(
            set(self.fixtures),
            {
                "western_ltr_six_panels",
                "manga_rtl_four_panels",
                "webtoon_vertical_three_panels",
                "polygon_page_edge_concave",
            },
        )

    def test_fixture_dimensions_directions_and_panel_counts(self) -> None:
        expected = {
            "western_ltr_six_panels": (1000, 1500, "comic", "ltr", 6),
            "manga_rtl_four_panels": (1000, 1500, "manga", "rtl", 4),
            "webtoon_vertical_three_panels": (720, 4000, "comic", "vertical", 3),
            "polygon_page_edge_concave": (1000, 1000, "comic", "ltr", 1),
        }
        for name, values in expected.items():
            fixture = self.fixtures[name]
            self.assertEqual(
                (fixture["width"], fixture["height"], fixture["content_type"],
                 fixture["reading_direction"], len(fixture["panels"])),
                values,
            )

    def test_all_goldens_have_valid_geometry_and_sequential_order(self) -> None:
        for fixture in self.fixtures.values():
            for expected_order, panel in enumerate(fixture["panels"], start=1):
                with self.subTest(fixture=fixture["name"], order=expected_order):
                    self.assertEqual(panel["order"], expected_order)
                    box = panel["bounding_box"]
                    self.assertTrue(valid_box(box), box)
                    self.assertEqual(len(panel["polygon"]) == 0, fixture["name"] != "polygon_page_edge_concave")
                    if panel["polygon"]:
                        self.assertTrue(valid_polygon(panel["polygon"]))

    def test_western_rtl_and_vertical_golden_order(self) -> None:
        western = self.fixtures["western_ltr_six_panels"]["panels"]
        self.assertEqual([panel["bounding_box"]["x"] for panel in western[:3]], [0.04, 0.35, 0.66])
        self.assertEqual([panel["bounding_box"]["y"] for panel in western[:3]], [40 / 1500] * 3)

        manga = self.fixtures["manga_rtl_four_panels"]["panels"]
        self.assertEqual([panel["bounding_box"]["x"] for panel in manga], [0.5, 0.04, 0.5, 0.04])
        self.assertEqual([panel["bounding_box"]["y"] for panel in manga], [40 / 1500] * 2 + [760 / 1500] * 2)

        webtoon = self.fixtures["webtoon_vertical_three_panels"]["panels"]
        self.assertEqual([panel["bounding_box"]["y"] for panel in webtoon], [30 / 4000, 1375 / 4000, 2750 / 4000])

    def test_polygon_edge_and_concavity_golden(self) -> None:
        panel = self.fixtures["polygon_page_edge_concave"]["panels"][0]
        self.assertEqual(
            panel["bounding_box"], {"x": 0.0, "y": 0.1, "width": 0.85, "height": 0.9}
        )
        self.assertEqual(
            panel["polygon"],
            [
                {"x": 0.0, "y": 0.1},
                {"x": 0.85, "y": 0.1},
                {"x": 0.85, "y": 0.35},
                {"x": 0.4, "y": 0.35},
                {"x": 0.4, "y": 1.0},
                {"x": 0.0, "y": 1.0},
            ],
        )
        self.assertTrue(valid_polygon(panel["polygon"]))
        self.assertGreater(polygon_area(panel["polygon"]), 0)

    def test_geometry_comparison_tolerance_is_explicit_and_bounded(self) -> None:
        self.assertTrue(close(0.5 + TOLERANCE / 2, 0.5))
        self.assertFalse(close(0.5 + TOLERANCE * 2, 0.5))
        self.assertTrue(valid_box({"x": -TOLERANCE / 2, "y": 0.0, "width": 1.0, "height": 1.0}))
        self.assertFalse(valid_box({"x": -TOLERANCE * 2, "y": 0.0, "width": 1.0, "height": 1.0}))
        self.assertFalse(valid_box({"x": 0.0, "y": 0.0, "width": math.inf, "height": 1.0}))
        self.assertFalse(valid_polygon([{"x": 0, "y": 0}, {"x": 1, "y": 1}]))
        self.assertFalse(
            valid_polygon(
                [{"x": 0.1, "y": 0.1}, {"x": 0.9, "y": 0.9}, {"x": 0.1, "y": 0.9}, {"x": 0.9, "y": 0.1}]
            )
        )

    def test_pngs_have_golden_dimensions_and_regenerate_byte_for_byte(self) -> None:
        paths = [FIXTURE_DIR / fixture["input"] for fixture in self.fixtures.values()]
        before = {path.name: path.read_bytes() for path in paths}
        for fixture in self.fixtures.values():
            path = FIXTURE_DIR / fixture["input"]
            contents = path.read_bytes()
            self.assertEqual(contents[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", contents[16:24])
            self.assertEqual((width, height), (fixture["width"], fixture["height"]))

        generator.main()
        after = {path.name: path.read_bytes() for path in paths}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
