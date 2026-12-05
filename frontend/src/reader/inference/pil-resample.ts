/**
 * Exact port of Pillow's `Image.resize(size, Image.BILINEAR)` (libImaging/Resample.c,
 * ImagingResampleInner, 8-bit path) for RGB, validated against Pillow 13.0.0.
 *
 * Contract (approved for Phase 2 Gate 2):
 * 1. Full-resolution 8-bit RGB input (the alpha channel of RGBA input is ignored).
 * 2. Separable two-pass resample with uint8 rounding between passes. Pass order follows Pillow:
 *    the vertical pass runs first only when the height shrinks by more than twice as many pixels
 *    as the width, `(inH - outH) > 0 && (inH - outH) > (inW - outW) * 2`; otherwise horizontal first.
 * 3. Triangle filter, support = max(1, in/out), center = (i + 0.5) * in/out.
 * 4. Taps from trunc(center - support + 0.5) to trunc(center + support + 0.5), clamped to the image.
 * 5. Normalized weights converted to 22-bit fixed point with round-half-away-from-zero.
 * 6. Accumulator starts at 2^21; result = clamp(acc >> 22, 0, 255).
 *
 * Edge rules (orientation, ICC, alpha onto white) are applied before this resampler, when the worker
 * decodes and composites the page; the resampler itself ignores alpha.
 */

const PRECISION_BITS = 22;
const HALF = 1 << (PRECISION_BITS - 1);
const ONE = 1 << PRECISION_BITS;

export interface Coefficients {
  /** First input index for each output index. */
  bounds: Int32Array;
  /** Number of taps for each output index. */
  counts: Int32Array;
  /** Fixed-point weights, `stride` slots per output index. */
  weights: Int32Array;
  /** Pillow's ksize: ceil(support) * 2 + 1. */
  stride: number;
}

/** Supplies consecutive full-resolution source rows (RGB or RGBA, packed) without one full-frame buffer. */
export interface RowSource {
  width: number;
  height: number;
  channels: 3 | 4;
  /** Returns `count` packed rows starting at `y`. The returned buffer may be reused by the next call. */
  readRows(y: number, count: number): Uint8Array | Uint8ClampedArray;
}

function bilinearFilter(x: number): number {
  const t = Math.abs(x);
  return t < 1 ? 1 - t : 0;
}

/** Mirrors Pillow's precompute_coeffs + normalize_coeffs_8bpc for the bilinear (support 1) filter. */
export function precomputeCoefficients(inSize: number, outSize: number): Coefficients {
  if (!Number.isSafeInteger(inSize) || !Number.isSafeInteger(outSize) || inSize <= 0 || outSize <= 0) {
    throw new RangeError("Resample sizes must be positive integers.");
  }
  const scale = inSize / outSize;
  const filterScale = Math.max(scale, 1);
  const support = filterScale; // bilinear support (1.0) scaled by the reduction factor
  const stride = Math.ceil(support) * 2 + 1;
  const bounds = new Int32Array(outSize);
  const counts = new Int32Array(outSize);
  const weights = new Int32Array(outSize * stride);
  const prekk = new Float64Array(stride);
  const inverseScale = 1 / filterScale;

  for (let xx = 0; xx < outSize; xx += 1) {
    const center = (xx + 0.5) * scale;
    let xmin = Math.trunc(center - support + 0.5);
    if (xmin < 0) xmin = 0;
    let xmax = Math.trunc(center + support + 0.5);
    if (xmax > inSize) xmax = inSize;
    xmax -= xmin;
    let total = 0;
    for (let x = 0; x < xmax; x += 1) {
      const w = bilinearFilter((x + xmin - center + 0.5) * inverseScale);
      prekk[x] = w;
      total += w;
    }
    const base = xx * stride;
    for (let x = 0; x < xmax; x += 1) {
      const normalized = total !== 0 ? prekk[x] / total : prekk[x];
      weights[base + x] = normalized < 0 ? Math.trunc(-0.5 + normalized * ONE) : Math.trunc(0.5 + normalized * ONE);
    }
    bounds[xx] = xmin;
    counts[xx] = xmax;
  }
  return { bounds, counts, weights, stride };
}

/** Pillow's pass-order rule from ImagingResampleInner. */
export function pillowHorizontalFirst(inWidth: number, inHeight: number, outWidth: number, outHeight: number): boolean {
  const shrinkY = inHeight - outHeight;
  return !(shrinkY > 0 && shrinkY > (inWidth - outWidth) * 2);
}

function clip8(accumulator: number): number {
  // Accumulators stay inside int32 (255 * 2^22 + 2^21 < 2^31), so >> matches C's arithmetic shift.
  const value = accumulator >> PRECISION_BITS;
  return value < 0 ? 0 : value > 255 ? 255 : value;
}

/** Horizontally resamples one packed row (`channels` per pixel, alpha ignored) into packed RGB. */
function horizontalRow(
  source: ArrayLike<number>,
  sourceOffset: number,
  channels: number,
  coefficients: Coefficients,
  out: Uint8Array,
  outOffset: number,
  outWidth: number,
): void {
  const { bounds, counts, weights, stride } = coefficients;
  for (let ox = 0; ox < outWidth; ox += 1) {
    const taps = counts[ox];
    const base = ox * stride;
    let p = sourceOffset + bounds[ox] * channels;
    let r = HALF;
    let g = HALF;
    let b = HALF;
    for (let i = 0; i < taps; i += 1, p += channels) {
      const k = weights[base + i];
      r += source[p] * k;
      g += source[p + 1] * k;
      b += source[p + 2] * k;
    }
    const o = outOffset + ox * 3;
    out[o] = clip8(r);
    out[o + 1] = clip8(g);
    out[o + 2] = clip8(b);
  }
}

/**
 * Sliding window of rows indexed by absolute row number. Rows are requested with a nondecreasing
 * window start, so a ring of Pillow's ksize rows always holds every row one output row needs.
 */
class RowRing {
  private readonly rows: Uint8Array[];
  private readonly rowIndex: Int32Array;
  private next = 0;
  private readonly produce: (y: number, into: Uint8Array) => void;

  constructor(capacity: number, rowBytes: number, produce: (y: number, into: Uint8Array) => void) {
    this.produce = produce;
    this.rows = Array.from({ length: capacity }, () => new Uint8Array(rowBytes));
    this.rowIndex = new Int32Array(capacity).fill(-1);
  }

  get(y: number): Uint8Array {
    while (this.next <= y) {
      const slot = this.next % this.rows.length;
      this.produce(this.next, this.rows[slot]);
      this.rowIndex[slot] = this.next;
      this.next += 1;
    }
    const slot = y % this.rows.length;
    if (this.rowIndex[slot] !== y) throw new Error(`Resample row ${y} left the sliding window.`);
    return this.rows[slot];
  }
}

/** Serves rows of a RowSource sequentially, reading `bandRows` rows per readRows call. */
class BandReader {
  private band: Uint8Array | Uint8ClampedArray | null = null;
  private bandStart = 0;
  private bandCount = 0;
  private readonly source: RowSource;
  private readonly bandRows: number;

  constructor(source: RowSource, bandRows: number) {
    this.source = source;
    this.bandRows = bandRows;
  }

  /** Copies source row `y` (packed, source channels) into `into`. */
  copyRow(y: number, into: Uint8Array): void {
    if (!this.band || y < this.bandStart || y >= this.bandStart + this.bandCount) {
      this.bandStart = y;
      this.bandCount = Math.min(this.bandRows, this.source.height - y);
      this.band = this.source.readRows(y, this.bandCount);
      if (this.band.length !== this.bandCount * this.source.width * this.source.channels) {
        throw new Error("Row source returned a band of unexpected size.");
      }
    }
    const rowBytes = this.source.width * this.source.channels;
    const start = (y - this.bandStart) * rowBytes;
    into.set(this.band.subarray(start, start + rowBytes));
  }

  release(): void {
    this.band = null;
  }
}

/** Default band budget: rows are read in bands of about this many bytes (at least the filter support). */
export const DEFAULT_BAND_BYTES = 4 * 1024 * 1024;

export function bandRowsFor(width: number, channels: number, verticalStride: number, bandBytes = DEFAULT_BAND_BYTES): number {
  return Math.max(1, verticalStride, Math.floor(bandBytes / (width * channels)));
}

/**
 * Banded Pillow BILINEAR resize. Peak extra memory is one source band, a ksize-row window, and the
 * output, instead of a full-frame copy. Returns packed RGB of `outWidth * outHeight * 3` bytes.
 */
export function pilBilinearResizeRows(source: RowSource, outWidth: number, outHeight: number, bandRows?: number): Uint8Array {
  const { width, height, channels } = source;
  if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width <= 0 || height <= 0) {
    throw new RangeError("Resample sizes must be positive integers.");
  }
  const horizontal = precomputeCoefficients(width, outWidth);
  const vertical = precomputeCoefficients(height, outHeight);
  const rows = bandRows ?? bandRowsFor(width, channels, vertical.stride);
  if (!Number.isSafeInteger(rows) || rows <= 0) throw new RangeError("Band rows must be a positive integer.");
  const reader = new BandReader(source, rows);
  const out = new Uint8Array(outWidth * outHeight * 3);

  if (pillowHorizontalFirst(width, height, outWidth, outHeight)) {
    // Horizontal pass on each source row once (in order), vertical pass from a window of those rows.
    const raw = new Uint8Array(width * channels);
    const window = new RowRing(vertical.stride, outWidth * 3, (y, into) => {
      reader.copyRow(y, raw);
      horizontalRow(raw, 0, channels, horizontal, into, 0, outWidth);
    });
    verticalPass(window, vertical, outWidth * 3, outHeight, (oy, row) => out.set(row, oy * outWidth * 3));
  } else {
    // Vertical pass over full-width source rows from a window, then horizontal on each result row.
    const rowBytes = width * channels;
    const window = new RowRing(vertical.stride, rowBytes, (y, into) => reader.copyRow(y, into));
    verticalPass(window, vertical, rowBytes, outHeight, (oy, row) => {
      horizontalRow(row, 0, channels, horizontal, out, oy * outWidth * 3, outWidth);
    });
  }
  reader.release();
  return out;
}

/**
 * Vertical pass: for each output row, combines the window rows bytewise. With `channels` = 4 the
 * alpha byte is still computed but ignored by the following horizontal pass.
 */
function verticalPass(
  window: RowRing,
  coefficients: Coefficients,
  rowBytes: number,
  outHeight: number,
  emit: (oy: number, row: Uint8Array) => void,
): void {
  const { bounds, counts, weights, stride } = coefficients;
  const result = new Uint8Array(rowBytes);
  const taps: Uint8Array[] = [];
  for (let oy = 0; oy < outHeight; oy += 1) {
    const ymin = bounds[oy];
    const count = counts[oy];
    const base = oy * stride;
    taps.length = count;
    for (let t = 0; t < count; t += 1) taps[t] = window.get(ymin + t);
    for (let i = 0; i < rowBytes; i += 1) {
      let sum = HALF;
      for (let t = 0; t < count; t += 1) sum += taps[t][i] * weights[base + t];
      result[i] = clip8(sum);
    }
    emit(oy, result);
  }
}

/** Banded resize of an in-memory frame (used by tests and callers that already hold the pixels). */
export function pilBilinearResize(
  source: Uint8Array | Uint8ClampedArray,
  width: number,
  height: number,
  channels: 3 | 4,
  outWidth: number,
  outHeight: number,
  bandRows?: number,
): Uint8Array {
  if (source.length !== width * height * channels) throw new RangeError("Resample source length does not match its dimensions.");
  const rowBytes = width * channels;
  return pilBilinearResizeRows({
    width,
    height,
    channels,
    readRows: (y, count) => source.subarray(y * rowBytes, (y + count) * rowBytes),
  }, outWidth, outHeight, bandRows);
}

/**
 * Straightforward full-frame two-pass reference (holds whole intermediate images). Kept as the
 * readable specification that the banded implementation is tested against.
 */
export function pilBilinearResizeFullFrame(
  source: Uint8Array | Uint8ClampedArray,
  width: number,
  height: number,
  channels: 3 | 4,
  outWidth: number,
  outHeight: number,
): Uint8Array {
  if (source.length !== width * height * channels) throw new RangeError("Resample source length does not match its dimensions.");
  const rgb = new Uint8Array(width * height * 3);
  for (let p = 0, q = 0; q < rgb.length; p += channels, q += 3) {
    rgb[q] = source[p];
    rgb[q + 1] = source[p + 1];
    rgb[q + 2] = source[p + 2];
  }
  const horizontalPass = (input: Uint8Array, w: number, h: number, ow: number): Uint8Array => {
    const coefficients = precomputeCoefficients(w, ow);
    const result = new Uint8Array(ow * h * 3);
    for (let y = 0; y < h; y += 1) horizontalRow(input, y * w * 3, 3, coefficients, result, y * ow * 3, ow);
    return result;
  };
  const verticalFull = (input: Uint8Array, w: number, h: number, oh: number): Uint8Array => {
    const { bounds, counts, weights, stride } = precomputeCoefficients(h, oh);
    const rowBytes = w * 3;
    const result = new Uint8Array(rowBytes * oh);
    for (let oy = 0; oy < oh; oy += 1) {
      for (let i = 0; i < rowBytes; i += 1) {
        let sum = HALF;
        for (let t = 0; t < counts[oy]; t += 1) sum += input[(bounds[oy] + t) * rowBytes + i] * weights[oy * stride + t];
        result[oy * rowBytes + i] = clip8(sum);
      }
    }
    return result;
  };
  return pillowHorizontalFirst(width, height, outWidth, outHeight)
    ? verticalFull(horizontalPass(rgb, width, height, outWidth), outWidth, height, outHeight)
    : horizontalPass(verticalFull(rgb, width, height, outHeight), width, outHeight, outWidth);
}
