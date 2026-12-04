import type { InferenceSession } from "onnxruntime-web";
import type { MangaPanelManifest } from "./manifest";
import { MODEL_CACHE_NAME, localModelUrl } from "./manifest";
import { decodeRfdetrPanelTensors } from "./decoder";

type WorkerRequest = { type: "infer"; requestId: number; manifest: MangaPanelManifest; bitmap: ImageBitmap } | { type: "cancel"; requestId: number };
type WorkerResponse =
  | { type: "progress"; requestId: number; phase: string; percent?: number }
  | { type: "result"; requestId: number; candidates: ReturnType<typeof decodeRfdetrPanelTensors>; provider: "webgpu" | "wasm"; fallbackReason?: string }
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
  try {
    if (!session || !loadedManifest || loadedManifest.source.sha256 !== manifest.source.sha256) {
      await closeSession();
      progress(requestId, "loading", 0);
      const modelBytes = await verifiedModelBytes(manifest, activeController.signal, requestId);
      assertManifestGraph(manifest);
      const loaded = await createSession(modelBytes);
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
    scope.postMessage({ type: "result", requestId, candidates, provider: executionProvider!, fallbackReason });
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
  const canvas = new OffscreenCanvas(width, height);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("Could not create the inference preprocessing canvas.");
  context.drawImage(bitmap, 0, 0, width, height);
  const pixels = context.getImageData(0, 0, width, height).data;
  const tensor = new Float32Array(width * height * 3);
  const plane = width * height;
  const { mean, std } = manifest.input.preprocessing;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const pixelIndex = (y * width + x) * 4;
      const tensorIndex = y * width + x;
      for (let channel = 0; channel < 3; channel += 1) {
        tensor[channel * plane + tensorIndex] = (pixels[pixelIndex + channel] / 255 - mean[channel]) / std[channel];
      }
    }
  }
  return tensor;
}

async function verifiedModelBytes(manifest: MangaPanelManifest, signal: AbortSignal, requestId: number): Promise<ArrayBuffer> {
  const url = localModelUrl(manifest, scope.location.origin);
  const cache = await caches.open(MODEL_CACHE_NAME);
  const cacheKey = new URL(`/__verified_panel_model__/${manifest.source.sha256}`, scope.location.origin).href;
  const cached = await cache.match(cacheKey);
  if (cached) {
    const buffer = await cached.arrayBuffer();
    if (buffer.byteLength === manifest.source.size_bytes && await matchesSha256(buffer, manifest.source.sha256)) {
      progress(requestId, "verified-cache", 100);
      return buffer;
    }
    await cache.delete(cacheKey);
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
  const chunks: Uint8Array[] = [];
  let received = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    received += value.byteLength;
    if (received > expectedBytes) throw new Error(`Manga panel model exceeds its manifest size of ${expectedBytes} bytes.`);
    chunks.push(value);
    progress(requestId, "downloading", Math.min(99, Math.round(received / expectedBytes * 100)));
  }
  const bytes = new Uint8Array(received);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  const buffer = bytes.buffer;
  if (buffer.byteLength !== expectedBytes) {
    throw new Error(`Manga panel model size mismatch: expected ${expectedBytes} bytes, received ${buffer.byteLength}.`);
  }
  if (!(await matchesSha256(buffer, manifest.source.sha256))) throw new Error("Manga panel model SHA-256 mismatch; the ONNX session was not created.");
  await cache.put(cacheKey, new Response(buffer.slice(0), { headers: {
    "Content-Type": "application/onnx",
    "Content-Length": String(expectedBytes),
  } }));
  progress(requestId, "verified", 100);
  return buffer;
}

async function matchesSha256(buffer: ArrayBuffer, expected: string): Promise<boolean> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  const hex = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  return hex === expected.toLowerCase();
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
  const gpu = (scope.navigator as Navigator & { gpu?: { requestAdapter(): Promise<unknown | null> } }).gpu;
  let reason = "WebGPU is not exposed in the inference worker; loaded the WASM session.";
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
