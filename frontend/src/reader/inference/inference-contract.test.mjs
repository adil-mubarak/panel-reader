import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { decodeRfdetrPanelTensors } from "./decoder.ts";
import { checkMangaModelAvailability, checkModelAvailability, createBrowserDetectionRequest } from "./browser-detection.ts";
import { browserModelForContentType, modelIdentity, validateMangaPanelManifest } from "./manifest.ts";

const manifestPath = new URL("../../../public/models/manga-panel-rfdetr.v1.json", import.meta.url);

test("validates the AI-owned manifest and keeps short model revision separate from full provenance revision", async () => {
  const manifest = validateMangaPanelManifest(JSON.parse(await readFile(manifestPath, "utf8")));
  assert.equal(manifest.source.file_commit, "0f3e11d");
  assert.equal(manifest.source.repository_revision_full, "0f3e11d3e14dc1cea57a19add50bc020247b5c7d");
  assert.equal(manifest.source.size_bytes, 120592688);
  assert.deepEqual(modelIdentity(manifest), {
    modelId: "forkger/manga-panel-rfdetr",
    modelRevision: "0f3e11d",
    sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
  });
});

test("decodes class-channel-one sigmoid logits, clips normalized boxes, sorts by score, and does not apply NMS", () => {
  const dets = new Float32Array(300 * 4);
  const labels = new Float32Array(300 * 5).fill(-20);
  dets.set([0.1, 0.5, 0.4, 0.2], 0);
  dets.set([0.2, 0.5, 0.4, 0.2], 4);
  labels[1] = 2;
  labels[6] = 1;

  const candidates = decodeRfdetrPanelTensors(
    { data: dets, dims: [1, 300, 4] },
    { data: labels, dims: [1, 300, 5] },
  );
  assert.equal(candidates.length, 2, "overlapping queries remain because the model contract specifies no NMS");
  assert.deepEqual(candidates.map((candidate) => candidate.x), [0, 0]);
  assert.ok(candidates[0].confidence > candidates[1].confidence);
  assert.ok(candidates.every((candidate) => candidate.x >= 0 && candidate.y >= 0
    && candidate.x + candidate.width <= 1 && candidate.y + candidate.height <= 1));
});

test("drops class-one scores below the 0.4 threshold and rejects malformed graph tensors", () => {
  const dets = new Float32Array(300 * 4);
  dets.set([0.5, 0.5, 0.4, 0.4]);
  const labels = new Float32Array(300 * 5).fill(-20);
  labels[1] = Math.log(0.39 / 0.61);
  assert.deepEqual(decodeRfdetrPanelTensors({ data: dets, dims: [1, 300, 4] }, { data: labels, dims: [1, 300, 5] }), []);
  assert.throws(() => decodeRfdetrPanelTensors({ data: dets, dims: [1, 300, 5] }, { data: labels, dims: [1, 300, 5] }), /dets output/);
});

test("builds the browser-detection request with approved top-level fields and short model revision", () => {
  const request = createBrowserDetectionRequest(7, 1200, 1800, {
    modelId: "forkger/manga-panel-rfdetr",
    modelRevision: "0f3e11d",
    sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
  }, [{ x: 0.1, y: 0.2, width: 0.3, height: 0.4, confidence: 0.9 }]);
  assert.equal(request.revision, 7);
  assert.equal(request.imageWidth, 1200);
  assert.equal(request.imageHeight, 1800);
  assert.equal(request.coordinateSpace, "normalized_page");
  assert.equal(request.modelId, "forkger/manga-panel-rfdetr");
  assert.equal(request.modelRevision, "0f3e11d");
  assert.equal(request.modelSha256, "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29");
  assert.equal("modelIdentity" in request, false);
  assert.equal(request.candidates.length, 1);
  assert.deepEqual(Object.keys(request), [
    "revision", "imageWidth", "imageHeight", "coordinateSpace", "modelId", "modelRevision", "modelSha256", "candidates",
  ]);
});

test("allows offline availability from the digest-keyed exact-size cache without reading the model body", async () => {
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  const modelKey = `https://reader.test/__verified_panel_model__/${manifest.source.sha256}`;
  const cachedModel = new Response(null, { headers: { "Content-Length": String(manifest.source.size_bytes) } });
  cachedModel.arrayBuffer = async () => { throw new Error("availability must not allocate the model body"); };
  const cache = {
    match: async (key) => key === modelKey ? cachedModel : undefined,
    put: async () => undefined,
    delete: async () => undefined,
  };
  const previousCaches = globalThis.caches;
  const previousLocation = globalThis.location;
  Object.defineProperty(globalThis, "caches", { configurable: true, value: { open: async () => cache } });
  Object.defineProperty(globalThis, "location", { configurable: true, value: { origin: "https://reader.test" } });
  let modelHeadRequested = false;
  try {
    const available = await checkMangaModelAvailability(async (url) => {
      if (url.includes("manga-panel-rfdetr.v1.json")) return new Response(JSON.stringify(manifest), { status: 200 });
      modelHeadRequested = true;
      return new Response(null, { status: 404 });
    });
    assert.equal(available.source.sha256, manifest.source.sha256);
    assert.equal(modelHeadRequested, false);
  } finally {
    if (previousCaches === undefined) delete globalThis.caches;
    else Object.defineProperty(globalThis, "caches", { configurable: true, value: previousCaches });
    if (previousLocation === undefined) delete globalThis.location;
    else Object.defineProperty(globalThis, "location", { configurable: true, value: previousLocation });
  }
});

test("Comic availability validates the v2 manifest, then HEAD-checks the same-origin C1 artifact size", async () => {
  const v2Path = new URL("../../../public/models/comic-panel-yolo11s-seg.v2.json", import.meta.url);
  const manifest = JSON.parse(await readFile(v2Path, "utf8"));
  const previousCaches = globalThis.caches;
  const previousLocation = globalThis.location;
  Object.defineProperty(globalThis, "caches", { configurable: true, value: { open: async () => { throw new Error("no cache"); } } });
  Object.defineProperty(globalThis, "location", { configurable: true, value: { origin: "https://reader.test" } });
  const requested = [];
  try {
    const entry = browserModelForContentType("comic");
    const fetcher = (size) => async (url, init) => {
      requested.push([url, init?.method ?? "GET"]);
      if (url === "/models/comic-panel-yolo11s-seg.v2.json") return new Response(JSON.stringify(manifest), { status: 200 });
      return new Response(null, { status: 200, headers: { "Content-Length": String(size) } });
    };
    const available = await checkModelAvailability(entry, fetcher(manifest.source.size_bytes));
    assert.equal(available.schema_version, 2);
    assert.deepEqual(requested[1], ["https://reader.test/models/comic-panel-yolo11s-seg-1024.onnx", "HEAD"]);
    await assert.rejects(checkModelAvailability(entry, fetcher(manifest.source.size_bytes + 1)), /Same-origin Comic panel model size mismatch/);
  } finally {
    if (previousCaches === undefined) delete globalThis.caches;
    else Object.defineProperty(globalThis, "caches", { configurable: true, value: previousCaches });
    if (previousLocation === undefined) delete globalThis.location;
    else Object.defineProperty(globalThis, "location", { configurable: true, value: previousLocation });
  }
});
