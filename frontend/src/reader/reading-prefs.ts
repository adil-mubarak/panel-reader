/** Per-browser reading preferences kept in localStorage (frontend only; nothing is sent to the API). */

export type PrefContentType = "comic" | "manga" | "webtoon";

export const RTL_STORAGE_KEY = "panel-reader:rtl";

type StorageLike = Pick<Storage, "getItem" | "setItem">;

/** Right-to-left navigation is on by default for manga only. */
export function defaultRtl(contentType: PrefContentType | undefined): boolean {
  return contentType === "manga";
}

function readMap(storage: StorageLike | undefined): Record<string, unknown> {
  try {
    const parsed = JSON.parse(storage?.getItem(RTL_STORAGE_KEY) || "null") as unknown;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

/** The user's saved right-to-left choice for this content type, or the content-type default. */
export function readRtlPreference(storage: StorageLike | undefined, contentType: PrefContentType | undefined): boolean {
  const saved = readMap(storage)[contentType || "comic"];
  return typeof saved === "boolean" ? saved : defaultRtl(contentType);
}

/** Saves the choice per content type, so turning it off for manga does not affect comics. */
export function writeRtlPreference(storage: StorageLike | undefined, contentType: PrefContentType | undefined, value: boolean): void {
  if (!storage) return;
  const map = readMap(storage);
  map[contentType || "comic"] = value;
  try {
    storage.setItem(RTL_STORAGE_KEY, JSON.stringify(map));
  } catch { /* Storage full or blocked: the choice still applies for this session. */ }
}
