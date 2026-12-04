import type { InferenceSession } from "onnxruntime-web";

export type RuntimeFeeds = Parameters<InferenceSession["run"]>[0];
export type RuntimeOutputs = Awaited<ReturnType<InferenceSession["run"]>>;
export type RuntimeTensor = RuntimeFeeds[string];
export type FloatTensorFactory = (data: Float32Array, dims: number[]) => RuntimeTensor;

export type ExecutionProvider = "webgpu" | "wasm";

export interface TensorMetadata {
  names: readonly string[];
  details: readonly unknown[];
}

export interface LoadedModelMetadata {
  provider: ExecutionProvider;
  inputs: TensorMetadata;
  outputs: TensorMetadata;
}

export interface InferenceProvider {
  readonly provider: ExecutionProvider;
  readonly metadata: LoadedModelMetadata;
  createFloatTensor: FloatTensorFactory;
  run(feeds: RuntimeFeeds): Promise<RuntimeOutputs>;
  close(): Promise<void>;
}

export interface GenericCocoSegmentationDetection {
  segmentation: number[][];
  bbox: [number, number, number, number];
  bounding_box: { x: number; y: number; width: number; height: number };
  polygon: Array<{ x: number; y: number }>;
  score: number;
  category_id: number;
  category_name: string;
  area: number;
  iscrowd: 0 | 1;
}

export interface ImageGeometryTransform {
  originalWidth: number;
  originalHeight: number;
  inputWidth: number;
  inputHeight: number;
  resizedWidth: number;
  resizedHeight: number;
  paddingLeft: number;
  paddingTop: number;
  scaleX: number;
  scaleY: number;
}

export interface DecodedSegmentationCandidate {
  polygons: Array<Array<{ x: number; y: number }>>;
  score: number;
  categoryId: number;
  categoryName: string;
  iscrowd: 0 | 1;
}

export interface PreparedImageInput {
  feeds: RuntimeFeeds;
  geometry: ImageGeometryTransform;
}

export interface ImageInferenceContract {
  preprocess(image: HTMLImageElement, inputs: TensorMetadata, createTensor: FloatTensorFactory): Promise<PreparedImageInput>;
  decode(
    outputs: RuntimeOutputs,
    metadata: TensorMetadata,
    geometry: ImageGeometryTransform,
  ): DecodedSegmentationCandidate[];
}

export interface RawOutputSummary {
  name: string;
  type: string;
  shape: number[];
  elementCount: number;
  sample: Array<number | string>;
}

export interface ProviderLoadResult {
  provider: InferenceProvider;
  webgpuAvailable: boolean;
  fallbackReason?: string;
}

interface WebGpuApi {
    requestAdapter(): Promise<unknown | null>;
}

export async function loadInferenceProvider(modelBytes: Uint8Array): Promise<ProviderLoadResult> {
  const gpu = (navigator as unknown as { gpu?: WebGpuApi }).gpu;
  if (!gpu) {
    return {
      provider: await createSession("wasm", modelBytes),
      webgpuAvailable: false,
      fallbackReason: "WebGPU is not exposed by this browser; loaded the WASM session.",
    };
  }

  let adapter: unknown | null;
  try {
    adapter = await gpu.requestAdapter();
  } catch {
    adapter = null;
  }

  if (!adapter) {
    return {
      provider: await createSession("wasm", modelBytes),
      webgpuAvailable: false,
      fallbackReason: "WebGPU is present but no adapter is available; loaded the WASM session.",
    };
  }

  try {
    return {
      provider: await createSession("webgpu", modelBytes),
      webgpuAvailable: true,
    };
  } catch {
    return {
      provider: await createSession("wasm", modelBytes),
      webgpuAvailable: true,
      fallbackReason: "WebGPU session setup failed; loaded the WASM session.",
    };
  }
}

async function createSession(provider: ExecutionProvider, modelBytes: Uint8Array): Promise<InferenceProvider> {
  try {
    const runtime = provider === "webgpu"
      ? await import("onnxruntime-web/webgpu")
      : await import("onnxruntime-web");
    const session = await runtime.InferenceSession.create(modelBytes, {
      executionProviders: [provider],
    });
    return wrapSession(provider, session, (data, dims) => new runtime.Tensor("float32", data, dims));
  } catch {
    throw new Error(`Could not create an ONNX Runtime ${provider.toUpperCase()} session.`);
  }
}

function wrapSession(provider: ExecutionProvider, session: InferenceSession, createFloatTensor: FloatTensorFactory): InferenceProvider {
  const metadata: LoadedModelMetadata = {
    provider,
    inputs: { names: session.inputNames, details: session.inputMetadata },
    outputs: { names: session.outputNames, details: session.outputMetadata },
  };

  return {
    provider,
    metadata,
    createFloatTensor,
    run: (feeds) => session.run(feeds),
    close: () => session.release(),
  };
}

export function summarizeRawOutputs(outputs: RuntimeOutputs): RawOutputSummary[] {
  return Object.entries(outputs).map(([name, value]) => {
    const tensor = value as unknown as { type?: unknown; dims?: unknown; data?: unknown };
    if (!Array.isArray(tensor.dims) || !tensor.dims.every(isNonNegativeInteger)) {
      throw new Error(`Output "${name}" did not report a valid tensor shape.`);
    }

    const shape = tensor.dims as number[];
    const elementCount = shape.reduce((count, dimension) => count * dimension, 1);
    if (!Number.isSafeInteger(elementCount) || !isArrayLike(tensor.data) || tensor.data.length !== elementCount) {
      throw new Error(`Output "${name}" data length does not match its reported shape.`);
    }

    return {
      name,
      type: typeof tensor.type === "string" ? tensor.type : "unknown",
      shape,
      elementCount,
      sample: Array.from(tensor.data).slice(0, 12).map((item) => typeof item === "string" ? item : Number(item)),
    };
  });
}

export function restoreCocoSegmentation(
  candidates: readonly DecodedSegmentationCandidate[],
  transform: ImageGeometryTransform,
): GenericCocoSegmentationDetection[] {
  validateTransform(transform);
  return candidates.map((candidate, index) => {
    if (!Number.isFinite(candidate.score) || candidate.score < 0 || candidate.score > 1 || !Number.isSafeInteger(candidate.categoryId) || candidate.categoryId < 0) {
      throw new Error(`Decoded candidate ${index + 1} has invalid confidence or category metadata.`);
    }
    if (!candidate.polygons.length || candidate.polygons.some((polygon) => polygon.length < 3)) throw new Error(`Decoded candidate ${index + 1} has fewer than three polygon points.`);

    const restoredPolygons = candidate.polygons.map((polygon) => polygon.map(({ x, y }) => {
      if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error(`Decoded candidate ${index + 1} contains a non-finite point.`);
      if (x < 0 || y < 0 || x > transform.inputWidth || y > transform.inputHeight) throw new Error(`Decoded candidate ${index + 1} has out-of-input bounds geometry.`);
      // Ultralytics scale_coords clips mask contours to original image edges after removing letterbox padding.
      const point = {
        x: clamp((x - transform.paddingLeft) / transform.scaleX, 0, transform.originalWidth),
        y: clamp((y - transform.paddingTop) / transform.scaleY, 0, transform.originalHeight),
      };
      if (!Number.isFinite(point.x) || !Number.isFinite(point.y) || point.x < 0 || point.y < 0 || point.x > transform.originalWidth || point.y > transform.originalHeight) {
        throw new Error(`Decoded candidate ${index + 1} has out-of-bounds restored geometry.`);
      }
      return point;
    }));
    const area = restoredPolygons.reduce((sum, polygon) => sum + polygonArea(polygon), 0);
    if (area <= 0) throw new Error(`Decoded candidate ${index + 1} collapses after restoring page coordinates.`);

    const allPoints = restoredPolygons.flat();
    const xs = allPoints.map((point) => point.x);
    const ys = allPoints.map((point) => point.y);
    const minX = Math.min(...xs);
    const minY = Math.min(...ys);
    const maxX = Math.max(...xs);
    const maxY = Math.max(...ys);
    const mainPolygon = reducePolygon(restoredPolygons[0], 100);
    if (mainPolygon.length < 3) throw new Error(`Decoded candidate ${index + 1} polygon simplification collapsed below three vertices.`);
    const normalizedPolygon = mainPolygon.map(({ x, y }) => ({ x: x / transform.originalWidth, y: y / transform.originalHeight }));
    const normalizedBox = { x: minX / transform.originalWidth, y: minY / transform.originalHeight, width: (maxX - minX) / transform.originalWidth, height: (maxY - minY) / transform.originalHeight };
    const geometryValues = [...normalizedPolygon.flatMap((point) => [point.x, point.y]), normalizedBox.x, normalizedBox.y, normalizedBox.width, normalizedBox.height];
    if (!geometryValues.every(Number.isFinite) || geometryValues.some((value) => value < 0 || value > 1)
        || normalizedBox.width <= 0 || normalizedBox.height <= 0 || normalizedPolygon.length < 3) {
      throw new Error(`Decoded candidate ${index + 1} has invalid normalized Panel Reader geometry.`);
    }
    return {
      segmentation: restoredPolygons.map((polygon) => reducePolygon(polygon, 100).flatMap((point) => [point.x, point.y])),
      bbox: [minX, minY, maxX - minX, maxY - minY],
      bounding_box: normalizedBox,
      polygon: normalizedPolygon,
      score: candidate.score,
      category_id: candidate.categoryId,
      category_name: candidate.categoryName,
      area,
      iscrowd: candidate.iscrowd,
    };
  });
}

function reducePolygon(points: readonly { x: number; y: number }[], maximum: number): Array<{ x: number; y: number }> {
  if (points.length <= maximum) return [...points];
  let low = 0;
  let high = Math.hypot(...[...points].reduce((bounds, point) => [Math.min(bounds[0], point.x), Math.min(bounds[1], point.y), Math.max(bounds[2], point.x), Math.max(bounds[3], point.y)], [Infinity, Infinity, -Infinity, -Infinity] as number[]));
  let best = [...points];
  for (let step = 0; step < 32; step += 1) {
    const tolerance = (low + high) / 2;
    const candidate = simplifyClosedRdp(points, tolerance);
    if (candidate.length > maximum) low = tolerance;
    else { if (candidate.length >= 3) best = candidate; high = tolerance; }
  }
  if (best.length <= maximum) return best;
  const lengths = points.map((point, index) => Math.hypot(points[(index + 1) % points.length].x - point.x, points[(index + 1) % points.length].y - point.y));
  const perimeter = lengths.reduce((sum, length) => sum + length, 0);
  if (!Number.isFinite(perimeter) || perimeter <= 0) throw new Error("Cannot reduce a degenerate segmentation polygon.");
  const sampled: Array<{ x: number; y: number }> = [];
  for (let index = 0; index < maximum; index += 1) {
    let distance = perimeter * index / maximum;
    let edge = 0;
    while (edge < lengths.length - 1 && distance > lengths[edge]) distance -= lengths[edge++];
    const start = points[edge]; const end = points[(edge + 1) % points.length];
    const ratio = lengths[edge] === 0 ? 0 : distance / lengths[edge];
    sampled.push({ x: start.x + (end.x - start.x) * ratio, y: start.y + (end.y - start.y) * ratio });
  }
  return sampled;
}

function simplifyClosedRdp(points: readonly { x: number; y: number }[], tolerance: number): Array<{ x: number; y: number }> {
  // Split the ring at its farthest pair so deterministic RDP preserves the major corners.
  const farthestFrom = (origin: { x: number; y: number }): number => {
    let best = 0; let distanceBest = -1;
    points.forEach((point, index) => {
      const distance = (point.x - origin.x) ** 2 + (point.y - origin.y) ** 2;
      if (distance > distanceBest) { best = index; distanceBest = distance; }
    });
    return best;
  };
  const a = farthestFrom(points[0]);
  const b = farthestFrom(points[a]);
  const first = circularPath(points, a, b);
  const second = circularPath(points, b, a);
  const left = rdp(first, tolerance);
  const right = rdp(second, tolerance);
  return [...left.slice(0, -1), ...right.slice(0, -1)];
}

function circularPath(points: readonly { x: number; y: number }[], start: number, end: number): Array<{ x: number; y: number }> {
  const result = [points[start]];
  while (start !== end) { start = (start + 1) % points.length; result.push(points[start]); }
  return result;
}

function rdp(points: readonly { x: number; y: number }[], tolerance: number): Array<{ x: number; y: number }> {
  if (points.length <= 2) return [...points];
  let farthest = tolerance * tolerance; let split = -1;
  const first = points[0]; const last = points[points.length - 1];
  for (let index = 1; index < points.length - 1; index += 1) {
    const distance = segmentDistanceSquared(points[index], first, last);
    if (distance > farthest) { farthest = distance; split = index; }
  }
  if (split < 0) return [first, last];
  return [...rdp(points.slice(0, split + 1), tolerance).slice(0, -1), ...rdp(points.slice(split), tolerance)];
}

function segmentDistanceSquared(point: { x: number; y: number }, start: { x: number; y: number }, end: { x: number; y: number }): number {
  const dx = end.x - start.x; const dy = end.y - start.y;
  const length = dx * dx + dy * dy;
  const t = length === 0 ? 0 : clamp(((point.x - start.x) * dx + (point.y - start.y) * dy) / length, 0, 1);
  return (point.x - start.x - t * dx) ** 2 + (point.y - start.y - t * dy) ** 2;
}

function validateTransform(transform: ImageGeometryTransform): void {
  const positive = [transform.originalWidth, transform.originalHeight, transform.inputWidth, transform.inputHeight, transform.resizedWidth, transform.resizedHeight, transform.scaleX, transform.scaleY];
  if (!positive.every((value) => Number.isFinite(value) && value > 0)
      || !Number.isFinite(transform.paddingLeft) || transform.paddingLeft < 0
      || !Number.isFinite(transform.paddingTop) || transform.paddingTop < 0
      || transform.paddingLeft + transform.resizedWidth > transform.inputWidth
      || transform.paddingTop + transform.resizedHeight > transform.inputHeight
      || Math.abs(transform.scaleX - Math.min(transform.inputWidth / transform.originalWidth, transform.inputHeight / transform.originalHeight)) > 1e-6
      || Math.abs(transform.scaleX - transform.scaleY) > 1e-6) {
    throw new Error("Image preprocessing returned an invalid geometry transform.");
  }
}

function polygonArea(polygon: readonly { x: number; y: number }[]): number {
  let twiceArea = 0;
  for (let index = 0; index < polygon.length; index += 1) {
    const current = polygon[index];
    const next = polygon[(index + 1) % polygon.length];
    twiceArea += current.x * next.y - next.x * current.y;
  }
  return Math.abs(twiceArea) / 2;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function isNonNegativeInteger(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0;
}

function isArrayLike(value: unknown): value is ArrayLike<unknown> {
  return value !== null && typeof value === "object" && Number.isSafeInteger((value as { length?: unknown }).length);
}
