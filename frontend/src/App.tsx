import { ReactNode, startTransition, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Library, ThemeButton } from "./library/Library";
import { lastEnabledFrameOrder, needsLastFrameLookup, parseShelfProgress, type ShelfProgress } from "./library/shelf";
import { useTheme } from "./theme";
import { Dialog } from "./ui/Dialog";
import { Icon, type IconName } from "./ui/Icon";
import { PagesDrawer, ReaderSettings } from "./reader/ReaderPanels";
import { FocusFrame } from "./reader/engine/camera";
import { FrameEditor } from "./reader/editor/FrameEditor";
import { preloadImage, preloadWindow } from "./reader/preloading/images";
import { ReaderControls, ReaderSpeed, SPEEDS } from "./reader/ReaderControls";
import { ReaderStage } from "./reader/ReaderStage";
import { adaptRfdetrPanelBoxes } from "./reader/inference/geometry";
import { browserAspectError, checkModelAvailability, createBrowserDetectionRequest, decodeRawPageBitmap, dropSubPixelCandidates, inferenceDeadlinePhase, INFERENCE_TIMEOUT_MS, PanelInferenceWorker, runWithInferenceDeadline, type InferenceProgress } from "./reader/inference/browser-detection";
import { browserModelForContentType, browserModelLabel, modelIdentity, type BrowserPanelManifest } from "./reader/inference/manifest";
import { panelPositionLabel } from "./reader/reader-labels";
import { isTypingTarget, logicalStep, readerKeyAction, verticalPageIndex, type Side } from "./reader/reader-input";
import { readRtlPreference, writeRtlPreference } from "./reader/reading-prefs";
import { effectiveDetectionProvider, fetchPageFrames, FrameRevisionConflictError, isEmptyResultKeptFrames, persistDetectionProvider, readDetectionProvider, requestServerDetection, saveFrames, submitBrowserDetection, type DetectionProvider, type PageFrameState } from "./reader/frames-api";

const API = "/api/v1";

interface Comic {
  id: string;
  title: string;
  status: string;
  progress: number;
  phase: string;
  error_message?: string;
  page_count: number;
  cover_url?: string;
  created_at?: string;
  contentType: "comic" | "manga" | "webtoon";
  readingDirection: "ltr" | "rtl" | "vertical";
  defaultReadingMode: "panel" | "page" | "vertical";
}

interface Page {
  number: number;
  width: number;
  height: number;
  media_type: string;
  image_url: string;
  frames: FocusFrame[];
  panels?: FocusFrame[];
  revision: number;
  frameSetupComplete: boolean;
  reviewStatus: string;
  detectionReport: {
    warnings: string[];
    panelCount: number;
    coverage: number;
    averageConfidence: number;
    aiCandidateCount?: number;
    structuralCandidateCount?: number;
    recoveredPanelCount?: number;
  };
}

type ReaderMode = "panel" | "page" | "book";

interface SavedProgress {
  page: number;
  frame: number;
  mode: "panel" | "page" | "vertical";
  direction: "ltr" | "rtl";
}

interface APIError {
  error?: { message?: string };
}

interface Toast {
  id: number;
  message: string;
  icon: IconName;
}

/** Reader chrome hides after this long without pointer movement or key presses. */
const CHROME_IDLE_MS = 3200;
/** Vertical mode saves progress at most this often while scrolling (trailing save included). */
const VERTICAL_PROGRESS_INTERVAL_MS = 1500;

const READER_MODES: Array<{ mode: ReaderMode; label: string; icon: IconName }> = [
  { mode: "panel", label: "Panel", icon: "panel" },
  { mode: "page", label: "Page", icon: "page" },
  { mode: "book", label: "Vertical", icon: "scroll" },
];

export function App() {
  const { theme, toggleTheme } = useTheme();
  const [shelfProgress, setShelfProgress] = useState<Record<string, ShelfProgress>>({});
  const [importName, setImportName] = useState("");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [pagesOpen, setPagesOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const toastId = useRef(0);
  const [comics, setComics] = useState<Comic[]>([]);
  const [comic, setComic] = useState<Comic | null>(null);
  const [pages, setPages] = useState<Page[]>([]);
  const [pageIndex, setPageIndex] = useState(0);
  const [panelIndex, setPanelIndex] = useState(-1);
  const [readerMode, setReaderMode] = useState<ReaderMode>("page");
  const [direction, setDirection] = useState<"ltr" | "rtl">("ltr");
  // Right-to-left navigation (arrow keys, tap zones, swipes, dock order). A per-browser preference
  // separate from the stored `direction` progress field, which is saved unchanged.
  const [rtl, setRtl] = useState(false);
  const [chromeHidden, setChromeHidden] = useState(false);
  const [editingFrames, setEditingFrames] = useState(false);
  const [showFrameDebug, setShowFrameDebug] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [importProgress, setImportProgress] = useState(0);
  const [importPhase, setImportPhase] = useState("");
  const [error, setError] = useState("");
  const [pendingDelete, setPendingDelete] = useState<Comic | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [changingPage, setChangingPage] = useState(false);
  const [speed, setSpeed] = useState<ReaderSpeed>("normal");
  const [zoom, setZoomState] = useState(1);
  const [fit, setFit] = useState<"page" | "width">("page");
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [imageError, setImageError] = useState("");
  const [importContentType, setImportContentType] = useState<"comic" | "manga" | "webtoon">("comic");
  // Per-content-type opt-in (design §2.2): the Phase 2 key keeps meaning Manga and never enables Comic.
  const [detectionProviders, setDetectionProviders] = useState<Record<Comic["contentType"], DetectionProvider>>(() => {
    const storage = safeLocalStorage();
    return { comic: readDetectionProvider(storage, "comic"), manga: readDetectionProvider(storage, "manga"), webtoon: "server" };
  });
  // Validated manifests and availability text, keyed by pinned registry entry key; checked lazily per open comic.
  const [browserModels, setBrowserModels] = useState<Record<string, { manifest: BrowserPanelManifest | null; status: string }>>({});
  const changingRef = useRef(false);
  const queuedNavigation = useRef<-1 | 1 | null>(null);
  const inferenceWorkerRef = useRef<PanelInferenceWorker | null>(null);
  const activeComicIdRef = useRef<string | null>(null);
  const chromeTimerRef = useRef<number | undefined>(undefined);
  const chromeBlockedRef = useRef(false);
  const lastProgressSaveRef = useRef(0);
  const rtlActive = rtl && readerMode !== "book";
  const chromeBlocked = settingsOpen || pagesOpen || shortcutsOpen || !!pendingDelete;
  chromeBlockedRef.current = chromeBlocked;

  useEffect(() => {
    void loadComics();
  }, []);

  useEffect(() => () => {
    inferenceWorkerRef.current?.dispose();
    inferenceWorkerRef.current = null;
  }, []);

  const openContentType = comic?.contentType;
  const openBrowserModel = openContentType ? browserModelForContentType(openContentType) : null;
  useEffect(() => {
    // Only the open comic's content type is checked, so a Manga reader never probes the Comic model.
    const entry = openBrowserModel;
    if (!entry || browserModels[entry.key]) return;
    const label = browserModelLabel(entry);
    setBrowserModels((current) => ({ ...current, [entry.key]: { manifest: null, status: `Checking same-origin ${label} model availability…` } }));
    void checkModelAvailability(entry).then((manifest) => {
      setBrowserModels((current) => ({ ...current, [entry.key]: {
        manifest,
        status: `Same-origin ${label} model is available; it will be SHA-256 verified in the worker before session creation.`,
      } }));
    }).catch((cause) => {
      setBrowserModels((current) => ({ ...current, [entry.key]: {
        manifest: null,
        status: cause instanceof Error ? cause.message : `Same-origin ${label} model is unavailable.`,
      } }));
    });
  }, [openBrowserModel, browserModels]);

  useEffect(() => {
    const storage = safeLocalStorage();
    persistDetectionProvider(storage, detectionProviders.manga, "manga");
    persistDetectionProvider(storage, detectionProviders.comic, "comic");
  }, [detectionProviders]);

  useEffect(() => {
    function navigate(event: KeyboardEvent) {
      // The frame editor owns the keyboard while it is open (its arrows nudge frames).
      if (!comic || editingFrames) return;
      if (isTypingTarget(event.target)) return;
      // Open dialogs own the keyboard; they handle Escape themselves.
      if (shortcutsOpen || pendingDelete) return;
      if (event.key === "Escape" && (pagesOpen || settingsOpen)) { setPagesOpen(false); setSettingsOpen(false); return; }
      if (event.key === "Escape" && document.fullscreenElement) { void document.exitFullscreen(); return; }
      const action = readerKeyAction({ key: event.key, shiftKey: event.shiftKey, ctrlKey: event.ctrlKey, metaKey: event.metaKey, altKey: event.altKey, typing: false }, { mode: readerMode, rtl });
      if (action?.type !== "toggle-chrome") wakeChrome();
      if (!action) return;
      switch (action.type) {
        case "step": event.preventDefault(); navigateReader(action.delta); break;
        case "first":
          event.preventDefault();
          if (readerMode === "book") scrollToBookPage(0); else void changePage(0, readerMode === "panel" ? 0 : -1);
          break;
        case "last":
          event.preventDefault();
          if (readerMode === "book") scrollToBookPage(pages.length - 1); else void changePage(pages.length - 1, readerMode === "panel" ? Math.max(0, activeFrames(pages[pages.length - 1]).length - 1) : -1);
          break;
        case "zoom-in": setZoom(zoom * 1.25); break;
        case "zoom-out": setZoom(zoom / 1.25); break;
        case "zoom-reset": setZoom(1); setPan({ x: 0, y: 0 }); break;
        case "toggle-outlines": setShowFrameDebug((value) => !value); break;
        case "toggle-pages": setSettingsOpen(false); setPagesOpen((value) => !value); break;
        case "edit": openEditor(); break;
        case "fullscreen": void document.documentElement.requestFullscreen?.(); break;
        case "toggle-chrome": toggleChrome(); break;
        case "cycle-mode": cycleMode(); break;
        case "shortcuts": event.preventDefault(); setShortcutsOpen(true); break;
      }
    }
    window.addEventListener("keydown", navigate);
    return () => window.removeEventListener("keydown", navigate);
  }, [comic, editingFrames, direction, rtl, zoom, chromeHidden, pageIndex, panelIndex, pages, readerMode, shortcutsOpen, pendingDelete, pagesOpen, settingsOpen]);

  // Chrome auto-hide: shown on mouse movement and key presses, hidden after CHROME_IDLE_MS. It never
  // hides while a menu, drawer or dialog is open, or while focus or the mouse is inside the chrome.
  // The chrome overlays the stage, so hiding it does not change the camera viewport.
  useEffect(() => {
    if (!comic || editingFrames) return;
    function move(event: PointerEvent) { if (event.pointerType === "mouse" || event.pointerType === "pen") wakeChrome(); }
    window.addEventListener("pointermove", move);
    wakeChrome();
    return () => {
      window.removeEventListener("pointermove", move);
      window.clearTimeout(chromeTimerRef.current);
    };
  }, [comic, editingFrames]);

  useEffect(() => {
    if (chromeBlocked) {
      window.clearTimeout(chromeTimerRef.current);
      setChromeHidden(false);
    } else if (comic) wakeChrome();
  }, [chromeBlocked]);

  // Vertical mode: the current page follows the scroll position (rAF-throttled), feeding the dock,
  // the title label and the throttled progress save below.
  useEffect(() => {
    if (!comic || readerMode !== "book" || editingFrames) return;
    let frame = 0;
    const elements = pages.map((item) => document.getElementById(`book-page-${item.number}`));
    function update() {
      frame = 0;
      const tops = elements.map((element) => element ? element.getBoundingClientRect().top : Number.POSITIVE_INFINITY);
      const atBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
      const index = verticalPageIndex(tops, window.innerHeight, atBottom && window.scrollY > 0);
      setPageIndex((current) => current === index ? current : index);
    }
    function schedule() { if (!frame) frame = window.requestAnimationFrame(update); }
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [comic, readerMode, pages, editingFrames]);

  // Entering vertical mode (or opening a comic in it) scrolls to the current page. Images carry their
  // page dimensions, so the layout is stable before they load.
  useLayoutEffect(() => {
    if (!comic || readerMode !== "book" || editingFrames) return;
    if (pageIndex <= 0) window.scrollTo(0, 0);
    else document.getElementById(`book-page-${pages[pageIndex]?.number}`)?.scrollIntoView({ block: "start" });
    // Only on entering the mode; scrolling itself updates pageIndex afterwards.
  }, [comic, readerMode, editingFrames]);

  useEffect(() => {
    if (!comic || !pages.length) return;
    const mode = readerMode === "book" ? "vertical" : readerMode;
    const frame = panelIndex >= 0 ? activeFrames(pages[pageIndex])[panelIndex]?.order ?? 1 : 1;
    // Vertical mode changes pages continuously while scrolling, so it is throttled; other modes keep the
    // existing 600 ms debounce.
    const delay = readerMode === "book" ? Math.max(200, lastProgressSaveRef.current + VERTICAL_PROGRESS_INTERVAL_MS - Date.now()) : 600;
    const timer = window.setTimeout(() => {
      lastProgressSaveRef.current = Date.now();
      const progress = { page: pageIndex + 1, frame, mode, direction };
      // savedAt is local-only (it orders "continue reading" when the API is unreachable); the API body is unchanged.
      localStorage.setItem(`panel-reader:${comic.id}`, JSON.stringify({ ...progress, savedAt: Date.now() }));
      void fetch(`${API}/comics/${comic.id}/progress`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(progress) });
    }, delay);
    return () => window.clearTimeout(timer);
  }, [comic, direction, pageIndex, panelIndex, pages, readerMode]);

  useEffect(() => {
    if (!comic || !pages.length || readerMode === "book") return;
    preloadWindow(pages.map((page) => page.image_url), pageIndex);
  }, [comic, pageIndex, pages, readerMode]);

  useEffect(() => {
    if (changingPage) return;
    changingRef.current = false;
    const queued = queuedNavigation.current;
    queuedNavigation.current = null;
    if (queued) navigateReader(queued);
  }, [changingPage, pageIndex, panelIndex]);

  async function loadComics() {
    try {
      const response = await fetch(`${API}/comics`);
      if (!response.ok) throw new Error("Could not load your comics.");
      const loaded = await response.json() as Comic[];
      setComics(loaded);
      void loadShelfProgress(loaded);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not connect to the API.");
    }
  }

  /** Reads each ready comic's saved position from the existing progress API (local copy as fallback). */
  async function loadShelfProgress(list: Comic[]) {
    const entries = await Promise.all(list.filter((item) => item.status === "ready").map(async (item) => {
      let saved: ShelfProgress | null = null;
      try {
        const response = await fetch(`${API}/comics/${item.id}/progress`);
        if (response.ok) saved = parseShelfProgress(await response.json());
      } catch { /* Fall back to this browser's copy below. */ }
      if (!saved || saved.updatedAt === 0) {
        try {
          saved = parseShelfProgress(JSON.parse(localStorage.getItem(`panel-reader:${item.id}`) || "null")) ?? saved;
        } catch { /* Ignore malformed local progress. */ }
      }
      // "Finished" in panel mode depends on the last page's frames; read them only for comics whose
      // saved position is already on the last page (existing frames endpoint, read-only).
      if (saved && needsLastFrameLookup(item, saved)) {
        try {
          const response = await fetch(`${API}/comics/${item.id}/pages/${item.page_count}/frames`);
          if (response.ok) {
            const body = await response.json() as { frames?: Array<{ order: number; isEnabled: boolean }> };
            if (Array.isArray(body.frames)) saved = { ...saved, lastFrame: lastEnabledFrameOrder(body.frames) };
          }
        } catch { /* Unknown: the comic simply is not shown as finished. */ }
      }
      return [item.id, saved] as const;
    }));
    setShelfProgress((current) => {
      const next = { ...current };
      for (const [id, saved] of entries) if (saved) next[id] = saved;
      return next;
    });
  }

  function showToast(message: string, icon: IconName = "check") {
    const id = ++toastId.current;
    setToasts((current) => [...current.slice(-2), { id, message, icon }]);
    window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), 2600);
  }

  function closeReader() {
    if (comic && pages.length) {
      const id = comic.id;
      const frame = panelIndex >= 0 ? activeFrames(pages[pageIndex])[panelIndex]?.order ?? 1 : 1;
      const mode = readerMode === "book" ? "vertical" : readerMode;
      const lastFrame = lastEnabledFrameOrder(pages[pages.length - 1].frames);
      setShelfProgress((current) => ({ ...current, [id]: { page: pageIndex + 1, updatedAt: Date.now(), mode, frame, lastFrame } }));
    }
    if (document.fullscreenElement) void document.exitFullscreen();
    setPagesOpen(false);
    setSettingsOpen(false);
    activeComicIdRef.current = null;
    setComic(null);
  }

  async function openComic(selected: Comic, fromStart = false) {
    setError("");
    const response = await fetch(`${API}/comics/${selected.id}/pages`);
    if (!response.ok) {
      setError("Could not load comic pages.");
      return;
    }
    const loaded = await response.json() as Page[];
    const preparedPages = loaded.map((page) => ({ ...page, frames: [...(page.frames?.length ? page.frames : page.panels ?? [])].sort((a, b) => a.order - b.order) }));
    if (!preparedPages.length) {
      setError("This comic has no readable page images. Re-import the source file.");
      return;
    }
    await preloadImage(preparedPages[0].image_url).catch(() => undefined);
    setPages(preparedPages);
    activeComicIdRef.current = selected.id;
    setComic(selected);
    let restored: SavedProgress | null = null;
    try {
      const response = await fetch(`${API}/comics/${selected.id}/progress`);
      if (response.ok) restored = await response.json() as SavedProgress;
      if (!restored) restored = JSON.parse(localStorage.getItem(`panel-reader:${selected.id}`) || "null") as SavedProgress | null;
    } catch { /* Local progress remains a safe fallback. */ }
    // "From the beginning" keeps the saved mode and direction but starts on the first page/frame.
    const restoredPage = fromStart ? 0 : Math.max(0, Math.min(loaded.length - 1, (restored?.page ?? 1) - 1));
    await preloadImage(preparedPages[restoredPage].image_url).catch(() => undefined);
    setPageIndex(restoredPage);
    const defaultMode = selected.defaultReadingMode === "vertical" ? "book" : selected.defaultReadingMode || "page";
    setReaderMode(restored?.mode === "vertical" ? "book" : restored?.mode ?? defaultMode);
    setDirection(restored?.direction ?? (selected.readingDirection === "rtl" ? "rtl" : "ltr"));
    setRtl(readRtlPreference(safeLocalStorage(), selected.contentType));
    setChromeHidden(false);
    const frameIndex = restored?.mode === "panel" ? fromStart ? 0 : Math.max(0, activeFrames(loaded[restoredPage]).findIndex((frame) => frame.order === restored?.frame)) : -1;
    setPanelIndex(frameIndex);
  }

  function selectMode(mode: ReaderMode) {
    if (mode !== readerMode) showToast(`${READER_MODES.find((item) => item.mode === mode)!.label} mode`, READER_MODES.find((item) => item.mode === mode)!.icon);
    setReaderMode(mode);
    setPanelIndex(mode === "panel" ? Math.max(0, panelIndex) : -1);
    setPan({ x: 0, y: 0 });
  }

  function cycleMode() {
    const modes: ReaderMode[] = ["panel", "page", "book"];
    selectMode(modes[(modes.indexOf(readerMode) + 1) % modes.length]);
  }

  function wakeChrome() {
    setChromeHidden(false);
    window.clearTimeout(chromeTimerRef.current);
    chromeTimerRef.current = window.setTimeout(function hide() {
      // Try again later instead of hiding under the user's focus or mouse.
      const active = document.activeElement;
      if (chromeBlockedRef.current) return;
      if (active?.closest(".r-top, .r-bottom") || document.querySelector(".r-top:hover, .r-bottom:hover")) {
        chromeTimerRef.current = window.setTimeout(hide, CHROME_IDLE_MS);
        return;
      }
      setChromeHidden(true);
    }, CHROME_IDLE_MS);
  }

  function toggleChrome() {
    if (!chromeHidden) {
      if (chromeBlocked) return;
      window.clearTimeout(chromeTimerRef.current);
      // Do not leave keyboard focus on a control that is about to be hidden.
      if ((document.activeElement as HTMLElement | null)?.closest(".r-top, .r-bottom")) (document.activeElement as HTMLElement).blur();
      setChromeHidden(true);
    } else wakeChrome();
  }

  function openEditor() {
    setPagesOpen(false);
    setSettingsOpen(false);
    setEditingFrames(true);
  }

  /** Editor page buttons: FrameEditor saves first, then calls this; a failed image load keeps the page. */
  async function editorPage(target: number) {
    if (!(await changePage(target, 0))) throw new Error(`Page ${target + 1} could not be loaded. Your frames on this page are saved; try again.`);
  }

  function toggleRtl(value: boolean) {
    setRtl(value);
    writeRtlPreference(safeLocalStorage(), comic?.contentType, value);
    showToast(value ? "Right-to-left reading" : "Left-to-right reading", "book");
  }

  function scrollToBookPage(index: number) {
    const target = pages[Math.max(0, Math.min(pages.length - 1, index))];
    if (!target) return;
    document.getElementById(`book-page-${target.number}`)?.scrollIntoView({ block: "start" });
  }

  /** Tap zones and swipes report a visual side; right-to-left reading swaps it. */
  function stepVisual(side: Side) {
    navigateReader(logicalStep(side, rtl, readerMode));
  }

  function navigateReader(direction: -1 | 1) {
    if (changingRef.current) { queuedNavigation.current = direction; return; }
    if (readerMode === "book") {
      const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      window.scrollBy({ top: direction * window.innerHeight * 0.85, behavior: reduce ? "auto" : "smooth" });
      return;
    }
    if (readerMode === "page") {
      const target = Math.max(0, Math.min(pages.length - 1, pageIndex + direction));
      if (target !== pageIndex) void changePage(target, -1);
      return;
    }
    const panelCount = activeFrames(pages[pageIndex]).length;
    if (direction === 1) {
      if (panelIndex < panelCount - 1) {
        setPanelIndex((value) => value + 1);
        setPan({ x: 0, y: 0 });
      } else if (pageIndex < pages.length - 1) {
        void changePage(pageIndex + 1, 0);
      }
      return;
    }
    if (panelIndex > 0) {
      setPanelIndex((value) => value - 1);
      setPan({ x: 0, y: 0 });
    } else if (pageIndex > 0) {
      const previousPage = pages[pageIndex - 1];
      void changePage(pageIndex - 1, Math.max(0, activeFrames(previousPage).length - 1));
    }
  }

  async function changePage(targetPage: number, targetFrame: number): Promise<boolean> {
    if (targetPage < 0 || targetPage >= pages.length || changingRef.current) return false;
    changingRef.current = true;
    setChangingPage(true);
    setImageError("");
    try {
      await preloadImage(pages[targetPage].image_url);
    } catch (cause) {
      setImageError(cause instanceof Error ? cause.message : "The page image could not be loaded.");
      changingRef.current = false;
      setChangingPage(false);
      return false;
    }
    startTransition(() => {
      setPageIndex(targetPage);
      setPanelIndex(targetFrame);
      setPan({ x: 0, y: 0 });
      setChangingPage(false);
    });
    return true;
  }

  function setZoom(value: number) { setZoomState(Math.max(.25, Math.min(5, value))); }

  async function changeContentType(contentType: Comic["contentType"]) {
    if (!comic) return;
    const response = await fetch(`${API}/comics/${comic.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ contentType }) });
    if (!response.ok) {
      const body = await response.json() as APIError;
      setError(body.error?.message ?? "Could not update comic type.");
      return;
    }
    const updated = await response.json() as Comic;
    activeComicIdRef.current = updated.id;
    setComic(updated);
    setComics((current) => current.map((item) => item.id === updated.id ? updated : item));
    setDirection(updated.readingDirection === "rtl" ? "rtl" : "ltr");
    setRtl(readRtlPreference(safeLocalStorage(), updated.contentType));
    if (updated.defaultReadingMode === "vertical") setReaderMode("book");
    showToast(`Reading as ${titleCase(updated.contentType)}`);
    const pagesResponse = await fetch(`${API}/comics/${updated.id}/pages`);
    if (pagesResponse.ok) {
      const refreshed = await pagesResponse.json() as Page[];
      setPages(refreshed.map((page) => ({ ...page, frames: [...(page.frames?.length ? page.frames : page.panels ?? [])].sort((a, b) => a.order - b.order) })));
    }
  }

  async function detectFrames(
    page: Page,
    reset: boolean,
    signal: AbortSignal,
    onProgress: (message: string) => void,
    onCommitStart: () => void,
  ): Promise<FocusFrame[]> {
    if (!comic) throw new Error("Open a comic before detecting frames.");
    const comicId = comic.id;
    const provider = effectiveDetectionProvider(comic.contentType, detectionProviders[comic.contentType]);
    const pageNumber = page.number;
    if (provider === "server") {
      onProgress("Contacting server detector…");
      if (signal.aborted) throw abortError();
      onCommitStart();
      const detected = await requestServerDetection(fetch, API, comicId, pageNumber, reset);
      if (activeComicIdRef.current === comicId) {
        applyPageState(pageNumber, detected, true);
        setPanelIndex(0);
      }
      onProgress("Server detection complete.");
      return detected.frames;
    }

    const entry = browserModelForContentType(comic.contentType);
    if (!entry) throw new Error("On-device detection is not available for this content type.");
    const modelLabel = browserModelLabel(entry);
    const modelState = browserModels[entry.key];
    if (!modelState?.manifest) throw new Error(`Local ${modelLabel} inference is unavailable: ${modelState?.status ?? `Checking same-origin ${modelLabel} model availability…`}`);
    const revision = page.revision;
    const manifest = modelState.manifest;
    // Same bound as the Go route's 422 unsupported_aspect, checked first so no inference is wasted.
    const aspectError = browserAspectError(page.width, page.height, modelLabel);
    if (aspectError) throw new Error(aspectError);
    // One overall deadline covers decode, model load/verification, preprocessing, and inference.
    const { image, inference } = await runWithInferenceDeadline(signal, async (deadlineSignal, setPhase) => {
      setPhase("loading the page image");
      onProgress("Loading the page image…");
      // Decode from the page bytes rather than the reader's <img>, which the browser has already EXIF-oriented.
      const pageResponse = await fetch(page.image_url, { signal: deadlineSignal, credentials: "same-origin" });
      if (!pageResponse.ok) throw new Error(`Could not load the page image (${pageResponse.status}).`);
      const pageBlob = await pageResponse.blob();
      setPhase("decoding the page image");
      const { bitmap } = await decodeRawPageBitmap(pageBlob, page.width, page.height);
      if (deadlineSignal.aborted) { bitmap.close(); throw abortError(); }
      const decoded = { naturalWidth: bitmap.width, naturalHeight: bitmap.height };
      setPhase("starting the inference worker");
      const worker = inferenceWorkerRef.current ?? (inferenceWorkerRef.current = new PanelInferenceWorker());
      const result = await worker.run(bitmap, manifest, deadlineSignal, (progress: InferenceProgress) => {
        setPhase(inferenceDeadlinePhase(progress.phase, modelLabel));
        const percentage = progress.percent === undefined ? "" : ` ${progress.percent}%`;
        onProgress(`${inferencePhase(progress.phase, modelLabel)}${percentage}`);
      });
      return { image: decoded, inference: result };
    }, INFERENCE_TIMEOUT_MS, modelLabel);
    if (signal.aborted) throw abortError();
    const identity = modelIdentity(manifest);
    const pageSizedCandidates = dropSubPixelCandidates(inference.candidates, image.naturalWidth, image.naturalHeight);
    const localFrames = adaptRfdetrPanelBoxes(pageSizedCandidates, comic.readingDirection, identity.modelRevision);
    const candidates = localFrames.map((frame) => ({
      x: frame.x,
      y: frame.y,
      width: frame.width,
      height: frame.height,
      confidence: frame.confidence!,
    }));
    const request = createBrowserDetectionRequest(revision, image.naturalWidth, image.naturalHeight, identity, candidates);
    const providerSummary = inference.fallbackReason
      ? `${inference.provider.toUpperCase()} (${inference.fallbackReason})`
      : inference.provider.toUpperCase();
    onProgress(`${providerSummary} inference complete; submitting candidates…`);
    if (signal.aborted) throw abortError();
    onCommitStart();
    let detected: PageFrameState;
    try {
      detected = await submitBrowserDetection(fetch, API, comicId, pageNumber, request, reset, modelLabel);
    } catch (cause) {
      // No panels found (a cover or ad page) on a page that already has frames: the server keeps them.
      // Show the kept frames with a notice instead of an error.
      if (isEmptyResultKeptFrames(cause)) {
        const kept = await fetchPageFrames(fetch, API, comicId, pageNumber);
        if (activeComicIdRef.current === comicId) applyPageState(pageNumber, kept, kept.frames.some((frame) => frame.isEnabled));
        onProgress(`No panels found on this page with ${modelLabel}; your existing frames were kept.`);
        return kept.frames;
      }
      // A revision conflict carries the reloaded server frames; other failures leave state untouched so a
      // later save against the stale revision surfaces as a conflict instead of overwriting server frames.
      if (cause instanceof FrameRevisionConflictError && cause.latest && activeComicIdRef.current === comicId) {
        applyPageState(pageNumber, cause.latest, cause.latest.frames.some((frame) => frame.isEnabled));
      }
      throw cause;
    }
    if (activeComicIdRef.current === comicId) {
      applyPageState(pageNumber, detected, true);
      setPanelIndex(0);
    }
    onProgress(`Saved ${detected.frames.length} ${modelLabel} candidates with ${providerSummary}.${inference.storageNote ? ` Note: ${inference.storageNote}` : ""}`);
    return detected.frames;
  }

  function applyPageState(pageNumber: number, state: PageFrameState, frameSetupComplete: boolean): void {
    setPages((current) => current.map((item) => item.number === pageNumber ? {
      ...item,
      frames: state.frames,
      revision: state.revision,
      frameSetupComplete,
      reviewStatus: state.reviewStatus ?? item.reviewStatus,
      detectionReport: state.detectionReport ?? item.detectionReport,
    } : item));
  }

  async function importFile(file: File) {
    if (uploading) return;
    setImportName(file.name);
    setUploading(true);
    setImportProgress(0);
    setImportPhase("Uploading");
    setError("");
    const data = new FormData();
    data.append("file", file);
    data.append("content_type", importContentType);
    try {
      const imported = await uploadComic(data, (percent) => {
        setImportProgress(Math.round(percent * 0.3));
      });
      setComics((current) => [imported, ...current]);
      const ready = await waitForImport(imported.id);
      setComics((current) => current.map((item) => item.id === ready.id ? ready : item));
      showToast(`“${ready.title}” is ready to read`);
      await openComic(ready);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Import failed.");
    } finally {
      setUploading(false);
      setImportProgress(0);
      setImportPhase("");
      setImportName("");
    }
  }

  function uploadComic(data: FormData, onProgress: (percent: number) => void): Promise<Comic> {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("POST", `${API}/comics`);
      request.responseType = "json";
      request.upload.addEventListener("progress", (progressEvent) => {
        if (progressEvent.lengthComputable) onProgress((progressEvent.loaded / progressEvent.total) * 100);
      });
      request.addEventListener("load", () => {
        if (request.status >= 200 && request.status < 300) {
          resolve(request.response as Comic);
          return;
        }
        const body = request.response as APIError | null;
        reject(new Error(body?.error?.message ?? "Import failed."));
      });
      request.addEventListener("error", () => reject(new Error("Could not connect to the API.")));
      request.send(data);
    });
  }

  async function waitForImport(id: string): Promise<Comic> {
    for (;;) {
      const response = await fetch(`${API}/comics/${id}`);
      if (!response.ok) throw new Error("Could not read import progress.");
      const current = await response.json() as Comic;
      const phase = current.phase === "publishing" ? "Finishing" : current.phase === "queued" ? "Preparing" : titleCase(current.phase);
      setImportPhase(phase);
      setImportProgress(Math.min(100, 30 + Math.round(current.progress * 0.7)));
      if (current.status === "ready") return current;
      if (current.status === "failed") throw new Error(current.error_message || "Import failed.");
      await new Promise((resolve) => window.setTimeout(resolve, 400));
    }
  }

  async function deleteComic() {
    if (!pendingDelete) return;
    setDeleting(true);
    setError("");
    try {
      const response = await fetch(`${API}/comics/${pendingDelete.id}`, { method: "DELETE" });
      if (!response.ok) {
        const body = await response.json() as APIError;
        throw new Error(body.error?.message ?? "Could not delete comic.");
      }
      setComics((current) => current.filter((item) => item.id !== pendingDelete.id));
      localStorage.removeItem(`panel-reader:${pendingDelete.id}`);
      showToast(`Deleted “${pendingDelete.title}”`, "trash");
      setPendingDelete(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete comic.");
    } finally {
      setDeleting(false);
    }
  }

  const toastStack = <div className="toasts" role="status" aria-live="polite">{toasts.map((toast) => <div className="toast" key={toast.id}><Icon name={toast.icon} />{toast.message}</div>)}</div>;
  const shortcutsDialog = shortcutsOpen && (
    <Dialog className="keys" labelledBy="shortcuts-title" onClose={() => setShortcutsOpen(false)}>
      <h2 id="shortcuts-title">Keyboard shortcuts</h2>
      <dl className="key-grid">{SHORTCUTS.map(([label, keys]) => <div className="key-row" key={label}><dt>{label}</dt><dd>{keys}</dd></div>)}</dl>
      <h3 className="key-sub">Frame editor</h3>
      <dl className="key-grid">{EDITOR_SHORTCUTS.map(([label, keys]) => <div className="key-row" key={label}><dt>{label}</dt><dd>{keys}</dd></div>)}</dl>
      <p className="key-note">Shortcuts are ignored while you type in a field. With right-to-left on, ← and → (and swipes and the side tap zones) are swapped.</p>
      <div className="dialog-actions"><button className="btn" data-autofocus onClick={() => setShortcutsOpen(false)}>Got it</button></div>
    </Dialog>
  );

  if (comic && pages.length > 0) {
    const page = pages[pageIndex];
    const positionLabel = readerMode === "panel"
      ? panelPositionLabel(pageIndex + 1, panelIndex, activeFrames(page).length)
      : `${pageIndex + 1} / ${pages.length}`;
    if (editingFrames) {
      const editorDetectionProvider = effectiveDetectionProvider(comic.contentType, detectionProviders[comic.contentType]);
      const editorBrowserModel = browserModelForContentType(comic.contentType);
      const editorModelState = editorBrowserModel ? browserModels[editorBrowserModel.key] : undefined;
      return <><FrameEditor key={page.number} title={comic.title} pageLabel={`Page ${pageIndex + 1} of ${pages.length}`} theme={theme} onToggleTheme={toggleTheme} image={page.image_url} initialFrames={page.frames} reviewStatus={page.reviewStatus || "unreviewed"} detectionReport={page.detectionReport || { warnings: [], panelCount: page.frames.length, coverage: 0, averageConfidence: 0 }} contentType={comic.contentType} detectionProvider={editorDetectionProvider} browserModel={editorBrowserModel} localInferenceAvailable={!!editorModelState?.manifest} localInferenceStatus={editorModelState?.status ?? "Checking same-origin model availability…"} localModelSizeBytes={editorModelState?.manifest?.source.size_bytes} onDetectionProviderChange={(provider) => setDetectionProviders((current) => ({ ...current, [comic.contentType]: provider }))} onCancel={() => setEditingFrames(false)}
        onPreviousPage={pageIndex > 0 ? () => editorPage(pageIndex - 1) : undefined}
        onNextPage={pageIndex < pages.length - 1 ? () => editorPage(pageIndex + 1) : undefined} onExport={(format) => { window.location.href = `${API}/comics/${comic.id}/training-export?format=${format}`; }} onApprove={async (approved) => {
        const response = await fetch(`${API}/comics/${comic.id}/pages/${page.number}/${approved ? "approve" : "unapprove"}`, { method: "POST" });
        if (!response.ok) {
          const body = await response.json() as APIError;
          throw new Error(body.error?.message ?? "Could not update page approval.");
        }
        const result = await response.json() as { reviewStatus: string };
        setPages((current) => current.map((item, index) => index === pageIndex ? { ...item, reviewStatus: result.reviewStatus } : item));
      }} onDetect={(reset, signal, onProgress, onCommitStart) => detectFrames(page, reset, signal, onProgress, onCommitStart)} onSave={async (frames) => {
        const comicId = comic.id;
        let saved: PageFrameState;
        try {
          saved = await saveFrames(fetch, API, comicId, page.number, page.revision, frames);
        } catch (cause) {
          if (cause instanceof FrameRevisionConflictError && cause.latest && activeComicIdRef.current === comicId) {
            applyPageState(page.number, cause.latest, cause.latest.frames.some((frame) => frame.isEnabled));
          }
          throw cause;
        }
        if (activeComicIdRef.current === comicId) applyPageState(page.number, saved, saved.frames.some((frame) => frame.isEnabled));
      }} />{toastStack}</>;
    }
    const busyNavigation = changingPage;
    const chromeClass = chromeHidden ? " chrome-hidden" : "";
    return (
      <main className={`reader-shell mode-${readerMode}${changingPage ? " loading" : ""}${chromeClass}`} aria-label="Reader">
        <header className="r-top" onFocus={wakeChrome}>
          <div className="r-left">
            <button className="icon-btn" data-tip="Back to library" aria-label="Back to library" onClick={closeReader}><Icon name="back" /></button>
            <div className="r-title"><strong>{comic.title}</strong><span>{positionLabel}</span></div>
          </div>
          <div className="modes-wrap">
            <div className="segmented glass" role="group" aria-label="Reading mode">
              {READER_MODES.map((item) => (
                <button className={readerMode === item.mode ? "active" : ""} aria-pressed={readerMode === item.mode} key={item.mode} onClick={() => selectMode(item.mode)}><Icon name={item.icon} />{item.label}</button>
              ))}
            </div>
          </div>
          <div className="r-right">
            {readerMode === "panel" && <button className={`icon-btn hide-sm${showFrameDebug ? " on" : ""}`} data-tip="Panel outlines (O)" aria-label="Show panel outlines" aria-pressed={showFrameDebug} onClick={() => setShowFrameDebug((value) => !value)}><Icon name="outline" /></button>}
            {readerMode === "panel" && <button className="icon-btn" data-tip="Edit frames (E)" aria-label="Edit frames" onClick={openEditor}><Icon name="pen" /></button>}
            <button className={`icon-btn${pagesOpen ? " on" : ""}`} data-tip="All pages (P)" aria-label="All pages" aria-expanded={pagesOpen} aria-controls="pages-drawer" onClick={() => { setSettingsOpen(false); setPagesOpen((value) => !value); }}><Icon name="grid" /></button>
            <div className="pop-wrap">
              <button className={`icon-btn${settingsOpen ? " on" : ""}`} data-tip="Reading settings" aria-label="Reading settings" aria-expanded={settingsOpen} aria-controls="reader-settings" onClick={() => { setPagesOpen(false); setSettingsOpen((value) => !value); }}><Icon name="settings" /></button>
              {settingsOpen && <ReaderSettings
                speed={speed} onSpeed={setSpeed}
                contentType={comic.contentType || "comic"} onContentType={(value) => void changeContentType(value)}
                theme={theme} onToggleTheme={toggleTheme}
                rtl={rtl} onRtl={toggleRtl}
                onClose={() => setSettingsOpen(false)}
              />}
            </div>
            <button className="icon-btn hide-sm" data-tip="Shortcuts (?)" aria-label="Keyboard shortcuts" onClick={() => setShortcutsOpen(true)}><Icon name="key" /></button>
            <button className="icon-btn hide-sm" data-tip="Fullscreen (F)" aria-label="Fullscreen" onClick={() => void document.documentElement.requestFullscreen?.()}><Icon name="max" /></button>
          </div>
        </header>
        {error && <div className="banner error floating" role="alert"><Icon name="alert" /><span>{error}</span><button className="icon-btn sm" aria-label="Dismiss message" onClick={() => setError("")}><Icon name="x" /></button></div>}
        {imageError && <div className="banner error floating reader-image-error" role="alert"><Icon name="alert" /><span>{imageError}</span><button className="btn btn-sm" onClick={() => void changePage(pageIndex, panelIndex)}>Retry</button></div>}
        {readerMode === "book" ? (
          // A touch tap (not a scroll, which cancels the pointer) toggles the chrome.
          <section className={`book-stage${comic.contentType === "webtoon" ? " webtoon" : ""}`} onPointerUp={(event) => { if (event.pointerType !== "mouse") toggleChrome(); }}>
            {pages.map((bookPage) => <img id={`book-page-${bookPage.number}`} key={bookPage.number} src={bookPage.image_url} alt={`${comic.title}, page ${bookPage.number}`} width={bookPage.width} height={bookPage.height} style={{ width: `min(100%, 760px, ${bookPage.width}px)`, aspectRatio: `${bookPage.width} / ${bookPage.height}` }} loading={bookPage.number < 3 ? "eager" : "lazy"} />)}
          </section>
        ) : readerMode === "panel" ? (
          <ReaderStage title={comic.title} page={page} mode="panel" panelIndex={panelIndex} showDebug={showFrameDebug} zoom={zoom} pan={pan} fit={fit} rtl={rtlActive} frameDuration={SPEEDS[speed].frame} pageDuration={SPEEDS[speed].page} onZoom={setZoom} onPan={setPan} onStep={stepVisual} onTap={(pointerType) => { if (pointerType !== "mouse") toggleChrome(); }} onFailure={setImageError} />
        ) : (
          <ReaderStage title={comic.title} page={page} mode="page" panelIndex={-1} showDebug={false} zoom={zoom} pan={pan} fit={fit} rtl={rtlActive} frameDuration={SPEEDS[speed].frame} pageDuration={SPEEDS[speed].page} onZoom={setZoom} onPan={setPan} onStep={stepVisual} onTap={(pointerType) => { if (pointerType !== "mouse") toggleChrome(); }} onFailure={setImageError} />
        )}
        {changingPage && <div className="loader" role="status" aria-label="Loading page" />}
        <footer className="r-bottom" aria-label="Reader navigation" onFocus={wakeChrome}>
          <ReaderControls page={pageIndex} total={pages.length} zoom={zoom} pageMode={readerMode === "page"} zoomControls={readerMode !== "book"} rtl={rtlActive} fit={fit} busy={busyNavigation} pageImage={(index) => pages[Math.max(0, Math.min(pages.length - 1, index))].image_url}
            onPage={(index) => { if (readerMode === "book") { setPageIndex(index); scrollToBookPage(index); } else void changePage(index, readerMode === "panel" ? 0 : -1); }}
            onZoom={setZoom} onFit={(value) => { setFit(value); setZoomState(1); setPan({ x: 0, y: 0 }); }} onPrevious={() => navigateReader(-1)} onNext={() => navigateReader(1)} />
          <div className="r-progress" aria-hidden="true"><i style={{ width: `${readerProgress(readerMode, pageIndex, panelIndex, pages) * 100}%` }} /></div>
        </footer>
        {pagesOpen && <PagesDrawer pages={pages} current={pageIndex} onClose={() => setPagesOpen(false)} onSelect={(index) => {
          setPagesOpen(false);
          if (readerMode === "book") { setPageIndex(index); scrollToBookPage(index); }
          else void changePage(index, readerMode === "panel" ? 0 : -1);
        }} />}
        {shortcutsDialog}
        {toastStack}
      </main>
    );
  }

  return (
    <>
      <Library
        comics={comics}
        progress={shelfProgress}
        error={error}
        onDismissError={() => setError("")}
        uploading={uploading}
        importProgress={importProgress}
        importPhase={importPhase}
        importName={importName}
        importContentType={importContentType}
        onImportContentType={setImportContentType}
        onImport={(file) => void importFile(file)}
        onOpen={(item, fromStart) => void openComic(comics.find((candidate) => candidate.id === item.id) ?? (item as Comic), fromStart)}
        onDelete={(item) => setPendingDelete(comics.find((candidate) => candidate.id === item.id) ?? null)}
        theme={theme}
        onToggleTheme={toggleTheme}
        dialogOpen={!!pendingDelete || shortcutsOpen}
      />
      {pendingDelete && (
        <Dialog className="delete-dialog" role="alertdialog" labelledBy="delete-title" describedBy="delete-description" onClose={() => { if (!deleting) setPendingDelete(null); }}>
          <button className="icon-btn sm dialog-close" aria-label="Close delete warning" disabled={deleting} onClick={() => setPendingDelete(null)}><Icon name="x" /></button>
          <div className="d-icon" aria-hidden="true"><Icon name="trash" /></div>
          <p className="tool-kicker">Delete comic</p>
          <h2 id="delete-title">Remove this comic?</h2>
          <p id="delete-description"><strong>{pendingDelete.title}</strong> and its imported pages, frames, and reading progress will be permanently deleted.</p>
          <div className="dialog-actions">
            <button className="btn" data-autofocus disabled={deleting} onClick={() => setPendingDelete(null)}>Close</button>
            <button className="btn btn-danger" disabled={deleting} onClick={() => void deleteComic()}>{deleting ? "Deleting..." : "Delete"}</button>
          </div>
        </Dialog>
      )}
      {shortcutsDialog}
      {toastStack}
    </>
  );
}

const SHORTCUTS: Array<[string, ReactNode]> = [
  ["Next frame / page", <><kbd>→</kbd><kbd>Space</kbd></>],
  ["Previous frame / page", <><kbd>←</kbd><kbd>⇧ Space</kbd></>],
  ["First / last page", <><kbd>Home</kbd><kbd>End</kbd></>],
  ["Cycle reading mode", <kbd>M</kbd>],
  ["Zoom in / out / reset", <><kbd>+</kbd><kbd>−</kbd><kbd>0</kbd></>],
  ["Zoom", <><kbd>Wheel</kbd><kbd>Ctrl Wheel</kbd></>],
  ["Pan / turn page", <><kbd>Drag</kbd><kbd>Swipe</kbd></>],
  ["Panel outlines (panel mode)", <kbd>O</kbd>],
  ["All pages", <kbd>P</kbd>],
  ["Edit frames (panel mode)", <kbd>E</kbd>],
  ["Hide / show controls", <kbd>H</kbd>],
  ["Fullscreen / exit", <><kbd>F</kbd><kbd>Esc</kbd></>],
  ["Go to typed page / cancel", <><kbd>Enter</kbd><kbd>Esc</kbd></>],
  ["Search the library", <kbd>/</kbd>],
  ["Show this list", <kbd>?</kbd>],
];

const EDITOR_SHORTCUTS: Array<[string, ReactNode]> = [
  ["Undo / redo", <><kbd>Ctrl Z</kbd><kbd>Ctrl ⇧ Z</kbd></>],
  ["Delete selected frames", <kbd>Del</kbd>],
  ["New / duplicate frame", <><kbd>N</kbd><kbd>D</kbd></>],
  ["Next / previous frame (on the canvas)", <><kbd>Tab</kbd><kbd>⇧ Tab</kbd></>],
  ["Nudge frame (larger step)", <><kbd>←↑→↓</kbd><kbd>⇧</kbd></>],
];

function titleCase(value: string): string {
  return value ? value[0].toUpperCase() + value.slice(1) : "Processing";
}

function readerProgress(mode: ReaderMode, pageIndex: number, panelIndex: number, pages: Page[]): number {
  if (mode !== "panel") return (pageIndex + 1) / pages.length;
  const completedBefore = pages.slice(0, pageIndex).reduce((sum, page) => sum + Math.max(1, activeFrames(page).length), 0);
  const total = pages.reduce((sum, page) => sum + Math.max(1, activeFrames(page).length), 0);
  return (completedBefore + panelIndex + 1) / total;
}

function activeFrames(page: Page): FocusFrame[] {
  return page.frames.filter((frame) => frame.isEnabled).sort((a, b) => a.order - b.order);
}

function safeLocalStorage(): Storage | undefined {
  try {
    return window.localStorage;
  } catch {
    return undefined;
  }
}

function inferencePhase(phase: string, label: string): string {
  const labels: Record<string, string> = {
    loading: `Loading and verifying ${label} model…`,
    downloading: `Downloading ${label} model…`,
    "verified-cache": `Verifying cached ${label} model…`,
    verified: "Model SHA-256 verified; preparing session…",
    ready: `${label} inference session ready…`,
    preprocessing: `Preparing ${label} page tensor…`,
    inference: `Running ${label} model locally…`,
    complete: `${label} model inference complete…`,
  };
  return labels[phase] ?? `Running local ${label} inference…`;
}

function abortError(): Error {
  return new DOMException("Browser detection was cancelled.", "AbortError");
}
