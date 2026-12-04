#!/usr/bin/env python3
"""Generate deterministic, non-copyrighted panel geometry fixtures.

The generated pages contain only flat fills and coordinate-derived abstract
bars. They are geometry and contract fixtures, not comic samples or model
accuracy benchmarks.
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path
from typing import Any


POC_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = POC_ROOT / "tests" / "fixtures"
MANIFEST_PATH = OUTPUT_DIR / "panel_geometry_manifest.json"


def rect_fixture(
    name: str,
    filename: str,
    width: int,
    height: int,
    content_type: str,
    direction: str,
    boxes: list[tuple[int, int, int, int]],
) -> dict[str, Any]:
    panels = []
    for order, (x, y, panel_width, panel_height) in enumerate(boxes, start=1):
        panels.append(
            {
                "order": order,
                "bounding_box": {
                    "x": x / width,
                    "y": y / height,
                    "width": panel_width / width,
                    "height": panel_height / height,
                },
                "polygon": [],
                "draw_box_px": [x, y, panel_width, panel_height],
            }
        )
    return {
        "name": name,
        "input": filename,
        "width": width,
        "height": height,
        "content_type": content_type,
        "reading_direction": direction,
        "coordinate_space": "normalized [0,1], origin at top-left",
        "panels": panels,
    }


FIXTURES: list[dict[str, Any]] = [
    rect_fixture(
        "western_ltr_six_panels",
        "western_ltr_six_panels.png",
        1000,
        1500,
        "comic",
        "ltr",
        [
            (40, 40, 280, 650),
            (350, 40, 290, 650),
            (660, 40, 300, 650),
            (40, 720, 280, 740),
            (350, 720, 290, 740),
            (660, 720, 300, 740),
        ],
    ),
    rect_fixture(
        "manga_rtl_four_panels",
        "manga_rtl_four_panels.png",
        1000,
        1500,
        "manga",
        "rtl",
        [
            (500, 40, 460, 700),
            (40, 40, 440, 700),
            (500, 760, 460, 700),
            (40, 760, 440, 700),
        ],
    ),
    rect_fixture(
        "webtoon_vertical_three_panels",
        "webtoon_vertical_three_panels.png",
        720,
        4000,
        "comic",
        "vertical",
        [
            (30, 30, 660, 1200),
            (30, 1375, 660, 1250),
            (30, 2750, 660, 1220),
        ],
    ),
]


POLYGON_POINTS = [
    {"x": 0.0, "y": 0.1},
    {"x": 0.85, "y": 0.1},
    {"x": 0.85, "y": 0.35},
    {"x": 0.4, "y": 0.35},
    {"x": 0.4, "y": 1.0},
    {"x": 0.0, "y": 1.0},
]
POLYGON_WIDTH = 1000
POLYGON_HEIGHT = 1000
FIXTURES.append(
    {
        "name": "polygon_page_edge_concave",
        "input": "polygon_page_edge_concave.png",
        "width": POLYGON_WIDTH,
        "height": POLYGON_HEIGHT,
        "content_type": "comic",
        "reading_direction": "ltr",
        "coordinate_space": "normalized [0,1], origin at top-left",
        "panels": [
            {
                "order": 1,
                "bounding_box": {
                    "x": min(point["x"] for point in POLYGON_POINTS),
                    "y": min(point["y"] for point in POLYGON_POINTS),
                    "width": max(point["x"] for point in POLYGON_POINTS)
                    - min(point["x"] for point in POLYGON_POINTS),
                    "height": max(point["y"] for point in POLYGON_POINTS)
                    - min(point["y"] for point in POLYGON_POINTS),
                },
                "polygon": POLYGON_POINTS,
                "draw_polygon_normalized": POLYGON_POINTS,
            }
        ],
    }
)


def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", checksum)


def write_png(path: Path, width: int, height: int, pixels: bytearray) -> None:
    scanlines = b"".join(
        b"\x00" + pixels[row * width : (row + 1) * width]
        for row in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    contents = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(scanlines, level=9))
        + png_chunk(b"IEND", b"")
    )
    path.write_bytes(contents)


def fill_rect(
    pixels: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    box_width: int,
    box_height: int,
    value: int,
) -> None:
    left, top = max(0, x), max(0, y)
    right, bottom = min(width, x + box_width), min(height, y + box_height)
    if left >= right or top >= bottom:
        return
    row_fill = bytes([value]) * (right - left)
    for row in range(top, bottom):
        start = row * width + left
        pixels[start : start + len(row_fill)] = row_fill


def draw_content(
    pixels: bytearray, width: int, height: int, box: tuple[int, int, int, int], index: int
) -> None:
    x, y, box_width, box_height = box
    inset_x = max(12, box_width // 12)
    inset_y = max(12, box_height // 12)
    available_width = max(1, box_width - inset_x * 2)
    bar_height = max(3, min(12, box_height // 90))
    gap = max(12, box_height // 18)
    for line in range(5):
        line_y = y + inset_y + line * gap
        if line_y + bar_height >= y + box_height - inset_y:
            break
        # The content pattern depends only on fixture geometry and panel order.
        line_width = available_width * (55 + ((index * 19 + line * 13) % 40)) // 100
        fill_rect(
            pixels,
            width,
            height,
            x + inset_x,
            line_y,
            line_width,
            bar_height,
            90 + ((index * 17 + line * 11) % 50),
        )
    accent_size = max(8, min(box_width, box_height) // 10)
    accent_x = x + box_width - inset_x - accent_size
    accent_y = y + box_height - inset_y - accent_size
    fill_rect(pixels, width, height, accent_x, accent_y, accent_size, accent_size, 125)


def draw_rect_panel(
    pixels: bytearray, width: int, height: int, box: tuple[int, int, int, int], index: int
) -> None:
    x, y, box_width, box_height = box
    fill_rect(pixels, width, height, x, y, box_width, box_height, 205)
    border = 3
    fill_rect(pixels, width, height, x, y, box_width, border, 40)
    fill_rect(pixels, width, height, x, y + box_height - border, box_width, border, 40)
    fill_rect(pixels, width, height, x, y, border, box_height, 40)
    fill_rect(pixels, width, height, x + box_width - border, y, border, box_height, 40)
    draw_content(pixels, width, height, box, index)


def fill_polygon(
    pixels: bytearray, width: int, height: int, points: list[dict[str, float]], value: int
) -> None:
    vertices = [(point["x"] * (width - 1), point["y"] * (height - 1)) for point in points]
    for y in range(max(0, math.floor(min(p[1] for p in vertices))), min(height, math.ceil(max(p[1] for p in vertices)) + 1)):
        scan_y = y + 0.5
        intersections = []
        for index, (x1, y1) in enumerate(vertices):
            x2, y2 = vertices[(index + 1) % len(vertices)]
            if (y1 <= scan_y < y2) or (y2 <= scan_y < y1):
                intersections.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
        intersections.sort()
        for left, right in zip(intersections[::2], intersections[1::2]):
            start = max(0, math.ceil(left))
            end = min(width - 1, math.floor(right))
            if start <= end:
                offset = y * width + start
                pixels[offset : offset + end - start + 1] = bytes([value]) * (end - start + 1)


def render_fixture(fixture: dict[str, Any]) -> None:
    width, height = fixture["width"], fixture["height"]
    pixels = bytearray([248]) * (width * height)
    for index, panel in enumerate(fixture["panels"], start=1):
        if panel["polygon"]:
            points = panel["polygon"]
            fill_polygon(pixels, width, height, points, 205)
        else:
            draw_rect_panel(pixels, width, height, tuple(panel["draw_box_px"]), index)
    write_png(OUTPUT_DIR / fixture["input"], width, height, pixels)


def public_fixture(fixture: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in fixture.items()
        if key not in {"draw_box_px", "draw_polygon_normalized"}
    } | {
        "panels": [
            {key: value for key, value in panel.items() if not key.startswith("draw_")}
            for panel in fixture["panels"]
        ]
    }


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for fixture in FIXTURES:
        render_fixture(fixture)
    manifest = {
        "schema_version": 1,
        "provenance": {
            "kind": "synthetic_geometry_fixture",
            "description": "Generated abstract grayscale shapes with known panel geometry; not real comic pages or model-accuracy samples.",
            "rights": "No third-party pages, characters, lettering, or image assets are included.",
            "generator": "poc/browser-inference/fixtures/generate_fixtures.py",
            "determinism": "Fixed dimensions and coordinates; patterns are coordinate-derived; no random seed or external assets.",
        },
        "coordinate_contract": {
            "origin": "top-left",
            "units": "normalized page coordinates in [0,1]",
            "box_fields": ["x", "y", "width", "height"],
            "polygon_points": "ordered normalized {x,y} vertices; empty list means rectangle",
            "golden_comparison_tolerance": 1e-9,
        },
        "fixtures": [public_fixture(fixture) for fixture in FIXTURES],
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
