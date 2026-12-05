export const MODEL_MANIFEST_URL = "/models/manga-panel-rfdetr.v1.json";
export const MANIFEST_CACHE_NAME = "panel-reader-manga-model-manifests-v1";
export const MODEL_CACHE_NAME = "panel-reader-verified-manga-panel-models-v1";
export const PANEL_CLASS_INDEX = 1;
export const PANEL_CONFIDENCE_THRESHOLD = 0.4;

/**
 * Model identity pinned in code (security finding F4). The served manifest must match these values
 * before any model bytes are fetched, so swapping both the manifest and the ONNX file cannot run a
 * different model. Keep in sync with the Go allowlist constants in
 * backend/internal/app/browser_detection_routes.go (checked by browser_detection_identity_test.go
 * against the same manifest file, and by the frontend contract test).
 */
export const PINNED_MANGA_PANEL_MODEL = Object.freeze({
  modelId: "forkger/manga-panel-rfdetr",
  fileCommit: "0f3e11d",
  file: "manga-panel-rfdetr-med-576.onnx",
  sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
  sizeBytes: 120_592_688,
});

export interface MangaPanelManifest {
  schema_version: 1;
  model_id: string;
  model_name: string;
  source: {
    repository: string;
    file_commit: string;
    repository_revision_full: string;
    file: string;
    download_url: string;
    sha256: string;
    size_bytes: number;
  };
  format: "onnx";
  task: "object-detection";
  input: {
    name: "input";
    dtype: "float32";
    shape: [1, 3, 576, 576];
    color_space: "RGB";
    preprocessing: {
      resize: [576, 576];
      resize_mode: "stretch";
      letterbox: false;
      resample: "bilinear";
      scale: "pixel / 255.0";
      mean: [0.485, 0.456, 0.406];
      std: [0.229, 0.224, 0.225];
      layout: "NCHW";
    };
  };
  outputs: [
    { name: "dets"; dtype: "float32"; shape: [1, 300, 4]; meaning: "normalized cx, cy, width, height boxes" },
    { name: "labels"; dtype: "float32"; shape: [1, 300, 5]; meaning: "per-query class logits" },
  ];
  classes: Array<{ id: number; name: string; threshold: number }>;
  unused_class_channels: [0, 4];
  decoding: {
    activation: "sigmoid";
    target_class_id: 1;
    threshold: 0.4;
    nms: false;
    sort: "descending score, then ascending query index";
    box_output: "normalized xyxy clipped to [0, 1]";
  };
}

export interface ModelIdentity {
  modelId: string;
  modelRevision: string;
  sha256: string;
}

export function validateMangaPanelManifest(value: unknown): MangaPanelManifest {
  if (!isRecord(value) || value.schema_version !== 1 || value.format !== "onnx" || value.task !== "object-detection"
      || !isRecord(value.source) || !isRecord(value.input) || !isRecord(value.input.preprocessing)
      || !Array.isArray(value.outputs) || !isRecord(value.decoding)) {
    throw new Error("Manga panel model manifest does not match the supported schema.");
  }
  const source = value.source;
  const input = value.input;
  const preprocessing = input.preprocessing;
  const decoding = value.decoding;
  const outputDets = value.outputs[0];
  const outputLabels = value.outputs[1];
  if (typeof value.model_id !== "string" || !value.model_id.trim()
      || typeof value.model_name !== "string" || !value.model_name.trim()
      || typeof source.file !== "string" || !/^[\w.-]+\.onnx$/i.test(source.file)
      || typeof source.sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(source.sha256)
      || !Number.isSafeInteger(source.size_bytes) || source.size_bytes <= 0
      || typeof source.file_commit !== "string" || !/^[a-f0-9]{7,40}$/i.test(source.file_commit)
      || typeof source.repository_revision_full !== "string" || !/^[a-f0-9]{40}$/i.test(source.repository_revision_full)
      || typeof source.repository !== "string" || !source.repository.trim()
      || typeof source.download_url !== "string"
      || source.download_url !== `${source.repository.replace(/\/$/, "")}/resolve/${source.repository_revision_full}/${source.file}`) {
    throw new Error("Manga panel model identity or artifact metadata is invalid.");
  }
  if (input.name !== "input" || input.dtype !== "float32" || !sameArray(input.shape, [1, 3, 576, 576])
      || input.color_space !== "RGB" || preprocessing.resize_mode !== "stretch" || preprocessing.letterbox !== false
      || preprocessing.resample !== "bilinear" || preprocessing.scale !== "pixel / 255.0"
      || preprocessing.layout !== "NCHW" || !sameArray(preprocessing.resize, [576, 576])
      || !sameArray(preprocessing.mean, [0.485, 0.456, 0.406]) || !sameArray(preprocessing.std, [0.229, 0.224, 0.225])) {
    throw new Error("Manga panel model preprocessing metadata is unsupported.");
  }
  if (value.outputs.length !== 2 || !matchesOutput(outputDets, "dets", [1, 300, 4]) || !matchesOutput(outputLabels, "labels", [1, 300, 5])
      || decoding.activation !== "sigmoid" || decoding.target_class_id !== PANEL_CLASS_INDEX
      || decoding.threshold !== PANEL_CONFIDENCE_THRESHOLD || decoding.nms !== false
      || decoding.sort !== "descending score, then ascending query index"
      || decoding.box_output !== "normalized xyxy clipped to [0, 1]") {
    throw new Error("Manga panel model output or decoding contract is unsupported.");
  }
  if (value.model_id !== PINNED_MANGA_PANEL_MODEL.modelId
      || source.file_commit !== PINNED_MANGA_PANEL_MODEL.fileCommit
      || source.file !== PINNED_MANGA_PANEL_MODEL.file
      || source.sha256.toLowerCase() !== PINNED_MANGA_PANEL_MODEL.sha256
      || source.size_bytes !== PINNED_MANGA_PANEL_MODEL.sizeBytes) {
    throw new Error("Manga panel model manifest does not match the model identity pinned in this build; the model was not loaded.");
  }
  const panelClass = value.classes?.find((item: unknown) => isRecord(item) && item.id === PANEL_CLASS_INDEX);
  if (!panelClass || panelClass.name !== "panel" || panelClass.threshold !== PANEL_CONFIDENCE_THRESHOLD) {
    throw new Error("Manga panel model manifest does not define the approved panel class threshold.");
  }
  return value as MangaPanelManifest;
}

export async function fetchMangaPanelManifest(fetcher: typeof fetch = fetch): Promise<MangaPanelManifest> {
  let cache: Cache | null = null;
  try { cache = await caches.open(MANIFEST_CACHE_NAME); } catch { /* The network path remains available without CacheStorage. */ }
  let response: Response;
  try {
    response = await fetcher(MODEL_MANIFEST_URL, { cache: "no-cache", credentials: "same-origin" });
  } catch (cause) {
    const cached = await cache?.match(MODEL_MANIFEST_URL);
    if (cached) return validateMangaPanelManifest(await cached.json());
    if (cause instanceof Error) throw cause;
    throw new Error("Manga panel model manifest is unavailable.");
  }
  if (!response.ok) throw new Error(`Manga panel model manifest is unavailable (${response.status}).`);
  const manifest = validateMangaPanelManifest(await response.clone().json());
  if (cache) await cache.put(MODEL_MANIFEST_URL, response.clone()).catch(() => undefined);
  return manifest;
}

export function localModelUrl(manifest: MangaPanelManifest, origin: string): string {
  const url = new URL(`/models/${encodeURIComponent(manifest.source.file)}`, origin);
  if (url.origin !== origin || !url.pathname.startsWith("/models/")) {
    throw new Error("Manga panel model artifact must be served from this origin under /models/.");
  }
  return url.href;
}

export function modelIdentity(manifest: MangaPanelManifest): ModelIdentity {
  return { modelId: manifest.model_id, modelRevision: manifest.source.file_commit, sha256: manifest.source.sha256.toLowerCase() };
}

function matchesOutput(value: unknown, name: string, shape: number[]): boolean {
  return isRecord(value) && value.name === name && value.dtype === "float32" && sameArray(value.shape, shape);
}

function sameArray(value: unknown, expected: readonly number[]): boolean {
  return Array.isArray(value) && value.length === expected.length && value.every((item, index) => item === expected[index]);
}

function isRecord(value: unknown): value is Record<string, any> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
