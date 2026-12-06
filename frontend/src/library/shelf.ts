/** Library shelf helpers: client-side search, filter, and sort over the already-loaded comic list. */

export interface ShelfComic {
  id: string;
  title: string;
  status: string;
  page_count: number;
  created_at?: string;
  contentType: "comic" | "manga" | "webtoon";
}

/** Last saved reading position for one comic, taken from the existing progress API or local fallback. */
export interface ShelfProgress {
  page: number;
  /** Milliseconds since the epoch; 0 when the time is unknown. */
  updatedAt: number;
  /** Saved reading mode and frame order (the progress API's `mode`/`frame`), when known. */
  mode?: "panel" | "page" | "vertical";
  frame?: number;
  /**
   * Panel mode only: order of the last enabled frame on the comic's last page, or null when that page
   * has no enabled frames. Undefined until it has been looked up.
   */
  lastFrame?: number | null;
}

export type ShelfFilter = "all" | "reading" | "comic" | "manga" | "webtoon";
export type ShelfSort = "recent" | "added" | "title" | "progress";

export const SHELF_FILTERS: Array<{ value: ShelfFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "reading", label: "In progress" },
  { value: "comic", label: "Comics" },
  { value: "manga", label: "Manga" },
  { value: "webtoon", label: "Webtoons" },
];

export const CONTENT_TYPE_LABELS: Record<ShelfComic["contentType"], string> = { comic: "Comic", manga: "Manga", webtoon: "Webtoon" };

/** Fraction of pages reached (0..1). A comic without saved progress has not been started. */
export function readFraction(comic: ShelfComic, progress: ShelfProgress | undefined): number {
  if (!progress || comic.page_count <= 0) return 0;
  return Math.min(1, Math.max(0, progress.page / comic.page_count));
}

/**
 * Derived from saved progress only (nothing extra is stored): the last page was reached in page or
 * vertical mode, or the last enabled frame of the last page was reached in panel mode.
 */
export function isFinished(comic: Pick<ShelfComic, "page_count">, progress: ShelfProgress | undefined): boolean {
  if (!progress || progress.updatedAt <= 0 || comic.page_count <= 0 || progress.page < comic.page_count) return false;
  if (progress.mode !== "panel") return true;
  if (progress.lastFrame === undefined) return false;
  return progress.lastFrame === null || (progress.frame ?? 0) >= progress.lastFrame;
}

/** True when panel-mode progress sits on the last page and finishing depends on that page's frames. */
export function needsLastFrameLookup(comic: Pick<ShelfComic, "page_count">, progress: ShelfProgress | undefined): boolean {
  return !!progress && progress.updatedAt > 0 && progress.mode === "panel" && comic.page_count > 0 && progress.page >= comic.page_count && progress.lastFrame === undefined;
}

/** Order of the last enabled frame, or null when none is enabled. */
export function lastEnabledFrameOrder(frames: Array<{ order: number; isEnabled: boolean }>): number | null {
  let last: number | null = null;
  for (const frame of frames) if (frame.isEnabled && (last === null || frame.order > last)) last = frame.order;
  return last;
}

export function isInProgress(comic: ShelfComic, progress: ShelfProgress | undefined): boolean {
  return !!progress && progress.updatedAt > 0 && !isFinished(comic, progress);
}

export function matchesFilter(comic: ShelfComic, progress: ShelfProgress | undefined, filter: ShelfFilter): boolean {
  if (filter === "all") return true;
  if (filter === "reading") return isInProgress(comic, progress);
  return (comic.contentType || "comic") === filter;
}

export function shelfView<T extends ShelfComic>(comics: T[], progress: Record<string, ShelfProgress>, query: string, filter: ShelfFilter, sort: ShelfSort): T[] {
  const needle = query.trim().toLocaleLowerCase();
  const added = (comic: T) => Date.parse(comic.created_at ?? "") || 0;
  const list = comics.filter((comic) => (!needle || comic.title.toLocaleLowerCase().includes(needle)) && matchesFilter(comic, progress[comic.id], filter));
  return list.sort((a, b) => {
    if (sort === "title") return a.title.localeCompare(b.title);
    if (sort === "added") return added(b) - added(a);
    if (sort === "progress") return readFraction(b, progress[b.id]) - readFraction(a, progress[a.id]) || added(b) - added(a);
    return (progress[b.id]?.updatedAt ?? 0) - (progress[a.id]?.updatedAt ?? 0) || added(b) - added(a);
  });
}

/**
 * The most recently read unfinished ready comic; when every read comic is finished, the most recently
 * finished one (shown as finished). Null when nothing has saved progress.
 */
export function continueCandidate<T extends ShelfComic>(comics: T[], progress: Record<string, ShelfProgress>): T | null {
  let best: T | null = null;
  let bestFinished: T | null = null;
  for (const comic of comics) {
    const saved = progress[comic.id];
    if (comic.status !== "ready" || !saved || saved.updatedAt <= 0) continue;
    if (isFinished(comic, saved)) {
      if (!bestFinished || saved.updatedAt > progress[bestFinished.id].updatedAt) bestFinished = comic;
    } else if (!best || saved.updatedAt > progress[best.id].updatedAt) best = comic;
  }
  return best ?? bestFinished;
}

/** Parses the progress API / localStorage payload; ignores malformed values. */
export function parseShelfProgress(value: unknown): ShelfProgress | null {
  if (!value || typeof value !== "object") return null;
  const record = value as { page?: unknown; updated_at?: unknown; savedAt?: unknown; mode?: unknown; frame?: unknown };
  if (typeof record.page !== "number" || !Number.isFinite(record.page) || record.page < 1) return null;
  const updatedAt = typeof record.updated_at === "string" ? Date.parse(record.updated_at) : typeof record.savedAt === "number" ? record.savedAt : NaN;
  // The API answers comics without a saved row with a default position and a zero timestamp.
  const parsed: ShelfProgress = { page: Math.floor(record.page), updatedAt: Number.isFinite(updatedAt) && updatedAt > 0 ? updatedAt : 0 };
  if (record.mode === "panel" || record.mode === "page" || record.mode === "vertical") parsed.mode = record.mode;
  if (typeof record.frame === "number" && Number.isFinite(record.frame) && record.frame >= 0) parsed.frame = Math.floor(record.frame);
  return parsed;
}

export function greeting(date = new Date()): string {
  const hour = date.getHours();
  return hour < 5 ? "Late night" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}
