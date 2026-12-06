import { CSSProperties, PointerEvent, useEffect, useRef, useState } from "react";
import { ThemeButton } from "../../library/Library";
import type { Theme } from "../../theme";
import { Icon } from "../../ui/Icon";
import { FocusFrame, defaultFrame, frameBounds } from "../engine/camera";
import { FrameOverlay } from "../debug/FrameOverlay";
import { FrameRevisionConflictError } from "../frames-api";
import { approximateDownloadSize } from "../inference/model-store";
import { browserModelLabel, type PinnedBrowserModelEntry } from "../inference/manifest";
import { newRectanglePlacement } from "./frame-placement";
import { saveThenNavigate } from "./editor-navigation";
import { editorKeyAction, isTypingTarget } from "../reader-input";

interface DragState {
  index: number;
  mode: "move" | "polygon-move" | "vertex" | "n" | "ne" | "e" | "se" | "s" | "sw" | "w" | "nw";
  pointIndex?: number;
  startX: number;
  startY: number;
  frame: FocusFrame;
}

interface DetectionReport {
  warnings: string[];
  panelCount: number;
  coverage: number;
  averageConfidence: number;
  aiCandidateCount?: number;
  structuralCandidateCount?: number;
  recoveredPanelCount?: number;
}

export function FrameEditor({ title, pageLabel, theme, onToggleTheme, image, initialFrames, reviewStatus, detectionReport, contentType, browserModel, detectionProvider, localInferenceAvailable, localInferenceStatus, localModelSizeBytes, onDetectionProviderChange, onSave, onDetect, onApprove, onExport, onCancel, onPreviousPage, onNextPage }: {
  title: string;
  pageLabel: string;
  theme: Theme;
  onToggleTheme: () => void;
  image: string;
  initialFrames: FocusFrame[];
  reviewStatus: string;
  detectionReport: DetectionReport;
  contentType: "comic" | "manga" | "webtoon";
  /** Pinned browser model offered for this content type; null means server detection only. */
  browserModel: PinnedBrowserModelEntry | null;
  detectionProvider: "server" | "browser";
  localInferenceAvailable: boolean;
  localInferenceStatus: string;
  localModelSizeBytes?: number;
  onDetectionProviderChange: (provider: "server" | "browser") => void;
  onSave: (frames: FocusFrame[]) => Promise<void>;
  onDetect: (reset: boolean, signal: AbortSignal, onProgress: (message: string) => void, onCommitStart: () => void) => Promise<FocusFrame[]>;
  onApprove: (approved: boolean) => Promise<void>;
  onExport: (format: "yolo" | "coco") => void;
  onCancel: () => void;
  /** Open the neighbouring page in the editor; called only after this page saved. Undefined at the ends. */
  onPreviousPage?: () => Promise<void>;
  onNextPage?: () => Promise<void>;
}) {
  const [frames, setFrames] = useState(() => initialFrames.map((frame) => ({ ...frame })));
  const [selected, setSelected] = useState(0);
  const [selectedFrames, setSelectedFrames] = useState<Set<number>>(() => new Set([0]));
  const [drag, setDrag] = useState<DragState | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [detecting, setDetecting] = useState(false);
  const [committingDetection, setCommittingDetection] = useState(false);
  const [detectionProgress, setDetectionProgress] = useState("");
  const [detectionSummary, setDetectionSummary] = useState("");
  const [approving, setApproving] = useState(false);
  const [draggedOrder, setDraggedOrder] = useState<number | null>(null);
  const [dirty, setDirty] = useState(false);
  const [undo, setUndo] = useState<FocusFrame[][]>([]);
  const [redo, setRedo] = useState<FocusFrame[][]>([]);
  const framesRef = useRef(frames);
  const detectingRef = useRef(false);
  const savingRef = useRef(false);
  const detectionAbortRef = useRef<AbortController | null>(null);
  const committingDetectionRef = useRef(false);
  const mountedRef = useRef(true);
  const dirtyRef = useRef(false);
  const saveInFlightRef = useRef<Promise<boolean> | null>(null);
  const [navigating, setNavigating] = useState(false);
  const navigatingRef = useRef(false);
  const keyHandlerRef = useRef<(event: KeyboardEvent) => void>(() => undefined);
  framesRef.current = frames;
  dirtyRef.current = dirty;

  useEffect(() => {
    if (!dirty || drag || detecting) return;
    const timer = window.setTimeout(() => void save(), 900);
    return () => window.clearTimeout(timer);
  }, [dirty, drag, frames, detecting]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (!committingDetectionRef.current) detectionAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    const listener = (event: KeyboardEvent) => keyHandlerRef.current(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  useEffect(() => {
    function warn(event: BeforeUnloadEvent) {
      if (!dirty) return;
      event.preventDefault();
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function commit(update: (current: FocusFrame[]) => FocusFrame[]) {
    setFrames((current) => {
      setUndo((history) => [...history.slice(-29), current.map((frame) => ({ ...frame, polygon: [...frame.polygon] }))]);
      setRedo([]);
      return update(current);
    });
    setDirty(true);
  }

  /** Replaces stale local frames with the server's latest revision after a conflict; Undo restores the previous frames. */
  function reloadAfterConflict(cause: unknown): boolean {
    if (!(cause instanceof FrameRevisionConflictError) || !cause.latest) return false;
    const latest = cause.latest.frames.map((frame) => ({ ...frame, polygon: frame.polygon.map((point) => ({ ...point })) }));
    setUndo((history) => [...history.slice(-29), framesRef.current.map((frame) => ({ ...frame, polygon: frame.polygon.map((point) => ({ ...point })) }))]);
    setRedo([]);
    setFrames(latest);
    framesRef.current = latest;
    setSelected(0);
    setSelectedFrames(new Set([0]));
    setDirty(false);
    setError(`${cause.message} Use Undo to restore the frames you had before reloading.`);
    return true;
  }

  function startDrag(event: PointerEvent, mode: DragState["mode"], pointIndex?: number) {
    if (detectingRef.current || !frames[selected]) return;
    const bounds = event.currentTarget.closest(".editor-canvas")!.getBoundingClientRect();
    setUndo((history) => [...history.slice(-29), frames.map((frame) => ({ ...frame, polygon: frame.polygon.map((point) => ({ ...point })) }))]);
    setRedo([]);
    setDrag({ index: selected, mode, pointIndex, startX: (event.clientX - bounds.left) / bounds.width, startY: (event.clientY - bounds.top) / bounds.height, frame: { ...frames[selected], polygon: frames[selected].polygon.map((point) => ({ ...point })) } });
    event.currentTarget.setPointerCapture(event.pointerId);
    event.stopPropagation();
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    if (detectingRef.current || !drag) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width;
    const y = (event.clientY - bounds.top) / bounds.height;
    const dx = x - drag.startX;
    const dy = y - drag.startY;
    setFrames((current) => current.map((frame, index) => {
      if (index !== drag.index) return frame;
      if (drag.mode === "vertex" && drag.pointIndex !== undefined) {
        return {
          ...frame,
          polygon: drag.frame.polygon.map((point, pointIndex) => pointIndex === drag.pointIndex ? { x: clamp(x, 0, 1), y: clamp(y, 0, 1) } : point),
          source: frame.source === "detected" ? "manual_edited" : "manual",
        };
      }
      if (drag.mode === "polygon-move") {
        const bounds = frameBounds(drag.frame);
        const adjustedX = clamp(dx, -bounds.x, 1 - bounds.x - bounds.width);
        const adjustedY = clamp(dy, -bounds.y, 1 - bounds.y - bounds.height);
        return {
          ...frame,
          polygon: drag.frame.polygon.map((point) => ({ x: point.x + adjustedX, y: point.y + adjustedY })),
          source: frame.source === "detected" ? "manual_edited" : "manual",
        };
      }
      if (drag.mode === "move") {
        return { ...frame, x: clamp(drag.frame.x + dx, 0, 1 - frame.width), y: clamp(drag.frame.y + dy, 0, 1 - frame.height), source: frame.source === "detected" ? "manual_edited" : "manual" };
      }
      let left = drag.frame.x;
      let right = drag.frame.x + drag.frame.width;
      let top = drag.frame.y;
      let bottom = drag.frame.y + drag.frame.height;
      if (drag.mode.includes("w")) left = clamp(left + dx, 0, right - 0.03);
      if (drag.mode.includes("e")) right = clamp(right + dx, left + 0.03, 1);
      if (drag.mode.includes("n")) top = clamp(top + dy, 0, bottom - 0.03);
      if (drag.mode.includes("s")) bottom = clamp(bottom + dy, top + 0.03, 1);
      return { ...frame, x: left, y: top, width: right - left, height: bottom - top, source: frame.source === "detected" ? "manual_edited" : "manual" };
    }));
    setDirty(true);
  }

  function addFrame() {
    commit((current) => [...current, defaultFrame(current.length + 1, newRectanglePlacement(current.length))]);
    setSelected(frames.length);
    setSelectedFrames(new Set([frames.length]));
  }

  function addPolygon() {
    commit((current) => [...current, defaultFrame(current.length + 1, {
      name: `Polygon ${current.length + 1}`,
      shapeType: "polygon",
      frameType: "focus",
      x: 0,
      y: 0,
      width: 0,
      height: 0,
      polygon: [{ x: 0.15, y: 0.15 }, { x: 0.85, y: 0.15 }, { x: 0.75, y: 0.45 }, { x: 0.2, y: 0.45 }],
    })]);
    setSelected(frames.length);
    setSelectedFrames(new Set([frames.length]));
  }

  function addFullPage() {
    commit((current) => [...current, defaultFrame(current.length + 1, { name: "Full page", frameType: "full_page", x: 0, y: 0, width: 1, height: 1, paddingPercent: 2, maskOpacity: 0 })]);
    setSelected(frames.length);
    setSelectedFrames(new Set([frames.length]));
  }

  function duplicateFrame() {
    if (!frames[selected]) return;
    commit((current) => [...current, { ...current[selected], id: undefined, name: `${current[selected].name} copy`, order: current.length + 1, source: "manual", polygon: current[selected].polygon.map((point) => ({ ...point })) }]);
    setSelected(frames.length);
    setSelectedFrames(new Set([frames.length]));
  }

  function removeFrame() {
    if (frames.length <= 1) return;
    const removing = selectedFrames.size ? selectedFrames : new Set([selected]);
    if (frames.length - removing.size < 1) return;
    commit((current) => current.filter((_, index) => !removing.has(index)).map((frame, index) => ({ ...frame, order: index + 1 })));
    const next = Math.max(0, Math.min(selected, frames.length - removing.size - 1));
    setSelected(next);
    setSelectedFrames(new Set([next]));
  }

  function splitFrame(axis: "horizontal" | "vertical") {
    const frame = frames[selected];
    if (!frame || frame.shapeType !== "rectangle") return;
    const first = { ...frame, id: undefined, name: `${frame.name} A`, source: "manual" as const, confidence: undefined, modelVersion: undefined };
    const second = { ...frame, id: undefined, name: `${frame.name} B`, source: "manual" as const, confidence: undefined, modelVersion: undefined };
    if (axis === "horizontal") {
      first.height = frame.height / 2;
      second.y = frame.y + frame.height / 2;
      second.height = frame.height / 2;
    } else {
      first.width = frame.width / 2;
      second.x = frame.x + frame.width / 2;
      second.width = frame.width / 2;
    }
    commit((current) => [...current.slice(0, selected), first, second, ...current.slice(selected + 1)].map((item, index) => ({ ...item, order: index + 1 })));
    setSelectedFrames(new Set([selected, selected + 1]));
  }

  function mergeFrames() {
    const indices = [...selectedFrames].sort((a, b) => a - b);
    if (indices.length < 2) return;
    const selectedItems = indices.map((index) => frames[index]);
    const bounds = selectedItems.map(frameBounds);
    const left = Math.min(...bounds.map((item) => item.x));
    const top = Math.min(...bounds.map((item) => item.y));
    const right = Math.max(...bounds.map((item) => item.x + item.width));
    const bottom = Math.max(...bounds.map((item) => item.y + item.height));
    const insertAt = indices[0];
    const merged = defaultFrame(insertAt + 1, { name: "Merged panel", x: left, y: top, width: right - left, height: bottom - top, source: "manual" });
    commit((current) => {
      const remaining = current.filter((_, index) => !selectedFrames.has(index));
      remaining.splice(insertAt, 0, merged);
      return remaining.map((frame, index) => ({ ...frame, order: index + 1 }));
    });
    setSelected(insertAt);
    setSelectedFrames(new Set([insertAt]));
  }

  function toggleSelected(index: number) {
    setSelected(index);
    setSelectedFrames((current) => {
      const next = new Set(current);
      if (next.has(index) && next.size > 1) next.delete(index); else next.add(index);
      return next;
    });
  }

  function dropOrder(target: number) {
    if (draggedOrder === null || draggedOrder === target) return;
    commit((current) => {
      const next = [...current];
      const [moved] = next.splice(draggedOrder, 1);
      next.splice(target, 0, moved);
      return next.map((frame, index) => ({ ...frame, order: index + 1, source: frame.source === "detected" ? "manual_edited" : frame.source }));
    });
    setSelected(target);
    setSelectedFrames(new Set([target]));
    setDraggedOrder(null);
  }

  function reorder(direction: -1 | 1) {
    const target = selected + direction;
    if (target < 0 || target >= frames.length) return;
    commit((current) => {
      const next = [...current];
      [next[selected], next[target]] = [next[target], next[selected]];
      return next.map((frame, index) => ({ ...frame, order: index + 1, source: frame.source === "detected" ? "manual_edited" : "manual" }));
    });
    setSelected(target);
  }

  function save(): Promise<boolean> {
    if (detectingRef.current) return Promise.resolve(false);
    // An autosave already running covers the latest frames it captured; callers wait for its result.
    if (savingRef.current) return saveInFlightRef.current ?? Promise.resolve(false);
    savingRef.current = true;
    setSaving(true);
    setError("");
    const run = (async () => {
      try {
        await onSave(framesRef.current.map((frame, index) => ({ ...frame, order: index + 1, source: frame.source === "detected" ? "manual_edited" : frame.source })));
        setDirty(false);
        dirtyRef.current = false;
        return true;
      } catch (cause) {
        if (!reloadAfterConflict(cause)) setError(cause instanceof Error ? cause.message : "Could not save frames.");
        return false;
      } finally {
        savingRef.current = false;
        saveInFlightRef.current = null;
        setSaving(false);
      }
    })();
    // Page navigation waits on an autosave that is already running instead of racing it.
    saveInFlightRef.current = run;
    return run;
  }

  /** Previous/next page: flush pending edits first and stay on this page if saving fails or conflicts. */
  async function goToPage(navigate: (() => Promise<void>) | undefined) {
    if (!navigate || navigatingRef.current || detectingRef.current) return;
    navigatingRef.current = true;
    setNavigating(true);
    try {
      await saveThenNavigate({ inFlight: () => saveInFlightRef.current, isDirty: () => dirtyRef.current, save, navigate });
    } catch (cause) {
      if (mountedRef.current) setError(cause instanceof Error ? cause.message : "Could not open that page.");
    } finally {
      navigatingRef.current = false;
      if (mountedRef.current) setNavigating(false);
    }
  }

  function nudge(dx: number, dy: number, repeat: boolean) {
    if (!frames[selected]) return;
    const apply = (current: FocusFrame[]) => current.map((frame, index) => {
      if (index !== selected) return frame;
      const source = frame.source === "detected" ? "manual_edited" as const : frame.source === "manual_edited" ? frame.source : "manual" as const;
      if (frame.shapeType === "polygon" && frame.polygon.length >= 3) {
        const bounds = frameBounds(frame);
        const ax = clamp(dx, -bounds.x, 1 - bounds.x - bounds.width);
        const ay = clamp(dy, -bounds.y, 1 - bounds.y - bounds.height);
        return { ...frame, polygon: frame.polygon.map((point) => ({ x: point.x + ax, y: point.y + ay })), source };
      }
      return { ...frame, x: clamp(frame.x + dx, 0, 1 - frame.width), y: clamp(frame.y + dy, 0, 1 - frame.height), source };
    });
    // Holding an arrow key repeats; only the first press records an undo step.
    if (repeat) { setFrames(apply); setDirty(true); } else commit(apply);
  }

  keyHandlerRef.current = (event: KeyboardEvent) => {
    if (detectingRef.current || navigatingRef.current || event.defaultPrevented) return;
    // Dialogs (confirm prompts are native) and the shortcuts list own their keys.
    if ((event.target as Element | null)?.closest?.("[role='dialog'], [role='alertdialog']")) return;
    const active = document.activeElement;
    const canvasFocus = !active || active === document.body || !!active.closest(".editor-canvas-wrap");
    const action = editorKeyAction({ key: event.key, shiftKey: event.shiftKey, ctrlKey: event.ctrlKey, metaKey: event.metaKey, altKey: event.altKey, repeat: event.repeat, typing: isTypingTarget(event.target) }, { frameCount: frames.length, selected, canvasFocus });
    if (!action) return;
    event.preventDefault();
    switch (action.type) {
      case "undo": undoChange(); break;
      case "redo": redoChange(); break;
      case "delete": removeFrame(); break;
      case "add": addFrame(); break;
      case "duplicate": duplicateFrame(); break;
      case "select": setSelected(action.index); setSelectedFrames(new Set([action.index])); break;
      case "nudge": nudge(action.dx, action.dy, action.repeat); break;
    }
  };

  function updateActive(patch: Partial<FocusFrame>) {
    commit((current) => current.map((frame, index) => index === selected ? { ...frame, ...patch, source: frame.source === "detected" ? "manual_edited" : "manual" } : frame));
  }

  function updatePoint(pointIndex: number, axis: "x" | "y", value: number) {
    if (!active) return;
    const polygon = active.polygon.map((point, index) => index === pointIndex ? { ...point, [axis]: clamp(value, 0, 1) } : point);
    updateActive({ polygon });
  }

  function addPoint() {
    if (!active || active.polygon.length >= 100) return;
    const last = active.polygon.at(-1) ?? { x: 0.5, y: 0.5 };
    updateActive({ polygon: [...active.polygon, { x: clamp(last.x + 0.03, 0, 1), y: clamp(last.y + 0.03, 0, 1) }] });
  }

  function removePoint(index: number) {
    if (!active || active.polygon.length <= 3) return;
    updateActive({ polygon: active.polygon.filter((_, pointIndex) => pointIndex !== index) });
  }

  function undoChange() {
    const previous = undo.at(-1);
    if (!previous) return;
    setRedo((history) => [...history, frames]);
    setUndo((history) => history.slice(0, -1));
    setFrames(previous);
    setDirty(true);
  }

  function redoChange() {
    const next = redo.at(-1);
    if (!next) return;
    setUndo((history) => [...history, frames]);
    setRedo((history) => history.slice(0, -1));
    setFrames(next);
    setDirty(true);
  }

  function done() {
    if (!committingDetectionRef.current) detectionAbortRef.current?.abort();
    if (dirty && !window.confirm("Discard unsaved frame changes?")) return;
    onCancel();
  }

  async function detect() {
    if (detectingRef.current || savingRef.current) return;
    const hasManual = frames.some((frame) => frame.source === "manual" || frame.source === "manual_edited");
    if (hasManual && !window.confirm("Automatic detection will replace your manual frames on this page. Continue?")) return;
    const controller = new AbortController();
    let lastProgress = "";
    detectionAbortRef.current = controller;
    committingDetectionRef.current = false;
    detectingRef.current = true;
    setDetecting(true);
    setCommittingDetection(false);
    setDetectionProgress(detectionProvider === "browser" ? "Preparing on-device inference…" : "Contacting server detector…");
    setError("");
    try {
      const detected = await onDetect(hasManual, controller.signal, (progress) => {
        lastProgress = progress;
        if (mountedRef.current && !controller.signal.aborted) setDetectionProgress(progress);
      }, () => {
        committingDetectionRef.current = true;
        if (mountedRef.current) setCommittingDetection(true);
      });
      if (controller.signal.aborted || !mountedRef.current) return;
      setFrames(detected);
      setSelected(0);
      setSelectedFrames(new Set([0]));
      setDirty(false);
      setDetectionSummary(lastProgress || "Detection complete.");
    } catch (cause) {
      if (cause instanceof Error && cause.name === "AbortError") return;
      if (mountedRef.current && reloadAfterConflict(cause)) return;
      setError(cause instanceof Error ? cause.message : "Could not detect panels.");
    } finally {
      if (detectionAbortRef.current === controller) detectionAbortRef.current = null;
      detectingRef.current = false;
      if (mountedRef.current) {
        setDetecting(false);
        setCommittingDetection(false);
        setDetectionProgress("");
      }
    }
  }

  function cancelDetection() {
    if (committingDetectionRef.current) return;
    detectionAbortRef.current?.abort();
    setDetectionProgress("Cancelling inference…");
  }

  async function approve() {
    setApproving(true);
    setError("");
    try {
      if (dirty) await save();
      await onApprove(reviewStatus !== "approved");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update review status.");
    } finally {
      setApproving(false);
    }
  }

  const active = frames[selected];
  const blocked = detecting ? { pointerEvents: "none" as const } : undefined;
  const saveState = saving ? "saving" : dirty ? "dirty" : "saved";
  return (
    <section className="frame-editor-shell" aria-label="Frame editor">
      <header className="e-top">
        <button className="icon-btn" data-tip="Back to reader" aria-label="Done" onClick={done}><Icon name="back" /></button>
        <div className="title"><strong>Frame editor</strong><span>{title} · {pageLabel}</span></div>
        <span className={`save-pill save-status ${saveState}`}><i aria-hidden="true" />{saving ? "Saving..." : dirty ? "Unsaved changes" : "Saved"}</span>
        <div className="spacer" />
        <button className="btn hide-sm" aria-label="Previous page (saves first)" disabled={!onPreviousPage || detecting || navigating} onClick={() => void goToPage(onPreviousPage)}><Icon name="back" />Page</button>
        <button className="btn hide-sm" aria-label="Next page (saves first)" disabled={!onNextPage || detecting || navigating} onClick={() => void goToPage(onNextPage)}>Page<Icon name="next" /></button>
        <button className="icon-btn" data-tip="Undo (Ctrl+Z)" aria-label="Undo" disabled={!undo.length || detecting} onClick={undoChange}><Icon name="undo" /></button>
        <button className="icon-btn" data-tip="Redo (Ctrl+Shift+Z)" aria-label="Redo" disabled={!redo.length || detecting} onClick={redoChange}><Icon name="redo" /></button>
        <ThemeButton theme={theme} onToggle={onToggleTheme} className="icon-btn hide-sm" />
        <button className="btn hide-sm" disabled={saving || !dirty} onClick={() => void save()}>{saving ? "Saving..." : "Save now"}</button>
        {detecting && !committingDetection && <button className="btn" onClick={cancelDetection}>Cancel detection</button>}
        <button className="btn btn-primary detect-action" disabled={detecting || saving} onClick={() => void detect()}><Icon name="wand" />{detecting ? committingDetection ? "Submitting candidates…" : "Detecting..." : "Auto detect"}</button>
      </header>
      <div className="e-body">
        <nav className="e-tools" aria-label="Frame tools" style={blocked}>
          <button className="icon-btn" data-tip="Add rectangle (N)" data-tip-side="right" aria-label="Add rectangle frame" onClick={addFrame}><Icon name="rect" /></button>
          <button className="icon-btn" data-tip="Add polygon" data-tip-side="right" aria-label="Add polygon frame" onClick={addPolygon}><Icon name="polygon" /></button>
          <button className="icon-btn" data-tip="Full-page frame" data-tip-side="right" aria-label="Add full page frame" onClick={addFullPage}><Icon name="full" /></button>
          <button className="icon-btn" data-tip="Duplicate (D)" data-tip-side="right" aria-label="Duplicate frame" onClick={duplicateFrame}><Icon name="copy" /></button>
          <hr />
          <button className="icon-btn" data-tip="Split horizontally" data-tip-side="right" aria-label="Split horizontally" disabled={active?.shapeType !== "rectangle"} onClick={() => splitFrame("horizontal")}><Icon name="split-h" /></button>
          <button className="icon-btn" data-tip="Split vertically" data-tip-side="right" aria-label="Split vertically" disabled={active?.shapeType !== "rectangle"} onClick={() => splitFrame("vertical")}><Icon name="split-v" /></button>
          <button className="icon-btn" data-tip="Merge selected" data-tip-side="right" aria-label="Merge selected frames" disabled={selectedFrames.size < 2} onClick={mergeFrames}><Icon name="merge" /></button>
          <hr />
          <button className="icon-btn" data-tip="Read earlier" data-tip-side="right" aria-label="Read earlier" disabled={selected === 0} onClick={() => reorder(-1)}><Icon name="up" /></button>
          <button className="icon-btn" data-tip="Read later" data-tip-side="right" aria-label="Read later" disabled={selected === frames.length - 1} onClick={() => reorder(1)}><Icon name="down" /></button>
          <hr />
          <button className="icon-btn danger" data-tip="Delete (Del)" data-tip-side="right" aria-label="Delete selected frames" disabled={frames.length <= 1} onClick={removeFrame}><Icon name="trash" /></button>
        </nav>
        <div className="editor-canvas-wrap" style={blocked} tabIndex={0} role="group" aria-label="Frame canvas" aria-describedby="canvas-keys">
          <div className={`editor-canvas${detecting ? " scanning" : ""}`} onPointerMove={moveDrag} onPointerUp={() => { if (!detectingRef.current) setDrag(null); }} onPointerCancel={() => { if (!detectingRef.current) setDrag(null); }}>
            <img src={image} alt="Page being framed" draggable={false} />
            <FrameOverlay frames={frames} selected={selected} onSelect={setSelected} />
            {active && active.shapeType === "rectangle" && (
              <div className="editable-frame" style={{ left: `${frameBounds(active).x * 100}%`, top: `${frameBounds(active).y * 100}%`, width: `${frameBounds(active).width * 100}%`, height: `${frameBounds(active).height * 100}%` }}>
                <button className="move-handle" aria-label="Move selected frame" onPointerDown={(event) => startDrag(event, "move")} />
                {(["nw", "n", "ne", "e", "se", "s", "sw", "w"] as const).map((side) => <button className={`resize-handle handle-${side}`} aria-label={`Resize frame from ${side}`} key={side} onPointerDown={(event) => startDrag(event, side)} />)}
              </div>
            )}
            {active && active.shapeType === "polygon" && (
              <div className="editable-polygon">
                <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                  <polygon points={active.polygon.map((point) => `${point.x * 100},${point.y * 100}`).join(" ")} />
                </svg>
                <button
                  className="polygon-move-handle"
                  aria-label="Move complete polygon frame"
                  style={{ left: `${(frameBounds(active).x + frameBounds(active).width / 2) * 100}%`, top: `${(frameBounds(active).y + frameBounds(active).height / 2) * 100}%` }}
                  onPointerDown={(event) => startDrag(event, "polygon-move")}
                />
                {active.polygon.map((point, index) => (
                  <button
                    className="polygon-vertex-handle"
                    aria-label={`Move polygon point ${index + 1}`}
                    key={index}
                    style={{ left: `${point.x * 100}%`, top: `${point.y * 100}%` }}
                    onPointerDown={(event) => startDrag(event, "vertex", index)}
                  >{index + 1}</button>
                ))}
              </div>
            )}
          </div>
          <p className="canvas-hint glass">Choose a frame, then drag its center to move it or its corner to resize it. Changes auto-save after you finish editing.</p>
          <p className="sr-only" id="canvas-keys">Tab and Shift+Tab select the next or previous frame. Arrow keys nudge the selected frame; hold Shift for a larger step. N adds a frame, D duplicates, Delete removes, Ctrl+Z undoes.</p>
        </div>
        <aside className="e-side">
          {(detecting && detectionProgress || (!detecting && detectionSummary) || error) && <section className="panel-sec status-sec">
            {detecting && detectionProgress && <p className="status-line" role="status" aria-live="polite">{detectionProgress}</p>}
            {!detecting && detectionSummary && <p className="muted" role="status">{detectionSummary}</p>}
            {error && <p className="error" role="alert">{error}</p>}
          </section>}
          {browserModel && browserModel.contentTypes.includes(contentType) && <section className="panel-sec provider-settings">
            <div className="sec-head"><h3>Detection</h3></div>
            <label className="field"><span>Auto detect provider</span>
              <select className="select" aria-label="Auto detect provider" aria-describedby="provider-help provider-credit" value={detectionProvider} disabled={detecting || saving} onChange={(event) => onDetectionProviderChange(event.target.value as "server" | "browser")}>
                <option value="server">Server detection (default)</option>
                <option value="browser" disabled={!localInferenceAvailable}>On-device {browserModelLabel(browserModel)} model</option>
              </select>
            </label>
            <small id="provider-help">
              {localInferenceAvailable
                ? `On-device detection downloads the model once (${approximateDownloadSize(localModelSizeBytes ?? browserModel.sizeBytes)}) and keeps it in this browser's storage. It runs locally; there is no server/cloud fallback on error.`
                : localInferenceStatus}
            </small>
            <ModelCredit model={browserModel} />
          </section>}
          <section className="panel-sec" style={blocked}>
            <div className="sec-head"><h3>Reading order</h3><span className="sec-count">{frames.length} frame{frames.length === 1 ? "" : "s"}</span></div>
            <ol className="frame-list">
              {frames.map((frame, index) => {
                const confidence = frame.confidence === undefined ? null : frame.confidence < .5 ? "low" : frame.confidence < .85 ? "review" : "likely";
                return <li draggable key={index} className={draggedOrder !== null && draggedOrder !== index ? "drop-ok" : undefined} onDragStart={() => setDraggedOrder(index)} onDragOver={(event) => event.preventDefault()} onDrop={() => dropOrder(index)} onDragEnd={() => setDraggedOrder(null)}>
                  <button className={`frame-item${selected === index ? " sel" : selectedFrames.has(index) ? " multi" : ""}${frame.isEnabled ? "" : " off"}`} aria-pressed={selectedFrames.has(index)} onClick={() => toggleSelected(index)}>
                    <span className="grip" aria-hidden="true"><Icon name="grip" /></span>
                    <span className="num" aria-hidden="true">{index + 1}</span>
                    <span className="nm">Frame {index + 1}<small>{frame.name} · {frame.frameType.replaceAll("_", " ")}</small></span>
                    {frame.confidence !== undefined && <small className={`conf ${confidence}`}>{Math.round(frame.confidence * 100)}%</small>}
                  </button>
                </li>;
              })}
            </ol>
          </section>
          {active && <section className="panel-sec frame-properties" style={blocked}>
            <div className="sec-head"><h3>Frame {selected + 1}</h3>
              <label className="switch-label">Enabled<span className="switch"><input type="checkbox" checked={active.isEnabled} onChange={(event) => updateActive({ isEnabled: event.target.checked })} /><span aria-hidden="true" /></span></label>
            </div>
            <label className="field"><span>Name</span><input className="input" value={active.name} onChange={(event) => updateActive({ name: event.target.value })} /></label>
            <div className="two">
              <label className="field"><span>Type</span><select className="select" value={active.frameType} onChange={(event) => updateActive({ frameType: event.target.value as FocusFrame["frameType"] })}><option value="panel">Panel</option><option value="full_page">Full page</option><option value="focus">Focus</option><option value="speech">Speech</option><option value="object">Object</option></select></label>
              <label className="field"><span>Fit</span><select className="select" value={active.fitMode} onChange={(event) => updateActive({ fitMode: event.target.value as FocusFrame["fitMode"] })}><option value="contain">Contain</option><option value="cover">Cover</option></select></label>
            </div>
            <Slider label="Padding" value={active.paddingPercent} display={`${active.paddingPercent}%`} min={0} max={50} step={1} onChange={(value) => updateActive({ paddingPercent: value })} />
            <Slider label="Mask" value={active.maskOpacity} display={`${Math.round(active.maskOpacity * 100)}%`} min={0} max={1} step={0.05} onChange={(value) => updateActive({ maskOpacity: value })} />
            <Slider label="Transition" value={active.transitionDurationMs} display={`${active.transitionDurationMs} ms`} min={0} max={1200} step={25} onChange={(value) => updateActive({ transitionDurationMs: value })} />
            {(active.confidence !== undefined || active.modelVersion) && <div className="detect-src">
              <div className="meter" style={{ "--v": active.confidence !== undefined ? Math.round(active.confidence * 100) : 100, "--c": active.confidence === undefined ? "var(--faint)" : active.confidence >= .85 ? "var(--teal)" : active.confidence >= .5 ? "var(--accent)" : "var(--rose)" } as CSSProperties} aria-hidden="true"><span>{active.confidence !== undefined ? Math.round(active.confidence * 100) : "—"}</span></div>
              <div><span className="label">Detection source</span><strong>{detectorLabel(active.modelVersion)}</strong><small>{active.confidence !== undefined ? `${Math.round(active.confidence * 100)}% confidence - ${active.confidence >= .85 ? "likely correct" : active.confidence >= .5 ? "review recommended" : "low confidence"}` : "Structural panel candidate"}</small></div>
            </div>}
            {active.shapeType === "polygon" && <fieldset className="polygon-points"><legend>Polygon points</legend>{active.polygon.map((point, index) => <div key={index}><span>{index + 1}</span><input className="input" aria-label={`Point ${index + 1} X`} type="number" min="0" max="1" step="0.01" value={point.x} onChange={(event) => updatePoint(index, "x", Number(event.target.value))} /><input className="input" aria-label={`Point ${index + 1} Y`} type="number" min="0" max="1" step="0.01" value={point.y} onChange={(event) => updatePoint(index, "y", Number(event.target.value))} /><button className="icon-btn sm" aria-label={`Remove point ${index + 1}`} disabled={active.polygon.length <= 3} onClick={() => removePoint(index)}><Icon name="x" /></button></div>)}<button className="btn btn-sm" onClick={addPoint}><Icon name="plus" />Point</button></fieldset>}
          </section>}
          <section className={`panel-sec review-card status-${reviewStatus}`} style={blocked}>
            <div className="sec-head"><h3>Page review</h3><span className={`status ${reviewStatus}`}>{reviewStatus === "approved" && <Icon name="check" />}{reviewStatus.replaceAll("_", " ")}</span></div>
            <dl className="metrics"><div className="metric"><dt>Coverage</dt><dd>{Math.round((detectionReport.coverage || 0) * 100)}%</dd></div><div className="metric"><dt>Frames</dt><dd>{detectionReport.panelCount || frames.length}</dd></div>{detectionReport.aiCandidateCount !== undefined && <div className="metric"><dt>AI</dt><dd>{detectionReport.aiCandidateCount}</dd></div>}{detectionReport.structuralCandidateCount !== undefined && <div className="metric"><dt>Structure</dt><dd>{detectionReport.structuralCandidateCount}</dd></div>}{!!detectionReport.recoveredPanelCount && <div className="metric"><dt>Recovered</dt><dd>+{detectionReport.recoveredPanelCount}</dd></div>}</dl>
            {!!detectionReport.warnings?.length && <ul className="warnings">{detectionReport.warnings.map((warning) => <li key={warning}><Icon name="alert" />{warning.replaceAll("_", " ")}</li>)}</ul>}
            <button className={`btn${reviewStatus === "approved" ? "" : " btn-primary"}`} disabled={approving || dirty} onClick={() => void approve()}>{reviewStatus !== "approved" && <Icon name="check" />}{approving ? "Updating..." : reviewStatus === "approved" ? "Unapprove page" : "Approve page"}</button>
            <div className="export-row"><button className="btn btn-sm" onClick={() => onExport("yolo")}><Icon name="download" />Export YOLO</button><button className="btn btn-sm" onClick={() => onExport("coco")}><Icon name="download" />Export COCO</button></div>
          </section>
          <div className="editor-pages"><button className="btn" aria-label="Previous page (saves first)" disabled={!onPreviousPage || detecting || navigating} onClick={() => void goToPage(onPreviousPage)}><Icon name="back" />Page</button><button className="btn" aria-label="Next page (saves first)" disabled={!onNextPage || detecting || navigating} onClick={() => void goToPage(onNextPage)}>Page<Icon name="next" /></button></div>
          <div className="editor-commit"><button className="btn" onClick={done}>Done</button><button className="btn btn-primary" disabled={saving || !dirty} onClick={() => void save()}>{saving ? "Saving..." : "Save now"}</button></div>
        </aside>
      </div>
    </section>
  );
}

function Slider({ label, value, display, min, max, step, onChange }: { label: string; value: number; display: string; min: number; max: number; step: number; onChange: (value: number) => void }) {
  const fill = max > min ? ((value - min) / (max - min)) * 100 : 0;
  return <label className="slider-field"><span className="top"><span>{label}</span><output>{display}</output></span><input type="range" min={min} max={max} step={step} value={value} style={{ "--p": `${fill}%` } as CSSProperties} onChange={(event) => onChange(Number(event.target.value))} /></label>;
}

function clamp(value: number, minimum: number, maximum: number) {
  return Math.max(minimum, Math.min(maximum, value));
}

function detectorLabel(version?: string) {
  if (version?.includes("hybrid/structural")) return "Hybrid recovery";
  if (version?.includes("roboflow")) return "AI detection";
  if (version?.includes("structural")) return "Structural detection";
  return "Detected";
}

/** Attribution for the pinned browser model, shown next to the provider choice (design §4.4). */
function ModelCredit({ model }: { model: PinnedBrowserModelEntry }) {
  if (model.family === "yolo-seg") {
    const [licenceFile, noticeFile] = model.licence.files;
    return <p className="provider-credit" id="provider-credit">
      Panel detection fine-tuned from <a href="https://github.com/ultralytics/ultralytics" target="_blank" rel="noopener noreferrer">Ultralytics YOLO11s-seg</a> (AGPL-3.0) on <a href="https://github.com/nhuvan/dcm772" target="_blank" rel="noopener noreferrer">DCM772</a> annotations.
      {" "}The model is licensed under the GNU AGPL-3.0; the DCM772 annotations have no stated licence. <strong>Personal use only.</strong>
      {" "}Model <a href={`/models/${licenceFile}`} target="_blank" rel="noopener">AGPL-3.0 license</a> and <a href={`/models/${noticeFile}`} target="_blank" rel="noopener">notice</a>; full credits in <a href="/THIRD_PARTY_NOTICES.txt" target="_blank" rel="noopener">third-party notices</a>.
    </p>;
  }
  return <p className="provider-credit" id="provider-credit">
    Panel detection by <a href="https://huggingface.co/forkger/manga-panel-rfdetr" target="_blank" rel="noopener noreferrer">Manga Panel Detector (forkger)</a>, trained on <a href="http://www.manga109.org/" target="_blank" rel="noopener noreferrer">Manga109-s</a>.
    {" "}Fine-tuned from <a href="https://github.com/roboflow/rf-detr" target="_blank" rel="noopener noreferrer">RF-DETR</a> (Roboflow, Apache-2.0).
    {" "}Model <a href="/models/LICENSE" target="_blank" rel="noopener">license</a> and <a href="/models/NOTICE" target="_blank" rel="noopener">notice</a>; full credits in <a href="/THIRD_PARTY_NOTICES.txt" target="_blank" rel="noopener">third-party notices</a>.
  </p>;
}
