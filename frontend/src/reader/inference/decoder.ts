import type { NormalizedRfdetrPanelBox } from "./geometry";
import { PANEL_CLASS_INDEX, PANEL_CONFIDENCE_THRESHOLD } from "./manifest";

export interface RfdetrTensor {
  data: Float32Array;
  dims: number[];
}

export function decodeRfdetrPanelTensors(dets: RfdetrTensor, labels: RfdetrTensor): NormalizedRfdetrPanelBox[] {
  assertTensor(dets, [1, 300, 4], "dets");
  assertTensor(labels, [1, 300, 5], "labels");
  assertFinite(dets.data, "dets");
  assertFinite(labels.data, "labels");

  const candidates: Array<NormalizedRfdetrPanelBox & { queryIndex: number }> = [];
  for (let queryIndex = 0; queryIndex < 300; queryIndex += 1) {
    const confidence = sigmoid(labels.data[queryIndex * 5 + PANEL_CLASS_INDEX]);
    if (confidence < PANEL_CONFIDENCE_THRESHOLD) continue;

    const centerX = dets.data[queryIndex * 4];
    const centerY = dets.data[queryIndex * 4 + 1];
    const width = dets.data[queryIndex * 4 + 2];
    const height = dets.data[queryIndex * 4 + 3];
    if (width <= 0 || height <= 0) continue;
    const left = clamp(centerX - width / 2, 0, 1);
    const top = clamp(centerY - height / 2, 0, 1);
    const right = clamp(centerX + width / 2, 0, 1);
    const bottom = clamp(centerY + height / 2, 0, 1);
    if (right <= left || bottom <= top) continue;
    candidates.push({ x: left, y: top, width: right - left, height: bottom - top, confidence, queryIndex });
  }

  candidates.sort((a, b) => b.confidence - a.confidence || a.queryIndex - b.queryIndex);
  return candidates.map(({ queryIndex: _queryIndex, ...candidate }) => candidate);
}

function assertTensor(tensor: RfdetrTensor, shape: number[], name: string): void {
  const expectedLength = shape.reduce((product, dimension) => product * dimension, 1);
  if (!tensor || tensor.data.constructor !== Float32Array || tensor.dims.length !== shape.length
      || tensor.dims.some((dimension, index) => dimension !== shape[index]) || tensor.data.length !== expectedLength) {
    throw new Error(`RF-DETR ${name} output must be FP32 ${JSON.stringify(shape)}.`);
  }
}

function assertFinite(data: Float32Array, name: string): void {
  for (let index = 0; index < data.length; index += 1) {
    if (!Number.isFinite(data[index])) throw new Error(`RF-DETR ${name} output has a non-finite value at ${index}.`);
  }
}

function sigmoid(value: number): number {
  if (value >= 0) return 1 / (1 + Math.exp(-value));
  const exponential = Math.exp(value);
  return exponential / (1 + exponential);
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
