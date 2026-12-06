/**
 * Box-only decode of the C1 YOLO-seg `output0` (design D4: the mask path is not shipped).
 * Exact port of the locked `decode_output0` + `nms` + `scale_boxes` in
 * `ai-service/scripts/predict_yolo_seg_onnx.py` and `harness_detection` in `panel_predict_common.py`.
 *
 * `output0` is [1, 4 + 1 + numMasks, anchors], channel-major (`data[c * anchors + i]`):
 * cx, cy, w, h in letterboxed model-input pixels, one already-sigmoid class score, mask coefficients.
 *
 * Coordinate spaces: letterboxed input pixels (inputSize^2) -> source page pixels (`scale_boxes`,
 * clipped) -> normalized page coordinates (divide by the page width/height, clamp to [0, 1]).
 * Output boxes are normalized top-left x, y, width, height, like the RF-DETR decoder.
 *
 * Numeric details that matter for parity:
 * - The threshold compare is float32: NumPy 2 compares a float32 array with a Python float in
 *   float32 (NEP 50), so a score equal to float32(threshold) is rejected. Hence `Math.fround`.
 * - Box math, IoU and scale_boxes run in float64 (JavaScript numbers), as `astype(np.float64)`.
 * - Sorting is stable by descending score (ties keep ascending anchor index); greedy NMS drops a
 *   box only when IoU > iou (so exactly iou is kept), with the union > 0 guard.
 * - scale_boxes uses the unrounded gain and pad = round_half_even(free / 2 - 0.1).
 */
import type { NormalizedRfdetrPanelBox } from "./geometry";
import { pythonRound } from "./letterbox";

export interface YoloTensor {
  data: Float32Array;
  dims: number[];
}

export interface YoloSegLayout {
  /** Model input side S (the letterbox is S x S). C1: 1024. */
  inputSize: number;
  /** Number of anchors N. C1: 21504. */
  anchors: number;
  /** Mask coefficients per anchor. C1: 32. */
  numMasks: number;
}

export interface YoloDecodeSettings {
  /** Keep anchors whose score is strictly greater than this (float32 compare). C1: 0.6. */
  threshold: number;
  /** NMS drops boxes with IoU strictly greater than this. C1: 0.7. */
  iou: number;
  /** Maximum detections after NMS. C1: 300. */
  maxDet: number;
  /** Ultralytics max_nms: candidates kept before NMS. Default 30,000. */
  preNmsTop?: number;
}

export const YOLO_MAX_NMS = 30_000;

function positiveInteger(value: number, name: string): void {
  if (!Number.isSafeInteger(value) || value <= 0) throw new RangeError(`${name} must be a positive integer.`);
}

function validate(output0: YoloTensor, layout: YoloSegLayout, settings: YoloDecodeSettings, pageWidth: number, pageHeight: number): void {
  positiveInteger(layout?.inputSize, "YOLO input size");
  positiveInteger(layout?.anchors, "YOLO anchor count");
  if (!Number.isSafeInteger(layout.numMasks) || layout.numMasks < 0) throw new RangeError("YOLO mask count must be a non-negative integer.");
  positiveInteger(pageWidth, "Page width");
  positiveInteger(pageHeight, "Page height");
  const { threshold, iou, maxDet } = settings ?? ({} as YoloDecodeSettings);
  if (!(Number.isFinite(threshold) && threshold >= 0 && threshold < 1)) throw new RangeError("YOLO threshold must be in [0, 1).");
  if (!(Number.isFinite(iou) && iou > 0 && iou <= 1)) throw new RangeError("YOLO NMS IoU must be in (0, 1].");
  positiveInteger(maxDet, "YOLO max_det");
  positiveInteger(settings.preNmsTop ?? YOLO_MAX_NMS, "YOLO pre-NMS top");

  const shape = [1, 4 + 1 + layout.numMasks, layout.anchors];
  if (!output0 || !(output0.data instanceof Float32Array) || !Array.isArray(output0.dims) || output0.dims.length !== 3
      || output0.dims.some((dimension, index) => dimension !== shape[index]) || output0.data.length !== shape[0] * shape[1] * shape[2]) {
    throw new Error(`YOLO output0 must be FP32 ${JSON.stringify(shape)}.`);
  }
  const { data } = output0;
  for (let index = 0; index < data.length; index += 1) {
    if (!Number.isFinite(data[index])) throw new Error(`YOLO output0 has a non-finite value at ${index}.`);
  }
}

/** IoU of two xyxy boxes, the locked `box_iou_one_to_many` for one pair. */
function boxIou(boxes: Float64Array, a: number, b: number): number {
  const ax1 = boxes[a * 4], ay1 = boxes[a * 4 + 1], ax2 = boxes[a * 4 + 2], ay2 = boxes[a * 4 + 3];
  const bx1 = boxes[b * 4], by1 = boxes[b * 4 + 1], bx2 = boxes[b * 4 + 2], by2 = boxes[b * 4 + 3];
  const ix = Math.max(Math.min(ax2, bx2) - Math.max(ax1, bx1), 0);
  const iy = Math.max(Math.min(ay2, by2) - Math.max(ay1, by1), 0);
  const inter = ix * iy;
  const union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter;
  return union > 0 ? inter / union : 0;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function decodeYoloSegBoxes(
  output0: YoloTensor,
  layout: YoloSegLayout,
  settings: YoloDecodeSettings,
  pageWidth: number,
  pageHeight: number,
): NormalizedRfdetrPanelBox[] {
  validate(output0, layout, settings, pageWidth, pageHeight);
  const { data } = output0;
  const anchors = layout.anchors;
  const threshold = Math.fround(settings.threshold);

  // 1. Strict float32 threshold; anchors in ascending index order.
  const candidates: number[] = [];
  for (let i = 0; i < anchors; i += 1) {
    if (data[4 * anchors + i] > threshold) candidates.push(i);
  }
  if (candidates.length === 0) return [];

  // 2. Stable sort by descending score, keep the top preNmsTop; xywh -> xyxy in float64.
  candidates.sort((a, b) => data[4 * anchors + b] - data[4 * anchors + a] || a - b);
  const count = Math.min(candidates.length, settings.preNmsTop ?? YOLO_MAX_NMS);
  const boxes = new Float64Array(count * 4);
  const scores = new Float64Array(count);
  for (let k = 0; k < count; k += 1) {
    const i = candidates[k];
    const cx = data[i], cy = data[anchors + i], w = data[2 * anchors + i], h = data[3 * anchors + i];
    boxes[k * 4] = cx - w / 2;
    boxes[k * 4 + 1] = cy - h / 2;
    boxes[k * 4 + 2] = cx + w / 2;
    boxes[k * 4 + 3] = cy + h / 2;
    scores[k] = data[4 * anchors + i];
  }

  // 3. Greedy NMS in score order (already sorted), suppress IoU > iou, then max_det.
  const suppressed = new Uint8Array(count);
  const keep: number[] = [];
  for (let k = 0; k < count && keep.length < settings.maxDet; k += 1) {
    if (suppressed[k]) continue;
    keep.push(k);
    for (let j = k + 1; j < count; j += 1) {
      if (!suppressed[j] && boxIou(boxes, k, j) > settings.iou) suppressed[j] = 1;
    }
  }

  // 4. scale_boxes + clip to source pixels, then normalize, clamp and drop empty boxes.
  const size = layout.inputSize;
  const gain = Math.min(size / pageHeight, size / pageWidth);
  const padX = pythonRound((size - pageWidth * gain) / 2 - 0.1);
  const padY = pythonRound((size - pageHeight * gain) / 2 - 0.1);
  const result: NormalizedRfdetrPanelBox[] = [];
  for (const k of keep) {
    const x1 = clamp((boxes[k * 4] - padX) / gain, 0, pageWidth);
    const y1 = clamp((boxes[k * 4 + 1] - padY) / gain, 0, pageHeight);
    const x2 = clamp((boxes[k * 4 + 2] - padX) / gain, 0, pageWidth);
    const y2 = clamp((boxes[k * 4 + 3] - padY) / gain, 0, pageHeight);
    const left = clamp(x1 / pageWidth, 0, 1);
    const top = clamp(y1 / pageHeight, 0, 1);
    const right = clamp(x2 / pageWidth, 0, 1);
    const bottom = clamp(y2 / pageHeight, 0, 1);
    if (!(right > left && bottom > top)) continue;
    result.push({ x: left, y: top, width: right - left, height: bottom - top, confidence: clamp(scores[k], 0, 1) });
  }
  // Already in descending score order (stable), matching the locked `detections.sort(key=-score)`.
  return result;
}
