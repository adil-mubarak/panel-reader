import assert from "node:assert/strict";
import test from "node:test";
import { newRectanglePlacement } from "../src/reader/editor/frame-placement.ts";
import { panelPositionLabel } from "../src/reader/reader-labels.ts";

test("+ Rectangle placements stay inside normalized page bounds for any existing frame count", () => {
  for (let count = 0; count < 50; count += 1) {
    const { x, y, width, height } = newRectanglePlacement(count);
    // Same checks as the Go frame validation: positive extents and far edges <= 1.
    assert.ok(x >= 0 && y >= 0 && width > 0 && height > 0, `count ${count}`);
    assert.ok(x + width <= 1 && y + height <= 1, `count ${count}: x+width=${x + width}`);
  }
});

test("+ Rectangle keeps the visible stagger and default size where it fits (QA repro: 3 and 4 existing frames)", () => {
  assert.deepEqual(newRectanglePlacement(0), { x: 0.1, y: 0.1, width: 0.8, height: 0.3 });
  const third = newRectanglePlacement(3);
  const fourth = newRectanglePlacement(4);
  assert.ok(third.x > newRectanglePlacement(2).x && fourth.x > third.x, "stagger preserved");
  assert.ok(third.width < 0.8 && fourth.width < third.width, "shrunk to fit instead of overflowing");
  assert.equal(newRectanglePlacement(5).x, 0.1, "stagger cycles every 5 frames");
});

test("panel-mode label says Full page for a page with no enabled frames", () => {
  assert.equal(panelPositionLabel(4, 0, 0), "Page 4 · Full page");
  assert.equal(panelPositionLabel(4, -1, 0), "Page 4 · Full page");
  assert.equal(panelPositionLabel(2, 1, 3), "Page 2 · Frame 2/3");
  assert.equal(panelPositionLabel(2, 7, 3), "Page 2 · Frame 3/3", "index is clamped to the frame count");
});
