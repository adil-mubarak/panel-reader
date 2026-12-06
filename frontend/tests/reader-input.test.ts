import assert from "node:assert/strict";
import test from "node:test";
import { continueCandidate, isFinished, isInProgress, lastEnabledFrameOrder, needsLastFrameLookup, parseShelfProgress, type ShelfProgress } from "../src/library/shelf.ts";
import { classifySwipe, editorKeyAction, isTypingTarget, logicalStep, readerKeyAction, verticalPageIndex, type KeyLike } from "../src/reader/reader-input.ts";
import { defaultRtl, readRtlPreference, RTL_STORAGE_KEY, writeRtlPreference } from "../src/reader/reading-prefs.ts";
import { saveThenNavigate } from "../src/reader/editor/editor-navigation.ts";

const comic = (id: string, pages = 10) => ({ id, title: id, status: "ready", page_count: pages, contentType: "comic" as const });
const key = (value: string, extra: Partial<KeyLike> = {}): KeyLike => ({ key: value, typing: false, ...extra });

// ---------- Finished derivation ----------

test("finished: page and vertical mode finish on the last page", () => {
  assert.equal(isFinished(comic("a"), { page: 10, updatedAt: 5, mode: "page" }), true);
  assert.equal(isFinished(comic("a"), { page: 10, updatedAt: 5, mode: "vertical" }), true);
  assert.equal(isFinished(comic("a"), { page: 9, updatedAt: 5, mode: "page" }), false);
  // Progress without a mode (older local copies) counts by page.
  assert.equal(isFinished(comic("a"), { page: 10, updatedAt: 5 }), true);
});

test("finished: panel mode needs the last enabled frame of the last page", () => {
  const base: ShelfProgress = { page: 10, updatedAt: 5, mode: "panel", frame: 3 };
  assert.equal(isFinished(comic("a"), base), false, "unknown last frame is not finished");
  assert.equal(needsLastFrameLookup(comic("a"), base), true);
  assert.equal(isFinished(comic("a"), { ...base, lastFrame: 4 }), false);
  assert.equal(isFinished(comic("a"), { ...base, lastFrame: 3 }), true);
  assert.equal(isFinished(comic("a"), { ...base, lastFrame: null }), true, "a last page without enabled frames is a full page");
  assert.equal(needsLastFrameLookup(comic("a"), { ...base, page: 9 }), false);
  assert.equal(needsLastFrameLookup(comic("a"), { ...base, lastFrame: 3 }), false);
});

test("finished: unsaved API defaults (zero timestamp) and empty comics are never finished", () => {
  assert.equal(isFinished(comic("a", 1), { page: 1, updatedAt: 0, mode: "page" }), false);
  assert.equal(isFinished(comic("a", 0), { page: 1, updatedAt: 5, mode: "page" }), false);
  assert.equal(isFinished(comic("a"), undefined), false);
});

test("finished comics are not in progress, and continue prefers unfinished ones", () => {
  const progress: Record<string, ShelfProgress> = {
    done: { page: 10, updatedAt: 300, mode: "page" },
    reading: { page: 4, updatedAt: 100, mode: "page" },
  };
  assert.equal(isInProgress(comic("done"), progress.done), false);
  assert.equal(isInProgress(comic("reading"), progress.reading), true);
  assert.equal(continueCandidate([comic("done"), comic("reading")], progress)?.id, "reading");
  assert.equal(continueCandidate([comic("done")], progress)?.id, "done", "falls back to the latest finished comic");
});

test("lastEnabledFrameOrder ignores disabled frames and parse keeps mode and frame", () => {
  assert.equal(lastEnabledFrameOrder([{ order: 1, isEnabled: true }, { order: 3, isEnabled: true }, { order: 4, isEnabled: false }]), 3);
  assert.equal(lastEnabledFrameOrder([{ order: 1, isEnabled: false }]), null);
  assert.deepEqual(parseShelfProgress({ page: 10, frame: 2, mode: "panel", direction: "ltr", updated_at: "2026-12-01T00:00:00Z" }), { page: 10, updatedAt: Date.parse("2026-12-01T00:00:00Z"), mode: "panel", frame: 2 });
  assert.deepEqual(parseShelfProgress({ page: 2, mode: "sideways", frame: -1, savedAt: 9 }), { page: 2, updatedAt: 9 });
});

// ---------- Right-to-left mapping and preference ----------

test("RTL swaps visual sides in panel and page mode but never in vertical mode", () => {
  assert.equal(logicalStep(1, false, "panel"), 1);
  assert.equal(logicalStep(-1, false, "page"), -1);
  assert.equal(logicalStep(1, true, "panel"), -1);
  assert.equal(logicalStep(-1, true, "page"), 1);
  assert.equal(logicalStep(1, true, "book"), 1);
  assert.deepEqual(readerKeyAction(key("ArrowRight"), { mode: "page", rtl: true }), { type: "step", delta: -1 });
  assert.deepEqual(readerKeyAction(key("ArrowLeft"), { mode: "page", rtl: true }), { type: "step", delta: 1 });
  assert.deepEqual(readerKeyAction(key(" "), { mode: "page", rtl: true }), { type: "step", delta: 1 }, "Space stays logical");
  assert.deepEqual(readerKeyAction(key("ArrowRight"), { mode: "page", rtl: false }), { type: "step", delta: 1 });
});

test("RTL preference defaults to manga only and is remembered per content type", () => {
  const values = new Map<string, string>();
  const storage = { getItem: (name: string) => values.get(name) ?? null, setItem: (name: string, value: string) => { values.set(name, value); } };
  assert.equal(defaultRtl("manga"), true);
  assert.equal(readRtlPreference(storage, "manga"), true);
  assert.equal(readRtlPreference(storage, "comic"), false);
  assert.equal(readRtlPreference(storage, "webtoon"), false);
  writeRtlPreference(storage, "manga", false);
  assert.equal(readRtlPreference(storage, "manga"), false);
  assert.equal(readRtlPreference(storage, "comic"), false, "comic default unchanged");
  writeRtlPreference(storage, "comic", true);
  assert.equal(readRtlPreference(storage, "comic"), true);
  values.set(RTL_STORAGE_KEY, "{broken");
  assert.equal(readRtlPreference(storage, "manga"), true, "malformed storage falls back to the default");
  assert.equal(readRtlPreference(undefined, "manga"), true);
});

// ---------- Key maps ----------

test("isTypingTarget covers text inputs, selects, text areas, sliders and editable content", () => {
  const element = (selector: string) => ({ matches: (query: string) => query.split(",").map((part) => part.trim()).includes(selector) });
  assert.equal(isTypingTarget(element("input")), true);
  assert.equal(isTypingTarget(element("textarea")), true);
  assert.equal(isTypingTarget(element("select")), true);
  assert.equal(isTypingTarget({ isContentEditable: true }), true);
  assert.equal(isTypingTarget(element("button")), false);
  assert.equal(isTypingTarget(null), false);
});

test("reader keys are ignored while typing and with browser modifiers", () => {
  for (const value of ["ArrowRight", " ", "+", "0", "o", "p", "e", "h", "m", "f", "?"]) {
    assert.equal(readerKeyAction(key(value, { typing: true }), { mode: "panel", rtl: false }), null, value);
  }
  assert.equal(readerKeyAction(key("p", { ctrlKey: true }), { mode: "panel", rtl: false }), null, "Ctrl+P is the browser's");
  assert.equal(readerKeyAction(key("f", { metaKey: true }), { mode: "panel", rtl: false }), null);
  assert.equal(readerKeyAction(key("ArrowLeft", { altKey: true }), { mode: "panel", rtl: false }), null, "Alt+Left is browser back");
});

test("reader shortcuts follow the reference", () => {
  const panel = { mode: "panel" as const, rtl: false };
  assert.deepEqual(readerKeyAction(key("+"), panel), { type: "zoom-in" });
  assert.deepEqual(readerKeyAction(key("="), panel), { type: "zoom-in" });
  assert.deepEqual(readerKeyAction(key("-"), panel), { type: "zoom-out" });
  assert.deepEqual(readerKeyAction(key("0"), panel), { type: "zoom-reset" });
  assert.deepEqual(readerKeyAction(key("O"), panel), { type: "toggle-outlines" });
  assert.deepEqual(readerKeyAction(key("p"), panel), { type: "toggle-pages" });
  assert.deepEqual(readerKeyAction(key("e"), panel), { type: "edit" });
  assert.deepEqual(readerKeyAction(key("h"), panel), { type: "toggle-chrome" });
  assert.deepEqual(readerKeyAction(key("m"), panel), { type: "cycle-mode" });
  assert.deepEqual(readerKeyAction(key("Home"), panel), { type: "first" });
  assert.deepEqual(readerKeyAction(key("?", { shiftKey: true }), panel), { type: "shortcuts" });
  // Panel-only and camera-only shortcuts do nothing elsewhere.
  assert.equal(readerKeyAction(key("o"), { mode: "page", rtl: false }), null);
  assert.equal(readerKeyAction(key("e"), { mode: "page", rtl: false }), null);
  assert.equal(readerKeyAction(key("+"), { mode: "book", rtl: false }), null);
  assert.equal(readerKeyAction(key("x"), panel), null);
});

test("editor keys: undo/redo, delete, new, duplicate, and nothing while typing", () => {
  const context = { frameCount: 3, selected: 1, canvasFocus: true };
  assert.deepEqual(editorKeyAction(key("z", { ctrlKey: true }), context), { type: "undo" });
  assert.deepEqual(editorKeyAction(key("Z", { ctrlKey: true, shiftKey: true }), context), { type: "redo" });
  assert.deepEqual(editorKeyAction(key("z", { metaKey: true }), context), { type: "undo" });
  assert.deepEqual(editorKeyAction(key("y", { ctrlKey: true }), context), { type: "redo" });
  assert.deepEqual(editorKeyAction(key("Delete"), context), { type: "delete" });
  assert.deepEqual(editorKeyAction(key("n"), context), { type: "add" });
  assert.deepEqual(editorKeyAction(key("d"), context), { type: "duplicate" });
  assert.equal(editorKeyAction(key("c", { ctrlKey: true }), context), null, "copy stays native");
  for (const value of ["z", "Delete", "Backspace", "n", "d", "Tab", "ArrowLeft"]) {
    assert.equal(editorKeyAction(key(value, { typing: true, ctrlKey: value === "z" }), context), null, value);
  }
});

test("editor Tab cycles frames on the canvas and lets focus leave at the ends", () => {
  assert.deepEqual(editorKeyAction(key("Tab"), { frameCount: 3, selected: 0, canvasFocus: true }), { type: "select", index: 1 });
  assert.deepEqual(editorKeyAction(key("Tab", { shiftKey: true }), { frameCount: 3, selected: 2, canvasFocus: true }), { type: "select", index: 1 });
  assert.equal(editorKeyAction(key("Tab"), { frameCount: 3, selected: 2, canvasFocus: true }), null, "no keyboard trap");
  assert.equal(editorKeyAction(key("Tab", { shiftKey: true }), { frameCount: 3, selected: 0, canvasFocus: true }), null);
  assert.equal(editorKeyAction(key("Tab"), { frameCount: 3, selected: 0, canvasFocus: false }), null, "normal Tab outside the canvas");
});

test("editor arrows nudge, Shift makes a larger step, repeats are flagged", () => {
  assert.deepEqual(editorKeyAction(key("ArrowRight"), { frameCount: 1, selected: 0, canvasFocus: false }), { type: "nudge", dx: 0.004, dy: 0, repeat: false });
  assert.deepEqual(editorKeyAction(key("ArrowUp", { shiftKey: true, repeat: true }), { frameCount: 1, selected: 0, canvasFocus: false }), { type: "nudge", dx: 0, dy: -0.02, repeat: true });
});

// ---------- Swipe classifier ----------

const swipe = (dx: number, dy: number, dt: number, extra: Partial<Parameters<typeof classifySwipe>[0]> = {}) => classifySwipe({ dx, dy, dt, width: 400, zoomed: false, multiTouch: false, ...extra });

test("swipes: a leftward swipe moves toward the right side (next in LTR)", () => {
  assert.equal(swipe(-120, 10, 400), 1);
  assert.equal(swipe(120, -10, 400), -1);
});

test("swipes: short slow drags are not swipes; quick flicks are", () => {
  assert.equal(swipe(-60, 0, 600), null, "slow and short");
  assert.equal(swipe(-60, 0, 100), 1, "flick: 0.6 px/ms over 60 px");
  assert.equal(swipe(-30, 0, 20), null, "too short even if fast");
  // On a wide stage the slow-drag distance scales with the width (18%).
  assert.equal(swipe(-150, 0, 800, { width: 1440 }), null);
  assert.equal(swipe(-270, 0, 800, { width: 1440 }), 1);
});

test("swipes: vertical drags, zoomed pans and pinches never navigate", () => {
  assert.equal(swipe(-120, 100, 300), null, "too vertical");
  assert.equal(swipe(-200, 0, 200, { zoomed: true }), null);
  assert.equal(swipe(-200, 0, 200, { multiTouch: true }), null);
  assert.equal(swipe(0, 0, 100), null);
});

// ---------- Vertical page index ----------

test("vertical page index follows the probe line 40% down the viewport", () => {
  const tops = [-2000, -900, 200, 1300];
  assert.equal(verticalPageIndex(tops, 1000, false), 2, "page 3 crossed the probe (400px)");
  assert.equal(verticalPageIndex([-2000, -900, 500, 1600], 1000, false), 1, "page 3 not yet at the probe");
  assert.equal(verticalPageIndex([100, 1200], 1000, false), 0);
  assert.equal(verticalPageIndex([500, 1600], 1000, false), 0, "nothing above the probe yet: first page");
  assert.equal(verticalPageIndex([-3000, -1000, -200, 300], 1000, true), 3, "scrolled to the bottom: short last page");
  assert.equal(verticalPageIndex([], 1000, false), 0);
  const many = Array.from({ length: 221 }, (_, index) => index * 1000 - 50_000);
  assert.equal(verticalPageIndex(many, 1000, false), 50);
});

// ---------- Autosave then navigate ----------

function editorDouble(options: { inFlight?: Promise<boolean> | null; dirty?: boolean; saveResult?: boolean; navigateError?: Error }) {
  const calls: string[] = [];
  let dirty = options.dirty ?? false;
  return {
    calls,
    steps: {
      inFlight: () => { calls.push("inFlight"); return options.inFlight ?? null; },
      isDirty: () => dirty,
      save: async () => { calls.push("save"); if (options.saveResult ?? true) dirty = false; return options.saveResult ?? true; },
      navigate: async () => { calls.push("navigate"); if (options.navigateError) throw options.navigateError; },
    },
  };
}

test("editor navigation saves pending edits first, then navigates", async () => {
  const double = editorDouble({ dirty: true });
  assert.equal(await saveThenNavigate(double.steps), true);
  assert.deepEqual(double.calls, ["inFlight", "save", "navigate"]);
});

test("editor navigation waits for an autosave already in flight", async () => {
  let finish!: (value: boolean) => void;
  const pending = new Promise<boolean>((resolve) => { finish = resolve; });
  const double = editorDouble({ inFlight: pending, dirty: false });
  const result = saveThenNavigate(double.steps);
  await Promise.resolve();
  assert.deepEqual(double.calls, ["inFlight"], "nothing navigates before the autosave settles");
  finish(true);
  assert.equal(await result, true);
  assert.deepEqual(double.calls, ["inFlight", "navigate"]);
});

test("editor navigation stays on the page when saving fails or conflicts", async () => {
  const failed = editorDouble({ dirty: true, saveResult: false });
  assert.equal(await saveThenNavigate(failed.steps), false);
  assert.deepEqual(failed.calls, ["inFlight", "save"]);
  const inFlightFailed = editorDouble({ inFlight: Promise.resolve(false), dirty: true });
  assert.equal(await saveThenNavigate(inFlightFailed.steps), false);
  assert.deepEqual(inFlightFailed.calls, ["inFlight"]);
});

test("editor navigation with nothing to save navigates directly and surfaces load errors", async () => {
  const clean = editorDouble({ dirty: false });
  assert.equal(await saveThenNavigate(clean.steps), true);
  assert.deepEqual(clean.calls, ["inFlight", "navigate"]);
  const broken = editorDouble({ dirty: false, navigateError: new Error("Page 3 could not be loaded.") });
  await assert.rejects(saveThenNavigate(broken.steps), /could not be loaded/);
});
