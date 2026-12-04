# Current API Contracts

**Snapshot:** 2026-12-04. The Go source is authoritative; this document records current behavior.

## Reader and frame routes

All public routes use `/api/v1` and are registered in `backend/internal/app/app.go`.

| Method and route | Current behavior |
|---|---|
| `GET /api/v1/health` | Returns `{"status":"ok"}`. |
| `GET /comics/{comicID}/pages` | Returns ordered pages with dimensions, image URL, `panels` and `frames`, revision, frame setup, review status, and detection report. |
| `GET /comics/{comicID}/pages/{pageNumber}/frames` | Returns `{revision, frames, reviewStatus, detectionReport}`. |
| `PUT /comics/{comicID}/pages/{pageNumber}/frames` | Replaces the complete frame list using `{revision, frames}`; stale revisions return `409 revision_conflict`. |
| `POST /comics/{comicID}/pages/{pageNumber}/frames/full-page` | Adds a full-page frame. |
| `POST /comics/{comicID}/pages/{pageNumber}/detect[?reset=true]` | Detects one stored page; returns a frame response with revision and report. Manual frames require reset. |
| `POST /comics/{comicID}/detect[?reset=true]` | Detects pages in order, skipping pages with manual frames unless reset; returns `pages` and `skipped`. Each page is saved independently. |
| `POST /comics/{comicID}/pages/{pageNumber}/approve` | Approves a page with at least one enabled valid frame. |
| `POST /comics/{comicID}/pages/{pageNumber}/unapprove` | Restores a report-derived or manual-correction review state. |
| `GET /comics/{comicID}/training-export?format=yolo\|coco` | ZIP export of approved pages and enabled frames. |
| `GET /comics/{comicID}/pages/{pageNumber}/image` | Serves the stored page image. |

Other routes handle comic import/list/read/update/delete and progress. See `Handler` in `backend/internal/app/app.go` and `review_routes.go`.

## Frame payload

`Panel` is the persisted frame record (`backend/internal/app/app.go`). Its JSON fields include:

```json
{
  "name": "Detected panel 1", "order": 1,
  "shapeType": "rectangle", "frameType": "panel",
  "x": 0.1, "y": 0.1, "width": 0.4, "height": 0.3,
  "polygon": [],
  "fitMode": "contain", "paddingPercent": 0,
  "maskOpacity": 0, "transitionDurationMs": 0, "easing": "",
  "isEnabled": true, "source": "detected",
  "confidence": 0.8, "modelVersion": "provider/model"
}
```

The complete response can also contain `id`, `createdAt`, and `updatedAt`. Geometry uses normalized page-relative coordinates in `[0,1]`; `x,y` are top-left and `width,height` are extents. Polygon points use the same normalized `{x,y}` coordinate space. `shapeType` is `rectangle` or `polygon`; source is currently `detected`, `manual`, or `manual_edited`.

The frame-save body is `{ "revision": <integer>, "frames": [<complete frame objects>] }`. Go caps request size, rejects unknown/trailing JSON, validates the entire list before transaction, and rejects stale revision writes. On successful save it increments revision and replaces all persisted frames. It marks the page `manually_corrected` unless already approved; it does not recompute `detection_report_json`.

The page list intentionally exposes both `panels` and `frames` for compatibility. The frontend prefers nonempty `frames` and falls back to `panels`.

## Detection contracts

### Browser to Go today

The browser sends no candidates for Auto Detect. It posts to the page route above; `?reset=true` is added after the user confirms replacement of manual or manually edited frames. The editor updates its state from the Go response.

### Go to Python today

Go posts to `/internal/v1/panel-detection` with `comicId`, `page`, `imagePath`, `readingDirection`, and `contentType`. Python returns `width`, `height`, `modelVersion`, and `panels`; each panel includes `confidence`, `boundingBox`, and optional polygon points. The service confines requested paths to configured roots. Go limits response size and validates metadata, candidate count, finite normalized bounds, confidence, and polygon length/points before conversion to rich frames.

No browser-result ingestion endpoint exists in this snapshot.

## Review and export semantics

Approval requires at least one enabled positive rectangle or polygon with three or more points. Approval toggles do not increment frame revision. Training export accepts only `yolo` or `coco`, selects approved pages in page order, and exports enabled frames. YOLO labels use normalized polygon vertices; COCO uses pixel-space segmentation and bounds and includes source/confidence/model-version attributes.

## Migration contract questions

- Whether browser candidates should use a new Go ingestion route or the existing full-frame PUT route.
- Whether a browser candidate should be represented as `detected` and how its model identity is validated.
- Whether the backend should require candidate dimensions to equal the stored page dimensions.
- How candidate ingestion preserves reset/manual protection, page revision, report counts, and review status.
- Whether public `panels` compatibility remains necessary and for how long.
