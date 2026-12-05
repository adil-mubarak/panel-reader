/**
 * Phase 2 runs browser inference on ONNX Runtime Web WASM only. The WebGPU path is kept in
 * the worker but disabled until Gate 4 (supported browsers/devices, WASM/WebGPU behavior,
 * latency, memory; see docs/phases/phase-2/PHASE_2_COMPLETION_REPORT.md) has measured it.
 */
export const WEBGPU_EXECUTION_PROVIDER_ENABLED = false;

type CacheLike = Pick<Cache, "match" | "put" | "delete">;
type CacheStorageLike = Pick<CacheStorage, "open">;

export const CACHE_UNAVAILABLE_NOTE = "Browser storage was unavailable, so the verified model was not cached; it will be downloaded again next time.";
export const CACHE_WRITE_FAILED_NOTE = "The verified model could not be saved to browser storage (it may be full); it will be downloaded again next time.";

/** Opens the verified-model cache. Failure is not fatal: inference continues without caching. */
export async function openModelCache(storage: CacheStorageLike | undefined, name: string): Promise<{ cache: CacheLike | null; note?: string }> {
  try {
    if (!storage) return { cache: null, note: CACHE_UNAVAILABLE_NOTE };
    return { cache: await storage.open(name) };
  } catch {
    return { cache: null, note: CACHE_UNAVAILABLE_NOTE };
  }
}

/**
 * Returns cached model bytes only when their size and SHA-256 match the manifest. A mismatched
 * entry is deleted (best effort). Cache read errors fall through to a fresh download.
 */
export async function readVerifiedCachedModel(cache: CacheLike | null, key: string, sizeBytes: number, sha256: string): Promise<ArrayBuffer | null> {
  if (!cache) return null;
  let buffer: ArrayBuffer;
  try {
    const cached = await cache.match(key);
    if (!cached) return null;
    buffer = await cached.arrayBuffer();
  } catch {
    return null;
  }
  if (buffer.byteLength === sizeBytes && await matchesSha256(buffer, sha256)) return buffer;
  await cache.delete(key).catch(() => false);
  return null;
}

/** Stores already-verified bytes. Returns a user-facing note when storage fails instead of throwing. */
export async function storeVerifiedModel(cache: CacheLike | null, key: string, buffer: ArrayBuffer, sizeBytes: number): Promise<string | undefined> {
  if (!cache) return undefined;
  try {
    // A BufferSource body would be copied by the Response constructor; a stream over a view of the
    // same buffer lets CacheStorage persist the bytes without a second full in-memory copy.
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new Uint8Array(buffer));
        controller.close();
      },
    });
    await cache.put(key, new Response(body, { headers: {
      "Content-Type": "application/onnx",
      "Content-Length": String(sizeBytes),
    } }));
    return undefined;
  } catch {
    return CACHE_WRITE_FAILED_NOTE;
  }
}

export async function matchesSha256(buffer: ArrayBuffer, expected: string): Promise<boolean> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  const hex = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  return hex === expected.toLowerCase();
}

/** Human-readable approximate download size, e.g. 120,592,688 bytes -> "~121 MB". */
export function approximateDownloadSize(sizeBytes: number): string {
  return `~${Math.round(sizeBytes / 1_000_000)} MB`;
}
