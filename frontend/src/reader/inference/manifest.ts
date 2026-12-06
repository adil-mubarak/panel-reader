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

export function localModelUrl(manifest: BrowserPanelManifest, origin: string): string {
  const url = new URL(`/models/${encodeURIComponent(manifest.source.file)}`, origin);
  if (url.origin !== origin || !url.pathname.startsWith("/models/")) {
    throw new Error("Manga panel model artifact must be served from this origin under /models/.");
  }
  return url.href;
}

export function modelIdentity(manifest: BrowserPanelManifest): ModelIdentity {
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

// ---------------------------------------------------------------------------------------------
// Phase 3: model registry pin table and the schema v2 (YOLO11s-seg, box-only) manifest.
// Everything above this line is the unchanged Phase 2 v1 contract.
// ---------------------------------------------------------------------------------------------

export type BrowserModelFamily = "rfdetr-box" | "yolo-seg";
export type BrowserModelStatus = "active" | "deprecated" | "revoked";
export type PanelContentType = "comic" | "manga" | "webtoon";

export interface PinnedBrowserModelEntry {
  readonly key: string;
  readonly status: BrowserModelStatus;
  readonly modelId: string;
  readonly revision: string;
  readonly sha256: string;
  readonly sizeBytes: number;
  readonly file: string;
  readonly manifest: string;
  readonly manifestSchema: 1 | 2;
  readonly family: BrowserModelFamily;
  readonly outputGeometry: "box";
  readonly contentTypes: readonly string[];
  readonly minConfidence: number;
  readonly maxCandidates: number;
  readonly source: Readonly<Record<string, string>>;
  readonly licence: Readonly<{ spdx: string; files: readonly string[]; attribution: string; usage?: string }>;
}

export interface PinnedBrowserModelTable {
  readonly registryVersion: 1;
  readonly defaults: Readonly<Record<PanelContentType, string>>;
  readonly entries: readonly PinnedBrowserModelEntry[];
}

/**
 * Browser model registry pinned in code (design D1, security finding F4). It must equal the
 * build-time source of truth `models/registry.json` exactly (checked by tests/model-registry.test.ts)
 * and is never fetched at runtime. Rollback is per content type: set `defaults.<type>` to "server"
 * here and in the registry, then rebuild.
 */
export const PINNED_BROWSER_MODELS: PinnedBrowserModelTable = deepFreeze({
  registryVersion: 1,
  defaults: { comic: "comic-c1", manga: "manga-b1", webtoon: "server" },
  entries: [
    {
      key: "manga-b1",
      status: "active",
      modelId: "forkger/manga-panel-rfdetr",
      revision: "0f3e11d",
      sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
      sizeBytes: 120592688,
      file: "manga-panel-rfdetr-med-576.onnx",
      manifest: "/models/manga-panel-rfdetr.v1.json",
      manifestSchema: 1,
      family: "rfdetr-box",
      outputGeometry: "box",
      contentTypes: ["manga"],
      minConfidence: 0.4,
      maxCandidates: 300,
      source: { kind: "huggingface", repository: "forkger/manga-panel-rfdetr" },
      licence: {
        spdx: "Apache-2.0",
        files: ["LICENSE", "NOTICE"],
        attribution: "Panel detection by Manga Panel Detector (forkger), trained on Manga109-s",
      },
    },
    {
      key: "comic-c1",
      status: "active",
      modelId: "panel-reader/comic-panel-yolo11s-seg",
      revision: "a06a192",
      sha256: "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
      sizeBytes: 40774824,
      file: "comic-panel-yolo11s-seg-1024.onnx",
      manifest: "/models/comic-panel-yolo11s-seg.v2.json",
      manifestSchema: 2,
      family: "yolo-seg",
      outputGeometry: "box",
      contentTypes: ["comic"],
      minConfidence: 0.6,
      maxCandidates: 300,
      source: {
        kind: "local",
        provenanceSha256: "a06a1927432c98483f57b24209856cd723d1a80021e91b932005e62475d3a68f",
        checkpointSha256: "0b9a8c6b3b859b06a81fe46deda2b21396f8a49b61759fc060fcabe47fb86461",
      },
      licence: {
        spdx: "AGPL-3.0-only",
        files: ["LICENSE-ultralytics-AGPL-3.0", "NOTICE-comic-panel-yolo11s-seg"],
        attribution: "Panel detection fine-tuned from Ultralytics YOLO11s-seg (AGPL-3.0) on DCM772 annotations (personal use only)",
        usage: "personal-only",
      },
    },
  ],
} as const satisfies PinnedBrowserModelTable);

/** C1 identity pinned in code; the v2 manifest must match before any model byte is fetched. */
export const PINNED_COMIC_PANEL_MODEL = Object.freeze({
  modelId: "panel-reader/comic-panel-yolo11s-seg",
  fileCommit: "a06a192",
  file: "comic-panel-yolo11s-seg-1024.onnx",
  sha256: "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
  sizeBytes: 40_774_824,
  provenanceSha256: "a06a1927432c98483f57b24209856cd723d1a80021e91b932005e62475d3a68f",
  checkpointSha256: "0b9a8c6b3b859b06a81fe46deda2b21396f8a49b61759fc060fcabe47fb86461",
});

/** C1 graph and decoding constants (manifest schema v2). 21504 = 128² + 64² + 32² anchors at 1024. */
export const YOLO_SEG_INPUT_SIZE = 1024;
export const YOLO_SEG_ANCHORS = 21_504;
export const YOLO_SEG_MASK_COEFFICIENTS = 32;
export const YOLO_SEG_CONFIDENCE_THRESHOLD = 0.6;
export const YOLO_SEG_NMS_IOU = 0.7;
export const YOLO_SEG_PRE_NMS_TOP = 30_000;
export const YOLO_SEG_MAX_DET = 300;

export interface YoloSegPanelManifest {
  schema_version: 2;
  model_id: string;
  model_name: string;
  family: "yolo-seg";
  content_types: ["comic"];
  output_geometry: "box";
  task: "object-detection";
  format: "onnx";
  source: {
    kind: "local";
    file_commit: string;
    file: string;
    sha256: string;
    size_bytes: number;
    provenance_sha256: string;
    checkpoint_sha256: string;
  };
  licence: { spdx: "AGPL-3.0-only"; files: string[]; usage: "personal-only" };
  attribution: string;
  input: {
    name: "images";
    dtype: "float32";
    shape: [1, 3, 1024, 1024];
    layout: "NCHW";
    color_space: "RGB";
    scale: "pixel / 255.0";
    preprocessing: {
      resize_mode: "letterbox";
      size: 1024;
      pad_value: 114;
      center: true;
      scaleup: true;
      resample: "opencv_inter_linear_u8";
      rounding: "python_round_half_even";
    };
  };
  outputs: [
    { name: "output0"; dtype: "float32"; shape: [1, 37, 21504] },
    { name: "output1"; dtype: "float32"; shape: [1, 32, 256, 256] },
  ];
  decoding: {
    score_channel: 4;
    threshold: 0.6;
    threshold_rule: "score > threshold";
    nms: { class_agnostic: true; iou: 0.7; suppress: "iou > threshold"; pre_nms_top: 30000; max_det: 300 };
    geometry: "detection_head_box";
    box_output: "normalized xyxy clipped to [0, 1]";
  };
}

export type BrowserPanelManifest = MangaPanelManifest | YoloSegPanelManifest;

/**
 * Validates a schema v2 (YOLO11s-seg, box-only) manifest and the pinned C1 identity. Separate from
 * validateMangaPanelManifest, which is unchanged; a v1 document is rejected here.
 */
export function validateYoloSegManifest(value: unknown): YoloSegPanelManifest {
  if (!isRecord(value) || value.schema_version !== 2 || value.format !== "onnx" || value.task !== "object-detection"
      || value.family !== "yolo-seg" || value.output_geometry !== "box" || !sameStrings(value.content_types, ["comic"])
      || !isRecord(value.source) || !isRecord(value.input) || !isRecord(value.input.preprocessing)
      || !Array.isArray(value.outputs) || !isRecord(value.decoding) || !isRecord(value.decoding.nms)
      || !isRecord(value.licence)) {
    throw new Error("Comic panel model manifest does not match the supported schema.");
  }
  const { source, input, decoding, licence } = value;
  const preprocessing = input.preprocessing;
  const nms = decoding.nms;
  if (typeof value.model_id !== "string" || !value.model_id.trim()
      || typeof value.model_name !== "string" || !value.model_name.trim()
      || source.kind !== "local" || "download_url" in source
      || typeof source.file !== "string" || !/^[\w.-]+\.onnx$/i.test(source.file)
      || typeof source.sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(source.sha256)
      || !Number.isSafeInteger(source.size_bytes) || source.size_bytes <= 0
      || typeof source.file_commit !== "string" || !/^[a-f0-9]{7,40}$/i.test(source.file_commit)
      || typeof source.provenance_sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(source.provenance_sha256)
      || typeof source.checkpoint_sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(source.checkpoint_sha256)) {
    throw new Error("Comic panel model identity or artifact metadata is invalid.");
  }
  if (input.name !== "images" || input.dtype !== "float32" || !sameArray(input.shape, [1, 3, YOLO_SEG_INPUT_SIZE, YOLO_SEG_INPUT_SIZE])
      || input.layout !== "NCHW" || input.color_space !== "RGB" || input.scale !== "pixel / 255.0"
      || "mean" in input || "std" in input || "mean" in preprocessing || "std" in preprocessing
      || preprocessing.resize_mode !== "letterbox" || preprocessing.size !== YOLO_SEG_INPUT_SIZE
      || preprocessing.pad_value !== 114 || preprocessing.center !== true || preprocessing.scaleup !== true
      || preprocessing.resample !== "opencv_inter_linear_u8" || preprocessing.rounding !== "python_round_half_even") {
    throw new Error("Comic panel model preprocessing metadata is unsupported.");
  }
  if (value.outputs.length !== 2
      || !matchesOutput(value.outputs[0], "output0", [1, 4 + 1 + YOLO_SEG_MASK_COEFFICIENTS, YOLO_SEG_ANCHORS])
      || !matchesOutput(value.outputs[1], "output1", [1, YOLO_SEG_MASK_COEFFICIENTS, 256, 256])
      || decoding.score_channel !== 4 || decoding.threshold !== YOLO_SEG_CONFIDENCE_THRESHOLD
      || decoding.threshold_rule !== "score > threshold"
      || nms.class_agnostic !== true || nms.iou !== YOLO_SEG_NMS_IOU || nms.suppress !== "iou > threshold"
      || nms.pre_nms_top !== YOLO_SEG_PRE_NMS_TOP || nms.max_det !== YOLO_SEG_MAX_DET
      || decoding.geometry !== "detection_head_box" || decoding.box_output !== "normalized xyxy clipped to [0, 1]") {
    throw new Error("Comic panel model output or decoding contract is unsupported.");
  }
  const entry = pinnedEntryByKey("comic-c1");
  if (value.model_id !== PINNED_COMIC_PANEL_MODEL.modelId
      || source.file_commit !== PINNED_COMIC_PANEL_MODEL.fileCommit
      || source.file !== PINNED_COMIC_PANEL_MODEL.file
      || source.sha256.toLowerCase() !== PINNED_COMIC_PANEL_MODEL.sha256
      || source.size_bytes !== PINNED_COMIC_PANEL_MODEL.sizeBytes
      || source.provenance_sha256.toLowerCase() !== PINNED_COMIC_PANEL_MODEL.provenanceSha256
      || source.checkpoint_sha256.toLowerCase() !== PINNED_COMIC_PANEL_MODEL.checkpointSha256) {
    throw new Error("Comic panel model manifest does not match the model identity pinned in this build; the model was not loaded.");
  }
  if (!entry || licence.spdx !== entry.licence.spdx || !sameStrings(licence.files, entry.licence.files)
      || licence.usage !== entry.licence.usage || value.attribution !== entry.licence.attribution) {
    throw new Error("Comic panel model manifest licence or attribution differs from the pinned registry entry.");
  }
  return value as unknown as YoloSegPanelManifest;
}

export function pinnedEntryByKey(key: string, table: PinnedBrowserModelTable = PINNED_BROWSER_MODELS): PinnedBrowserModelEntry | null {
  return table.entries.find((entry) => entry.key === key) ?? null;
}

/**
 * The browser model offered for a content type, or null when that type uses server detection only.
 * Requires a non-"server" default that names an active entry listing the content type.
 */
export function browserModelForContentType(contentType: string, table: PinnedBrowserModelTable = PINNED_BROWSER_MODELS): PinnedBrowserModelEntry | null {
  const key = (table.defaults as Record<string, string | undefined>)[contentType];
  if (!key || key === "server") return null;
  const entry = pinnedEntryByKey(key, table);
  return entry && entry.status === "active" && entry.contentTypes.includes(contentType) ? entry : null;
}

/** SHA-256 digests the build still accepts (revoked entries excluded); the model cache keeps only these. */
export function pinnedModelSha256s(table: PinnedBrowserModelTable = PINNED_BROWSER_MODELS): Set<string> {
  return new Set(table.entries.filter((entry) => entry.status !== "revoked").map((entry) => entry.sha256.toLowerCase()));
}

/** Human label used in UI and error text ("Manga", "Comic"). */
export function browserModelLabel(entry: Pick<PinnedBrowserModelEntry, "contentTypes">): string {
  const type = entry.contentTypes[0] ?? "panel";
  return type.charAt(0).toUpperCase() + type.slice(1);
}

/** Validates a manifest with the validator for the entry's schema, then requires it to name that entry. */
export function validateManifestForEntry(entry: PinnedBrowserModelEntry, value: unknown): BrowserPanelManifest {
  const manifest: BrowserPanelManifest = entry.manifestSchema === 1 ? validateMangaPanelManifest(value) : validateYoloSegManifest(value);
  if (manifest.model_id !== entry.modelId || manifest.source.file_commit !== entry.revision
      || manifest.source.sha256.toLowerCase() !== entry.sha256 || manifest.source.size_bytes !== entry.sizeBytes
      || manifest.source.file !== entry.file || manifestFamily(manifest) !== entry.family) {
    throw new Error(`${browserModelLabel(entry)} panel model manifest does not match the model identity pinned in this build; the model was not loaded.`);
  }
  return manifest;
}

/** Model family of a validated manifest: v1 manifests are RF-DETR by construction. */
export function manifestFamily(manifest: BrowserPanelManifest): BrowserModelFamily {
  return manifest.schema_version === 2 ? manifest.family : "rfdetr-box";
}

/** Fetches and validates the manifest for a pinned entry; same cache and fallback rules as the v1 fetch. */
export async function fetchBrowserPanelManifest(entry: PinnedBrowserModelEntry, fetcher: typeof fetch = fetch): Promise<BrowserPanelManifest> {
  const label = browserModelLabel(entry);
  const url = entry.manifest;
  const validate = (value: unknown) => validateManifestForEntry(entry, value);
  let cache: Cache | null = null;
  try { cache = await caches.open(MANIFEST_CACHE_NAME); } catch { /* The network path remains available without CacheStorage. */ }
  let response: Response;
  try {
    response = await fetcher(url, { cache: "no-cache", credentials: "same-origin" });
  } catch (cause) {
    const cached = await cache?.match(url);
    if (cached) return validate(await cached.json());
    if (cause instanceof Error) throw cause;
    throw new Error(`${label} panel model manifest is unavailable.`);
  }
  if (!response.ok) throw new Error(`${label} panel model manifest is unavailable (${response.status}).`);
  const manifest = validate(await response.clone().json());
  if (cache) await cache.put(url, response.clone()).catch(() => undefined);
  return manifest;
}

function sameStrings(value: unknown, expected: readonly string[]): boolean {
  return Array.isArray(value) && value.length === expected.length && value.every((item, index) => item === expected[index]);
}

function deepFreeze<T>(value: T): T {
  if (value && typeof value === "object") {
    for (const item of Object.values(value)) deepFreeze(item);
    Object.freeze(value);
  }
  return value;
}
