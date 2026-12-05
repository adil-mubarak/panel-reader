import assert from "node:assert/strict";
import test from "node:test";
import { BROWSER_MAX_ASPECT, browserAspectError, decodeRawPageBitmap, RAW_BITMAP_OPTIONS } from "../src/reader/inference/browser-detection.ts";
import { APIRequestError, BROWSER_DETECTION_REJECTIONS, submitBrowserDetection } from "../src/reader/frames-api.ts";
import { createBrowserDetectionRequest } from "../src/reader/inference/browser-detection.ts";

const MODEL = { modelId: "forkger/manga-panel-rfdetr", modelRevision: "0f3e11d", sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29" };

function fakeBitmap(width: number, height: number) {
  return { width, height, closed: false, close() { this.closed = true; } } as unknown as ImageBitmap & { closed: boolean };
}

test("aspect pre-check mirrors the Go bound: max(w,h)/min(w,h) > 2.0 is rejected", () => {
  assert.equal(BROWSER_MAX_ASPECT, 2.0);
  assert.equal(browserAspectError(1988, 3057), null, "library single page ~1.54");
  assert.equal(browserAspectError(3975, 3057), null, "spread ~1.30");
  assert.equal(browserAspectError(1000, 2000), null, "exactly 2:1 is allowed");
  assert.match(browserAspectError(1000, 2001) ?? "", /2:1 aspect ratio\. Use server detection/);
  assert.match(browserAspectError(2001, 1000) ?? "", /Use server detection/);
  assert.notEqual(browserAspectError(0, 100), null);
});

test("raw bitmap options disable color management, premultiplication, and request un-oriented pixels", () => {
  assert.deepEqual(RAW_BITMAP_OPTIONS, { imageOrientation: "none", colorSpaceConversion: "none", premultiplyAlpha: "none" });
});

test("decodes from the page Blob with raw options and accepts matching stored dimensions", async () => {
  const calls: ImageBitmapOptions[] = [];
  const blob = new Blob([new Uint8Array([1, 2, 3])], { type: "image/jpeg" });
  const result = await decodeRawPageBitmap(blob, 1988, 3057, async (source, options) => {
    assert.equal(source, blob, "decodes the bytes, not an <img> element");
    calls.push(options);
    return fakeBitmap(1988, 3057);
  });
  assert.equal(result.orientationOption, "none");
  assert.deepEqual(calls, [RAW_BITMAP_OPTIONS]);
});

test("engines that reject imageOrientation 'none' (current spec enum) fall back to the default, keeping the other raw options", async () => {
  const calls: ImageBitmapOptions[] = [];
  const result = await decodeRawPageBitmap(new Blob([]), 10, 20, async (_source, options) => {
    calls.push(options);
    if (options.imageOrientation === "none") throw new TypeError("The provided value 'none' is not a valid enum value");
    return fakeBitmap(10, 20);
  });
  assert.equal(result.orientationOption, "from-image");
  assert.deepEqual(calls[1], { imageOrientation: "from-image", colorSpaceConversion: "none", premultiplyAlpha: "none" });
});

test("a decoded size that differs from the stored size (e.g. EXIF 90-degree rotation) is rejected and the bitmap closed", async () => {
  const rotated = fakeBitmap(3057, 1988);
  await assert.rejects(decodeRawPageBitmap(new Blob([]), 1988, 3057, async () => rotated), /3057 × 1988 but the stored page is 1988 × 3057.*Use server detection/);
  assert.equal(rotated.closed, true);
});

test("decode failures other than an unsupported option are not retried", async () => {
  let calls = 0;
  await assert.rejects(decodeRawPageBitmap(new Blob([]), 1, 1, async () => { calls += 1; throw new DOMException("bad image", "InvalidStateError"); }), /bad image/);
  assert.equal(calls, 1);
});

for (const code of ["unsupported_orientation", "unsupported_color_model", "unsupported_aspect"]) {
  test(`422 ${code} maps to a clear message that suggests server detection`, async () => {
    const request = createBrowserDetectionRequest(1, 10, 10, MODEL, [{ x: 0, y: 0, width: 1, height: 1, confidence: 0.9 }]);
    const fetcher = (async () => new Response(JSON.stringify({ error: { code, message: "server text" } }), { status: 422 })) as typeof fetch;
    await assert.rejects(submitBrowserDetection(fetcher, "/api/v1", "c1", 1, request, false), (error: unknown) => {
      assert.ok(error instanceof APIRequestError);
      assert.equal(error.status, 422);
      assert.equal(error.code, code);
      assert.equal(error.message, BROWSER_DETECTION_REJECTIONS[code]);
      assert.match(error.message, /Use server detection for this page\.$/);
      return true;
    });
  });
}
