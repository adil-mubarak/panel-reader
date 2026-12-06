import { CSSProperties, DragEvent, useEffect, useMemo, useRef, useState } from "react";
import { BrandMark, Icon } from "../ui/Icon";
import type { Theme } from "../theme";
import { continueCandidate, CONTENT_TYPE_LABELS, greeting, isFinished, isInProgress, readFraction, SHELF_FILTERS, shelfView, type ShelfComic, type ShelfFilter, type ShelfProgress, type ShelfSort } from "./shelf";

export interface LibraryComic extends ShelfComic {
  cover_url?: string;
  error_message?: string;
}

type ContentType = ShelfComic["contentType"];

const ACCEPT = ".cbz,.cbr,.pdf,application/vnd.comicbook+zip,application/vnd.comicbook-rar,application/pdf";
const FORMATS: Array<{ value: ContentType; label: string; hint: string }> = [
  { value: "comic", label: "Comic", hint: "Left to right" },
  { value: "manga", label: "Manga", hint: "Right to left" },
  { value: "webtoon", label: "Webtoon", hint: "Vertical scroll" },
];
const IMPORT_STEPS = ["Upload", "Extract", "Detect panels", "Finish"];

interface Props {
  comics: LibraryComic[];
  progress: Record<string, ShelfProgress>;
  error: string;
  onDismissError: () => void;
  uploading: boolean;
  importProgress: number;
  importPhase: string;
  importName: string;
  importContentType: ContentType;
  onImportContentType: (value: ContentType) => void;
  onImport: (file: File) => void;
  onOpen: (comic: LibraryComic, fromStart?: boolean) => void;
  onDelete: (comic: LibraryComic) => void;
  theme: Theme;
  onToggleTheme: () => void;
  dialogOpen: boolean;
}

export function Library(props: Props) {
  const { comics, progress } = props;
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<ShelfFilter>("all");
  const [sort, setSort] = useState<ShelfSort>("recent");
  const [dragging, setDragging] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const visible = useMemo(() => shelfView(comics, progress, query, filter, sort), [comics, progress, query, filter, sort]);
  const current = continueCandidate(comics, progress);
  const inProgress = comics.filter((comic) => isInProgress(comic, progress[comic.id])).length;
  const totalPages = comics.reduce((sum, comic) => sum + (comic.page_count || 0), 0);

  useEffect(() => {
    function focusSearch(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (props.dialogOpen || event.key !== "/" || target?.matches("input, textarea, select, [contenteditable='true']")) return;
      event.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener("keydown", focusSearch);
    return () => window.removeEventListener("keydown", focusSearch);
  }, [props.dialogOpen]);

  function dropFile(event: DragEvent<HTMLElement>) {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file && !props.uploading) props.onImport(file);
  }

  const step = importStep(props.importPhase, props.importProgress);

  return (
    <main className="library-shell" onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); if (!props.uploading) setDragging(true); } }} onDragLeave={(event) => { if (!event.relatedTarget) setDragging(false); }} onDrop={dropFile}>
      <header className="topnav">
        <span className="brand"><BrandMark /><span>Panel <em>Reader</em></span></span>
        <label className="search">
          <Icon name="search" />
          <span className="sr-only">Search your library</span>
          <input ref={searchRef} type="search" placeholder="Search your shelf" autoComplete="off" value={query} onChange={(event) => setQuery(event.target.value)} />
          <kbd aria-hidden="true">/</kbd>
        </label>
        <ThemeButton theme={props.theme} onToggle={props.onToggleTheme} />
      </header>

      <div className="lib-main">
        <div className="hello">
          <div>
            <p className="eyebrow">Your local archive</p>
            <h1>{greeting()}. <em>Pick up a story.</em></h1>
          </div>
          <dl className="stats">
            <div className="stat"><dt>Volumes</dt><dd>{comics.length}</dd></div>
            <div className="stat"><dt>In progress</dt><dd>{inProgress}</dd></div>
            <div className="stat"><dt>Pages</dt><dd>{totalPages}</dd></div>
          </dl>
        </div>

        {props.error && <div className="banner error" role="alert"><Icon name="alert" /><span>{props.error}</span><button className="icon-btn sm" aria-label="Dismiss message" onClick={props.onDismissError}><Icon name="x" /></button></div>}

        <div className="hero">
          <ContinueCard comic={current} progress={current ? progress[current.id] : undefined} hasComics={comics.length > 0} onOpen={props.onOpen} />

          <section className={`dropzone${dragging ? " drag" : ""}${props.uploading ? " importing" : ""}`} aria-label="Import a comic" aria-busy={props.uploading}>
            {!props.uploading ? (
              <div className="dz-idle">
                <div className="dz-head">
                  <div className="dz-icon"><Icon name="upload" /></div>
                  <div>
                    <strong>Import a comic</strong>
                    <span>Drop a CBZ, CBR or PDF here, or <button type="button" className="link-button" onClick={() => fileRef.current?.click()}>browse files</button></span>
                  </div>
                </div>
                <fieldset className="format-pick">
                  <legend className="sr-only">Reading format</legend>
                  {FORMATS.map((format) => (
                    <label key={format.value}>
                      <input type="radio" name="import-format" value={format.value} checked={props.importContentType === format.value} onChange={() => props.onImportContentType(format.value)} />
                      <span className="opt"><strong>{format.label}</strong><small>{format.hint}</small></span>
                    </label>
                  ))}
                </fieldset>
              </div>
            ) : (
              <div className="import-progress" role="status" aria-live="polite">
                <div className="import-row">
                  <div className="ring" style={{ "--p": props.importProgress } as CSSProperties}><span>{props.importProgress}%</span></div>
                  <div className="import-copy">
                    <strong>{props.importName || "Importing"}</strong>
                    <span>{props.importPhase || "Preparing"}</span>
                  </div>
                </div>
                <div className="steps" aria-hidden="true">{IMPORT_STEPS.map((label, index) => <i key={label} className={index < step ? "done" : index === step ? "now" : ""} />)}</div>
                <div className="import-labels" aria-hidden="true">{IMPORT_STEPS.map((label) => <span key={label}>{label}</span>)}</div>
              </div>
            )}
            <input ref={fileRef} className="sr-only" type="file" tabIndex={-1} aria-hidden="true" accept={ACCEPT} disabled={props.uploading} onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) props.onImport(file); }} />
          </section>
        </div>

        <section aria-label="Comic library">
          <div className="shelf-head">
            <h2>Your shelf</h2>
            <div className="shelf-tools">
              <div className="chips" role="group" aria-label="Filter shelf">
                {SHELF_FILTERS.map((item) => {
                  const count = comics.filter((comic) => item.value === "all" || (item.value === "reading" ? isInProgress(comic, progress[comic.id]) : (comic.contentType || "comic") === item.value)).length;
                  return <button key={item.value} className={`chip${filter === item.value ? " active" : ""}`} aria-pressed={filter === item.value} onClick={() => setFilter(item.value)}>{item.label} <span className="count">{count}</span></button>;
                })}
              </div>
              <select className="select sort" aria-label="Sort shelf" value={sort} onChange={(event) => setSort(event.target.value as ShelfSort)}>
                <option value="recent">Recently read</option>
                <option value="added">Recently added</option>
                <option value="title">Title A–Z</option>
                <option value="progress">Progress</option>
              </select>
            </div>
          </div>
          {visible.length === 0 ? (
            <div className="empty">
              <svg className="art" viewBox="0 0 120 90" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><rect x="10" y="8" width="44" height="74" rx="4" /><rect x="66" y="8" width="44" height="32" rx="4" strokeDasharray="4 4" /><rect x="66" y="50" width="44" height="32" rx="4" strokeDasharray="4 4" /></svg>
              <strong>{comics.length ? "Nothing matches" : "Your first story starts here"}</strong>
              <span>{comics.length ? "Try another search or filter." : "Import a CBZ, CBR or PDF above."}</span>
            </div>
          ) : (
            <ul className="grid">
              {visible.map((comic, index) => <ComicCard key={comic.id} comic={comic} index={index} progress={progress[comic.id]} onOpen={props.onOpen} onDelete={props.onDelete} />)}
            </ul>
          )}
        </section>
      </div>
    </main>
  );
}

export function ThemeButton({ theme, onToggle, className = "icon-btn" }: { theme: Theme; onToggle: () => void; className?: string }) {
  const label = theme === "dark" ? "Switch to light theme" : "Switch to dark theme";
  return <button className={className} data-tip="Switch theme" aria-label={label} onClick={onToggle}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>;
}

function ContinueCard({ comic, progress, hasComics, onOpen }: { comic: LibraryComic | null; progress?: ShelfProgress; hasComics: boolean; onOpen: Props["onOpen"] }) {
  if (!comic || !progress) {
    return (
      <article className="continue is-empty">
        <div className="continue-body">
          <span className="label">{hasComics ? "Nothing in progress" : "Nothing yet"}</span>
          <h2>{hasComics ? "Choose a story from your shelf" : "Your shelf is empty"}</h2>
          <p>{hasComics ? "Comics you open appear here so you can resume where you stopped." : "Import your first comic to start reading."}</p>
        </div>
      </article>
    );
  }
  const fraction = readFraction(comic, progress);
  const finished = isFinished(comic, progress);
  return (
    <article className={`continue${finished ? " is-finished" : ""}`} aria-label={finished ? `Finished reading ${comic.title}` : `Continue reading ${comic.title}`}>
      <div className="continue-cover">{comic.cover_url ? <img src={comic.cover_url} alt="" /> : <CoverPlaceholder title={comic.title} />}</div>
      <div className="continue-body">
        <span className="label">{finished ? "Finished" : "Continue reading"}</span>
        <h2>{comic.title}</h2>
        <p><span className={`badge ${comic.contentType || "comic"}`}>{CONTENT_TYPE_LABELS[comic.contentType || "comic"]}</span> {finished && <span className="badge done"><Icon name="check" />Finished</span>} {comic.page_count} pages · last opened {timeAgo(progress.updatedAt)}</p>
        <div className="progress-line"><div className="bar" aria-hidden="true"><i style={{ width: `${finished ? 100 : fraction * 100}%` }} /></div><span>{finished ? `All ${comic.page_count} pages read` : `Page ${progress.page} of ${comic.page_count}`}</span></div>
        <div className="continue-actions">
          {finished
            ? <><button className="btn btn-primary" onClick={() => onOpen(comic, true)}><Icon name="play" className="filled" />Read again</button><button className="btn" onClick={() => onOpen(comic)}>Open last page</button></>
            : <><button className="btn btn-primary" onClick={() => onOpen(comic)}><Icon name="play" className="filled" />Resume</button><button className="btn" onClick={() => onOpen(comic, true)}>From the beginning</button></>}
        </div>
      </div>
    </article>
  );
}

function ComicCard({ comic, index, progress, onOpen, onDelete }: { comic: LibraryComic; index: number; progress?: ShelfProgress; onOpen: Props["onOpen"]; onDelete: Props["onDelete"] }) {
  const type = comic.contentType || "comic";
  const fraction = readFraction(comic, progress);
  const started = !!progress && progress.updatedAt > 0;
  const finished = isFinished(comic, progress);
  const processing = comic.status === "processing";
  const failed = comic.status === "failed";
  const meta = processing ? "Processing…" : failed ? "Import failed" : `${comic.page_count} pages · ${finished ? "Read" : started ? `page ${progress!.page}` : "New"}`;
  return (
    <li className={`card${processing ? " processing" : ""}`} style={{ "--i": Math.min(index, 12) } as CSSProperties}>
      <div className="card-cover">
        {comic.cover_url ? <img src={comic.cover_url} alt="" loading="lazy" /> : <CoverPlaceholder title={comic.title} />}
        <span className="card-shade" />
        <button className="card-open" aria-label={`Read ${comic.title}`} onClick={() => onOpen(comic)} />
        <span className={`badge ${type}`}>{CONTENT_TYPE_LABELS[type]}</span>
        <span className="card-play" aria-hidden="true"><Icon name="play" /></span>
        <button className="card-del" aria-label={`Delete ${comic.title}`} onClick={() => onDelete(comic)}><Icon name="trash" /></button>
        {finished ? <span className="card-done"><Icon name="check" />Finished</span> : started && <span className="card-progress" aria-hidden="true"><i style={{ width: `${fraction * 100}%` }} /></span>}
      </div>
      <div className="card-copy">
        <div className="card-title">{comic.title}</div>
        <div className={`card-meta${failed ? " failed" : ""}`} title={failed ? comic.error_message : undefined}>{meta}</div>
      </div>
    </li>
  );
}

function CoverPlaceholder({ title }: { title: string }) {
  return <span className="cover-placeholder" aria-hidden="true"><span>{title.trim().slice(0, 1).toUpperCase() || "?"}</span></span>;
}

/** Maps the import phase/progress reported by the existing import flow onto the four reference steps. */
function importStep(phase: string, progress: number): number {
  const value = phase.toLowerCase();
  if (value.startsWith("finishing") || value.startsWith("publishing") || value.startsWith("ready")) return 3;
  if (value.startsWith("detecting")) return 2;
  if (value.startsWith("extracting") || value.startsWith("preparing")) return 1;
  return progress >= 30 ? 1 : 0;
}

function timeAgo(timestamp: number): string {
  const minutes = Math.round((Date.now() - timestamp) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return days === 1 ? "yesterday" : `${days} days ago`;
}
