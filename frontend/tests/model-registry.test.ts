import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import {
  browserModelForContentType,
  manifestFamily,
  modelIdentity,
  PINNED_BROWSER_MODELS,
  PINNED_COMIC_PANEL_MODEL,
  PINNED_MANGA_PANEL_MODEL,
  pinnedEntryByKey,
  pinnedModelSha256s,
  validateManifestForEntry,
  validateMangaPanelManifest,
  validateYoloSegManifest,
  type PinnedBrowserModelTable,
} from "../src/reader/inference/manifest.ts";

const registryUrl = new URL("../../models/registry.json", import.meta.url);
const v1Url = new URL("../public/models/manga-panel-rfdetr.v1.json", import.meta.url);
const v2Url = new URL("../public/models/comic-panel-yolo11s-seg.v2.json", import.meta.url);
const loadJson = async (url: URL) => JSON.parse(await readFile(url, "utf8"));

test("the TypeScript pin table equals models/registry.json exactly (design D1)", async () => {
  assert.deepEqual(PINNED_BROWSER_MODELS, await loadJson(registryUrl));
});

test("the pin table is immutable at runtime", () => {
  assert.ok(Object.isFrozen(PINNED_BROWSER_MODELS));
  assert.ok(Object.isFrozen(PINNED_BROWSER_MODELS.entries[1].contentTypes));
  assert.throws(() => { (PINNED_BROWSER_MODELS.defaults as Record<string, string>).comic = "server"; }, TypeError);
});

test("registry rules: unique identity triples and defaults that name an active entry for that type", () => {
  const triples = PINNED_BROWSER_MODELS.entries.map((entry) => `${entry.modelId}@${entry.revision}+${entry.sha256}`);
  assert.equal(new Set(triples).size, triples.length);
  for (const [type, key] of Object.entries(PINNED_BROWSER_MODELS.defaults)) {
    if (key === "server") continue;
    const entry = pinnedEntryByKey(key);
    assert.ok(entry, `${type} default ${key} exists`);
    assert.equal(entry!.status, "active");
    assert.ok(entry!.contentTypes.includes(type));
  }
  assert.equal(PINNED_BROWSER_MODELS.defaults.webtoon, "server", "webtoon stays server only");
});

test("the per-model pins equal their registry entries", () => {
  const b1 = pinnedEntryByKey("manga-b1")!;
  assert.deepEqual(
    { modelId: b1.modelId, fileCommit: b1.revision, file: b1.file, sha256: b1.sha256, sizeBytes: b1.sizeBytes },
    { ...PINNED_MANGA_PANEL_MODEL },
  );
  const c1 = pinnedEntryByKey("comic-c1")!;
  assert.deepEqual({
    modelId: c1.modelId, fileCommit: c1.revision, file: c1.file, sha256: c1.sha256, sizeBytes: c1.sizeBytes,
    provenanceSha256: c1.source.provenanceSha256, checkpointSha256: c1.source.checkpointSha256,
  }, { ...PINNED_COMIC_PANEL_MODEL });
});

test("content-type gating: manga → B1, comic → C1, webtoon and unknown → server", () => {
  assert.equal(browserModelForContentType("manga")?.key, "manga-b1");
  assert.equal(browserModelForContentType("comic")?.key, "comic-c1");
  assert.equal(browserModelForContentType("webtoon"), null);
  assert.equal(browserModelForContentType("novel"), null);
  assert.equal(browserModelForContentType("__proto__"), null);
});

test("rollback comic → server and a revoked entry both remove the Comic browser model", () => {
  const rolledBack: PinnedBrowserModelTable = { ...PINNED_BROWSER_MODELS, defaults: { ...PINNED_BROWSER_MODELS.defaults, comic: "server" } };
  assert.equal(browserModelForContentType("comic", rolledBack), null);
  assert.equal(browserModelForContentType("manga", rolledBack)?.key, "manga-b1");
  const revoked: PinnedBrowserModelTable = {
    ...PINNED_BROWSER_MODELS,
    entries: PINNED_BROWSER_MODELS.entries.map((entry) => entry.key === "comic-c1" ? { ...entry, status: "revoked" as const } : entry),
  };
  assert.equal(browserModelForContentType("comic", revoked), null);
  assert.deepEqual([...pinnedModelSha256s(revoked)], [pinnedEntryByKey("manga-b1")!.sha256]);
  // A misconfigured default (B1 for comic) is not offered: B1 does not list comic.
  const misconfigured: PinnedBrowserModelTable = { ...PINNED_BROWSER_MODELS, defaults: { ...PINNED_BROWSER_MODELS.defaults, comic: "manga-b1" } };
  assert.equal(browserModelForContentType("comic", misconfigured), null);
});

test("the v2 validator accepts the served C1 manifest and yields the C1 identity triple", async () => {
  const manifest = validateYoloSegManifest(await loadJson(v2Url));
  assert.equal(manifestFamily(manifest), "yolo-seg");
  assert.deepEqual(modelIdentity(manifest), {
    modelId: "panel-reader/comic-panel-yolo11s-seg",
    modelRevision: "a06a192",
    sha256: "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
  });
  assert.equal(validateManifestForEntry(pinnedEntryByKey("comic-c1")!, await loadJson(v2Url)).model_id, manifest.model_id);
});

test("the v2 validator rejects each pinned field changed one at a time", async () => {
  const mutations: Array<[string, (m: any) => void]> = [
    ["schema_version", (m) => { m.schema_version = 1; }],
    ["family", (m) => { m.family = "rfdetr-box"; }],
    ["content_types", (m) => { m.content_types = ["comic", "manga"]; }],
    ["output_geometry", (m) => { m.output_geometry = "polygon"; }],
    ["model_id", (m) => { m.model_id = "someone/else"; }],
    ["file_commit", (m) => { m.source.file_commit = "1234567"; }],
    ["file", (m) => { m.source.file = "other.onnx"; }],
    ["sha256", (m) => { m.source.sha256 = "a".repeat(64); }],
    ["size_bytes", (m) => { m.source.size_bytes += 1; }],
    ["provenance_sha256", (m) => { m.source.provenance_sha256 = "b".repeat(64); }],
    ["checkpoint_sha256", (m) => { m.source.checkpoint_sha256 = "c".repeat(64); }],
    ["source.kind", (m) => { m.source.kind = "huggingface"; }],
    ["download_url", (m) => { m.source.download_url = "https://example.test/model.onnx"; }],
    ["input.name", (m) => { m.input.name = "input"; }],
    ["input.shape", (m) => { m.input.shape = [1, 3, 640, 640]; }],
    ["input.layout", (m) => { m.input.layout = "NHWC"; }],
    ["input.scale", (m) => { m.input.scale = "pixel"; }],
    ["input.mean", (m) => { m.input.preprocessing.mean = [0.485, 0.456, 0.406]; }],
    ["resize_mode", (m) => { m.input.preprocessing.resize_mode = "stretch"; }],
    ["size", (m) => { m.input.preprocessing.size = 640; }],
    ["pad_value", (m) => { m.input.preprocessing.pad_value = 0; }],
    ["center", (m) => { m.input.preprocessing.center = false; }],
    ["scaleup", (m) => { m.input.preprocessing.scaleup = false; }],
    ["resample", (m) => { m.input.preprocessing.resample = "bilinear"; }],
    ["rounding", (m) => { m.input.preprocessing.rounding = "half_up"; }],
    ["output0 shape", (m) => { m.outputs[0].shape = [1, 37, 8400]; }],
    ["output1 name", (m) => { m.outputs[1].name = "protos"; }],
    ["outputs length", (m) => { m.outputs.pop(); }],
    ["score_channel", (m) => { m.decoding.score_channel = 5; }],
    ["threshold", (m) => { m.decoding.threshold = 0.4; }],
    ["threshold_rule", (m) => { m.decoding.threshold_rule = "score >= threshold"; }],
    ["nms.iou", (m) => { m.decoding.nms.iou = 0.5; }],
    ["nms.suppress", (m) => { m.decoding.nms.suppress = "iou >= threshold"; }],
    ["nms.class_agnostic", (m) => { m.decoding.nms.class_agnostic = false; }],
    ["nms.pre_nms_top", (m) => { m.decoding.nms.pre_nms_top = 1000; }],
    ["nms.max_det", (m) => { m.decoding.nms.max_det = 100; }],
    ["geometry", (m) => { m.decoding.geometry = "mask_polygon"; }],
    ["box_output", (m) => { m.decoding.box_output = "pixels"; }],
    ["licence.spdx", (m) => { m.licence.spdx = "MIT"; }],
    ["licence.files", (m) => { m.licence.files = ["LICENSE"]; }],
    ["licence.usage", (m) => { m.licence.usage = "commercial"; }],
    ["attribution", (m) => { m.attribution = "Someone else"; }],
  ];
  for (const [name, mutate] of mutations) {
    const manifest = await loadJson(v2Url);
    mutate(manifest);
    assert.throws(() => validateYoloSegManifest(manifest), Error, name);
  }
});

test("validators do not cross schemas: v1 rejects v2, v2 rejects v1, and an entry rejects the other model", async () => {
  const v1 = await loadJson(v1Url);
  const v2 = await loadJson(v2Url);
  assert.throws(() => validateYoloSegManifest(v1), /supported schema/);
  assert.throws(() => validateMangaPanelManifest(v2), /supported schema/);
  assert.throws(() => validateManifestForEntry(pinnedEntryByKey("comic-c1")!, v1), /supported schema/);
  assert.throws(() => validateManifestForEntry(pinnedEntryByKey("manga-b1")!, v2), /supported schema/);
  assert.equal(validateManifestForEntry(pinnedEntryByKey("manga-b1")!, v1).model_id, "forkger/manga-panel-rfdetr");
});
