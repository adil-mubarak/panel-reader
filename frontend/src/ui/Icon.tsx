import type { ReactNode } from "react";

// Stroke icons from the owner's "Ink & Marigold" reference design (docs/design/reference-ink-marigold.html).
const PATHS = {
  search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z" />,
  upload: <><path d="M12 15V4M7 9l5-5 5 5" /><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" /></>,
  play: <path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.5-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5Z" />,
  trash: <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />,
  x: <path d="M18 6 6 18M6 6l12 12" />,
  back: <path d="M15 18l-6-6 6-6" />,
  next: <path d="m9 18 6-6-6-6" />,
  panel: <><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M3 10h18M12 10v11" /></>,
  page: <><rect x="5" y="3" width="14" height="18" rx="2" /><path d="M9 8h6M9 12h6M9 16h3" /></>,
  scroll: <><rect x="6" y="2" width="12" height="8" rx="1.5" /><rect x="6" y="14" width="12" height="8" rx="1.5" /><path d="M12 10v4" /></>,
  settings: <><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></>,
  pen: <><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4Z" /><path d="m13.5 6.5 4 4" /></>,
  max: <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />,
  outline: <><rect x="3" y="3" width="18" height="18" rx="2" strokeDasharray="3 3" /><rect x="8" y="8" width="8" height="8" rx="1" /></>,
  grid: <><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="9" rx="1.5" /><rect x="3" y="15" width="7" height="6" rx="1.5" /><rect x="14" y="15" width="7" height="6" rx="1.5" /></>,
  key: <><rect x="2" y="6" width="20" height="12" rx="2" /><path d="M6 10h0M10 10h0M14 10h0M18 10h0M7 14h10" /></>,
  minus: <path d="M5 12h14" />,
  plus: <path d="M12 5v14M5 12h14" />,
  wand: <path d="m3 21 12-12M14 4l1-2 1 2 2 1-2 1-1 2-1-2-2-1 2-1ZM19 11l.7-1.3L21 9l-1.3-.7L19 7l-.7 1.3L17 9l1.3.7L19 11ZM8 4l.5-1 .5 1 1 .5-1 .5L8.5 6 8 5l-1-.5L8 4Z" />,
  undo: <><path d="M9 14 4 9l5-5" /><path d="M4 9h11a5 5 0 0 1 0 10h-3" /></>,
  redo: <><path d="m15 14 5-5-5-5" /><path d="M20 9H9a5 5 0 0 0 0 10h3" /></>,
  check: <path d="M20 6 9 17l-5-5" />,
  download: <path d="M12 4v11M7 10l5 5 5-5M4 20h16" />,
  rect: <><rect x="4" y="5" width="16" height="14" rx="2" /><path d="M12 9v6M9 12h6" /></>,
  polygon: <><path d="M5 6h14l-3 12H8Z" /><circle cx="5" cy="6" r="1.4" /><circle cx="19" cy="6" r="1.4" /><circle cx="16" cy="18" r="1.4" /><circle cx="8" cy="18" r="1.4" /></>,
  full: <><rect x="5" y="3" width="14" height="18" rx="2" /><rect x="8" y="6" width="8" height="12" rx="1" /></>,
  copy: <><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V5a1 1 0 0 1 1-1h10" /></>,
  "split-h": <><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M4 12h16" strokeDasharray="2.5 2" /></>,
  "split-v": <><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M12 4v16" strokeDasharray="2.5 2" /></>,
  merge: <><rect x="3" y="6" width="8" height="12" rx="1.5" /><rect x="13" y="6" width="8" height="12" rx="1.5" /><path d="M9 12h6" /></>,
  up: <path d="m6 15 6-6 6 6" />,
  down: <path d="m6 9 6 6 6-6" />,
  grip: <><circle cx="9" cy="6" r="1" /><circle cx="15" cy="6" r="1" /><circle cx="9" cy="12" r="1" /><circle cx="15" cy="12" r="1" /><circle cx="9" cy="18" r="1" /><circle cx="15" cy="18" r="1" /></>,
  alert: <><path d="M12 9v4M12 17h0" /><path d="M10.3 3.9 2.4 17.5A2 2 0 0 0 4.1 20.5h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" /></>,
  book: <><path d="M4 19.5V5a2 2 0 0 1 2-2h13v16H6.5A2.5 2.5 0 0 0 4 21.5" /><path d="M19 19v3H6.5" /></>,
} satisfies Record<string, ReactNode>;

export type IconName = keyof typeof PATHS;

/** Decorative stroke icon; the owning control supplies the accessible name. */
export function Icon({ name, className }: { name: IconName; className?: string }) {
  return <svg className={className ? `i ${className}` : "i"} viewBox="0 0 24 24" aria-hidden="true" focusable="false">{PATHS[name]}</svg>;
}

export function BrandMark() {
  return <span className="brand-mark" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="3" y="3" width="8" height="10" rx="1.5" /><rect x="13" y="3" width="8" height="6" rx="1.5" opacity=".7" /><rect x="13" y="11" width="8" height="10" rx="1.5" /><rect x="3" y="15" width="8" height="6" rx="1.5" opacity=".7" /></svg></span>;
}
