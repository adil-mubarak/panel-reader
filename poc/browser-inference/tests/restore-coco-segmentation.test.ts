import assert from "node:assert/strict";
import test from "node:test";
import {
  restoreCocoSegmentation,
  type DecodedSegmentationCandidate,
  type ImageGeometryTransform,
} from "../src/inference/provider.ts";

const portraitLetterbox: ImageGeometryTransform = {
  originalWidth: 640,
  originalHeight: 1280,
  inputWidth: 640,
  inputHeight: 640,
  resizedWidth: 320,
  resizedHeight: 640,
  paddingLeft: 160,
  paddingTop: 0,
  scaleX: 0.5,
  scaleY: 0.5,
};

function candidate(points: Array<{ x: number; y: number }>): DecodedSegmentationCandidate {
  return {
    polygons: [points],
    score: 0.9,
    categoryId: 1,
    categoryName: "panel",
    iscrowd: 0,
  };
}

function ring(vertexCount: number): Array<{ x: number; y: number }> {
  return Array.from({ length: vertexCount }, (_, index) => {
    const angle = (2 * Math.PI * index) / vertexCount;
    return { x: 320 + 120 * Math.cos(angle), y: 320 + 120 * Math.sin(angle) };
  });
}

test("restores portrait-letterbox geometry to normalized top-left page coordinates", () => {
  const points = [
    { x: 210, y: 80 },
    { x: 310, y: 80 },
    { x: 310, y: 180 },
    { x: 210, y: 180 },
  ];
  const [restored] = restoreCocoSegmentation([candidate(points)], portraitLetterbox);

  assert.deepEqual(restored.bbox, [100, 160, 200, 200]);
  assert.deepEqual(restored.bounding_box, {
    x: 100 / 640,
    y: 160 / 1280,
    width: 200 / 640,
    height: 200 / 1280,
  });
  assert.deepEqual(restored.polygon, [
    { x: 100 / 640, y: 160 / 1280 },
    { x: 300 / 640, y: 160 / 1280 },
    { x: 300 / 640, y: 360 / 1280 },
    { x: 100 / 640, y: 360 / 1280 },
  ]);
  assert.deepEqual(restored.segmentation, [[100, 160, 300, 160, 300, 360, 100, 360]]);
});

test("accepts geometry on normalized page bounds and keeps all values within [0,1]", () => {
  const edgePolygon = [
    { x: 160, y: 0 },
    { x: 480, y: 0 },
    { x: 480, y: 640 },
    { x: 160, y: 640 },
  ];
  const [restored] = restoreCocoSegmentation([candidate(edgePolygon)], portraitLetterbox);

  assert.deepEqual(restored.bounding_box, { x: 0, y: 0, width: 1, height: 1 });
  for (const point of restored.polygon) {
    assert.ok(point.x >= 0 && point.x <= 1, `x=${point.x}`);
    assert.ok(point.y >= 0 && point.y <= 1, `y=${point.y}`);
  }
  for (const value of restored.bounding_box ? Object.values(restored.bounding_box) : []) {
    assert.ok(value >= 0 && value <= 1, `box value=${value}`);
  }
});

test("preserves polygons with 3 through 100 vertices and deterministically reduces larger rings", () => {
  for (const count of [3, 4, 32, 100]) {
    const [restored] = restoreCocoSegmentation([candidate(ring(count))], portraitLetterbox);
    assert.equal(restored.polygon.length, count);
  }

  const input = candidate(ring(137));
  const [first] = restoreCocoSegmentation([input], portraitLetterbox);
  const [second] = restoreCocoSegmentation([input], portraitLetterbox);
  assert.ok(first.polygon.length >= 3 && first.polygon.length <= 100);
  assert.ok(first.polygon.length < input.polygons[0].length);
  assert.deepEqual(first.polygon, second.polygon);
  assert.equal(first.segmentation[0].length, first.polygon.length * 2);
});

test("rejects missing, undersized, nonfinite, and out-of-input polygon geometry", () => {
  assert.throws(() => restoreCocoSegmentation([candidate([])], portraitLetterbox), /fewer than three polygon points/);
  assert.throws(() => restoreCocoSegmentation([candidate([{ x: 1, y: 1 }, { x: 2, y: 2 }])], portraitLetterbox), /fewer than three polygon points/);
  assert.throws(() => restoreCocoSegmentation([candidate([
    { x: 200, y: 100 },
    { x: Number.NaN, y: 120 },
    { x: 240, y: 160 },
  ])], portraitLetterbox), /non-finite point/);
  assert.throws(() => restoreCocoSegmentation([candidate([
    { x: 200, y: Number.POSITIVE_INFINITY },
    { x: 240, y: 120 },
    { x: 260, y: 160 },
  ])], portraitLetterbox), /non-finite point/);
  assert.throws(() => restoreCocoSegmentation([candidate([
    { x: -1, y: 100 },
    { x: 240, y: 120 },
    { x: 260, y: 160 },
  ])], portraitLetterbox), /out-of-input bounds/);
  assert.throws(() => restoreCocoSegmentation([candidate([
    { x: 200, y: 100 },
    { x: 640.1, y: 120 },
    { x: 260, y: 160 },
  ])], portraitLetterbox), /out-of-input bounds/);
});

test("rejects collapsed geometry after letterbox padding is clipped", () => {
  const inPadding = candidate([
    { x: 0, y: 100 },
    { x: 80, y: 200 },
    { x: 150, y: 300 },
  ]);
  assert.throws(() => restoreCocoSegmentation([inPadding], portraitLetterbox), /collapses after restoring/);
});

test("rejects invalid transforms and zero-area restored polygons", () => {
  assert.throws(
    () => restoreCocoSegmentation([candidate(ring(3))], { ...portraitLetterbox, scaleY: Number.NaN }),
    /invalid geometry transform/,
  );
  assert.throws(() => restoreCocoSegmentation([candidate([
    { x: 200, y: 100 },
    { x: 240, y: 100 },
    { x: 280, y: 100 },
  ])], portraitLetterbox), /collapses after restoring/);
});
