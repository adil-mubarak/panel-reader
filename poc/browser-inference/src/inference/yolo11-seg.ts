import type { ImageInferenceContract, ImageGeometryTransform, RuntimeOutputs } from "./provider";
import { COCO_CLASSES, YOLO_INPUT, YOLO_OUTPUTS, assertYoloOutputMetadata } from "./yolo11-seg-manifest";

const CONFIDENCE = 0.25;
const IOU = 0.7;
const MAX_DETECTIONS = 300;
const CANDIDATES = 8400;
const PROTO_SIZE = 160;
const MASK_CHANNELS = 32;
const MODEL_SIZE = 640;

type Detection = { x1: number; y1: number; x2: number; y2: number; score: number; categoryId: number; coeffs: Float32Array };

export const yolo11SegContract: ImageInferenceContract = {
  async preprocess(image, inputs, createTensor) {
    if (inputs.names.length !== 1 || inputs.names[0] !== YOLO_INPUT.name) throw new Error("Pinned YOLO11-seg input name mismatch.");
    const width = image.naturalWidth;
    const height = image.naturalHeight;
    const ratio = Math.min(MODEL_SIZE / height, MODEL_SIZE / width);
    const resizedWidth = roundEven(width * ratio);
    const resizedHeight = roundEven(height * ratio);
    const padX = (MODEL_SIZE - resizedWidth) / 2;
    const padY = (MODEL_SIZE - resizedHeight) / 2;
    const paddingLeft = Math.round(padX - 0.1);
    const paddingTop = Math.round(padY - 0.1);

    const sourceCanvas = document.createElement("canvas");
    sourceCanvas.width = width;
    sourceCanvas.height = height;
    const sourceContext = sourceCanvas.getContext("2d", { willReadFrequently: true });
    if (!sourceContext) throw new Error("Could not create a local image preprocessing canvas.");
    sourceContext.drawImage(image, 0, 0, width, height);
    const source = sourceContext.getImageData(0, 0, width, height).data;
    const planar = new Float32Array(3 * MODEL_SIZE * MODEL_SIZE);
    planar.fill(114 / 255);
    const plane = MODEL_SIZE * MODEL_SIZE;

    for (let dy = 0; dy < resizedHeight; dy += 1) {
      const fy = clamp((dy + 0.5) * height / resizedHeight - 0.5, 0, height - 1);
      const y0 = Math.floor(fy);
      const y1 = Math.min(y0 + 1, height - 1);
      const wy = fy - y0;
      const outY = dy + paddingTop;
      for (let dx = 0; dx < resizedWidth; dx += 1) {
        const fx = clamp((dx + 0.5) * width / resizedWidth - 0.5, 0, width - 1);
        const x0 = Math.floor(fx);
        const x1 = Math.min(x0 + 1, width - 1);
        const wx = fx - x0;
        const outIndex = outY * MODEL_SIZE + dx + paddingLeft;
        const i00 = (y0 * width + x0) * 4;
        const i01 = (y0 * width + x1) * 4;
        const i10 = (y1 * width + x0) * 4;
        const i11 = (y1 * width + x1) * 4;
        for (let channel = 0; channel < 3; channel += 1) {
          const top = source[i00 + channel] * (1 - wx) + source[i01 + channel] * wx;
          const bottom = source[i10 + channel] * (1 - wx) + source[i11 + channel] * wx;
          const pixel = roundEven(top * (1 - wy) + bottom * wy);
          planar[channel * plane + outIndex] = pixel / 255;
        }
      }
    }
    const geometry: ImageGeometryTransform = {
      originalWidth: width, originalHeight: height, inputWidth: MODEL_SIZE, inputHeight: MODEL_SIZE,
      resizedWidth, resizedHeight, paddingLeft, paddingTop,
      // Ultralytics scale_coords restores with the common theoretical letterbox gain.
      scaleX: ratio, scaleY: ratio,
    };
    return { feeds: { [YOLO_INPUT.name]: createTensor(planar, [1, 3, MODEL_SIZE, MODEL_SIZE]) }, geometry };
  },
  decode(outputs, metadata, geometry) {
    assertYoloOutputMetadata(metadata);
    const raw = tensor(outputs, YOLO_OUTPUTS[0].name, YOLO_OUTPUTS[0].shape);
    const proto = tensor(outputs, YOLO_OUTPUTS[1].name, YOLO_OUTPUTS[1].shape);
    const data = raw.data as Float32Array;
    const detections: Detection[] = [];
    for (let anchor = 0; anchor < CANDIDATES; anchor += 1) {
      let categoryId = -1;
      let score = CONFIDENCE;
      for (let category = 0; category < COCO_CLASSES.length; category += 1) {
        const candidate = data[(category + 4) * CANDIDATES + anchor];
        if (!Number.isFinite(candidate)) throw new Error("YOLO11-seg output contains non-finite class scores.");
        if (candidate > score) { score = candidate; categoryId = category; }
      }
      if (categoryId < 0) continue;
      const cx = data[anchor]; const cy = data[CANDIDATES + anchor];
      const width = data[2 * CANDIDATES + anchor]; const height = data[3 * CANDIDATES + anchor];
      if (![cx, cy, width, height].every(Number.isFinite) || width <= 0 || height <= 0) continue;
      const coeffs = new Float32Array(MASK_CHANNELS);
      for (let channel = 0; channel < MASK_CHANNELS; channel += 1) {
        const value = data[(84 + channel) * CANDIDATES + anchor];
        if (!Number.isFinite(value)) throw new Error("YOLO11-seg output contains non-finite mask coefficients.");
        coeffs[channel] = value;
      }
      detections.push({ x1: cx - width / 2, y1: cy - height / 2, x2: cx + width / 2, y2: cy + height / 2, score, categoryId, coeffs });
    }
    const selected = nms(detections).slice(0, MAX_DETECTIONS);
    const protoData = proto.data as Float32Array;
    const decoded = [];
    for (const detection of selected) {
      const polygon = processOneMask(detection, protoData);
      if (!polygon.length) continue;
      decoded.push({ polygons: polygon, score: detection.score, categoryId: detection.categoryId, categoryName: COCO_CLASSES[detection.categoryId], iscrowd: 0 as const });
    }
    void geometry;
    return decoded;
  },
};

function tensor(outputs: RuntimeOutputs, name: string, shape: readonly number[]): { data: ArrayLike<number>; dims: number[]; type?: string } {
  const value = outputs[name] as unknown as { data?: unknown; dims?: unknown; type?: unknown } | undefined;
  if (!value || value.type !== "float32" || !Array.isArray(value.dims) || value.dims.length !== shape.length || value.dims.some((dimension, index) => dimension !== shape[index])) {
    throw new Error(`Inference output ${name} differs from the pinned YOLO11-seg shape ${JSON.stringify(shape)} float32.`);
  }
  const count = shape.reduce((product, dimension) => product * dimension, 1);
  if (!value.data || typeof (value.data as { length?: unknown }).length !== "number" || (value.data as ArrayLike<unknown>).length !== count) throw new Error(`Inference output ${name} has an invalid data length.`);
  return value as { data: ArrayLike<number>; dims: number[]; type?: string };
}

function nms(input: Detection[]): Detection[] {
  input.sort((a, b) => b.score - a.score);
  const kept: Detection[] = [];
  for (const candidate of input) {
    if (kept.some((prior) => prior.categoryId === candidate.categoryId && boxIou(prior, candidate) > IOU)) continue;
    kept.push(candidate);
    if (kept.length >= MAX_DETECTIONS) break;
  }
  return kept;
}

function boxIou(a: Detection, b: Detection): number {
  const width = Math.max(0, Math.min(a.x2, b.x2) - Math.max(a.x1, b.x1));
  const height = Math.max(0, Math.min(a.y2, b.y2) - Math.max(a.y1, b.y1));
  const intersection = width * height;
  const areaA = Math.max(0, a.x2 - a.x1) * Math.max(0, a.y2 - a.y1);
  const areaB = Math.max(0, b.x2 - b.x1) * Math.max(0, b.y2 - b.y1);
  return intersection / (areaA + areaB - intersection + Number.EPSILON);
}

function processOneMask(detection: Detection, prototypes: Float32Array): Array<Array<{ x: number; y: number }>> {
  const logits = new Float32Array(PROTO_SIZE * PROTO_SIZE);
  const cropX1 = detection.x1 * PROTO_SIZE / MODEL_SIZE;
  const cropY1 = detection.y1 * PROTO_SIZE / MODEL_SIZE;
  const cropX2 = detection.x2 * PROTO_SIZE / MODEL_SIZE;
  const cropY2 = detection.y2 * PROTO_SIZE / MODEL_SIZE;
  // Ultralytics crop_mask semantics: prototype integer coordinates >= start and < end.
  for (let y = 0; y < PROTO_SIZE; y += 1) for (let x = 0; x < PROTO_SIZE; x += 1) {
    if (!(y >= cropY1 && y < cropY2 && x >= cropX1 && x < cropX2)) continue;
    let sum = 0;
    for (let channel = 0; channel < MASK_CHANNELS; channel += 1) sum = Math.fround(sum + Math.fround(detection.coeffs[channel] * prototypes[channel * PROTO_SIZE * PROTO_SIZE + y * PROTO_SIZE + x]));
    logits[y * PROTO_SIZE + x] = sum;
  }
  const mask = new Uint8Array(MODEL_SIZE * MODEL_SIZE);
  let any = false;
  // PyTorch bilinear interpolate, align_corners=False, then gt(0).
  for (let y = 0; y < MODEL_SIZE; y += 1) {
    const sy = clamp((y + 0.5) * PROTO_SIZE / MODEL_SIZE - 0.5, 0, PROTO_SIZE - 1);
    const py0 = Math.floor(sy); const py1 = Math.min(py0 + 1, PROTO_SIZE - 1); const wy = sy - py0;
    for (let x = 0; x < MODEL_SIZE; x += 1) {
      const sx = clamp((x + 0.5) * PROTO_SIZE / MODEL_SIZE - 0.5, 0, PROTO_SIZE - 1);
      const px0 = Math.floor(sx); const px1 = Math.min(px0 + 1, PROTO_SIZE - 1); const wx = sx - px0;
      const value = (logits[py0 * PROTO_SIZE + px0] * (1 - wx) + logits[py0 * PROTO_SIZE + px1] * wx) * (1 - wy)
        + (logits[py1 * PROTO_SIZE + px0] * (1 - wx) + logits[py1 * PROTO_SIZE + px1] * wx) * wy;
      const inside = value > 0;
      if (inside) { mask[y * MODEL_SIZE + x] = 1; any = true; }
    }
  }
  return any ? outerContours(mask) : [];
}

function outerContours(mask: Uint8Array): Array<Array<{ x: number; y: number }>> {
  const edges = new Map<string, Array<[number, number]>>();
  const add = (x: number, y: number, nx: number, ny: number) => {
    const key = `${x},${y}`;
    const list = edges.get(key) ?? [];
    list.push([nx, ny]); edges.set(key, list);
  };
  for (let y = 0; y < MODEL_SIZE; y += 1) for (let x = 0; x < MODEL_SIZE; x += 1) {
    if (!mask[y * MODEL_SIZE + x]) continue;
    if (y === 0 || !mask[(y - 1) * MODEL_SIZE + x]) add(x, y, x + 1, y);
    if (x === MODEL_SIZE - 1 || !mask[y * MODEL_SIZE + x + 1]) add(x + 1, y, x + 1, y + 1);
    if (y === MODEL_SIZE - 1 || !mask[(y + 1) * MODEL_SIZE + x]) add(x + 1, y + 1, x, y + 1);
    if (x === 0 || !mask[y * MODEL_SIZE + x - 1]) add(x, y + 1, x, y);
  }
  // Empty predictions do not exercise this contour path, so parity remains empirically unvalidated.
  const polygons: Array<{ x: number; y: number }[]> = [];
  while (edges.size) {
    const [key] = edges.keys();
    const [sx, sy] = key.split(",").map(Number);
    const points: Array<{ x: number; y: number }> = [{ x: sx, y: sy }];
    let x = sx; let y = sy; let guard = 0;
    while (guard++ <= MODEL_SIZE * MODEL_SIZE * 4) {
      const list = edges.get(`${x},${y}`);
      if (!list?.length) break;
      const [nx, ny] = list.pop()!;
      if (!list.length) edges.delete(`${x},${y}`);
      x = nx; y = ny;
      if (x === sx && y === sy) break;
      points.push({ x, y });
    }
    if (x === sx && y === sy && points.length >= 3) {
      const simplified = points.filter((point, index) => {
        const previous = points[(index + points.length - 1) % points.length];
        const next = points[(index + 1) % points.length];
        return (point.x - previous.x) * (next.y - point.y) !== (point.y - previous.y) * (next.x - point.x);
      });
      if (simplified.length >= 3 && signedArea(simplified) > 0) polygons.push(simplified);
    }
  }
  polygons.sort((a, b) => Math.abs(signedArea(b)) - Math.abs(signedArea(a)));
  return polygons;
}

function signedArea(points: readonly { x: number; y: number }[]): number {
  let area = 0;
  for (let i = 0; i < points.length; i += 1) { const a = points[i]; const b = points[(i + 1) % points.length]; area += a.x * b.y - b.x * a.y; }
  return area / 2;
}

function roundEven(value: number): number {
  const floor = Math.floor(value); const fraction = value - floor;
  if (fraction < 0.5) return floor;
  if (fraction > 0.5) return floor + 1;
  return floor % 2 === 0 ? floor : floor + 1;
}

function clamp(value: number, minimum: number, maximum: number): number { return Math.min(maximum, Math.max(minimum, value)); }
