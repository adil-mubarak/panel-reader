import type { InferenceSession } from "onnxruntime-web";
import type { BrowserModelFamily, BrowserPanelManifest, MangaPanelManifest, YoloSegPanelManifest } from "./manifest";
import {
  MODEL_CACHE_NAME,
  localModelUrl,
  pinnedModelSha256s,
  validateMangaPanelManifest,
  validateYoloSegManifest,
  YOLO_SEG_ANCHORS,
  YOLO_SEG_INPUT_SIZE,
  YOLO_SEG_MASK_COEFFICIENTS,
} from "./manifest";
import { decodeRfdetrPanelTensors } from "./decoder";
import { bandRowsFor, DEFAULT_BAND_BYTES, pilBilinearResizeRows, precomputeCoefficients, type RowSource } from "./pil-resample";
import { opencvLinearLetterboxRows } from "./letterbox";
import { decodeYoloSegBoxes } from "./yolo-decoder";
import { matchesSha256, openModelCache, purgeUnpinnedModels, readVerifiedCachedModel, storeVerifiedModel, WEBGPU_EXECUTION_PROVIDER_ENABLED } from "./model-store";

type WorkerRequest =
  | { type: "infer"; requestId: number; family: BrowserModelFamily; manifest: BrowserPanelManifest; bitmap: ImageBitmap }
  | { type: "cancel"; requestId: number };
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
let loadedManifest: BrowserPanelManifest | null = null;
let cachePurged = false;

scope.onmessage = (event) => {
  if (event.data.type === "cancel") {
    if (activeRequest === event.data.requestId) activeController?.abort();
    return;
  }
  void runInference(event.data);
};

async function runInference(request: Extract<WorkerRequest, { type: "infer" }>): Promise<void> {
  const { requestId, family, manifest, bitmap } = request;
  activeRequest = requestId;
  activeController = new AbortController();
  let storageNote: string | undefined;
  try {
    if (family !== "rfdetr-box" && family !== "yolo-seg") throw new Error("Unsupported browser panel model family.");
    if (!session || !loadedManifest || loadedManifest.source.sha256 !== manifest.source.sha256) {
      await closeSession();
      // Re-check the posted manifest, including the pinned identity, before fetching any model bytes.
      // The validator is chosen by the posted family, and must agree with the manifest's own schema.
      if (family === "rfdetr-box") {
        validateMangaPanelManifest(manifest);
        assertManifestGraph(manifest as MangaPanelManifest);
      } else {
        validateYoloSegManifest(manifest);
      }
      progress(requestId, "loading", 0);
      const loaded = await loadVerifiedSession(manifest, family, activeController.signal, requestId);
      storageNote = loaded.storageNote;
      session = loaded.session;
      executionProvider = loaded.provider;
      fallbackReason = loaded.fallbackReason;
      loadedManifest = manifest;
      progress(requestId, "ready", 100);
    }
    if (manifestFamilyOf(loadedManifest) !== family) throw new Error("Posted model family does not match the loaded manifest.");

    const candidates = family === "rfdetr-box"
      ? await runRfdetr(requestId, bitmap, manifest as MangaPanelManifest)
      : await runYoloSeg(requestId, bitmap, manifest as YoloSegPanelManifest);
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

/** Phase 2 RF-DETR path, unchanged: Pillow-exact stretch to 576, ImageNet normalization, no NMS. */
async function runRfdetr(requestId: number, bitmap: ImageBitmap, manifest: MangaPanelManifest) {
  const signal = activeController!.signal;
  if (signal.aborted) throw abortError();
  progress(requestId, "preprocessing", 0);
  const input = preprocess(bitmap, manifest);
  if (signal.aborted) throw abortError();
  progress(requestId, "inference", 0);
  const outputs = await session!.run({ [manifest.input.name]: new (await runtimeFor(executionProvider!)).Tensor("float32", input, [1, 3, 576, 576]) });
  if (signal.aborted) throw abortError();
  const dets = outputs.dets as unknown as { data: unknown; dims: number[]; type: string } | undefined;
  const labels = outputs.labels as unknown as { data: unknown; dims: number[]; type: string } | undefined;
  if (!dets || !labels || dets.type !== "float32" || labels.type !== "float32"
      || !(dets.data instanceof Float32Array) || !(labels.data instanceof Float32Array)) {
    throw new Error("RF-DETR returned missing or non-FP32 dets/labels outputs.");
  }
  return decodeRfdetrPanelTensors({ data: dets.data, dims: dets.dims }, { data: labels.data, dims: labels.dims });
}

/**
 * C1 path (design §3.3, box-only D4): Ultralytics letterbox with OpenCV uint8 INTER_LINEAR to 1024,
 * pad 114, /255 NCHW with no mean/std, then output0 decode (strict > 0.6, NMS IoU 0.7, max 300) and
 * scale_boxes back to page-normalized top-left boxes. output1 (prototypes) is produced by the graph
 * but never read.
 */
async function runYoloSeg(requestId: number, bitmap: ImageBitmap, manifest: YoloSegPanelManifest) {
  const signal = activeController!.signal;
  if (signal.aborted) throw abortError();
  progress(requestId, "preprocessing", 0);
  const size = manifest.input.preprocessing.size;
  const input = preprocessLetterbox(bitmap, size);
  if (signal.aborted) throw abortError();
  progress(requestId, "inference", 0);
  const outputs = await session!.run({ [manifest.input.name]: new (await runtimeFor(executionProvider!)).Tensor("float32", input, [1, 3, size, size]) });
  if (signal.aborted) throw abortError();
  const output0 = outputs.output0 as unknown as { data: unknown; dims: number[]; type: string } | undefined;
  if (!output0 || output0.type !== "float32" || !(output0.data instanceof Float32Array)) {
    throw new Error("YOLO-seg returned a missing or non-FP32 output0.");
  }
  const { threshold, nms } = manifest.decoding;
  return decodeYoloSegBoxes(
    { data: output0.data, dims: output0.dims },
    { inputSize: size, anchors: YOLO_SEG_ANCHORS, numMasks: YOLO_SEG_MASK_COEFFICIENTS },
    { threshold, iou: nms.iou, maxDet: nms.max_det, preNmsTop: nms.pre_nms_top },
    bitmap.width,
    bitmap.height,
  );
}

function manifestFamilyOf(manifest: BrowserPanelManifest | null): BrowserModelFamily | null {
  if (!manifest) return null;
  return manifest.schema_version === 2 ? manifest.family : "rfdetr-box";
}

function preprocessLetterbox(bitmap: ImageBitmap, size: number): Float32Array {
  assertInferenceDimensions(bitmap);
  const { rgb } = withBandedRows(bitmap, YOLO_SEG_BAND_ROWS, (source, bandRows) => opencvLinearLetterboxRows(source, size, bandRows));
  const plane = size * size;
  const tensor = new Float32Array(plane * 3);
  for (let index = 0; index < plane; index += 1) {
    for (let channel = 0; channel < 3; channel += 1) {
      tensor[channel * plane + index] = rgb[index * 3 + channel] / 255;
    }
  }
  return tensor;
}

/** Band height for the letterbox read; INTER_LINEAR needs two source rows per output row. */
const YOLO_SEG_BAND_ROWS = (width: number) => Math.max(2, Math.floor(DEFAULT_BAND_BYTES / Math.max(1, width * 4)));

function assertInferenceDimensions(bitmap: ImageBitmap): void {
  if (bitmap.width <= 0 || bitmap.height <= 0 || bitmap.width * bitmap.height > 60_000_000) {
    throw new Error("Page image dimensions exceed browser inference limits.");
  }
}

/**
 * Exposes the bitmap as a banded RGBA RowSource composited onto opaque white (Gate 2 alpha rule),
 * through one band-sized canvas, so no full-frame RGBA copy is held at once.
 */
function withBandedRows<T>(bitmap: ImageBitmap, rowsForWidth: (width: number) => number, run: (source: RowSource, bandRows: number) => T): T {
  const width = bitmap.width;
  const height = bitmap.height;
  const bandRows = Math.min(height, rowsForWidth(width));
  const canvas = new OffscreenCanvas(width, bandRows);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("Could not create the inference preprocessing canvas.");
  context.imageSmoothingEnabled = false;
  try {
    return run({
      width,
      height,
      channels: 4,
      readRows(y, count) {
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, width, count);
        context.drawImage(bitmap, 0, y, width, count, 0, 0, width, count);
        return context.getImageData(0, 0, width, count).data;
      },
    }, bandRows);
  } finally {
    canvas.width = 0;
    canvas.height = 0;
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
async function loadVerifiedSession(manifest: BrowserPanelManifest, family: BrowserModelFamily, signal: AbortSignal, requestId: number) {
  const verified = await verifiedModelBytes(manifest, signal, requestId);
  const loaded = await createSession(verified.buffer, family, modelLabel(manifest));
  return { ...loaded, storageNote: verified.storageNote };
}

async function verifiedModelBytes(manifest: BrowserPanelManifest, signal: AbortSignal, requestId: number): Promise<{ buffer: ArrayBuffer; storageNote?: string }> {
  const url = localModelUrl(manifest, scope.location.origin);
  const { cache, note: openNote } = await openModelCache(typeof caches === "undefined" ? undefined : caches, MODEL_CACHE_NAME);
  const label = modelLabel(manifest);
  if (!cachePurged && cache) {
    // Design §4.3: drop cached bytes of models this build no longer pins. Best effort, never awaited.
    cachePurged = true;
    void purgeUnpinnedModels(cache as Cache, pinnedModelSha256s()).catch(() => undefined);
  }
  const cacheKey = new URL(`/__verified_panel_model__/${manifest.source.sha256}`, scope.location.origin).href;
  const cached = await readVerifiedCachedModel(cache, cacheKey, manifest.source.size_bytes, manifest.source.sha256);
  if (cached) {
    progress(requestId, "verified-cache", 100);
    return { buffer: cached };
  }

  const response = await fetch(url, { signal, credentials: "same-origin", cache: "no-store" });
  if (!response.ok) throw new Error(`Same-origin ${label} panel model is unavailable (${response.status}).`);
  const expectedBytes = manifest.source.size_bytes;
  const contentLength = Number(response.headers.get("content-length"));
  if (Number.isFinite(contentLength) && contentLength > 0 && contentLength !== expectedBytes) {
    throw new Error(`${label} panel model size mismatch: expected ${expectedBytes} bytes, received ${contentLength}.`);
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error(`Browser could not stream the ${label} panel model download.`);
  // Stream straight into one buffer of the pinned size: no chunk list plus contiguous copy.
  const bytes = new Uint8Array(expectedBytes);
  let received = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (received + value.byteLength > expectedBytes) {
      await reader.cancel().catch(() => undefined);
      throw new Error(`${label} panel model exceeds its manifest size of ${expectedBytes} bytes.`);
    }
    bytes.set(value, received);
    received += value.byteLength;
    progress(requestId, "downloading", Math.min(99, Math.round(received / expectedBytes * 100)));
  }
  if (received !== expectedBytes) {
    throw new Error(`${label} panel model size mismatch: expected ${expectedBytes} bytes, received ${received}.`);
  }
  const buffer = bytes.buffer;
  if (!(await matchesSha256(buffer, manifest.source.sha256))) throw new Error(`${label} panel model SHA-256 mismatch; the ONNX session was not created.`);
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

async function createSession(modelBytes: ArrayBuffer, family: BrowserModelFamily, label: string): Promise<{ session: InferenceSession; provider: "webgpu" | "wasm"; fallbackReason?: string }> {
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
        validateSession(result, family);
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
    validateSession(result, family);
    return { session: result, provider: "wasm", fallbackReason: reason };
  } catch {
    throw new Error(`Could not create an ONNX Runtime WebGPU or WASM session for the pinned ${label} panel model.`);
  }
}

/** Graph contract per family, checked against the session metadata (21504 anchors for C1 at 1024). */
const SESSION_CONTRACTS: Record<BrowserModelFamily, { label: string; inputs: string[]; outputs: string[]; shapes: number[][] }> = {
  "rfdetr-box": {
    label: "RF-DETR",
    inputs: ["input"],
    outputs: ["dets", "labels"],
    shapes: [[1, 3, 576, 576], [1, 300, 4], [1, 300, 5]],
  },
  "yolo-seg": {
    label: "YOLO-seg",
    inputs: ["images"],
    outputs: ["output0", "output1"],
    shapes: [
      [1, 3, YOLO_SEG_INPUT_SIZE, YOLO_SEG_INPUT_SIZE],
      [1, 4 + 1 + YOLO_SEG_MASK_COEFFICIENTS, YOLO_SEG_ANCHORS],
      [1, YOLO_SEG_MASK_COEFFICIENTS, 256, 256],
    ],
  },
};

function validateSession(value: InferenceSession, family: BrowserModelFamily): void {
  const contract = SESSION_CONTRACTS[family];
  if (value.inputNames.length !== contract.inputs.length || value.inputNames.some((name, index) => name !== contract.inputs[index])
      || value.outputNames.length !== contract.outputs.length || value.outputNames.some((name, index) => name !== contract.outputs[index])) {
    throw new Error(`${contract.label} session input/output names differ from the manifest.`);
  }
  const details = [...value.inputMetadata, ...value.outputMetadata] as Array<{ name?: unknown; type?: unknown; shape?: unknown }>;
  const names = [...contract.inputs, ...contract.outputs];
  if (details.length !== names.length || details.some((detail, index) => detail.name !== names[index]
      || detail.type !== "float32" || !Array.isArray(detail.shape)
      // Exact rank for YOLO-seg; the Phase 2 RF-DETR check is kept as it was (per-axis only).
      || (family === "yolo-seg" && detail.shape.length !== contract.shapes[index].length)
      || detail.shape.some((dimension, axis) => dimension !== contract.shapes[index][axis]))) {
    throw new Error(`${contract.label} session input/output tensor shapes differ from the manifest.`);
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

function modelLabel(manifest: BrowserPanelManifest): string {
  return manifest.schema_version === 2 ? "Comic" : "Manga";
}

function safeMessage(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return "Browser Manga panel inference failed.";
}

function abortError(): Error {
  return new DOMException("Browser inference was cancelled.", "AbortError");
}
