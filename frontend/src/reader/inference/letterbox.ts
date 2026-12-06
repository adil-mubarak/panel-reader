/**
 * Letterbox preprocessing for the C1 YOLO-seg model: an exact port of the locked path in
 * `ai-service/scripts/predict_yolo_seg_onnx.py` (`letterbox_params` + `letterbox`), that is
 * Ultralytics `LetterBox(auto=False, scaleup=True, center=True)` with OpenCV 5.1
 * (opencv-python 5.1.0.95) uint8 `cv2.resize(INTER_LINEAR)` and a constant 114 border.
 *
 * Coordinate spaces: source page pixels (width x height) -> resized pixels -> letterboxed
 * model-input pixels (size x size, offset by `left`/`top`). Nothing here is normalized.
 *
 * OpenCV INTER_LINEAR uint8 arithmetic, as produced by the locked wheel on x86-64 (the wheel ships
 * no C++ source, so every rule below was established and is guarded by byte comparisons against
 * `cv2.resize`, see frontend/tests/letterbox.test.ts and the AI/ML fixtures):
 * 1. Per axis: inv = out/in (double), scale = 1/inv (double), and for each output index d
 *    f = float32((d + 0.5) * scale - 0.5), s = floor(f), f = float32(f - s).
 * 2. Weights: a0 = rint(float32(1 - f) * 2048), a1 = rint(f * 2048), rint = round half to even
 *    (11-bit INTER_RESIZE_COEF_BITS).
 * 3. Taps are the source indices clamp(s) and clamp(s + 1); the fraction is NOT zeroed at the
 *    edges (both taps then read the same edge row/column with the unmodified weights). For the
 *    horizontal pass this is equivalent to OpenCV's zeroing because a0 + a1 = 2048; for the
 *    vertical pass it is observable and is what the wheel produces.
 * 4. Horizontal pass first, int32: H = S[x0] * a0 + S[x1] * a1 (scale 2^11).
 * 5. Vertical pass in the SIMD form (VResizeLinearVec_32s8u), used for every byte of the row:
 *    out = sat_u8((((H0 >> 4) * b0 >> 16) + ((H1 >> 4) * b1 >> 16) + 2) >> 2).
 *    This differs from the scalar `(H0*b0 + H1*b1 + 2^21) >> 22` by one level on some pixels.
 * Exact 2x downscale: OpenCV routes it through INTER_AREA, `(a + b + c + d + 2) >> 2`. With the 2x
 * weights (1024, 1024) rule 5 reduces to exactly that: H = (a + b) * 1024, (H >> 4) * 1024 >> 16 = a + b,
 * so no special case is needed (fixtures `exact-2x-*` and the 2048x2048 page confirm it).
 */
import type { RowSource } from "./pil-resample";

export const LETTERBOX_PAD_VALUE = 114;
const COEF_SCALE = 2048; // 1 << INTER_RESIZE_COEF_BITS (11)

/** Python 3 `round(x)` for finite x: nearest integer, ties to even. */
export function pythonRound(x: number): number {
  if (!Number.isFinite(x)) throw new RangeError("pythonRound needs a finite number.");
  const floor = Math.floor(x);
  const diff = x - floor;
  if (diff < 0.5) return floor;
  if (diff > 0.5) return floor + 1;
  return floor % 2 === 0 ? floor : floor + 1;
}

export interface LetterboxParams {
  /** Model input side (S); the letterboxed image is S x S. */
  size: number;
  /** min(S / height, S / width), unrounded. */
  ratio: number;
  resizedWidth: number;
  resizedHeight: number;
  top: number;
  bottom: number;
  left: number;
  right: number;
}

function assertDimension(value: number, name: string): void {
  if (!Number.isSafeInteger(value) || value <= 0) throw new RangeError(`${name} must be a positive integer.`);
}

/** `letterbox_params(height, width, size)` from the locked script (argument order h, w). */
export function letterboxParams(height: number, width: number, size: number): LetterboxParams {
  assertDimension(height, "Letterbox height");
  assertDimension(width, "Letterbox width");
  assertDimension(size, "Letterbox size");
  const ratio = Math.min(size / height, size / width);
  const resizedWidth = pythonRound(width * ratio);
  const resizedHeight = pythonRound(height * ratio);
  const dw = (size - resizedWidth) / 2;
  const dh = (size - resizedHeight) / 2;
  const params: LetterboxParams = {
    size,
    ratio,
    resizedWidth,
    resizedHeight,
    top: pythonRound(dh - 0.1),
    bottom: pythonRound(dh + 0.1),
    left: pythonRound(dw - 0.1),
    right: pythonRound(dw + 0.1),
  };
  if (resizedWidth <= 0 || resizedHeight <= 0 || params.top < 0 || params.left < 0
      || params.top + resizedHeight + params.bottom !== size || params.left + resizedWidth + params.right !== size) {
    throw new RangeError(`Letterbox of ${width}x${height} into ${size} is degenerate.`);
  }
  return params;
}

export interface LinearAxis {
  /** First source tap per output index (already clamped). */
  index0: Int32Array;
  /** Second source tap per output index (already clamped). */
  index1: Int32Array;
  /** Fixed-point weights (scale 2048) for index0 / index1. */
  weight0: Int32Array;
  weight1: Int32Array;
}

/** OpenCV INTER_LINEAR fixed-point taps for one axis (rules 1-3 above). */
export function opencvLinearAxis(inSize: number, outSize: number): LinearAxis {
  assertDimension(inSize, "Resize input size");
  assertDimension(outSize, "Resize output size");
  const inverseScale = outSize / inSize;
  const scale = 1 / inverseScale;
  const index0 = new Int32Array(outSize);
  const index1 = new Int32Array(outSize);
  const weight0 = new Int32Array(outSize);
  const weight1 = new Int32Array(outSize);
  const last = inSize - 1;
  for (let d = 0; d < outSize; d += 1) {
    let f = Math.fround((d + 0.5) * scale - 0.5);
    const s = Math.floor(f);
    f = Math.fround(f - s);
    index0[d] = s < 0 ? 0 : s > last ? last : s;
    index1[d] = s + 1 < 0 ? 0 : s + 1 > last ? last : s + 1;
    weight0[d] = pythonRound(Math.fround(1 - f) * COEF_SCALE);
    weight1[d] = pythonRound(f * COEF_SCALE);
  }
  return { index0, index1, weight0, weight1 };
}

/** Horizontal pass of one packed source row into int32 RGB (alpha of 4-channel input ignored). */
function horizontalRow(row: ArrayLike<number>, channels: number, axis: LinearAxis, out: Int32Array): void {
  const { index0, index1, weight0, weight1 } = axis;
  for (let dx = 0, o = 0; dx < index0.length; dx += 1, o += 3) {
    const p0 = index0[dx] * channels;
    const p1 = index1[dx] * channels;
    const a0 = weight0[dx];
    const a1 = weight1[dx];
    out[o] = row[p0] * a0 + row[p1] * a1;
    out[o + 1] = row[p0 + 1] * a0 + row[p1 + 1] * a1;
    out[o + 2] = row[p0 + 2] * a0 + row[p1 + 2] * a1;
  }
}

/** Vertical pass (SIMD form, rule 5) of two horizontal rows into `out` at `offset`. */
function verticalRow(h0: Int32Array, h1: Int32Array, b0: number, b1: number, out: Uint8Array, offset: number): void {
  for (let i = 0; i < h0.length; i += 1) {
    // (h >> 4) <= 32640 and b <= 2048, so each product stays inside int32 and `>>` is arithmetic.
    const value = ((((h0[i] >> 4) * b0) >> 16) + (((h1[i] >> 4) * b1) >> 16) + 2) >> 2;
    out[offset + i] = value < 0 ? 0 : value > 255 ? 255 : value;
  }
}

/** Serves source rows from bands of `bandRows` rows (nondecreasing access). */
class BandRows {
  private band: Uint8Array | Uint8ClampedArray | null = null;
  private start = 0;
  private count = 0;
  private readonly rowBytes: number;
  private readonly source: RowSource;
  private readonly bandRows: number;

  constructor(source: RowSource, bandRows: number) {
    this.source = source;
    this.bandRows = bandRows;
    this.rowBytes = source.width * source.channels;
  }

  row(y: number): Uint8Array | Uint8ClampedArray {
    if (!this.band || y < this.start || y >= this.start + this.count) {
      this.start = y;
      this.count = Math.min(this.bandRows, this.source.height - y);
      this.band = this.source.readRows(y, this.count);
      if (this.band.length !== this.count * this.rowBytes) throw new Error("Row source returned a band of unexpected size.");
    }
    const begin = (y - this.start) * this.rowBytes;
    return this.band.subarray(begin, begin + this.rowBytes);
  }

  release(): void {
    this.band = null;
  }
}

/** Default band budget, as in pil-resample: rows are read in bands of about this many bytes. */
export const DEFAULT_LETTERBOX_BAND_BYTES = 4 * 1024 * 1024;

function defaultBandRows(width: number, channels: number): number {
  return Math.max(2, Math.floor(DEFAULT_LETTERBOX_BAND_BYTES / (width * channels)));
}

function assertSource(source: RowSource): void {
  assertDimension(source.width, "Source width");
  assertDimension(source.height, "Source height");
  if (source.channels !== 3 && source.channels !== 4) throw new RangeError("Source must have 3 or 4 channels.");
}

/**
 * Writes the INTER_LINEAR resize of `source` (outWidth x outHeight, packed RGB) into `out`, row r at
 * `offset + r * rowStride`. Peak extra memory: one source band and two int32 horizontal rows.
 */
function resizeInto(
  source: RowSource,
  outWidth: number,
  outHeight: number,
  bandRows: number,
  out: Uint8Array,
  offset: number,
  rowStride: number,
): void {
  const horizontal = opencvLinearAxis(source.width, outWidth);
  const vertical = opencvLinearAxis(source.height, outHeight);
  const reader = new BandRows(source, bandRows);
  const rowLength = outWidth * 3;
  // Two cached horizontal rows keyed by source row; vertical taps are nondecreasing in dy.
  const cache = [new Int32Array(rowLength), new Int32Array(rowLength)];
  const cachedRow = [-1, -1];
  let nextSlot = 0;
  const horizontalFor = (y: number): Int32Array => {
    if (cachedRow[0] === y) return cache[0];
    if (cachedRow[1] === y) return cache[1];
    const slot = nextSlot;
    nextSlot = 1 - nextSlot;
    horizontalRow(reader.row(y), source.channels, horizontal, cache[slot]);
    cachedRow[slot] = y;
    return cache[slot];
  };
  for (let dy = 0; dy < outHeight; dy += 1) {
    const y0 = vertical.index0[dy];
    const y1 = vertical.index1[dy];
    const h0 = horizontalFor(y0);
    // Protect h0 from eviction: the next fill goes to the other slot.
    nextSlot = h0 === cache[0] ? 1 : 0;
    const h1 = y1 === y0 ? h0 : horizontalFor(y1);
    verticalRow(h0, h1, vertical.weight0[dy], vertical.weight1[dy], out, offset + dy * rowStride);
  }
  reader.release();
}

/** Banded OpenCV uint8 INTER_LINEAR resize; returns packed RGB of outWidth * outHeight * 3 bytes. */
export function opencvLinearResizeRows(source: RowSource, outWidth: number, outHeight: number, bandRows?: number): Uint8Array {
  assertSource(source);
  assertDimension(outWidth, "Resize output width");
  assertDimension(outHeight, "Resize output height");
  const rows = bandRows ?? defaultBandRows(source.width, source.channels);
  assertDimension(rows, "Band rows");
  const out = new Uint8Array(outWidth * outHeight * 3);
  resizeInto(source, outWidth, outHeight, rows, out, 0, outWidth * 3);
  return out;
}

/** In-memory convenience wrapper over opencvLinearResizeRows (tests and callers holding pixels). */
export function opencvLinearResize(
  pixels: Uint8Array | Uint8ClampedArray,
  width: number,
  height: number,
  channels: 3 | 4,
  outWidth: number,
  outHeight: number,
  bandRows?: number,
): Uint8Array {
  if (pixels.length !== width * height * channels) throw new RangeError("Resize source length does not match its dimensions.");
  const rowBytes = width * channels;
  return opencvLinearResizeRows({
    width,
    height,
    channels,
    readRows: (y, count) => pixels.subarray(y * rowBytes, (y + count) * rowBytes),
  }, outWidth, outHeight, bandRows);
}

/**
 * The locked `letterbox(image, size)`: resize only when the size changes, then a constant 114
 * border. Returns packed HWC RGB of size * size * 3 bytes (channel order follows the source; the
 * locked script runs on BGR, which is equivalent because every step is per channel) and the params.
 */
export function opencvLinearLetterboxRows(source: RowSource, size: number, bandRows?: number): { rgb: Uint8Array; params: LetterboxParams } {
  assertSource(source);
  const params = letterboxParams(source.height, source.width, size);
  const rows = bandRows ?? defaultBandRows(source.width, source.channels);
  assertDimension(rows, "Band rows");
  const rgb = new Uint8Array(size * size * 3).fill(LETTERBOX_PAD_VALUE);
  const rowStride = size * 3;
  const offset = params.top * rowStride + params.left * 3;
  if (params.resizedWidth === source.width && params.resizedHeight === source.height) {
    const reader = new BandRows(source, rows);
    for (let y = 0; y < source.height; y += 1) {
      const row = reader.row(y);
      const target = offset + y * rowStride;
      for (let x = 0, p = 0; x < source.width; x += 1, p += source.channels) {
        rgb[target + x * 3] = row[p];
        rgb[target + x * 3 + 1] = row[p + 1];
        rgb[target + x * 3 + 2] = row[p + 2];
      }
    }
    reader.release();
  } else {
    resizeInto(source, params.resizedWidth, params.resizedHeight, rows, rgb, offset, rowStride);
  }
  return { rgb, params };
}
