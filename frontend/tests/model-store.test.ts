import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import {
  approximateDownloadSize,
  CACHE_UNAVAILABLE_NOTE,
  CACHE_WRITE_FAILED_NOTE,
  openModelCache,
  purgeUnpinnedModels,
  readVerifiedCachedModel,
  storeVerifiedModel,
  WEBGPU_EXECUTION_PROVIDER_ENABLED,
} from "../src/reader/inference/model-store.ts";

const bytes = new TextEncoder().encode("verified model bytes").buffer as ArrayBuffer;
const sha = createHash("sha256").update(new Uint8Array(bytes)).digest("hex");
const KEY = "https://reader.test/__verified_panel_model__/x";

function memoryCache() {
  const entries = new Map<string, Response>();
  const deleted: string[] = [];
  return {
    entries,
    deleted,
    match: async (key: string) => entries.get(key)?.clone(),
    put: async (key: string, response: Response) => { entries.set(key, response); },
    delete: async (key: string) => { deleted.push(key); return entries.delete(key); },
  };
}

test("Phase 2 forces the WASM execution provider until Gate 4 measures WebGPU", () => {
  assert.equal(WEBGPU_EXECUTION_PROVIDER_ENABLED, false);
});

test("CacheStorage open failure or absence is non-fatal and yields a note", async () => {
  assert.deepEqual(await openModelCache({ open: async () => { throw new DOMException("denied", "SecurityError"); } }, "c"), { cache: null, note: CACHE_UNAVAILABLE_NOTE });
  assert.deepEqual(await openModelCache(undefined, "c"), { cache: null, note: CACHE_UNAVAILABLE_NOTE });
  assert.equal(await readVerifiedCachedModel(null, KEY, bytes.byteLength, sha), null);
  assert.equal(await storeVerifiedModel(null, KEY, bytes, bytes.byteLength), undefined);
});

test("cache put failure (for example quota) is non-fatal and yields a note", async () => {
  const cache = { ...memoryCache(), put: async () => { throw new DOMException("full", "QuotaExceededError"); } };
  assert.equal(await storeVerifiedModel(cache, KEY, bytes, bytes.byteLength), CACHE_WRITE_FAILED_NOTE);
});

test("cached bytes are returned only after size and SHA-256 verification", async () => {
  const cache = memoryCache();
  assert.equal(await storeVerifiedModel(cache, KEY, bytes, bytes.byteLength), undefined);
  const hit = await readVerifiedCachedModel(cache, KEY, bytes.byteLength, sha);
  assert.deepEqual(new Uint8Array(hit!), new Uint8Array(bytes));
  assert.equal(cache.entries.get(KEY)?.headers.get("content-length"), String(bytes.byteLength));
});

test("a cached model with the wrong digest or size is rejected and evicted", async () => {
  const cache = memoryCache();
  await storeVerifiedModel(cache, KEY, bytes, bytes.byteLength);
  assert.equal(await readVerifiedCachedModel(cache, KEY, bytes.byteLength, "0".repeat(64)), null);
  assert.deepEqual(cache.deleted, [KEY]);
  await storeVerifiedModel(cache, KEY, bytes, bytes.byteLength);
  assert.equal(await readVerifiedCachedModel(cache, KEY, bytes.byteLength + 1, sha), null);
});

test("cache read errors fall back to a fresh download instead of failing", async () => {
  const cache = { ...memoryCache(), match: async () => { throw new Error("broken cache"); } };
  assert.equal(await readVerifiedCachedModel(cache, KEY, bytes.byteLength, sha), null);
});

test("download size disclosure rounds the manifest size", () => {
  assert.equal(approximateDownloadSize(120_592_688), "~121 MB");
});

test("cache purge removes only verified-model entries whose SHA-256 is not pinned", async () => {
  const pinnedA = "a".repeat(64);
  const pinnedB = "b".repeat(64);
  const unpinned = "c".repeat(64);
  const keys = [
    `https://reader.test/__verified_panel_model__/${pinnedA}`,
    `https://reader.test/__verified_panel_model__/${pinnedB.toUpperCase()}`,
    `https://reader.test/__verified_panel_model__/${unpinned}`,
    "https://reader.test/models/manga-panel-rfdetr.v1.json",
  ];
  const entries = new Set(keys);
  const cache = {
    keys: async () => [...entries].map((url) => new Request(url)),
    delete: async (request: RequestInfo | URL) => entries.delete(typeof request === "string" ? request : (request as Request).url),
  };
  const deleted = await purgeUnpinnedModels(cache as unknown as Cache, new Set([pinnedA, pinnedB]));
  assert.deepEqual(deleted, [keys[2]]);
  assert.deepEqual([...entries], [keys[0], keys[1], keys[3]]);
});

test("cache purge is best effort: no cache, keys() failure, or delete failure never throws", async () => {
  assert.deepEqual(await purgeUnpinnedModels(null, new Set()), []);
  assert.deepEqual(await purgeUnpinnedModels({ keys: async () => { throw new Error("broken"); }, delete: async () => true } as unknown as Cache, new Set()), []);
  const failingDelete = {
    keys: async () => [new Request(`https://reader.test/__verified_panel_model__/${"d".repeat(64)}`)],
    delete: async () => { throw new Error("locked"); },
  };
  assert.deepEqual(await purgeUnpinnedModels(failingDelete as unknown as Cache, new Set()), []);
});
