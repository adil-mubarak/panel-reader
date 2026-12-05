import type { FocusFrame } from "./engine/camera";
import type { BrowserDetectionRequest } from "./inference/browser-detection";

/** Page-level frame state returned by the Go frame, detect, and browser-detection routes. */
export interface PageFrameState {
  revision: number;
  frames: FocusFrame[];
  reviewStatus?: string;
  detectionReport?: {
    warnings: string[];
    panelCount: number;
    coverage: number;
    averageConfidence: number;
    aiCandidateCount?: number;
    structuralCandidateCount?: number;
    recoveredPanelCount?: number;
  };
}

export type DetectionProvider = "server" | "browser";
export const DETECTION_PROVIDER_KEY = "panel-reader:auto-detect-provider";

type ProviderStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** Server detection is the default; only an explicit saved browser choice opts in. */
export function readDetectionProvider(storage: ProviderStorage | undefined): DetectionProvider {
  try {
    return storage?.getItem(DETECTION_PROVIDER_KEY) === "browser" ? "browser" : "server";
  } catch {
    return "server";
  }
}

export function persistDetectionProvider(storage: ProviderStorage | undefined, provider: DetectionProvider): void {
  try {
    if (provider === "browser") storage?.setItem(DETECTION_PROVIDER_KEY, "browser");
    else storage?.removeItem(DETECTION_PROVIDER_KEY);
  } catch { /* Private browsing may disable storage; the in-memory choice still applies. */ }
}

/** The browser provider only applies to Manga; other content always uses server detection. */
export function effectiveDetectionProvider(contentType: string, preferred: DetectionProvider): DetectionProvider {
  return contentType === "manga" ? preferred : "server";
}

export class APIRequestError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "APIRequestError";
    this.status = status;
    this.code = code;
  }
}

/**
 * The server rejected a write because the page revision changed. `latest` holds the
 * reloaded server state (when it could be fetched) so the editor can replace stale frames.
 */
export class FrameRevisionConflictError extends APIRequestError {
  readonly latest: PageFrameState | null;

  constructor(message: string, latest: PageFrameState | null) {
    super(message, 409, "revision_conflict");
    this.name = "FrameRevisionConflictError";
    this.latest = latest;
  }
}

type Fetcher = typeof fetch;

export async function readAPIError(response: Response, fallback: string): Promise<APIRequestError> {
  let message = fallback;
  let code: string | undefined;
  try {
    const body = await response.json() as { error?: { message?: unknown; code?: unknown } };
    if (typeof body?.error?.message === "string" && body.error.message.trim()) message = body.error.message;
    if (typeof body?.error?.code === "string") code = body.error.code;
  } catch { /* Non-JSON error bodies (for example a proxy error page) keep the fallback message. */ }
  return new APIRequestError(message, response.status, code);
}

export function parsePageFrameState(value: unknown, source: string): PageFrameState {
  const body = value as Partial<PageFrameState> | null;
  if (!body || typeof body !== "object" || !Number.isSafeInteger(body.revision) || !Array.isArray(body.frames)) {
    throw new Error(`${source} returned an invalid frames response.`);
  }
  return body as PageFrameState;
}

export async function fetchPageFrames(fetcher: Fetcher, api: string, comicId: string, pageNumber: number): Promise<PageFrameState> {
  const response = await fetcher(`${api}/comics/${encodeURIComponent(comicId)}/pages/${pageNumber}/frames`);
  if (!response.ok) throw await readAPIError(response, "Could not reload page frames.");
  return parsePageFrameState(await response.json(), "Frame endpoint");
}

/** Converts a revision conflict into a FrameRevisionConflictError carrying the latest server frames. */
async function conflictOrError(
  fetcher: Fetcher,
  api: string,
  comicId: string,
  pageNumber: number,
  error: APIRequestError,
): Promise<APIRequestError> {
  if (error.status !== 409 || error.code !== "revision_conflict") return error;
  const latest = await fetchPageFrames(fetcher, api, comicId, pageNumber).catch(() => null);
  return new FrameRevisionConflictError(
    latest
      ? "Frames changed elsewhere; the editor now shows the latest saved frames."
      : `${error.message} The latest frames could not be reloaded.`,
    latest,
  );
}

export async function requestServerDetection(fetcher: Fetcher, api: string, comicId: string, pageNumber: number, reset: boolean): Promise<PageFrameState> {
  const response = await fetcher(`${api}/comics/${encodeURIComponent(comicId)}/pages/${pageNumber}/detect${reset ? "?reset=true" : ""}`, { method: "POST" });
  if (!response.ok) throw await readAPIError(response, "Could not detect panels.");
  return parsePageFrameState(await response.json(), "Server detection endpoint");
}

/** Clear messages for the Go route's page-eligibility rejections (422), all pointing to server detection. */
export const BROWSER_DETECTION_REJECTIONS: Readonly<Record<string, string>> = Object.freeze({
  unsupported_orientation: "This page is rotated or flipped by EXIF metadata, which on-device Manga detection does not support. Use server detection for this page.",
  unsupported_color_model: "This page uses CMYK color, which on-device Manga detection does not support. Use server detection for this page.",
  unsupported_aspect: "This page is wider or taller than a 2:1 aspect ratio, which on-device Manga detection does not support. Use server detection for this page.",
});

/** Submits browser-produced candidates to the Go route, which validates and persists them. */
export async function submitBrowserDetection(
  fetcher: Fetcher,
  api: string,
  comicId: string,
  pageNumber: number,
  request: BrowserDetectionRequest,
  reset: boolean,
): Promise<PageFrameState> {
  const response = await fetcher(`${api}/comics/${encodeURIComponent(comicId)}/pages/${pageNumber}/browser-detection${reset ? "?reset=true" : ""}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!response.ok) {
    const error = await readAPIError(response, "Could not submit browser panel candidates.");
    const rejection = response.status === 422 && error.code ? BROWSER_DETECTION_REJECTIONS[error.code] : undefined;
    if (rejection) throw new APIRequestError(rejection, 422, error.code);
    throw await conflictOrError(fetcher, api, comicId, pageNumber, error);
  }
  return parsePageFrameState(await response.json(), "Browser detection endpoint");
}

export async function saveFrames(
  fetcher: Fetcher,
  api: string,
  comicId: string,
  pageNumber: number,
  revision: number,
  frames: FocusFrame[],
): Promise<PageFrameState> {
  const response = await fetcher(`${api}/comics/${encodeURIComponent(comicId)}/pages/${pageNumber}/frames`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ revision, frames }),
  });
  if (!response.ok) throw await conflictOrError(fetcher, api, comicId, pageNumber, await readAPIError(response, "Could not save frames."));
  return parsePageFrameState(await response.json(), "Frame save endpoint");
}
