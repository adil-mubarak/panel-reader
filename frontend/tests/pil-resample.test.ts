import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { bandRowsFor, pilBilinearResize, pilBilinearResizeFullFrame, pilBilinearResizeRows, pillowHorizontalFirst, precomputeCoefficients } from "../src/reader/inference/pil-resample.ts";

interface SmallCase { name: string; inWidth: number; inHeight: number; outWidth: number; outHeight: number; input: string; expected: string }
interface PatternCase { name: string; inWidth: number; inHeight: number; outWidth: number; outHeight: number; expectedSha256: string }

const fixtures = JSON.parse(await readFile(new URL("./fixtures/pil-resample/fixtures.json", import.meta.url), "utf8")) as {
  pillowVersion: string;
  small: SmallCase[];
  pattern: PatternCase[];
};
const bytes = (value: string) => new Uint8Array(Buffer.from(value, "base64"));

/** Must match pattern_value() in fixtures/pil-resample/generate.py. */
function patternImage(width: number, height: number): Uint8Array {
  const data = new Uint8Array(width * height * 3);
  let i = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      for (let c = 0; c < 3; c += 1) {
        data[i] = (x * 37 + y * 91 + c * 53 + ((x * y) % 29) * 7 + ((Math.floor(x / 17) + Math.floor(y / 23)) % 2) * 128) & 255;
        i += 1;
      }
    }
  }
  return data;
}

function toRgba(rgb: Uint8Array, alphaSeed: number): Uint8ClampedArray {
  const rgba = new Uint8ClampedArray((rgb.length / 3) * 4);
  for (let p = 0, q = 0; p < rgb.length; p += 3, q += 4) {
    rgba[q] = rgb[p];
    rgba[q + 1] = rgb[p + 1];
    rgba[q + 2] = rgb[p + 2];
    rgba[q + 3] = (p * 31 + alphaSeed) & 255; // alpha must not influence RGB output
  }
  return rgba;
}

test("fixtures were generated with Pillow BILINEAR", () => {
  assert.match(fixtures.pillowVersion, /^\d+\.\d+/);
  assert.ok(fixtures.small.length >= 6 && fixtures.pattern.length >= 2);
});

for (const fixture of fixtures.small) {
  test(`matches Pillow byte-for-byte: ${fixture.name} (${fixture.inWidth}x${fixture.inHeight} -> ${fixture.outWidth}x${fixture.outHeight})`, () => {
    const input = bytes(fixture.input);
    const expected = bytes(fixture.expected);
    assert.deepEqual(pilBilinearResize(input, fixture.inWidth, fixture.inHeight, 3, fixture.outWidth, fixture.outHeight), expected);
    // The worker feeds canvas RGBA; alpha is ignored by this contract (alpha edge rules are still open).
    assert.deepEqual(pilBilinearResize(toRgba(input, 7), fixture.inWidth, fixture.inHeight, 4, fixture.outWidth, fixture.outHeight), expected);
  });
}

for (const fixture of fixtures.pattern) {
  test(`matches Pillow SHA-256 at model input size: ${fixture.name}`, () => {
    const input = patternImage(fixture.inWidth, fixture.inHeight);
    const output = pilBilinearResize(input, fixture.inWidth, fixture.inHeight, 3, fixture.outWidth, fixture.outHeight);
    assert.equal(output.length, fixture.outWidth * fixture.outHeight * 3);
    assert.equal(createHash("sha256").update(output).digest("hex"), fixture.expectedSha256);
  });
}

test("pass order follows Pillow 13 ImagingResampleInner", () => {
  assert.equal(pillowHorizontalFirst(1988, 3057, 576, 576), true, "library page size: 2481 <= 2 * 1412");
  assert.equal(pillowHorizontalFirst(1000, 1500, 576, 576), false, "924 > 2 * 424");
  assert.equal(pillowHorizontalFirst(3, 50, 3, 7), false);
  assert.equal(pillowHorizontalFirst(5, 4, 13, 9), true, "no vertical shrink");
});

test("banded output is bit-exact with the full-frame reference for every band size and both pass orders", () => {
  const cases = [
    ...fixtures.small.map((f) => ({ name: f.name, w: f.inWidth, h: f.inHeight, ow: f.outWidth, oh: f.outHeight, input: bytes(f.input) })),
    { name: "pattern-301x467", w: 301, h: 467, ow: 57, oh: 41, input: patternImage(301, 467) },
    { name: "pattern-467x301", w: 467, h: 301, ow: 41, oh: 57, input: patternImage(467, 301) },
  ];
  for (const c of cases) {
    const reference = pilBilinearResizeFullFrame(c.input, c.w, c.h, 3, c.ow, c.oh);
    const rgba = toRgba(c.input, 3);
    for (const band of [1, 2, 3, 7, 16, c.h]) {
      assert.deepEqual(pilBilinearResize(c.input, c.w, c.h, 3, c.ow, c.oh, band), reference, `${c.name} band=${band}`);
      assert.deepEqual(pilBilinearResize(rgba, c.w, c.h, 4, c.ow, c.oh, band), reference, `${c.name} rgba band=${band}`);
    }
  }
});

test("banded resize reads each source row exactly once, in order, within the band size", () => {
  const w = 120, h = 900, input = patternImage(w, h);
  for (const [ow, oh] of [[57, 41], [119, 30]]) {
    const reads: Array<[number, number]> = [];
    const band = 5;
    pilBilinearResizeRows({
      width: w, height: h, channels: 3,
      readRows: (y, count) => { reads.push([y, count]); return input.subarray(y * w * 3, (y + count) * w * 3); },
    }, ow, oh, band);
    let expected = 0;
    for (const [y, count] of reads) {
      assert.equal(y, expected, "sequential, non-overlapping bands");
      assert.ok(count <= band);
      expected = y + count;
    }
    assert.ok(expected <= h);
  }
});

test("band size budget keeps a 60 MP page's source band small", () => {
  const width = 7746; // ~60 MP square page
  const verticalStride = precomputeCoefficients(width, 576).stride;
  const rows = bandRowsFor(width, 4, verticalStride);
  const bandBytes = rows * width * 4;
  // Window: ksize rows of either the RGBA source (vertical-first) or 576-wide RGB rows (horizontal-first).
  const windowBytes = verticalStride * width * 4;
  assert.ok(bandBytes + windowBytes < 16 * 1024 * 1024, `band ${bandBytes} + window ${windowBytes} bytes`);
});

test("rejects mismatched buffers and invalid sizes", () => {
  assert.throws(() => pilBilinearResize(new Uint8Array(10), 2, 2, 3, 1, 1), /length/);
  assert.throws(() => pilBilinearResize(new Uint8Array(12), 2, 2, 3, 0, 1), RangeError);
});
