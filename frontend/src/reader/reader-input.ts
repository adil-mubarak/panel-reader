/**
 * Pure input mapping for the reader and frame editor: keyboard shortcuts, right-to-left direction
 * mapping, swipe classification, and vertical-mode page tracking. Kept DOM-free so it can be unit tested.
 */

export type Side = -1 | 1;
export type InputReaderMode = "panel" | "page" | "book";

/** The subset of a KeyboardEvent the key maps read. `typing` is true when focus is in a text-entry control. */
export interface KeyLike {
  key: string;
  shiftKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  repeat?: boolean;
  typing: boolean;
}

interface MatchableTarget { matches?: (selector: string) => boolean; isContentEditable?: boolean }

/**
 * True when keys should go to the focused control instead of shortcuts: text fields, number fields,
 * selects, text areas, editable content, and range sliders (whose arrow keys move the slider).
 */
export function isTypingTarget(target: unknown): boolean {
  if (!target || typeof target !== "object") return false;
  const element = target as MatchableTarget;
  if (element.isContentEditable) return true;
  return typeof element.matches === "function" && element.matches("input, textarea, select, [contenteditable=''], [contenteditable='true']");
}

/**
 * Maps a visual direction (-1 = toward the left edge, 1 = toward the right edge) to a reading step.
 * Right-to-left reading swaps it; vertical mode scrolls and is never swapped.
 */
export function logicalStep(visual: Side, rtl: boolean, mode: InputReaderMode): Side {
  return rtl && mode !== "book" ? (-visual as Side) : visual;
}

export type ReaderKeyAction =
  | { type: "step"; delta: Side }
  | { type: "first" } | { type: "last" }
  | { type: "zoom-in" } | { type: "zoom-out" } | { type: "zoom-reset" }
  | { type: "toggle-outlines" } | { type: "toggle-pages" } | { type: "edit" }
  | { type: "fullscreen" } | { type: "toggle-chrome" } | { type: "cycle-mode" } | { type: "shortcuts" };

/** Reader shortcuts. Returns null for keys the reader does not handle (including any key while typing). */
export function readerKeyAction(event: KeyLike, context: { mode: InputReaderMode; rtl: boolean }): ReaderKeyAction | null {
  if (event.typing) return null;
  // Leave browser and OS shortcuts (Ctrl+F, Ctrl+P, Ctrl+plus, Alt+Left...) alone.
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  const { mode, rtl } = context;
  switch (event.key) {
    case "ArrowRight": return { type: "step", delta: logicalStep(1, rtl, mode) };
    case "ArrowLeft": return { type: "step", delta: logicalStep(-1, rtl, mode) };
    case " ": return { type: "step", delta: event.shiftKey ? -1 : 1 };
    case "Home": return { type: "first" };
    case "End": return { type: "last" };
    case "?": return { type: "shortcuts" };
    case "+": case "=": return mode === "book" ? null : { type: "zoom-in" };
    case "-": case "_": return mode === "book" ? null : { type: "zoom-out" };
    case "0": return mode === "book" ? null : { type: "zoom-reset" };
  }
  switch (event.key.toLowerCase()) {
    case "o": return mode === "panel" ? { type: "toggle-outlines" } : null;
    case "p": return { type: "toggle-pages" };
    case "e": return mode === "panel" ? { type: "edit" } : null;
    case "f": return { type: "fullscreen" };
    case "h": return { type: "toggle-chrome" };
    case "m": return { type: "cycle-mode" };
  }
  return null;
}

export type EditorKeyAction =
  | { type: "undo" } | { type: "redo" } | { type: "delete" } | { type: "add" } | { type: "duplicate" }
  | { type: "select"; index: number }
  | { type: "nudge"; dx: number; dy: number; repeat: boolean };

export const NUDGE_STEP = 0.004;
export const NUDGE_STEP_LARGE = 0.02;

/**
 * Frame editor shortcuts. Tab only cycles frames while focus is on the canvas (or nowhere), and lets
 * focus leave normally past the first/last frame so the canvas never traps the keyboard.
 */
export function editorKeyAction(event: KeyLike, context: { frameCount: number; selected: number; canvasFocus: boolean }): EditorKeyAction | null {
  if (event.typing) return null;
  const key = event.key.toLowerCase();
  if (event.ctrlKey || event.metaKey) {
    if (event.altKey) return null;
    if (key === "z") return event.shiftKey ? { type: "redo" } : { type: "undo" };
    if (key === "y") return { type: "redo" };
    return null;
  }
  if (event.altKey) return null;
  if (event.key === "Delete" || event.key === "Backspace") return { type: "delete" };
  if (key === "n" && !event.shiftKey) return { type: "add" };
  if (key === "d" && !event.shiftKey) return { type: "duplicate" };
  if (event.key === "Tab") {
    if (!context.canvasFocus || context.frameCount === 0) return null;
    const index = context.selected + (event.shiftKey ? -1 : 1);
    return index >= 0 && index < context.frameCount ? { type: "select", index } : null;
  }
  const arrows: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  const arrow = arrows[event.key];
  if (arrow) {
    const step = event.shiftKey ? NUDGE_STEP_LARGE : NUDGE_STEP;
    return { type: "nudge", dx: arrow[0] * step, dy: arrow[1] * step, repeat: !!event.repeat };
  }
  return null;
}

export interface SwipeInput {
  /** Pointer travel in CSS pixels (end minus start). */
  dx: number;
  dy: number;
  /** Gesture duration in milliseconds. */
  dt: number;
  /** Width of the stage in CSS pixels. */
  width: number;
  /** True when the user has zoomed in; drags then pan instead of navigating. */
  zoomed: boolean;
  /** True when more than one pointer touched during the gesture (pinch). */
  multiTouch: boolean;
}

/** Minimum travel for a slow drag to count as a swipe: 18% of the stage, at least 80 px. */
export const SWIPE_MIN_DISTANCE = 80;
export const SWIPE_DISTANCE_RATIO = 0.18;
/** A quick flick needs at least this travel and speed. */
export const SWIPE_FLICK_DISTANCE = 40;
export const SWIPE_FLICK_VELOCITY = 0.45; // px per ms

/**
 * Classifies a finished pointer gesture. Returns the visual side the reader should move toward
 * (1 = like pressing →, which a leftward swipe means) or null when the gesture is not a swipe.
 */
export function classifySwipe(input: SwipeInput): Side | null {
  if (input.zoomed || input.multiTouch) return null;
  const distance = Math.abs(input.dx);
  // Mostly horizontal: vertical travel must stay under 60% of the horizontal travel.
  if (distance === 0 || Math.abs(input.dy) > distance * 0.6) return null;
  const far = distance >= Math.max(SWIPE_MIN_DISTANCE, input.width * SWIPE_DISTANCE_RATIO);
  const flick = distance >= SWIPE_FLICK_DISTANCE && input.dt > 0 && distance / input.dt >= SWIPE_FLICK_VELOCITY;
  if (!far && !flick) return null;
  return input.dx < 0 ? 1 : -1;
}

/**
 * Current page in vertical mode: the last page whose top edge is at or above the probe line
 * (40% down the viewport). When the document is scrolled to the bottom the last page is current,
 * so a short final page can still be reached. `tops` are viewport-relative and ascending.
 */
export function verticalPageIndex(tops: number[], viewportHeight: number, atBottom: boolean): number {
  if (!tops.length) return 0;
  if (atBottom) return tops.length - 1;
  const probe = viewportHeight * 0.4;
  let low = 0;
  let high = tops.length - 1;
  let found = 0;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (tops[middle] <= probe) { found = middle; low = middle + 1; } else high = middle - 1;
  }
  return found;
}
