import { getPanelAiInferenceContract } from "./inference/contracts";
import { loadInferenceProvider, restoreCocoSegmentation, summarizeRawOutputs, type InferenceProvider, type PreparedImageInput, type RuntimeOutputs } from "./inference/provider";
import { normalizeExpectedSha256, sha256Hex } from "./inference/integrity";
import { PINNED_MODEL_BYTES, PINNED_MODEL_SHA256, assertYoloSessionMetadata } from "./inference/yolo11-seg-manifest";
import "./style.css";

const MAX_IMAGE_FILE_BYTES = 80 * 1024 * 1024;
const MAX_IMAGE_DIMENSION = 12_000;
const MAX_IMAGE_PIXELS = 25_000_000;
const MAX_MODEL_FILE_BYTES = 256 * 1024 * 1024;

const imageInput = required<HTMLInputElement>("image-file");
const modelInput = required<HTMLInputElement>("model-file");
const expectedHashInput = required<HTMLInputElement>("expected-sha256");
const loadButton = required<HTMLButtonElement>("load-model");
const preview = required<HTMLImageElement>("image-preview");
const previewWrap = required<HTMLDivElement>("image-preview-wrap");
const imageStatus = required<HTMLParagraphElement>("image-status");
const modelStatus = required<HTMLParagraphElement>("model-status");
const providerBadge = required<HTMLSpanElement>("provider-badge");
const webgpuStatus = required<HTMLElement>("webgpu-status");
const sessionProvider = required<HTMLElement>("session-provider");
const fallbackStatus = required<HTMLElement>("fallback-status");
const modelDigest = required<HTMLElement>("model-digest");
const inputMetadata = required<HTMLPreElement>("input-metadata");
const outputMetadata = required<HTMLPreElement>("output-metadata");
const runButton = required<HTMLButtonElement>("run-inference");
const inferenceStatus = required<HTMLParagraphElement>("inference-status");
const rawOutput = required<HTMLPreElement>("raw-output");
const structuredResults = required<HTMLPreElement>("structured-results");

let imageUrl: string | null = null;
let activeProvider: InferenceProvider | null = null;
let busy = false;
let inferenceBusy = false;
let imageReady = false;

expectedHashInput.value = PINNED_MODEL_SHA256;
expectedHashInput.readOnly = true;

void inspectWebGpuCapability();

imageInput.addEventListener("change", () => {
  const file = imageInput.files?.[0];
  if (!file) return;
  if (file.size > MAX_IMAGE_FILE_BYTES) {
    rejectSelectedImage(`Image file exceeds the ${formatBytes(MAX_IMAGE_FILE_BYTES)} limit.`);
    return;
  }
  if (!file.type.startsWith("image/")) {
    rejectSelectedImage("Choose a supported image file.");
    return;
  }

  if (imageUrl) URL.revokeObjectURL(imageUrl);
  imageReady = false;
  imageUrl = URL.createObjectURL(file);
  preview.src = imageUrl;
  previewWrap.hidden = false;
  imageStatus.className = "muted";
  imageStatus.textContent = `${file.name} · ${formatBytes(file.size)} · decoding locally…`;
  refreshRunButton();
});

preview.addEventListener("load", () => {
  const { naturalWidth: width, naturalHeight: height } = preview;
  if (!validImageDimensions(width, height)) {
    rejectSelectedImage(`Decoded image is outside the limits (${MAX_IMAGE_DIMENSION}px per side and ${formatPixelCount(MAX_IMAGE_PIXELS)} total).`);
    return;
  }
  imageReady = true;
  const file = imageInput.files?.[0];
  imageStatus.textContent = `${file?.name ?? "Image"} · ${width} × ${height} · local preview only`;
  refreshRunButton();
});

preview.addEventListener("error", () => {
  rejectSelectedImage("The selected file could not be decoded as an image.");
});

modelInput.addEventListener("change", () => {
  const file = modelInput.files?.[0];
  if (!file) return;
  void clearActiveProvider();
  sessionProvider.textContent = "—";
  modelDigest.textContent = "—";
  inputMetadata.textContent = "Load a verified model to inspect its inputs.";
  outputMetadata.textContent = "Load a verified model to inspect its outputs.";
  fallbackStatus.textContent = "—";
  rawOutput.textContent = "No inference has run.";
  structuredResults.textContent = "No structured detections available.";
  inferenceStatus.textContent = "Verify the selected model to enable inference.";
  providerBadge.textContent = "Not loaded";
  providerBadge.className = "badge";
  refreshRunButton();
  modelStatus.textContent = `${file.name} · ${formatBytes(file.size)} · not loaded`;
  modelStatus.className = "status";
  refreshLoadButton();
});

expectedHashInput.addEventListener("input", () => {
  if (activeProvider) {
    void clearActiveProvider();
    sessionProvider.textContent = "—";
    providerBadge.textContent = "Verification changed";
    providerBadge.className = "badge pending";
    modelDigest.textContent = "—";
    fallbackStatus.textContent = "—";
    modelStatus.textContent = "Expected SHA-256 changed. Verify the selected model again.";
    inputMetadata.textContent = "Verify the model again after changing its expected digest.";
    outputMetadata.textContent = "Verify the model again after changing its expected digest.";
    inferenceStatus.textContent = "The digest changed. Verify the selected model again before inference.";
  }
  refreshLoadButton();
  refreshRunButton();
});
loadButton.addEventListener("click", () => void verifyAndLoadModel());
runButton.addEventListener("click", () => void runInference());

window.addEventListener("beforeunload", () => {
  if (imageUrl) URL.revokeObjectURL(imageUrl);
  void activeProvider?.close();
});

async function inspectWebGpuCapability(): Promise<void> {
  if (!("gpu" in navigator)) {
    webgpuStatus.textContent = "Unavailable: navigator.gpu is absent.";
    return;
  }

  try {
    const gpu = (navigator as unknown as { gpu?: { requestAdapter(): Promise<unknown | null> } }).gpu;
    const adapter = await gpu?.requestAdapter();
    webgpuStatus.textContent = adapter ? "Available: adapter detected." : "Unavailable: no adapter returned.";
  } catch {
    webgpuStatus.textContent = "Unavailable: adapter request failed.";
  }
}

async function verifyAndLoadModel(): Promise<void> {
  const file = modelInput.files?.[0];
  if (!file || busy) return;

  setBusy(true);
  await clearActiveProvider();
  modelStatus.className = "status";
  providerBadge.textContent = "Verifying";
  providerBadge.className = "badge pending";
  fallbackStatus.textContent = "—";

  try {
    if (file.size <= 0 || file.size > MAX_MODEL_FILE_BYTES) {
      throw new Error(`Model file must be between 1 byte and ${formatBytes(MAX_MODEL_FILE_BYTES)}.`);
    }
    if (file.size !== PINNED_MODEL_BYTES) throw new Error(`Selected model size differs from the pinned export (${formatBytes(PINNED_MODEL_BYTES)}).`);
    const expected = normalizeExpectedSha256(expectedHashInput.value);
    if (expected !== PINNED_MODEL_SHA256) throw new Error("Expected SHA-256 does not match the pinned model contract.");
    const modelBytes = await file.arrayBuffer();
    const actual = await sha256Hex(modelBytes);
    modelDigest.textContent = actual;

    if (actual !== expected) {
      throw new Error("SHA-256 mismatch. The model session was not created.");
    }

    modelStatus.textContent = "SHA-256 verified. Creating an ONNX Runtime session…";
    const bytes = new Uint8Array(modelBytes);
    const result = await loadInferenceProvider(bytes);
    try {
      assertYoloSessionMetadata(result.provider.metadata.inputs, result.provider.metadata.outputs);
    } catch (error) {
      await result.provider.close();
      throw error;
    }
    activeProvider = result.provider;

    sessionProvider.textContent = result.provider.provider.toUpperCase();
    fallbackStatus.textContent = result.fallbackReason ?? "Not needed; WebGPU session created successfully.";
    providerBadge.textContent = `${result.provider.provider.toUpperCase()} session ready`;
    providerBadge.className = `badge ${result.provider.provider}`;
    modelStatus.textContent = `${file.name} verified and loaded · ${formatBytes(file.size)}`;
    renderMetadata(inputMetadata, result.provider.metadata.inputs.names, result.provider.metadata.inputs.details);
    renderMetadata(outputMetadata, result.provider.metadata.outputs.names, result.provider.metadata.outputs.details);
    inferenceStatus.textContent = "Pinned YOLO11-seg session ready. Generic COCO object masks only; this checkpoint is not a panel detector.";
    refreshRunButton();
  } catch (cause) {
    modelStatus.textContent = cause instanceof Error ? cause.message : "Could not verify or load this model.";
    modelStatus.className = "status error";
    providerBadge.textContent = "Load failed";
    providerBadge.className = "badge error";
    sessionProvider.textContent = "—";
    inputMetadata.textContent = "No active model session.";
    outputMetadata.textContent = "No active model session.";
    refreshRunButton();
  } finally {
    setBusy(false);
  }
}

async function clearActiveProvider(): Promise<void> {
  const previous = activeProvider;
  activeProvider = null;
  if (previous) await previous.close().catch(() => undefined);
}

async function runInference(): Promise<void> {
  const provider = activeProvider;
  const contract = getPanelAiInferenceContract();
  if (!provider || !imageInput.files?.[0] || !imageReady || inferenceBusy) {
    inferenceStatus.textContent = "Load the pinned model and choose an image before inference.";
    inferenceStatus.className = "status error";
    rawOutput.textContent = "No inference outputs are available.";
    structuredResults.textContent = "No generic COCO segmentation results are available.";
    return;
  }

  inferenceBusy = true;
  refreshRunButton();
  inferenceStatus.textContent = "Preparing the selected image…";
  inferenceStatus.className = "status";
  rawOutput.textContent = "Inference is running…";
  structuredResults.textContent = "Waiting for generic COCO segmentation results…";

  let rawSummary: ReturnType<typeof summarizeRawOutputs>;
  let outputs: RuntimeOutputs;
  let prepared: PreparedImageInput;
  try {
    await preview.decode();
    const imageWidth = preview.naturalWidth;
    const imageHeight = preview.naturalHeight;
    if (!validImageDimensions(imageWidth, imageHeight)) {
      throw new Error(`Decoded image is outside the limits (${MAX_IMAGE_DIMENSION}px per side and ${formatPixelCount(MAX_IMAGE_PIXELS)} total).`);
    }
    prepared = await contract.preprocess(preview, provider.metadata.inputs, provider.createFloatTensor);
    outputs = await provider.run(prepared.feeds);
    rawSummary = summarizeRawOutputs(outputs);
    rawOutput.textContent = JSON.stringify(rawSummary, null, 2);
  } catch (cause) {
    inferenceStatus.textContent = cause instanceof Error ? cause.message : "Inference failed before validated outputs were available.";
    inferenceStatus.className = "status error";
    rawOutput.textContent = "No validated raw outputs were produced.";
    structuredResults.textContent = "No structured generic COCO segmentation results were produced.";
    inferenceBusy = false;
    refreshRunButton();
    return;
  }

  try {
    const decoded = contract.decode(outputs, provider.metadata.outputs, prepared.geometry);
    const restored = restoreCocoSegmentation(decoded, prepared.geometry);
    structuredResults.textContent = JSON.stringify({
      type: "generic_coco_segmentation",
      model_sha256: PINNED_MODEL_SHA256,
      coordinate_space: "normalized top-left [0,1] geometry relative to the original image; raw COCO pixel fields are also included",
      mask_parity_status: restored.length === 0 ? "unvalidated: no detections exercised mask decoding" : "decoder output produced; empirical Ultralytics parity is not asserted",
      detections: restored,
    }, null, 2);
    inferenceStatus.textContent = `Inference completed with ${provider.provider.toUpperCase()}; results are generic COCO objects, not panel detections.`;
  } catch (cause) {
    inferenceStatus.textContent = cause instanceof Error ? `Raw outputs validated; decoder rejected the results: ${cause.message}` : "Raw outputs validated; decoder rejected the results.";
    inferenceStatus.className = "status error";
    structuredResults.textContent = "No structured generic COCO segmentation results were produced.";
  }
  inferenceBusy = false;
  refreshRunButton();
}

function renderMetadata(target: HTMLPreElement, names: readonly string[], details: readonly unknown[]): void {
  const rows = names.map((name, index) => ({ name, metadata: details[index] ?? null }));
  target.textContent = rows.length ? JSON.stringify(rows, null, 2) : "No tensor metadata reported.";
}

function refreshLoadButton(): void {
  const hasModel = !!modelInput.files?.[0];
  const validHash = expectedHashInput.value.trim().toLowerCase() === PINNED_MODEL_SHA256;
  loadButton.disabled = busy || !hasModel || !validHash;
}

function refreshRunButton(): void {
  runButton.disabled = busy || inferenceBusy || !activeProvider || !imageInput.files?.[0] || !imageReady;
}

function setBusy(value: boolean): void {
  busy = value;
  modelInput.disabled = value;
  expectedHashInput.disabled = value;
  loadButton.textContent = value ? "Verifying and loading…" : "Verify and load model";
  refreshLoadButton();
  refreshRunButton();
}

function rejectSelectedImage(message: string): void {
  imageReady = false;
  imageInput.value = "";
  if (imageUrl) URL.revokeObjectURL(imageUrl);
  imageUrl = null;
  preview.removeAttribute("src");
  previewWrap.hidden = true;
  imageStatus.textContent = message;
  imageStatus.className = "muted error-text";
  refreshRunButton();
}

function validImageDimensions(width: number, height: number): boolean {
  return Number.isSafeInteger(width)
    && Number.isSafeInteger(height)
    && width > 0
    && height > 0
    && width <= MAX_IMAGE_DIMENSION
    && height <= MAX_IMAGE_DIMENSION
    && width * height <= MAX_IMAGE_PIXELS;
}

function formatPixelCount(pixels: number): string {
  return `${(pixels / 1_000_000).toFixed(0)} megapixels`;
}

function formatBytes(bytes: number): string {
  if (bytes < 1_000_000) return `${Math.max(1, Math.round(bytes / 1_000))} KB`;
  return `${(bytes / 1_000_000).toFixed(1)} MB`;
}

function required<T extends HTMLElement>(id: string): T {
  const element = document.getElementById(id);
  if (!element) throw new Error(`Missing UI element: ${id}`);
  return element as T;
}
