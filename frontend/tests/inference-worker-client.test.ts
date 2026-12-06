import assert from "node:assert/strict";
import test from "node:test";
import { MangaInferenceWorker } from "../src/reader/inference/browser-detection.ts";

type Message = { type: string; requestId: number };

/** Minimal stand-in for the browser Worker constructor used by MangaInferenceWorker. */
class FakeWorker {
  static instances: FakeWorker[] = [];
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onerror: ((event: { message: string; preventDefault(): void }) => void) | null = null;
  onmessageerror: (() => void) | null = null;
  posted: Message[] = [];
  terminated = false;
  constructor() { FakeWorker.instances.push(this); }
  postMessage(message: Message) { this.posted.push(message); }
  terminate() { this.terminated = true; }
  reply(data: Record<string, unknown>) { this.onmessage?.({ data: { requestId: this.posted.at(-1)!.requestId, ...data } }); }
}

function installBrowserStubs() {
  FakeWorker.instances = [];
  const previous = { Worker: globalThis.Worker, createImageBitmap: globalThis.createImageBitmap };
  Object.assign(globalThis, {
    Worker: FakeWorker,
    createImageBitmap: async () => ({ close() {} }),
  });
  return () => Object.assign(globalThis, previous);
}

const image = { width: 1000, height: 1500, close() {} } as unknown as ImageBitmap;
const manifest = {} as never;

test("worker result resolves and the worker is reused for the next run", async (t) => {
  t.after(installBrowserStubs());
  const client = new MangaInferenceWorker();
  const run = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  FakeWorker.instances[0].reply({ type: "result", candidates: [], provider: "wasm", storageNote: "not cached" });
  assert.deepEqual(await run, { candidates: [], provider: "wasm", fallbackReason: undefined, storageNote: "not cached" });
  const second = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(FakeWorker.instances.length, 1);
  FakeWorker.instances[0].reply({ type: "result", candidates: [], provider: "wasm" });
  await second;
});

test("model hash/load errors posted by the worker reject with the worker's message", async (t) => {
  t.after(installBrowserStubs());
  const client = new MangaInferenceWorker();
  const run = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  FakeWorker.instances[0].reply({ type: "error", message: "Manga panel model SHA-256 mismatch; the ONNX session was not created." });
  await assert.rejects(run, /SHA-256 mismatch/);
});

test("a worker-level error rejects, discards the broken worker, and the next run uses a fresh worker", async (t) => {
  t.after(installBrowserStubs());
  const client = new MangaInferenceWorker();
  const first = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  const broken = FakeWorker.instances[0];
  broken.onerror?.({ message: "Failed to load worker module", preventDefault() {} });
  await assert.rejects(first, /Failed to load worker module/);
  assert.equal(broken.terminated, true);

  const second = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(FakeWorker.instances.length, 2, "a new worker is created instead of reusing the failed one");
  FakeWorker.instances[1].reply({ type: "result", candidates: [], provider: "wasm" });
  await second;
});

test("cancelling rejects with AbortError and terminates the worker", async (t) => {
  t.after(installBrowserStubs());
  const client = new MangaInferenceWorker();
  const controller = new AbortController();
  const run = client.run(image, manifest, controller.signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  controller.abort();
  await assert.rejects(run, (error: unknown) => error instanceof Error && error.name === "AbortError");
  assert.equal(FakeWorker.instances[0].terminated, true);
});

test("oversized pages are rejected before any worker is started", async (t) => {
  t.after(installBrowserStubs());
  const client = new MangaInferenceWorker();
  await assert.rejects(client.run({ width: 10000, height: 7000, close() {} } as unknown as ImageBitmap, manifest, new AbortController().signal, () => undefined), /60 megapixels/);
  assert.equal(FakeWorker.instances.length, 0);
});

test("the overall deadline starts before page decode and names the phase that timed out", async () => {
  const { runWithInferenceDeadline, INFERENCE_TIMEOUT_MS } = await import("../src/reader/inference/browser-detection.ts");
  assert.equal(INFERENCE_TIMEOUT_MS, 120_000);
  let taskSignal: AbortSignal | undefined;
  const run = runWithInferenceDeadline(new AbortController().signal, async (signal, setPhase) => {
    taskSignal = signal;
    setPhase("decoding the page image");
    await new Promise(() => undefined); // decode never finishes
  }, 30);
  await assert.rejects(run, /timed out after 0 s while decoding the page image; the inference worker was stopped/);
  assert.equal(taskSignal?.aborted, true);
});

test("a deadline during inference terminates the worker; the next run starts a fresh worker", async (t) => {
  t.after(installBrowserStubs());
  const { runWithInferenceDeadline, inferenceDeadlinePhase } = await import("../src/reader/inference/browser-detection.ts");
  const client = new MangaInferenceWorker();
  const run = runWithInferenceDeadline(new AbortController().signal, (signal, setPhase) =>
    client.run(image, manifest, signal, (progress) => setPhase(inferenceDeadlinePhase(progress.phase))), 40);
  await new Promise((resolve) => setImmediate(resolve));
  FakeWorker.instances[0].reply({ type: "progress", phase: "inference" });
  await assert.rejects(run, /timed out after 0 s while running the Manga model/);
  assert.equal(FakeWorker.instances[0].terminated, true);
  const next = client.run(image, manifest, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(FakeWorker.instances.length, 2);
  FakeWorker.instances[1].reply({ type: "result", candidates: [], provider: "wasm" });
  await next;
});

test("user cancel rejects the deadline wrapper with AbortError and a finished run leaves no timer", async (t) => {
  t.after(installBrowserStubs());
  const { runWithInferenceDeadline } = await import("../src/reader/inference/browser-detection.ts");
  const parent = new AbortController();
  const cancelled = runWithInferenceDeadline(parent.signal, () => new Promise(() => undefined), 10_000);
  parent.abort();
  await assert.rejects(cancelled, (error: unknown) => error instanceof Error && error.name === "AbortError");

  const client = new MangaInferenceWorker();
  const done = runWithInferenceDeadline(new AbortController().signal, (signal) => client.run(image, manifest, signal, () => undefined), 40);
  await new Promise((resolve) => setImmediate(resolve));
  FakeWorker.instances[0].reply({ type: "result", candidates: [], provider: "wasm" });
  await done;
  await new Promise((resolve) => setTimeout(resolve, 80));
  assert.equal(FakeWorker.instances[0].terminated, false, "a settled run's deadline must not stop the reused worker");
});

test("the worker request carries the model family: v1 → rfdetr-box, v2 → yolo-seg", async (t) => {
  t.after(installBrowserStubs());
  const { PanelInferenceWorker } = await import("../src/reader/inference/browser-detection.ts");
  assert.equal(PanelInferenceWorker, MangaInferenceWorker, "the Phase 2 name stays an alias");
  const client = new PanelInferenceWorker();
  const v1 = { schema_version: 1 } as never;
  const first = client.run(image, v1, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  const posted = FakeWorker.instances[0].posted as unknown as Array<{ type: string; family: string; manifest: unknown }>;
  assert.equal(posted[0].type, "infer");
  assert.equal(posted[0].family, "rfdetr-box");
  assert.equal(posted[0].manifest, v1);
  FakeWorker.instances[0].reply({ type: "result", candidates: [], provider: "wasm" });
  await first;

  const v2 = { schema_version: 2, family: "yolo-seg", content_types: ["comic"] } as never;
  const second = client.run(image, v2, new AbortController().signal, () => undefined);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(posted[1].family, "yolo-seg");
  FakeWorker.instances[0].reply({ type: "error" });
  await assert.rejects(second, /Browser Comic panel inference failed/);
});

test("Comic labels reach the deadline phase, timeout and aspect messages; Manga defaults are unchanged", async () => {
  const { browserAspectError, inferenceDeadlinePhase, runWithInferenceDeadline } = await import("../src/reader/inference/browser-detection.ts");
  assert.equal(inferenceDeadlinePhase("inference"), "running the Manga model");
  assert.equal(inferenceDeadlinePhase("downloading", "Comic"), "downloading and verifying the Comic model");
  assert.equal(browserAspectError(1000, 2500), "On-device Manga detection supports pages up to a 2:1 aspect ratio. Use server detection for this page.");
  assert.match(browserAspectError(1000, 2500, "Comic")!, /^On-device Comic detection supports pages up to a 2:1/);
  assert.equal(browserAspectError(1000, 2000, "Comic"), null, "the 2.0 bound is kept for C1");
  const run = runWithInferenceDeadline(new AbortController().signal, () => new Promise(() => undefined), 20, "Comic");
  await assert.rejects(run, /^Error: Browser Comic panel inference timed out/);
});
