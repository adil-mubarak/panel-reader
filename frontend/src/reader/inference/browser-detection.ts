import type { NormalizedRfdetrPanelBox } from "./geometry";
import {
  browserModelLabel,
  fetchBrowserPanelManifest,
  fetchMangaPanelManifest,
  localModelUrl,
  manifestFamily,
  MODEL_CACHE_NAME,
  type BrowserModelFamily,
  type BrowserPanelManifest,
  type MangaPanelManifest,
  type ModelIdentity,
  type PinnedBrowserModelEntry,
} from "./manifest";

export interface BrowserDetectionRequest {
  revision: number;
  imageWidth: number;
  imageHeight: number;
  coordinateSpace: "normalized_page";
  modelId: string;
  modelRevision: string;
  modelSha256: string;
  candidates: NormalizedRfdetrPanelBox[];
}

export type InferenceProgress = { phase: string; percent?: number };
export interface LocalInferenceResult {
  candidates: NormalizedRfdetrPanelBox[];
  provider: "webgpu" | "wasm";
  fallbackReason?: string;
  /** Non-fatal note, e.g. the verified model could not be cached in browser storage. */
  storageNote?: string;
}

export async function checkMangaModelAvailability(fetcher: typeof fetch = fetch): Promise<MangaPanelManifest> {
  return confirmModelArtifact(await fetchMangaPanelManifest(fetcher), "Manga", fetcher);
}

/**
 * Fetches and validates the pinned entry's manifest, then confirms the same-origin artifact is present
 * (digest-keyed exact-size cache hit, else a same-origin HEAD). Model bytes are verified in the worker.
 */
export async function checkModelAvailability(entry: PinnedBrowserModelEntry, fetcher: typeof fetch = fetch): Promise<BrowserPanelManifest> {
  return confirmModelArtifact(await fetchBrowserPanelManifest(entry, fetcher), browserModelLabel(entry), fetcher);
}

/** UI label ("Manga", "Comic") for a validated manifest. */
export function manifestLabel(manifest: BrowserPanelManifest): string {
  return manifest.schema_version === 2 ? browserModelLabel({ contentTypes: manifest.content_types }) : "Manga";
}

async function confirmModelArtifact<T extends BrowserPanelManifest>(manifest: T, label: string, fetcher: typeof fetch): Promise<T> {
  const origin = location.origin;
  const cacheKey = new URL(`/__verified_panel_model__/${manifest.source.sha256}`, origin).href;
  try {
    const cache = await caches.open(MODEL_CACHE_NAME);
    const cached = await cache.match(cacheKey);
    if (cached) {
      const cachedBytes = Number(cached.headers.get("content-length"));
      if (cachedBytes === manifest.source.size_bytes) return manifest;
    }
  } catch {
    // Cache API may be unavailable; same-origin HEAD remains the non-offline preflight.
  }
  const artifact = await fetcher(localModelUrl(manifest, origin), {
    method: "HEAD",
    cache: "no-store",
    credentials: "same-origin",
  });
  if (!artifact.ok) throw new Error(`Same-origin ${label} panel model is unavailable (${artifact.status}).`);
  const contentLength = Number(artifact.headers.get("content-length"));
  if (Number.isFinite(contentLength) && contentLength > 0 && contentLength !== manifest.source.size_bytes) {
    throw new Error(`Same-origin ${label} panel model size mismatch: expected ${manifest.source.size_bytes} bytes, received ${contentLength}.`);
  }
  return manifest;
}

/** Largest accepted max(w/h, h/w) for on-device detection (mirrors the Go route's 422 unsupported_aspect). */
export const BROWSER_MAX_ASPECT = 2.0;

/** Returns a user-facing reason when the stored page shape is outside the on-device detection bound. */
export function browserAspectError(width: number, height: number, modelLabel = "Manga"): string | null {
  if (!(width > 0) || !(height > 0) || Math.max(width, height) / Math.min(width, height) > BROWSER_MAX_ASPECT) {
    return `On-device ${modelLabel} detection supports pages up to a 2:1 aspect ratio. Use server detection for this page.`;
  }
  return null;
}

/**
 * Bitmap options for the inference raster (Gate 2 edge rules): skip color management and keep
 * alpha unpremultiplied so the worker can composite onto white like the Python reference.
 *
 * Orientation: the current HTML spec only defines "from-image" (default) and "flipY"; the old
 * "none" value was renamed to "from-image". "none" is requested so that engines that still treat it
 * as "ignore EXIF orientation" give the raw raster; engines that reject it fall back to the default.
 * The client therefore cannot guarantee a raw (un-oriented) raster. The trusted defense is the Go
 * route's 422 unsupported_orientation plus the stored-dimension check below.
 */
export const RAW_BITMAP_OPTIONS: ImageBitmapOptions = {
  imageOrientation: "none",
  colorSpaceConversion: "none",
  premultiplyAlpha: "none",
};

type BitmapFactory = (image: Blob, options: ImageBitmapOptions) => Promise<ImageBitmap>;

/**
 * Decodes the page bytes (not an already-oriented <img>) into an ImageBitmap and requires its size to
 * equal the stored page size, so a 90-degree EXIF rotation applied by the browser is caught before inference.
 */
export async function decodeRawPageBitmap(
  blob: Blob,
  storedWidth: number,
  storedHeight: number,
  create: BitmapFactory = (image, options) => createImageBitmap(image, options),
): Promise<{ bitmap: ImageBitmap; orientationOption: "none" | "from-image" }> {
  let bitmap: ImageBitmap;
  let orientationOption: "none" | "from-image" = "none";
  try {
    bitmap = await create(blob, RAW_BITMAP_OPTIONS);
  } catch (cause) {
    if (!(cause instanceof TypeError)) throw cause;
    orientationOption = "from-image";
    bitmap = await create(blob, { ...RAW_BITMAP_OPTIONS, imageOrientation: "from-image" });
  }
  if (bitmap.width !== storedWidth || bitmap.height !== storedHeight) {
    const decoded = `${bitmap.width} × ${bitmap.height}`;
    bitmap.close();
    throw new Error(`The decoded page is ${decoded} but the stored page is ${storedWidth} × ${storedHeight}; it may be rotated by EXIF metadata. Use server detection for this page.`);
  }
  return { bitmap, orientationOption };
}

/** Smallest accepted candidate side, in stored page pixels (mirrors the Go browser-detection route). */
export const MIN_CANDIDATE_SIDE_PIXELS = 1;

/**
 * Drops normalized candidates narrower or shorter than one stored page pixel. The Go route rejects the
 * whole submission if any candidate is below that size, so they are filtered before ordering and submit.
 * Uses the same float64 expression as the server (normalized extent * page dimension).
 */
export function dropSubPixelCandidates<T extends { width: number; height: number }>(candidates: readonly T[], imageWidth: number, imageHeight: number): T[] {
  return candidates.filter((candidate) => candidate.width * imageWidth >= MIN_CANDIDATE_SIDE_PIXELS
    && candidate.height * imageHeight >= MIN_CANDIDATE_SIDE_PIXELS);
}

export function createBrowserDetectionRequest(
  revision: number,
  imageWidth: number,
  imageHeight: number,
  identity: ModelIdentity,
  candidates: NormalizedRfdetrPanelBox[],
): BrowserDetectionRequest {
  if (!Number.isSafeInteger(revision) || revision < 0 || !Number.isSafeInteger(imageWidth) || imageWidth <= 0
      || !Number.isSafeInteger(imageHeight) || imageHeight <= 0) {
    throw new Error("Browser detection requires a valid captured page revision and dimensions.");
  }
  return {
    revision,
    imageWidth,
    imageHeight,
    coordinateSpace: "normalized_page",
    modelId: identity.modelId,
    modelRevision: identity.modelRevision,
    modelSha256: identity.sha256,
    candidates,
  };
}

/**
 * Overall bound for one browser detection request (F8): page decode, model download/verification,
 * session setup, preprocessing, and inference. Submitting candidates to the Go route is not included.
 */
export const INFERENCE_TIMEOUT_MS = 120_000;

/** Maps worker progress phases to the wording used in a timeout message ("timed out while …"). */
export function inferenceDeadlinePhase(workerPhase: string, modelLabel = "Manga"): string {
  switch (workerPhase) {
    case "loading":
    case "downloading":
      return `downloading and verifying the ${modelLabel} model`;
    case "verified-cache":
    case "verified":
      return "starting the ONNX session";
    case "ready":
    case "preprocessing":
      return "preparing the page tensor";
    case "inference":
    case "complete":
      return `running the ${modelLabel} model`;
    default:
      return "running browser inference";
  }
}

/**
 * Runs `task` under one deadline that starts immediately (before page decode). On timeout the task's
 * signal is aborted, which terminates the inference worker, and the promise rejects with an error that
 * names the phase in progress. A parent abort (user cancel) rejects with an AbortError.
 */
export async function runWithInferenceDeadline<T>(
  parentSignal: AbortSignal,
  task: (signal: AbortSignal, setPhase: (phase: string) => void) => Promise<T>,
  timeoutMs = INFERENCE_TIMEOUT_MS,
  modelLabel = "Manga",
): Promise<T> {
  if (parentSignal.aborted) throw abortError();
  const controller = new AbortController();
  let phase = "starting browser inference";
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onParentAbort: (() => void) | undefined;
  const stopped = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      const seconds = Math.round(timeoutMs / 1000);
      reject(new Error(`Browser ${modelLabel} panel inference timed out after ${seconds} s while ${phase}; the inference worker was stopped. Try again or use server detection.`));
      controller.abort();
    }, timeoutMs);
    onParentAbort = () => {
      reject(abortError());
      controller.abort();
    };
    parentSignal.addEventListener("abort", onParentAbort, { once: true });
  });
  try {
    return await Promise.race([task(controller.signal, (next) => { phase = next; }), stopped]);
  } finally {
    clearTimeout(timer);
    if (onParentAbort) parentSignal.removeEventListener("abort", onParentAbort);
  }
}

/** Message posted to inference.worker.ts; `family` selects the RF-DETR or YOLO-seg path. */
export type InferenceWorkerRequest =
  | { type: "infer"; requestId: number; family: BrowserModelFamily; manifest: BrowserPanelManifest; bitmap: ImageBitmap }
  | { type: "cancel"; requestId: number };

export class PanelInferenceWorker {
  private worker: Worker | null = null;

  private nextRequestId = 0;
  private active: {
    id: number;
    resolve: (result: LocalInferenceResult) => void;
    reject: (error: Error) => void;
    onProgress: (progress: InferenceProgress) => void;
    signal: AbortSignal;
    abortListener: () => void;
    label: string;
  } | null = null;

  /** Takes ownership of `bitmap`: it is transferred to the worker or closed on failure. */
  async run(
    bitmap: ImageBitmap,
    manifest: BrowserPanelManifest,
    signal: AbortSignal,
    onProgress: (progress: InferenceProgress) => void,
  ): Promise<LocalInferenceResult> {
    if (signal.aborted) { bitmap.close(); throw abortError(); }
    if (this.active) { bitmap.close(); throw new Error(`${workerLabel(manifest)} panel inference is already running.`); }
    const imageWidth = bitmap.width;
    const imageHeight = bitmap.height;
    if (!Number.isSafeInteger(imageWidth) || !Number.isSafeInteger(imageHeight)
        || imageWidth <= 0 || imageHeight <= 0 || imageWidth * imageHeight > 60_000_000) {
      bitmap.close();
      throw new Error("Page image dimensions exceed browser inference limits (60 megapixels).");
    }
    const id = ++this.nextRequestId;
    const worker = this.getWorker();
    return new Promise((resolve, reject) => {
      const abortListener = () => {
        bitmap.close();
        this.terminateWorker();
        reject(abortError());
      };
      this.active = { id, resolve, reject, onProgress, signal, abortListener, label: workerLabel(manifest) };
      signal.addEventListener("abort", abortListener, { once: true });
      const message: InferenceWorkerRequest = { type: "infer", requestId: id, family: workerFamily(manifest), manifest, bitmap };
      worker.postMessage(message, [bitmap]);
    });
  }

  dispose(): void {
    this.terminateWorker();
  }

  private getWorker(): Worker {
    if (this.worker) return this.worker;
    const worker = new Worker(new URL("./inference.worker.ts", import.meta.url), { type: "module", name: "panel-inference" });
    worker.onmessage = (event: MessageEvent<{
      type: "progress" | "result" | "error";
      requestId: number;
      phase?: string;
      percent?: number;
      candidates?: NormalizedRfdetrPanelBox[];
      provider?: "webgpu" | "wasm";
      fallbackReason?: string;
      storageNote?: string;
      message?: string;
    }>) => {
      const pending = this.active;
      if (!pending || pending.id !== event.data.requestId || pending.signal.aborted) return;
      if (event.data.type === "progress") {
        pending.onProgress({ phase: event.data.phase ?? "working", percent: event.data.percent });
      } else if (event.data.type === "result") {
        this.finish();
        pending.resolve({ candidates: event.data.candidates ?? [], provider: event.data.provider ?? "wasm", fallbackReason: event.data.fallbackReason, storageNote: event.data.storageNote });
      } else {
        this.finish();
        pending.reject(new Error(event.data.message ?? `Browser ${pending.label} panel inference failed.`));
      }
    };
    // A worker-level error (for example a failed module load) can leave the worker unable to answer
    // later requests, so discard it; the next run starts a fresh worker instead of waiting forever.
    worker.onerror = (event) => {
      event.preventDefault?.();
      this.failWorker(worker, new Error(event.message || "Browser inference worker failed."));
    };
    worker.onmessageerror = () => {
      this.failWorker(worker, new Error("Browser inference worker returned an unreadable result."));
    };
    this.worker = worker;
    return worker;
  }

  private failWorker(worker: Worker, error: Error): void {
    if (this.worker !== worker) return;
    const pending = this.active;
    this.finish();
    worker.terminate();
    this.worker = null;
    pending?.reject(error);
  }

  private finish(): void {
    if (!this.active) return;
    this.active.signal.removeEventListener("abort", this.active.abortListener);
    this.active = null;
  }

  private terminateWorker(): void {
    const pending = this.active;
    this.finish();
    if (pending) pending.reject(abortError());
    this.worker?.terminate();
    this.worker = null;
  }
}

/** Phase 2 name kept for existing callers and tests. */
export const MangaInferenceWorker = PanelInferenceWorker;
export type MangaInferenceWorker = PanelInferenceWorker;

/** Tolerates unvalidated input (the worker re-validates): anything that is not a v2 manifest is RF-DETR. */
function workerFamily(manifest: BrowserPanelManifest): BrowserModelFamily {
  return manifest && (manifest as { schema_version?: unknown }).schema_version === 2 ? manifestFamily(manifest) : "rfdetr-box";
}

function workerLabel(manifest: BrowserPanelManifest): string {
  return workerFamily(manifest) === "yolo-seg" && Array.isArray((manifest as { content_types?: unknown }).content_types)
    ? manifestLabel(manifest)
    : "Manga";
}

function abortError(): Error {
  return new DOMException("Browser Manga panel inference was cancelled.", "AbortError");
}
