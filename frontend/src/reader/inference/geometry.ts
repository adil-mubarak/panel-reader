// @ts-expect-error Native Node type stripping requires explicit TypeScript extensions; Vite resolves this source import.
import { defaultFrame, type FocusFrame } from "../engine/camera.ts";

export type ReadingDirection = "ltr" | "rtl" | "vertical";

/** A top-left, page-normalized RF-DETR box using the Panel Reader box convention. */
export interface NormalizedRfdetrPanelBox {
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

interface IndexedBox {
  box: NormalizedRfdetrPanelBox;
  inputIndex: number;
}

interface PanelRow {
  top: number;
  minHeight: number;
  boxes: IndexedBox[];
}

/**
 * Convert normalized RF-DETR panel boxes to detected rectangle frames.
 * Coordinates are top-left page-relative x/y/width/height values in [0, 1].
 */
export function adaptRfdetrPanelBoxes(
  boxes: readonly NormalizedRfdetrPanelBox[],
  direction: ReadingDirection,
  modelVersion: string,
): FocusFrame[] {
  if (!Array.isArray(boxes)) throw new TypeError("RF-DETR panel boxes must be an array.");
  if (direction !== "ltr" && direction !== "rtl" && direction !== "vertical") {
    throw new TypeError("Reading direction must be ltr, rtl, or vertical.");
  }
  if (typeof modelVersion !== "string" || !modelVersion.trim() || modelVersion.length > 200) {
    throw new TypeError("Model version must be a non-empty string of at most 200 characters.");
  }

  const indexed = boxes.map((box, inputIndex) => {
    validateBox(box, inputIndex);
    return { box, inputIndex };
  });
  const ordered = sortReadingOrder(indexed, direction);

  return ordered.map(({ box }, index) => defaultFrame(index + 1, {
    name: `Detected panel ${index + 1}`,
    order: index + 1,
    shapeType: "rectangle",
    frameType: "panel",
    x: box.x,
    y: box.y,
    width: box.width,
    height: box.height,
    polygon: [],
    source: "detected",
    isEnabled: true,
    confidence: box.confidence,
    modelVersion,
  }));
}

function validateBox(box: NormalizedRfdetrPanelBox, index: number): void {
  if (!box || ![box.x, box.y, box.width, box.height, box.confidence].every(Number.isFinite)) {
    throw new TypeError(`RF-DETR panel box ${index + 1} must contain finite geometry and confidence.`);
  }
  if (box.confidence < 0 || box.confidence > 1) {
    throw new RangeError(`RF-DETR panel box ${index + 1} confidence must be within [0, 1].`);
  }
  if (box.x < 0 || box.y < 0 || box.width <= 0 || box.height <= 0 || box.x + box.width > 1 || box.y + box.height > 1) {
    throw new RangeError(`RF-DETR panel box ${index + 1} must have positive extents within normalized page bounds.`);
  }
}

function sortReadingOrder(boxes: IndexedBox[], direction: ReadingDirection): IndexedBox[] {
  const topThenLeft = (a: IndexedBox, b: IndexedBox): number =>
    a.box.y - b.box.y || a.box.x - b.box.x || a.inputIndex - b.inputIndex;
  const sorted = [...boxes].sort(topThenLeft);

  if (direction === "vertical") return sorted;

  const rows: PanelRow[] = [];
  for (const item of sorted) {
    let rowIndex = -1;
    let bestDistance = Number.POSITIVE_INFINITY;
    for (let index = 0; index < rows.length; index += 1) {
      const row = rows[index];
      const tolerance = Math.max(0.015, Math.min(row.minHeight, item.box.height) * 0.4);
      const distance = Math.abs(item.box.y - row.top);
      if (distance <= tolerance && distance < bestDistance) {
        rowIndex = index;
        bestDistance = distance;
      }
    }
    if (rowIndex < 0) {
      rows.push({ top: item.box.y, minHeight: item.box.height, boxes: [item] });
      continue;
    }
    rows[rowIndex].boxes.push(item);
    rows[rowIndex].minHeight = Math.min(rows[rowIndex].minHeight, item.box.height);
  }

  return rows.flatMap((row) => row.boxes.sort((a, b) =>
    direction === "rtl"
      ? b.box.x - a.box.x || a.inputIndex - b.inputIndex
      : a.box.x - b.box.x || a.inputIndex - b.inputIndex,
  ));
}
