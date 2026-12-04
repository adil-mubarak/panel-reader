import type { NormalizedRfdetrPanelBox } from "./geometry";
import { fetchMangaPanelManifest, localModelUrl, MODEL_CACHE_NAME, type MangaPanelManifest, type ModelIdentity } from "./manifest";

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
}

export async function checkMangaModelAvailability(fetcher: typeof fetch = fetch): Promise<MangaPanelManifest> {
  const manifest = await fetchMangaPanelManifest(fetcher);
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
  if (!artifact.ok) throw new Error(`Same-origin Manga panel model is unavailable (${artifact.status}).`);
  const contentLength = Number(artifact.headers.get("content-length"));
  if (Number.isFinite(contentLength) && contentLength > 0 && contentLength !== manifest.source.size_bytes) {
    throw new Error(`Same-origin Manga panel model size mismatch: expected ${manifest.source.size_bytes} bytes, received ${contentLength}.`);
  }
  return manifest;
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

export class MangaInferenceWorker {
  private worker: Worker | null = null;
  private nextRequestId = 0;
  private active: {
    id: number;
    resolve: (result: LocalInferenceResult) => void;
    reject: (error: Error) => void;
    onProgress: (progress: InferenceProgress) => void;
    signal: AbortSignal;
    abortListener: () => void;
  } | null = null;

  async run(
    image: HTMLImageElement,
    manifest: MangaPanelManifest,
    signal: AbortSignal,
    onProgress: (progress: InferenceProgress) => void,
  ): Promise<LocalInferenceResult> {
    if (signal.aborted) throw abortError();
    if (this.active) throw new Error("Manga panel inference is already running.");
    const imageWidth = image.naturalWidth;
    const imageHeight = image.naturalHeight;
    if (!Number.isSafeInteger(imageWidth) || !Number.isSafeInteger(imageHeight)
        || imageWidth <= 0 || imageHeight <= 0 || imageWidth * imageHeight > 60_000_000) {
      throw new Error("Page image dimensions exceed browser inference limits (60 megapixels).");
    }
    // This prevents a second bitmap allocation; the reader/preloader has already decoded the HTMLImageElement.
    const bitmap = await createImageBitmap(image);
    if (signal.aborted) { bitmap.close(); throw abortError(); }
    const id = ++this.nextRequestId;
    const worker = this.getWorker();
    return new Promise((resolve, reject) => {
      const abortListener = () => {
        bitmap.close();
        this.terminateWorker();
        reject(abortError());
      };
      this.active = { id, resolve, reject, onProgress, signal, abortListener };
      signal.addEventListener("abort", abortListener, { once: true });
      worker.postMessage({ type: "infer", requestId: id, manifest, bitmap }, [bitmap]);
    });
  }

  dispose(): void {
    this.terminateWorker();
  }

  private getWorker(): Worker {
    if (this.worker) return this.worker;
    const worker = new Worker(new URL("./inference.worker.ts", import.meta.url), { type: "module", name: "manga-panel-inference" });
    worker.onmessage = (event: MessageEvent<{
      type: "progress" | "result" | "error";
      requestId: number;
      phase?: string;
      percent?: number;
      candidates?: NormalizedRfdetrPanelBox[];
      provider?: "webgpu" | "wasm";
      fallbackReason?: string;
      message?: string;
    }>) => {
      const pending = this.active;
      if (!pending || pending.id !== event.data.requestId || pending.signal.aborted) return;
      if (event.data.type === "progress") {
        pending.onProgress({ phase: event.data.phase ?? "working", percent: event.data.percent });
      } else if (event.data.type === "result") {
        this.finish();
        pending.resolve({ candidates: event.data.candidates ?? [], provider: event.data.provider ?? "wasm", fallbackReason: event.data.fallbackReason });
      } else {
        this.finish();
        pending.reject(new Error(event.data.message ?? "Browser Manga panel inference failed."));
      }
    };
    worker.onerror = (event) => {
      const pending = this.active;
      this.finish();
      pending?.reject(new Error(event.message || "Browser inference worker failed."));
    };
    worker.onmessageerror = () => {
      const pending = this.active;
      this.finish();
      pending?.reject(new Error("Browser inference worker returned an unreadable result."));
    };
    this.worker = worker;
    return worker;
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

function abortError(): Error {
  return new DOMException("Browser Manga panel inference was cancelled.", "AbortError");
}
