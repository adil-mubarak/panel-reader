import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { PINNED_MANGA_PANEL_MODEL, validateMangaPanelManifest } from "../src/reader/inference/manifest.ts";

const manifestUrl = new URL("../public/models/manga-panel-rfdetr.v1.json", import.meta.url);
const load = async () => JSON.parse(await readFile(manifestUrl, "utf8"));

test("the served manifest matches the identity pinned in code (same file the Go identity test reads)", async () => {
  const manifest = validateMangaPanelManifest(await load());
  assert.equal(manifest.model_id, PINNED_MANGA_PANEL_MODEL.modelId);
  assert.equal(manifest.source.file_commit, PINNED_MANGA_PANEL_MODEL.fileCommit);
  assert.equal(manifest.source.file, PINNED_MANGA_PANEL_MODEL.file);
  assert.equal(manifest.source.sha256, PINNED_MANGA_PANEL_MODEL.sha256);
  assert.equal(manifest.source.size_bytes, PINNED_MANGA_PANEL_MODEL.sizeBytes);
});

test("a swapped manifest (different digest, size, file, revision, or model id) is rejected before any model fetch", async () => {
  const swaps: Array<(manifest: any) => void> = [
    (m) => { m.source.sha256 = "a".repeat(64); },
    (m) => { m.source.size_bytes = 120_592_689; },
    (m) => {
      m.source.file = "other-model.onnx";
      m.source.download_url = `${m.source.repository}/resolve/${m.source.repository_revision_full}/other-model.onnx`;
    },
    (m) => { m.source.file_commit = "1234567"; },
    (m) => { m.model_id = "someone/else"; },
  ];
  for (const swap of swaps) {
    const manifest = await load();
    swap(manifest);
    assert.throws(() => validateMangaPanelManifest(manifest), /pinned in this build|identity or artifact metadata/);
  }
});

test("the pinned digest comparison is case-insensitive like the worker's SHA-256 check", async () => {
  const manifest = await load();
  manifest.source.sha256 = manifest.source.sha256.toUpperCase();
  assert.doesNotThrow(() => validateMangaPanelManifest(manifest));
});
