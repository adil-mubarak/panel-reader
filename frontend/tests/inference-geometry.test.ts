import assert from "node:assert/strict";
import test from "node:test";
import { adaptRfdetrPanelBoxes, type NormalizedRfdetrPanelBox } from "../src/reader/inference/geometry.ts";

function box(x: number, y: number, width = 0.2, height = 0.2, confidence = 0.9): NormalizedRfdetrPanelBox {
  return { x, y, width, height, confidence };
}

test("adapts normalized boxes to detected rectangle FocusFrames and keeps defaults", () => {
  const [frame] = adaptRfdetrPanelBoxes([box(0.2, 0.3, 0.4, 0.25, 0.82)], "ltr", "rfdetr/panel-v1");

  assert.deepEqual(
    {
      name: frame.name,
      order: frame.order,
      shapeType: frame.shapeType,
      frameType: frame.frameType,
      x: frame.x,
      y: frame.y,
      width: frame.width,
      height: frame.height,
      polygon: frame.polygon,
      source: frame.source,
      isEnabled: frame.isEnabled,
      confidence: frame.confidence,
      modelVersion: frame.modelVersion,
      fitMode: frame.fitMode,
      paddingPercent: frame.paddingPercent,
      maskOpacity: frame.maskOpacity,
      transitionDurationMs: frame.transitionDurationMs,
      easing: frame.easing,
    },
    {
      name: "Detected panel 1",
      order: 1,
      shapeType: "rectangle",
      frameType: "panel",
      x: 0.2,
      y: 0.3,
      width: 0.4,
      height: 0.25,
      polygon: [],
      source: "detected",
      isEnabled: true,
      confidence: 0.82,
      modelVersion: "rfdetr/panel-v1",
      fitMode: "contain",
      paddingPercent: 4,
      maskOpacity: 0.7,
      transitionDurationMs: 350,
      easing: "cubic-bezier(.22,.61,.36,1)",
    },
  );
});

test("orders LTR panels top-to-bottom and left-to-right within rows", () => {
  const frames = adaptRfdetrPanelBoxes([
    box(0.58, 0.12, 0.32, 0.24),
    box(0.08, 0.1, 0.38, 0.28),
    box(0.55, 0.55, 0.35, 0.3),
    box(0.1, 0.53, 0.35, 0.32),
  ], "ltr", "rfdetr/panel-v1");

  assert.deepEqual(frames.map((frame) => [frame.x, frame.order]), [[0.08, 1], [0.58, 2], [0.1, 3], [0.55, 4]]);
});

test("orders RTL panels right-to-left within top-to-bottom rows", () => {
  const frames = adaptRfdetrPanelBoxes([
    box(0.08, 0.1, 0.38, 0.28),
    box(0.58, 0.12, 0.32, 0.24),
    box(0.1, 0.53, 0.35, 0.32),
    box(0.55, 0.55, 0.35, 0.3),
  ], "rtl", "rfdetr/panel-v1");

  assert.deepEqual(frames.map((frame) => [frame.x, frame.order]), [[0.58, 1], [0.08, 2], [0.55, 3], [0.1, 4]]);
});

test("orders vertical panels by top edge then left edge and assigns consecutive order", () => {
  const frames = adaptRfdetrPanelBoxes([
    box(0.6, 0.3),
    box(0.6, 0.1),
    box(0.1, 0.3),
    box(0.1, 0.1),
  ], "vertical", "rfdetr/panel-v1");

  assert.deepEqual(frames.map((frame) => [frame.x, frame.y, frame.order]), [
    [0.1, 0.1, 1],
    [0.6, 0.1, 2],
    [0.1, 0.3, 3],
    [0.6, 0.3, 4],
  ]);
});

test("preserves input order for identical geometry ties", () => {
  const frames = adaptRfdetrPanelBoxes([
    box(0.2, 0.2, 0.2, 0.2, 0.4),
    box(0.2, 0.2, 0.2, 0.2, 0.9),
  ], "ltr", "rfdetr/panel-v1");

  assert.deepEqual(frames.map((frame) => frame.confidence), [0.4, 0.9]);
});

test("rejects invalid direction and missing model identity", () => {
  assert.throws(() => adaptRfdetrPanelBoxes([], "diagonal" as "ltr", "rfdetr/panel-v1"), /Reading direction/);
  assert.throws(() => adaptRfdetrPanelBoxes([], "ltr", "  "), /Model version/);
  assert.throws(() => adaptRfdetrPanelBoxes([], "ltr", "v".repeat(201)), /Model version/);
});

test("rejects non-finite confidence or coordinates and confidence outside [0,1]", () => {
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.1, 0.2, 0.2, Number.NaN)], "ltr", "rfdetr/v1"), /finite/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(Number.POSITIVE_INFINITY, 0.1)], "ltr", "rfdetr/v1"), /finite/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.1, 0.2, 0.2, -0.01)], "ltr", "rfdetr/v1"), /confidence/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.1, 0.2, 0.2, 1.01)], "ltr", "rfdetr/v1"), /confidence/);
});

test("rejects non-positive extents and boxes outside normalized page bounds", () => {
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.1, 0, 0.2)], "ltr", "rfdetr/v1"), /positive extents/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.1, 0.2, -0.1)], "ltr", "rfdetr/v1"), /positive extents/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(-0.01, 0.1)], "ltr", "rfdetr/v1"), /normalized page bounds/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.8, 0.1, 0.21)], "ltr", "rfdetr/v1"), /normalized page bounds/);
  assert.throws(() => adaptRfdetrPanelBoxes([box(0.1, 0.8, 0.2, 0.21)], "ltr", "rfdetr/v1"), /normalized page bounds/);
});
