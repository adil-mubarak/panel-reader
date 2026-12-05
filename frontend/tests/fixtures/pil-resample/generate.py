"""Generate tiny synthetic Pillow BILINEAR fixtures for frontend/tests/pil-resample.test.ts.

Run from the repository root with the Phase 1 venv (Pillow 13.0.0 was used):
    /tmp/panel-reader-phase1-venv/bin/python frontend/tests/fixtures/pil-resample/generate.py

All inputs are synthetic (seeded random bytes or a closed-form pattern); no comic pages are used.
Cases cover both Pillow pass orders (vertical first when the height shrinks by more than twice the
width shrink). Small cases store raw input/expected bytes. Large 576x576 cases store only the SHA-256 of Pillow's
output for a pattern image that the TypeScript test regenerates with the same formula.
"""

import base64
import hashlib
import json
import random
from pathlib import Path

import PIL
from PIL import Image

OUT = Path(__file__).with_name("fixtures.json")

SMALL_CASES = [
    # (name, in_w, in_h, out_w, out_h)
    ("downsample-both", 37, 23, 7, 5),
    ("upsample-both", 5, 4, 13, 9),
    ("identity", 16, 16, 16, 16),
    ("horizontal-down-vertical-up", 40, 6, 9, 11),
    ("vertical-only", 3, 50, 3, 7),
    ("single-pixel-up", 1, 1, 4, 3),
    ("non-integer-ratio", 29, 31, 11, 13),
    ("vertical-first-both", 12, 80, 9, 10),
]

PATTERN_CASES = [
    ("pattern-1000x1500-to-576", 1000, 1500, 576, 576),
    ("pattern-1988x3057-to-576", 1988, 3057, 576, 576),
    ("pattern-700x1200-to-576", 700, 1200, 576, 576),
]


def pattern_value(x: int, y: int, c: int) -> int:
    """Closed-form test pattern; must match patternImage() in pil-resample.test.ts."""
    return (x * 37 + y * 91 + c * 53 + ((x * y) % 29) * 7 + ((x // 17 + y // 23) % 2) * 128) & 255


def pattern_bytes(width: int, height: int) -> bytes:
    data = bytearray(width * height * 3)
    i = 0
    for y in range(height):
        for x in range(width):
            for c in range(3):
                data[i] = pattern_value(x, y, c)
                i += 1
    return bytes(data)


def resize(raw: bytes, size_in, size_out) -> bytes:
    image = Image.frombytes("RGB", size_in, raw)
    return image.resize(size_out, Image.Resampling.BILINEAR).tobytes()


def main() -> None:
    rng = random.Random(20261205)
    small = []
    for name, iw, ih, ow, oh in SMALL_CASES:
        raw = bytes(rng.randrange(256) for _ in range(iw * ih * 3))
        small.append({
            "name": name,
            "inWidth": iw, "inHeight": ih, "outWidth": ow, "outHeight": oh,
            "input": base64.b64encode(raw).decode("ascii"),
            "expected": base64.b64encode(resize(raw, (iw, ih), (ow, oh))).decode("ascii"),
        })
    pattern = []
    for name, iw, ih, ow, oh in PATTERN_CASES:
        expected = resize(pattern_bytes(iw, ih), (iw, ih), (ow, oh))
        pattern.append({
            "name": name,
            "inWidth": iw, "inHeight": ih, "outWidth": ow, "outHeight": oh,
            "expectedSha256": hashlib.sha256(expected).hexdigest(),
        })
    OUT.write_text(json.dumps({
        "generator": "frontend/tests/fixtures/pil-resample/generate.py",
        "pillowVersion": PIL.__version__,
        "resample": "Image.Resampling.BILINEAR",
        "small": small,
        "pattern": pattern,
    }, indent=1) + "\n")
    print(f"wrote {OUT} with Pillow {PIL.__version__}")


if __name__ == "__main__":
    main()
