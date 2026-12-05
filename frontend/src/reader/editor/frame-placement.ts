/** Normalized page geometry for a new rectangle frame. */
export interface RectanglePlacement {
  x: number;
  y: number;
  width: number;
  height: number;
}

const BASE_POSITION = 0.1;
const STAGGER_STEP = 0.035;
const STAGGER_SLOTS = 5;
const DEFAULT_WIDTH = 0.8;
const DEFAULT_HEIGHT = 0.3;

/**
 * Places a new rectangle with a visible diagonal stagger per existing frame, shrinking it when the
 * stagger would push it past the page edge, so it always satisfies the Go frame validation
 * (x >= 0, y >= 0, x + width <= 1, y + height <= 1 in normalized page coordinates).
 */
export function newRectanglePlacement(existingFrameCount: number): RectanglePlacement {
  const slot = Number.isSafeInteger(existingFrameCount) && existingFrameCount > 0 ? existingFrameCount % STAGGER_SLOTS : 0;
  const x = BASE_POSITION + slot * STAGGER_STEP;
  const y = BASE_POSITION + slot * STAGGER_STEP;
  return { x, y, width: fitExtent(x, DEFAULT_WIDTH), height: fitExtent(y, DEFAULT_HEIGHT) };
}

/** Largest extent <= preferred whose far edge (origin + extent) stays <= 1 in float arithmetic. */
function fitExtent(origin: number, preferred: number): number {
  let extent = Math.min(preferred, 1 - origin);
  while (origin + extent > 1) extent -= Number.EPSILON;
  return extent;
}
