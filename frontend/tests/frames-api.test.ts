import assert from "node:assert/strict";
import test from "node:test";
import {
  APIRequestError,
  BROWSER_DETECTION_REJECTIONS,
  browserDetectionRejection,
  COMIC_DETECTION_PROVIDER_KEY,
  DETECTION_PROVIDER_KEY,
  detectionProviderKey,
  effectiveDetectionProvider,
  FrameRevisionConflictError,
  isEmptyResultKeptFrames,
  persistDetectionProvider,
  readDetectionProvider,
  requestServerDetection,
  saveFrames,
  submitBrowserDetection,
} from "../src/reader/frames-api.ts";
import { createBrowserDetectionRequest } from "../src/reader/inference/browser-detection.ts";
import { decodeRfdetrPanelTensors } from "../src/reader/inference/decoder.ts";
import { PINNED_BROWSER_MODELS } from "../src/reader/inference/manifest.ts";

const MODEL = {
  modelId: "forkger/manga-panel-rfdetr",
  modelRevision: "0f3e11d",
  sha256: "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29",
};

interface Call { url: string; init?: RequestInit }

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function fakeFetch(responses: Response[]): { fetcher: typeof fetch; calls: Call[] } {
  const calls: Call[] = [];
  const fetcher = (async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const next = responses.shift();
    if (!next) throw new Error(`unexpected request ${String(url)}`);
    return next;
  }) as typeof fetch;
  return { fetcher, calls };
}

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); },
  };
}

const latestFrames = { revision: 9, frames: [{ name: "Manual", order: 1, source: "manual", isEnabled: true }], reviewStatus: "manually_corrected" };

test("server detection is the default provider and only an explicit browser choice persists", () => {
  assert.equal(readDetectionProvider(memoryStorage()), "server");
  assert.equal(readDetectionProvider(undefined), "server");
  assert.equal(readDetectionProvider(memoryStorage({ [DETECTION_PROVIDER_KEY]: "webgpu" })), "server");
  assert.equal(readDetectionProvider({ getItem: () => { throw new Error("denied"); }, setItem() {}, removeItem() {} }), "server");

  const storage = memoryStorage();
  persistDetectionProvider(storage, "browser");
  assert.equal(storage.values.get(DETECTION_PROVIDER_KEY), "browser");
  assert.equal(readDetectionProvider(storage), "browser", "browser choice survives a reload");
  persistDetectionProvider(storage, "server");
  assert.equal(storage.values.has(DETECTION_PROVIDER_KEY), false, "choosing server clears the opt-in");
  assert.doesNotThrow(() => persistDetectionProvider({ getItem: () => null, setItem() { throw new Error("quota"); }, removeItem() {} }, "browser"));
});

test("browser provider applies only to content types with a pinned browser default (manga, comic)", () => {
  assert.equal(effectiveDetectionProvider("manga", "browser"), "browser");
  assert.equal(effectiveDetectionProvider("comic", "browser"), "browser");
  assert.equal(effectiveDetectionProvider("webtoon", "browser"), "server");
  assert.equal(effectiveDetectionProvider("manga", "server"), "server");
  assert.equal(effectiveDetectionProvider("comic", "server"), "server");
});

test("comic rollback to server (defaults.comic = server) forces server even with a saved Comic opt-in", () => {
  const rolledBack = { ...PINNED_BROWSER_MODELS, defaults: { ...PINNED_BROWSER_MODELS.defaults, comic: "server" } };
  assert.equal(effectiveDetectionProvider("comic", "browser", rolledBack), "server");
  assert.equal(effectiveDetectionProvider("manga", "browser", rolledBack), "browser");
});

test("preference keys are per content type: the existing Manga key never enables Comic", () => {
  assert.equal(detectionProviderKey("manga"), "panel-reader:auto-detect-provider");
  assert.equal(detectionProviderKey("comic"), "panel-reader:auto-detect-provider:comic");
  assert.equal(detectionProviderKey("webtoon"), null);

  const mangaOnly = memoryStorage({ [DETECTION_PROVIDER_KEY]: "browser" });
  assert.equal(readDetectionProvider(mangaOnly, "manga"), "browser");
  assert.equal(readDetectionProvider(mangaOnly), "browser", "the default content type is manga (Phase 2 call shape)");
  assert.equal(readDetectionProvider(mangaOnly, "comic"), "server", "a Manga opt-in must not start a Comic model download");
  assert.equal(readDetectionProvider(mangaOnly, "webtoon"), "server");

  const storage = memoryStorage();
  persistDetectionProvider(storage, "browser", "comic");
  assert.deepEqual([...storage.values.keys()], [COMIC_DETECTION_PROVIDER_KEY]);
  assert.equal(readDetectionProvider(storage, "comic"), "browser");
  assert.equal(readDetectionProvider(storage, "manga"), "server", "a Comic opt-in does not enable Manga either");
  persistDetectionProvider(storage, "server", "comic");
  assert.equal(storage.values.size, 0);
  persistDetectionProvider(storage, "browser", "webtoon");
  assert.equal(storage.values.size, 0, "webtoon has no browser opt-in key");
});

test("422 rejection text keeps the Phase 2 Manga wording and names the Comic model for Comic pages", () => {
  for (const code of Object.keys(BROWSER_DETECTION_REJECTIONS)) {
    assert.equal(browserDetectionRejection(code), BROWSER_DETECTION_REJECTIONS[code]);
    assert.match(browserDetectionRejection(code, "Comic")!, /on-device Comic detection/);
  }
  assert.equal(browserDetectionRejection("toString"), undefined);
  assert.equal(browserDetectionRejection("invalid_content_type", "Comic"), undefined);
});

test("server detection posts to the existing detect route with reset only when requested", async () => {
  const { fetcher, calls } = fakeFetch([json(200, { revision: 3, frames: [] }), json(200, { revision: 4, frames: [] })]);
  await requestServerDetection(fetcher, "/api/v1", "c1", 2, false);
  await requestServerDetection(fetcher, "/api/v1", "c1", 2, true);
  assert.equal(calls[0].url, "/api/v1/comics/c1/pages/2/detect");
  assert.equal(calls[0].init?.method, "POST");
  assert.equal(calls[0].init?.body, undefined);
  assert.equal(calls[1].url, "/api/v1/comics/c1/pages/2/detect?reset=true");
});

test("browser detection submits exactly the approved top-level body to the Go route", async () => {
  const request = createBrowserDetectionRequest(5, 1200, 1800, MODEL, [{ x: 0.1, y: 0.2, width: 0.3, height: 0.4, confidence: 0.9 }]);
  const { fetcher, calls } = fakeFetch([json(200, { revision: 6, frames: [{ order: 1 }], reviewStatus: "auto_detected" })]);
  const result = await submitBrowserDetection(fetcher, "/api/v1", "c1", 3, request, false);
  assert.equal(result.revision, 6);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "/api/v1/comics/c1/pages/3/browser-detection");
  assert.equal(calls[0].init?.method, "POST");
  assert.deepEqual(calls[0].init?.headers, { "Content-Type": "application/json" });
  const body = JSON.parse(String(calls[0].init?.body));
  assert.deepEqual(Object.keys(body), ["revision", "imageWidth", "imageHeight", "coordinateSpace", "modelId", "modelRevision", "modelSha256", "candidates"]);
  assert.deepEqual(body, { revision: 5, imageWidth: 1200, imageHeight: 1800, coordinateSpace: "normalized_page", ...{
    modelId: MODEL.modelId, modelRevision: MODEL.modelRevision, modelSha256: MODEL.sha256,
  }, candidates: [{ x: 0.1, y: 0.2, width: 0.3, height: 0.4, confidence: 0.9 }] });
});

test("browser detection sends reset=true only when the user confirmed replacing manual frames", async () => {
  const request = createBrowserDetectionRequest(1, 10, 10, MODEL, []);
  const { fetcher, calls } = fakeFetch([json(200, { revision: 2, frames: [] })]);
  await submitBrowserDetection(fetcher, "/api/v1", "c1", 1, request, true);
  assert.equal(calls[0].url, "/api/v1/comics/c1/pages/1/browser-detection?reset=true");
});

test("an empty result on a page with frames (409 empty_candidates) is recognised as 'frames kept', not a conflict", async () => {
  const request = createBrowserDetectionRequest(4, 10, 10, MODEL, []);
  const { fetcher, calls } = fakeFetch([json(409, { error: { code: "empty_candidates", message: "An empty browser detection result cannot replace existing frames." } })]);
  const cause = await submitBrowserDetection(fetcher, "/api/v1", "c1", 2, request, false).then(() => undefined, (error: unknown) => error);
  assert.equal(isEmptyResultKeptFrames(cause), true);
  assert.equal(cause instanceof FrameRevisionConflictError, false);
  assert.equal(calls.length, 1);
  assert.equal(isEmptyResultKeptFrames(new APIRequestError("x", 409, "manual_frames")), false);
  assert.equal(isEmptyResultKeptFrames(new APIRequestError("x", 409, "revision_conflict")), false);
  assert.equal(isEmptyResultKeptFrames(new Error("empty_candidates")), false);
});

test("manual-frame protection (409 manual_frames) surfaces the server message and does not reload or retry", async () => {
  const request = createBrowserDetectionRequest(1, 10, 10, MODEL, [{ x: 0, y: 0, width: 1, height: 1, confidence: 0.5 }]);
  const message = "Page contains manual or manually edited frames; use reset=true to replace them.";
  const { fetcher, calls } = fakeFetch([json(409, { error: { code: "manual_frames", message } })]);
  await assert.rejects(submitBrowserDetection(fetcher, "/api/v1", "c1", 1, request, false), (error: unknown) => {
    assert.ok(error instanceof APIRequestError);
    assert.ok(!(error instanceof FrameRevisionConflictError));
    assert.equal(error.code, "manual_frames");
    assert.equal(error.message, message);
    return true;
  });
  assert.equal(calls.length, 1, "no reset retry and no silent reload");
});

test("browser-detection revision conflict reloads the latest frames for the editor", async () => {
  const request = createBrowserDetectionRequest(4, 10, 10, MODEL, [{ x: 0, y: 0, width: 1, height: 1, confidence: 0.5 }]);
  const { fetcher, calls } = fakeFetch([
    json(409, { error: { code: "revision_conflict", message: "Frames have changed; reload the latest revision." } }),
    json(200, latestFrames),
  ]);
  await assert.rejects(submitBrowserDetection(fetcher, "/api/v1", "c1", 7, request, false), (error: unknown) => {
    assert.ok(error instanceof FrameRevisionConflictError);
    assert.equal(error.latest?.revision, 9);
    assert.equal(error.latest?.frames[0].source, "manual");
    return true;
  });
  assert.equal(calls[1].url, "/api/v1/comics/c1/pages/7/frames");
  assert.equal(calls[1].init, undefined, "reload is a plain GET");
});

test("revision conflict still rejects as a conflict when the reload itself fails", async () => {
  const request = createBrowserDetectionRequest(4, 10, 10, MODEL, []);
  const { fetcher } = fakeFetch([json(409, { error: { code: "revision_conflict", message: "Frames have changed." } }), json(500, {})]);
  await assert.rejects(submitBrowserDetection(fetcher, "/api/v1", "c1", 7, request, false), (error: unknown) => {
    assert.ok(error instanceof FrameRevisionConflictError);
    assert.equal(error.latest, null);
    assert.match(error.message, /could not be reloaded/);
    return true;
  });
});

test("frame saves send the captured revision and convert revision conflicts to a reload", async () => {
  const frames = [{ order: 1 }] as never[];
  const ok = fakeFetch([json(200, { revision: 3, frames })]);
  await saveFrames(ok.fetcher, "/api/v1", "c1", 2, 2, frames);
  assert.equal(ok.calls[0].url, "/api/v1/comics/c1/pages/2/frames");
  assert.equal(ok.calls[0].init?.method, "PUT");
  assert.deepEqual(JSON.parse(String(ok.calls[0].init?.body)), { revision: 2, frames });

  const conflict = fakeFetch([json(409, { error: { code: "revision_conflict", message: "changed" } }), json(200, latestFrames)]);
  await assert.rejects(saveFrames(conflict.fetcher, "/api/v1", "c1", 2, 2, frames), FrameRevisionConflictError);
});

test("non-JSON error bodies and invalid success bodies produce clear errors", async () => {
  const request = createBrowserDetectionRequest(1, 10, 10, MODEL, []);
  const proxy = fakeFetch([new Response("<html>Bad gateway</html>", { status: 502 })]);
  await assert.rejects(submitBrowserDetection(proxy.fetcher, "/api/v1", "c1", 1, request, false), /Could not submit browser panel candidates\./);
  const invalid = fakeFetch([json(200, { frames: "nope" })]);
  await assert.rejects(requestServerDetection(invalid.fetcher, "/api/v1", "c1", 1, false), /Server detection endpoint returned an invalid frames response/);
});

test("decoded candidates always satisfy the Go route's normalized bounds check", () => {
  // Go rejects x+width > 1 or y+height > 1 using the same IEEE-754 float64 arithmetic.
  let seed = 12345;
  const random = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const labels = new Float32Array(300 * 5).fill(5);
  for (let round = 0; round < 50; round += 1) {
    const dets = new Float32Array(300 * 4);
    for (let index = 0; index < dets.length; index += 1) dets[index] = random() * 1.4 - 0.2;
    for (const candidate of decodeRfdetrPanelTensors({ data: dets, dims: [1, 300, 4] }, { data: labels, dims: [1, 300, 5] })) {
      const wire = JSON.parse(JSON.stringify(candidate));
      assert.ok(wire.x >= 0 && wire.y >= 0 && wire.width > 0 && wire.height > 0, JSON.stringify(wire));
      assert.ok(wire.x + wire.width <= 1 && wire.y + wire.height <= 1, JSON.stringify(wire));
    }
  }
});

test("sub-pixel candidates are dropped before submit using the Go route's 1-page-pixel rule", async () => {
  const { dropSubPixelCandidates } = await import("../src/reader/inference/browser-detection.ts");
  const kept = { x: 0.1, y: 0.1, width: 1 / 1988, height: 0.2, confidence: 0.9 }; // exactly 1 px wide on a 1988 px page
  const narrow = { x: 0.2, y: 0.1, width: 0.9 / 1988, height: 0.2, confidence: 0.9 };
  const short = { x: 0.3, y: 0.1, width: 0.2, height: 0.5 / 3057, confidence: 0.9 };
  assert.deepEqual(dropSubPixelCandidates([kept, narrow, short], 1988, 3057), [kept]);
  // Matches Go: candidate.Width*float64(imageWidth) < 1 is rejected.
  for (const candidate of dropSubPixelCandidates([kept, narrow, short], 1988, 3057)) {
    assert.ok(candidate.width * 1988 >= 1 && candidate.height * 3057 >= 1);
  }
});
