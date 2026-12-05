import type { InferenceSession } from "onnxruntime-web";
import type { MangaPanelManifest } from "./manifest";
import { MODEL_CACHE_NAME, localModelUrl, validateMangaPanelManifest } from "./manifest";
import { decodeRfdetrPanelTensors } from "./decoder";
import { bandRowsFor, pilBilinearResizeRows, precomputeCoefficients } from "./pil-resample";
import { matchesSha256, openModelCache, readVerifiedCachedModel, storeVerifiedModel, WEBGPU_EXECUTION_PROVIDER_ENABLED } from "./model-store";

type WorkerRequest = { type: "infer"; requestId: number; manifest: MangaPanelManifest; bitmap: ImageBitmap } | { type: "cancel"; requestId: number };
type WorkerResponse =
  | { type: "progress"; requestId: number; phase: string; percent?: number }
  | { type: "result"; requestId: number; candidates: ReturnType<typeof decodeRfdetrPanelTensors>; provider: "webgpu" | "wasm"; fallbackReason?: string; storageNote?: string }
  | { type: "error"; requestId: number; message: string };

interface WorkerScope {
  onmessage: ((event: MessageEvent<WorkerRequest>) => void) | null;
  postMessage(message: WorkerResponse): void;
  navigator: Navigator;
  location: Location;
}

const scope = self as unknown as WorkerScope;
let activeRequest: number | null = null;
let activeController: AbortController | null = null;
let session: InferenceSession | null = null;
let executionProvider: "webgpu" | "wasm" | null = null;
let fallbackReason: string | undefined;
let loadedManifest: MangaPanelManifest | null = null;

scope.onmessage = (event) => {
  if (event.data.type === "cancel") {
    if (activeRequest === event.data.requestId) activeController?.abort();
    return;
  }
  void runInference(event.data);
};

async function runInference(request: Extract<WorkerRequest, { type: "infer" }>): Promise<void> {
  const { requestId, manifest, bitmap } = request;
  activeRequest = requestId;
  activeController = new AbortController();
  let storageNote: string | undefined;
  try {
    if (!session || !loadedManifest || loadedManifest.source.sha256 !== manifest.source.sha256) {
      await closeSession();
      // Re-check the posted manifest, including the pinned identity, before fetching any model bytes.
      validateMangaPanelManifest(manifest);
      assertManifestGraph(manifest);
      progress(requestId, "loading", 0);
      const loaded = await loadVerifiedSession(manifest, activeController.signal, requestId);
      storageNote = loaded.storageNote;
      session = loaded.session;
      executionProvider = loaded.provider;
      fallbackReason = loaded.fallbackReason;
      loadedManifest = manifest;
      progress(requestId, "ready", 100);
    }

    if (activeController.signal.aborted) throw abortError();
    progress(requestId, "preprocessing", 0);
    const input = preprocess(bitmap, manifest);
    if (activeController.signal.aborted) throw abortError();
    progress(requestId, "inference", 0);
    const outputs = await session!.run({ [manifest.input.name]: new (await runtimeFor(executionProvider!)).Tensor("float32", input, [1, 3, 576, 576]) });
    if (activeController.signal.aborted) throw abortError();
    const dets = outputs.dets as unknown as { data: unknown; dims: number[]; type: string } | undefined;
    const labels = outputs.labels as unknown as { data: unknown; dims: number[]; type: string } | undefined;
    if (!dets || !labels || dets.type !== "float32" || labels.type !== "float32"
        || !(dets.data instanceof Float32Array) || !(labels.data instanceof Float32Array)) {
      throw new Error("RF-DETR returned missing or non-FP32 dets/labels outputs.");
    }
    const candidates = decodeRfdetrPanelTensors({ data: dets.data, dims: dets.dims }, { data: labels.data, dims: labels.dims });
    progress(requestId, "complete", 100);
    scope.postMessage({ type: "result", requestId, candidates, provider: executionProvider!, fallbackReason, storageNote });
  } catch (cause) {
    if (!activeController.signal.aborted) {
      scope.postMessage({ type: "error", requestId, message: safeMessage(cause) });
    }
  } finally {
    bitmap.close();
    if (activeRequest === requestId) {
      activeRequest = null;
      activeController = null;
    }
  }
}

function preprocess(bitmap: ImageBitmap, manifest: MangaPanelManifest): Float32Array {
  if (bitmap.width <= 0 || bitmap.height <= 0 || bitmap.width * bitmap.height > 60_000_000) {
    throw new Error("Page image dimensions exceed browser inference limits.");
  }
  const width = manifest.input.shape[3];
  const height = manifest.input.shape[2];
  const rgb = resizeLikePillowBilinear(bitmap, width, height);
  const tensor = new Float32Array(width * height * 3);
  const plane = width * height;
  const { mean, std } = manifest.input.preprocessing;
  for (let index = 0; index < plane; index += 1) {
    for (let channel = 0; channel < 3; channel += 1) {
      tensor[channel * plane + index] = (rgb[index * 3 + channel] / 255 - mean[channel]) / std[channel];
    }
  }
  return tensor;
}

/**
 * Pillow-exact BILINEAR stretch (Gate 2 contract) of the full-resolution decoded page. The page is
 * read in row bands through a band-sized canvas, so no full-frame RGBA copy is held at once.
 * The bitmap is created by decodeRawPageBitmap without color management and with unpremultiplied
 * alpha; it is composited onto white here. 16-bit sources are reduced to 8-bit by the browser decoder
 * (not controllable from JS; see the Gate 2 tolerance note).
 */
function resizeLikePillowBilinear(bitmap: ImageBitmap, outWidth: number, outHeight: number): Uint8Array {
  const width = bitmap.width;
  const height = bitmap.height;
  const bandRows = Math.min(height, bandRowsFor(width, 4, precomputeCoefficients(height, outHeight).stride));
  const canvas = new OffscreenCanvas(width, bandRows);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("Could not create the inference preprocessing canvas.");
  // 1:1 integer-offset copies only; disabling smoothing guarantees no resampling by the canvas.
  context.imageSmoothingEnabled = false;
  try {
    return pilBilinearResizeRows({
      width,
      height,
      channels: 4,
      readRows(y, count) {
        // Composite onto opaque white (Gate 2 alpha rule, like Python alpha_composite onto white then RGB).
        // Opaque and fully transparent pixels are exact; partial alpha may differ by 1 level because canvas
        // blending runs in premultiplied 8-bit.
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, width, count);
        context.drawImage(bitmap, 0, y, width, count, 0, 0, width, count);
        return context.getImageData(0, 0, width, count).data;
      },
    }, outWidth, outHeight, bandRows);
  } finally {
    // Release the band backing store immediately instead of waiting for GC.
    canvas.width = 0;
    canvas.height = 0;
  }
}

/**
 * Returns model bytes whose size and SHA-256 match the manifest. SHA-256 verification is mandatory
 * on both the cached and downloaded paths; CacheStorage failures only skip caching.
 */
/**
 * Keeps the only reference to the verified model bytes inside this call, so they become unreachable
 * as soon as ONNX Runtime has copied them into its WASM heap instead of living through inference.
 */
async function loadVerifiedSession(manifest: MangaPanelManifest, signal: AbortSignal, requestId: number) {
  const verified = await verifiedModelBytes(manifest, signal, requestId);
  const loaded = await createSession(verified.buffer);
  return { ...loaded, storageNote: verified.storageNote };
}

async function verifiedModelBytes(manifest: MangaPanelManifest, signal: AbortSignal, requestId: number): Promise<{ buffer: ArrayBuffer; storageNote?: string }> {
  const url = localModelUrl(manifest, scope.location.origin);
  const { cache, note: openNote } = await openModelCache(typeof caches === "undefined" ? undefined : caches, MODEL_CACHE_NAME);
  const cacheKey = new URL(`/__verified_panel_model__/${manifest.source.sha256}`, scope.location.origin).href;
  const cached = await readVerifiedCachedModel(cache, cacheKey, manifest.source.size_bytes, manifest.source.sha256);
  if (cached) {
    progress(requestId, "verified-cache", 100);
    return { buffer: cached };
  }

  const response = await fetch(url, { signal, credentials: "same-origin", cache: "no-store" });
  if (!response.ok) throw new Error(`Same-origin Manga panel model is unavailable (${response.status}).`);
  const expectedBytes = manifest.source.size_bytes;
  const contentLength = Number(response.headers.get("content-length"));
  if (Number.isFinite(contentLength) && contentLength > 0 && contentLength !== expectedBytes) {
    throw new Error(`Manga panel model size mismatch: expected ${expectedBytes} bytes, received ${contentLength}.`);
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Browser could not stream the Manga panel model download.");
  // Stream straight into one buffer of the pinned size: no chunk list plus contiguous copy.
  const bytes = new Uint8Array(expectedBytes);
  let received = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (received + value.byteLength > expectedBytes) {
      await reader.cancel().catch(() => undefined);
      throw new Error(`Manga panel model exceeds its manifest size of ${expectedBytes} bytes.`);
    }
    bytes.set(value, received);
    received += value.byteLength;
    progress(requestId, "downloading", Math.min(99, Math.round(received / expectedBytes * 100)));
  }
  if (received !== expectedBytes) {
    throw new Error(`Manga panel model size mismatch: expected ${expectedBytes} bytes, received ${received}.`);
  }
  const buffer = bytes.buffer;
  if (!(await matchesSha256(buffer, manifest.source.sha256))) throw new Error("Manga panel model SHA-256 mismatch; the ONNX session was not created.");
  const storeNote = await storeVerifiedModel(cache, cacheKey, buffer, expectedBytes);
  progress(requestId, "verified", 100);
  return { buffer, storageNote: openNote ?? storeNote };
}

function assertManifestGraph(manifest: MangaPanelManifest): void {
  if (manifest.input.name !== "input" || manifest.input.shape[0] !== 1 || manifest.input.shape[1] !== 3
      || manifest.input.shape[2] !== 576 || manifest.input.shape[3] !== 576
      || manifest.outputs[0].name !== "dets" || manifest.outputs[0].shape.join(",") !== "1,300,4"
      || manifest.outputs[1].name !== "labels" || manifest.outputs[1].shape.join(",") !== "1,300,5") {
    throw new Error("Manga panel model graph differs from the verified RF-DETR contract.");
  }
}

async function createSession(modelBytes: ArrayBuffer): Promise<{ session: InferenceSession; provider: "webgpu" | "wasm"; fallbackReason?: string }> {
  const gpu = WEBGPU_EXECUTION_PROVIDER_ENABLED
    ? (scope.navigator as Navigator & { gpu?: { requestAdapter(): Promise<unknown | null> } }).gpu
    : undefined;
  let reason: string | undefined = WEBGPU_EXECUTION_PROVIDER_ENABLED
    ? "WebGPU is not exposed in the inference worker; loaded the WASM session."
    : undefined;
  if (gpu) {
    try {
      const adapter = await gpu.requestAdapter();
      if (adapter) {
        const runtime = await import("onnxruntime-web/webgpu");
        const result = await runtime.InferenceSession.create(modelBytes, { executionProviders: ["webgpu"] });
        validateSession(result);
        return { session: result, provider: "webgpu" };
      }
      reason = "WebGPU is present but no adapter is available; loaded the WASM session.";
    } catch {
      reason = "WebGPU session setup failed; loaded the WASM session.";
    }
  }
  try {
    const runtime = await import("onnxruntime-web");
    const result = await runtime.InferenceSession.create(modelBytes, { executionProviders: ["wasm"] });
    validateSession(result);
    return { session: result, provider: "wasm", fallbackReason: reason };
  } catch {
    throw new Error("Could not create an ONNX Runtime WebGPU or WASM session for the pinned Manga panel model.");
  }
}

function validateSession(value: InferenceSession): void {
  if (value.inputNames.length !== 1 || value.inputNames[0] !== "input"
      || value.outputNames.length !== 2 || value.outputNames[0] !== "dets" || value.outputNames[1] !== "labels") {
    throw new Error("RF-DETR session input/output names differ from the manifest.");
  }
  const details = [...value.inputMetadata, ...value.outputMetadata] as Array<{ name?: unknown; type?: unknown; shape?: unknown }>;
  const expected = [
    { name: "input", shape: [1, 3, 576, 576] },
    { name: "dets", shape: [1, 300, 4] },
    { name: "labels", shape: [1, 300, 5] },
  ];
  if (details.length !== expected.length || details.some((detail, index) => detail.name !== expected[index].name
      || detail.type !== "float32" || !Array.isArray(detail.shape)
      || detail.shape.some((dimension, axis) => dimension !== expected[index].shape[axis]))) {
    throw new Error("RF-DETR session input/output tensor shapes differ from the manifest.");
  }
}

async function runtimeFor(provider: "webgpu" | "wasm") {
  return provider === "webgpu" ? import("onnxruntime-web/webgpu") : import("onnxruntime-web");
}

async function closeSession(): Promise<void> {
  const old = session;
  session = null;
  executionProvider = null;
  fallbackReason = undefined;
  loadedManifest = null;
  if (old) await old.release().catch(() => undefined);
}

function progress(requestId: number, phase: string, percent?: number): void {
  scope.postMessage({ type: "progress", requestId, phase, percent });
}

function safeMessage(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return "Browser Manga panel inference failed.";
}

function abortError(): Error {
  return new DOMException("Browser inference was cancelled.", "AbortError");
}
