import { CSSProperties, KeyboardEvent, PointerEvent, useEffect, useRef, useState } from "react";
import { Icon } from "../ui/Icon";

export type ReaderSpeed = "instant" | "fast" | "normal" | "cinematic";
export const SPEEDS: Record<ReaderSpeed, { page: number; frame: number }> = {
  instant: { page: 0, frame: 0 }, fast: { page: 180, frame: 220 }, normal: { page: 220, frame: 460 }, cinematic: { page: 250, frame: 850 },
};

interface Props {
  page: number; total: number; zoom: number; pageMode: boolean; fit: "page" | "width"; busy: boolean;
  /** Zoom buttons are hidden in vertical mode, which has no camera. */
  zoomControls: boolean;
  /** Right-to-left reading: "next" sits on the left and the scrubber runs right to left. */
  rtl: boolean;
  pageImage: (index: number) => string;
  onPage: (index: number) => void;
  onZoom: (zoom: number) => void; onFit: (fit: "page" | "width") => void;
  onPrevious: () => void; onNext: () => void;
}

/** Floating reader dock: previous/next, page scrubber, page number entry, zoom, and page-mode fit. */
export function ReaderControls({ page, total, zoom, pageMode, zoomControls, rtl, fit, busy, pageImage, onPage, onZoom, onFit, onPrevious, onNext }: Props) {
  const [draft, setDraft] = useState(String(page + 1));
  const [scrub, setScrub] = useState(page + 1);
  const [tip, setTip] = useState<{ page: number; x: number } | null>(null);
  const scrubberRef = useRef<HTMLInputElement>(null);
  const onPageRef = useRef(onPage);
  onPageRef.current = onPage;
  useEffect(() => setDraft(String(page + 1)), [page]);
  useEffect(() => setScrub(page + 1), [page]);

  useEffect(() => {
    // The native change event fires once on release (or once per keyboard step), so dragging the
    // scrubber previews page numbers without starting a page load for every intermediate value.
    const input = scrubberRef.current;
    if (!input) return;
    const commit = () => { setTip(null); onPageRef.current(Number(input.value) - 1); };
    input.addEventListener("change", commit);
    return () => input.removeEventListener("change", commit);
  }, []);

  function pageKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      onPage(Math.max(0, Math.min(total - 1, (Number.parseInt(draft, 10) || 1) - 1)));
      event.currentTarget.blur();
    } else if (event.key === "Escape") {
      setDraft(String(page + 1));
      event.currentTarget.blur();
    }
  }

  function hover(event: PointerEvent<HTMLInputElement>) {
    if (total < 2 || event.pointerType === "touch") return;
    const bounds = event.currentTarget.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width));
    setTip({ page: Math.round((rtl ? 1 - ratio : ratio) * (total - 1)) + 1, x: ratio * bounds.width });
  }

  const fill = total > 1 ? ((scrub - 1) / (total - 1)) * 100 : 100;
  const previousButton = <button className="icon-btn" aria-label="Previous" disabled={busy} onClick={onPrevious}><Icon name={rtl ? "next" : "back"} /></button>;
  const nextButton = <button className="icon-btn" aria-label={busy ? "Loading next page" : "Next"} disabled={busy} onClick={onNext}><Icon name={rtl ? "back" : "next"} /></button>;
  return <div className={`r-dock glass${rtl ? " rtl" : ""}`}>
    {rtl ? nextButton : previousButton}
    <div className="scrub" dir={rtl ? "rtl" : undefined}>
      {tip && <div className="scrub-tip" style={{ left: tip.x }} aria-hidden="true"><img src={pageImage(tip.page - 1)} alt="" /><span>Page {tip.page}</span></div>}
      <input ref={scrubberRef} type="range" min={1} max={Math.max(1, total)} value={scrub} aria-label="Go to page" aria-valuetext={`Page ${scrub} of ${total}`} style={{ "--p": `${fill}%` } as CSSProperties}
        onChange={(event) => setScrub(Number(event.target.value))}
        onPointerMove={hover} onPointerLeave={() => setTip(null)} onBlur={() => { setTip(null); setScrub(page + 1); }} />
    </div>
    <div className="page-pill"><input aria-label="Page number" inputMode="numeric" value={draft} onChange={(event) => setDraft(event.target.value.replace(/\D/g, ""))} onKeyDown={pageKey} onBlur={() => setDraft(String(page + 1))} /> <span aria-hidden="true">/ {total}</span></div>
    {zoomControls && <div className="dock-sep hide-sm" />}
    {zoomControls && <div className="zoom-group hide-sm" role="group" aria-label="Zoom controls">
      <button className="icon-btn sm" aria-label="Zoom out" data-tip="Zoom out" data-tip-side="up" onClick={() => onZoom(zoom / 1.25)}><Icon name="minus" /></button>
      <button className="zoom-val" aria-label={`Reset zoom, currently ${Math.round(zoom * 100)}%`} data-tip="Reset zoom" data-tip-side="up" onClick={() => onZoom(1)}>{Math.round(zoom * 100)}%</button>
      <button className="icon-btn sm" aria-label="Zoom in" data-tip="Zoom in" data-tip-side="up" onClick={() => onZoom(zoom * 1.25)}><Icon name="plus" /></button>
    </div>}
    {pageMode && <div className="segmented compact hide-sm" role="group" aria-label="Fit">
      <button className={fit === "page" ? "active" : ""} aria-pressed={fit === "page"} onClick={() => onFit("page")}>Fit page</button>
      <button className={fit === "width" ? "active" : ""} aria-pressed={fit === "width"} onClick={() => onFit("width")}>Fit width</button>
    </div>}
    {rtl ? previousButton : nextButton}
  </div>;
}
