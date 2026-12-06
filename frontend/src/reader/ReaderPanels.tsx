import { CSSProperties, useEffect, useRef } from "react";
import type { Theme } from "../theme";
import { Icon } from "../ui/Icon";
import { SPEEDS, type ReaderSpeed } from "./ReaderControls";

type ContentType = "comic" | "manga" | "webtoon";
const CONTENT_TYPES: Array<{ value: ContentType; label: string }> = [{ value: "comic", label: "Comic" }, { value: "manga", label: "Manga" }, { value: "webtoon", label: "Webtoon" }];

/** Reading settings popover: transition speed, the comic's stored content type, and the app theme. */
export function ReaderSettings({ speed, onSpeed, contentType, onContentType, theme, onToggleTheme, rtl, onRtl, onClose }: {
  speed: ReaderSpeed; onSpeed: (speed: ReaderSpeed) => void;
  contentType: ContentType; onContentType: (value: ContentType) => void;
  theme: Theme; onToggleTheme: () => void;
  rtl: boolean; onRtl: (value: boolean) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    function outside(event: MouseEvent) {
      if (!(event.target as Element | null)?.closest(".pop-wrap")) onClose();
    }
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [onClose]);

  return (
    <div className="popover" id="reader-settings" role="dialog" aria-label="Reading settings" ref={ref}>
      <div className="field"><span id="speed-label">Transition speed</span>
        <div className="segmented" role="group" aria-labelledby="speed-label">
          {(Object.keys(SPEEDS) as ReaderSpeed[]).map((value) => <button key={value} className={speed === value ? "active" : ""} aria-pressed={speed === value} onClick={() => onSpeed(value)}>{value[0].toUpperCase() + value.slice(1)}</button>)}
        </div>
      </div>
      <div className="field"><span>Format</span>
        <div className="segmented" role="group" aria-label="Comic type">
          {CONTENT_TYPES.map((item) => <button key={item.value} className={contentType === item.value ? "active" : ""} aria-pressed={contentType === item.value} onClick={() => { if (item.value !== contentType) onContentType(item.value); }}>{item.label}</button>)}
        </div>
        <small>Saved for this comic; sets its reading direction and default mode.</small>
      </div>
      <label className="row switch-row"><span><span id="rtl-label">Right-to-left</span><small id="rtl-help">Swap arrow keys, tap zones, swipes and the dock. Remembered for {contentType} in this browser.</small></span><span className="switch"><input type="checkbox" checked={rtl} aria-labelledby="rtl-label" aria-describedby="rtl-help" onChange={(event) => onRtl(event.target.checked)} /><span aria-hidden="true" /></span></label>
      <div className="row"><div>Theme<small>{theme === "dark" ? "Dark" : "Light"}</small></div><button className="btn btn-sm" onClick={onToggleTheme}><Icon name={theme === "dark" ? "sun" : "moon"} />Toggle light / dark</button></div>
    </div>
  );
}

export interface DrawerPage { number: number; width: number; height: number; image_url: string }

/** Thumbnail drawer of every page in the open comic. */
export function PagesDrawer({ pages, current, onClose, onSelect }: { pages: DrawerPage[]; current: number; onClose: () => void; onSelect: (index: number) => void }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const currentRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    currentRef.current?.scrollIntoView({ block: "center" });
    closeRef.current?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, []);

  return (
    <aside className="drawer" id="pages-drawer" aria-label="All pages">
      <div className="drawer-head"><strong>Pages</strong><button ref={closeRef} className="icon-btn" aria-label="Close pages" onClick={onClose}><Icon name="x" /></button></div>
      <ol className="thumbs">
        {pages.map((page, index) => (
          <li key={page.number}>
            <button ref={index === current ? currentRef : undefined} className={`thumb${index === current ? " cur" : ""}`} aria-current={index === current ? "page" : undefined} aria-label={`Page ${index + 1}`} style={{ "--ar": `${page.width} / ${page.height}` } as CSSProperties} onClick={() => onSelect(index)}>
              <img src={page.image_url} alt="" loading="lazy" />
              <span aria-hidden="true">{index + 1}</span>
            </button>
          </li>
        ))}
      </ol>
    </aside>
  );
}
