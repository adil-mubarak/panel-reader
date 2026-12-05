# Dataset Preparation Quality Audit (Phase 3, wave 1)

**Status:** Audit complete and the page-level split leakage is fixed ([DATASET_SPLIT_SPEC.md](./DATASET_SPLIT_SPEC.md)). The other findings below are open. No dataset was built and no model was trained.

[Documentation index](../../README.md) · [Evaluation methodology proposal](./EVALUATION_METHODOLOGY_PROPOSAL.md) · [Owner decisions](./OWNER_DECISIONS.md)

## 1. Scope and method

Code read:
- `ai-service/prepare_approved_export.py`, `prepare_roboflow_dataset.py`, `validate_dataset.py`, `train.py`, `dataset.yaml`, `dataset.example.yaml`
- `backend/internal/app/review_routes.go` (read only)
- frame-type handling in `backend/internal/app/app.go` and `detector.go` (read only)

Local data was queried with `sqlite3 -readonly` and only aggregates are reported here.

## 2. Current data (measured, 2026-12-05)

- **Library:** 1 comic (LTR) with 29 pages.
  - Review status: 1 `approved`, 1 `manually_corrected`, 3 `review_recommended`, 24 `unreviewed`.
- **The export includes only `approved` pages.** Today a YOLO export would hold **1 page** (5 manual panel rectangles).
  - The `manually_corrected` page has 6 enabled frames (1 `manual`, 5 `manual_edited`) but is **not** exported.
- **Frames on unreviewed pages:** 84 `panel` and 9 `full_page` frames, all from the detector.
- **No trained panel checkpoint exists.**
  - `train.py` defaults to `--base yolo11n-seg.pt`, the generic COCO checkpoint, and no `.pt` file is present in `ai-service/`.
  - With that default, Ultralytics will try to fetch the weights on first use. Not exercised here: no training or downloads are allowed.

The owner library therefore cannot yet produce a valid group split, which needs at least 3 comics.

## 3. Export format (backend, `trainingExport`)

- One ZIP per comic: `images/page-NNNN.<ext>` (the stored bytes), `labels/page-NNNN.txt`, `manifest.json`.
- `manifest.json` = `{format, comicId, normalization, pages: [{page, image, width, height}]}`.
- **YOLO labels:** one line per **enabled** frame. Class `0`, then the polygon (rectangles become 4 corners), normalized, 6 decimals.
- **COCO:** pixel segmentation and bbox, `category_id: 1` (`panel`), and per-annotation `attributes {source, confidence, modelVersion}`.

## 4. Findings

| # | Finding | Evidence | Impact | Status |
|---|---|---|---|---|
| F1 | **Page-level random split leaks.** The old script shuffled one comic's pages into train/valid/test, so every test page shared its comic with training pages. | old `prepare_approved_export.py` (`rng.shuffle(pairs)`) | Inflated validation/test scores | **Fixed:** group split plus validator leakage checks ([spec](./DATASET_SPLIT_SPEC.md)) |
| F2 | **Comic identity exists but is weak.** The manifest carries `comicId`, a random ID minted per import. There is no title, series, source-archive hash, original filename, content type or reading direction. | `review_routes.go` manifest; `comics` schema (`id, title, …, content_type, reading_direction`) | Re-importing a comic gives a new ID. Two volumes of one title look unrelated. | Mitigated: byte-identical pages across groups are rejected, and `--group-map` supplies title keys. Backend change needed (§5). |
| F3 | **Every enabled frame becomes class 0 `panel`, whatever its `frame_type`.** Valid frame types are `panel`, `full_page`, `focus`, `speech` and `object`. | `review_routes.go` YOLO loop (no `FrameType` filter); `app.go` frame-type validation | Speech, focus or object frames on an approved page would become "panel" labels (label noise). Not present in current data. | Open: backend (§5) |
| F4 | **`full_page` frames are exported as panels.** These are fallback or splash frames. | `detector.go` full-page fallback; `app.go` `addFullPageFrame` | Teaches "whole page = panel"; whether that is wanted is a labeling-policy decision | Open: owner/architect decision |
| F5 | **YOLO export has no label provenance.** COCO has per-frame `source`/`confidence`/`modelVersion`; YOLO has none, and neither records page `review_status` or whether frames were machine-proposed and only approved. | `review_routes.go` | Detector frames that were approved without edits are indistinguishable from human labels | Open: backend (§5) |
| F6 | **`manually_corrected` pages are not exported.** Only `approved` pages are. | `trainingExport` SQL `review_status='approved'` | Corrected pages are lost unless the user also approves them. This may be intentional (approval = sign-off). | Open: owner decision |
| F7 | **EXIF-oriented pages produce misaligned labels.** Frames are normalized against raw stored dimensions; the image keeps its EXIF tag. | Phase 2 backlog B1; `inspectPage` uses `image.DecodeConfig` | Wrong labels for oriented JPEGs. Many image loaders apply EXIF orientation when reading (whether Ultralytics' loader does is **not verified** here). | Open: Backlog A. Local pages are all orientation 1. |
| F8 | **Old prepare script deleted any existing `--output` path** (`shutil.rmtree`). | old `prepare_approved_export.py` | Data-loss risk on a mistyped path | **Fixed:** refuses non-empty, non-dataset paths |
| F9 | **Untrusted ZIP handling had no limits.** | old `prepare_approved_export.py` | Archive-bomb or exhaustion risk (entry names were already flattened to basenames) | **Fixed:** entry, size and name limits |
| F10 | **Validator does not check images.** It checks labels and classes, not that images decode, their dimensions, or EXIF orientation. | `validate_dataset.py` | Corrupt or oriented images reach training | Open (AI/ML follow-up) |
| F11 | **`prepare_roboflow_dataset.py` keeps the Roboflow splits as given.** It does not regroup by comic, and Roboflow often splits by image. | `prepare_roboflow_dataset.py` | Possible leakage in third-party data | Partly mitigated: byte-identical cross-split images are now an error. Near-duplicates are not detected (no perceptual hash). |
| F12 | **`dataset.yaml` / `dataset.example.yaml` point to `../datasets/comic-panels`,** which is not in the repository. | files | None (placeholder) | Informational |

## 5. Backend need (not changed: backend-owned)

To give split and quality tooling reliable identity and labels, the export (`review_routes.go`) would need:

1. **Manifest identity:**
   - `title`, `contentType` and `readingDirection` (all already in `comics`);
   - a **stable content identity**: the source archive's SHA-256 and original filename. These are not stored today, so they need new `comics` columns set at import.
   - an optional owner-supplied **title/series key**: a new field, or have the dataset manifest assign it, per the proposal.
2. **Per page:** image `sha256`, `reviewStatus`, and the page's EXIF orientation, or simply the existing B4 "orientation/color model at import" record.
3. **Per frame (YOLO):** a sidecar (for example in `manifest.json`) with `frameType`, `source`, `confidence` and `modelVersion` per label line, in label-line order.
4. **Class policy:** export only `frame_type = 'panel'` as class 0, or export frame types as separate classes. `full_page` handling needs an explicit decision (F4).

Items 1 and 3 change the export contract and item 1 needs a schema change, so the System Architect should review them before Backend implements.

## 6. Verification

- `cd ai-service && /tmp/panel-reader-phase1-venv/bin/python -m unittest discover -s tests` → 84 tests, OK. Exact counts and the mutation check are in the AI/ML p3w1 report.
- No exports were generated from the owner library, no dataset was built, and nothing was trained.

## 7. DCM772 label audit (p3w4)

Task p3w4, 2026-12-05. Source data and licence: `~/panel-reader-eval/datasets/PROVENANCE.md` and owner decisions 15–17. DCM772 annotations are used for **personal use only**; **[LEGAL]** revisit before any sharing. Comiman is not used for validation or test (decision 17).

Method:
- Every DCM772 page with no panel box (102) was viewed in contact sheets.
- Splash and feature pages were also viewed at about 450×620.
- All 4,470 panel boxes were measured automatically.
- 150 random pages had their frame lines measured.
- All 52 test-audit overlays were viewed.
- No model was run.

### 7.1 Format (verified against the files and the authors' tool)
- `groundtruth/<book>/<page>.txt` holds 20,665 lines, every one `class_id x1 y1 x2 y2` in integers.
- **Panel = class 8** (README: `{"human-like": 1, "object-like": 4, "animal-like": 5, "extra": 6, "face": 7, "panel": 8}`). There are 4,470 panel boxes.
- Undocumented classes 0 (×2) and 3 (×1) are ignored.
- **Coordinates are absolute top-left pixel corners of the page image.** The annotation tool (`tool/main.py`) stores `int(canvas_xy / ratio)` for the min/max corners.
- 0 panel boxes are inverted or out of bounds. The 2 inverted boxes are a character box and a face box.
- **Image matching:**
  - Ben Webster F-01 and G-01 exist as both `.jpg` and a 4× `.png`. The converter picks the smallest image that contains every box, which is the `.jpg`.
  - Atomic Attack GT `no5_` matches image `no.5_` by a dot-insensitive fallback.
  - No page has a non-identity EXIF orientation.

### 7.2 Differences from our labelling rules
Our rules: one tight rectangle per panel, edges within 0.6% of the page snapped to the page edge, captions inside a panel are not separate panels, titles over the margins are excluded, non-panel pages have 0 boxes, and a borderless splash is one full-page box.

| # | Finding | Evidence | Effect | Handling |
|---|---|---|---|---|
| D1 | **Some pages have no panel boxes at all although they have panels** (annotation omissions) | 6 pages: Adventures Into Darkness #5024 (7 framed panels, 25 character boxes, 0 panels); Blazing 01_32 Jun-Gal and Dynamic Comics p11 (framed lower or inset panels); Wash Tubbs 19430819-21, 19430909-11, 19430913-15 (strip pages, about 12 panels each) | As negatives, these would teach "panel = background" and score correct detections as false positives | **Excluded** (`missing_panels`) |
| D2 | **Story-opening splash pages are inconsistent** | 10 splash pages (framed, plus 1 borderless) have no box: Airboy scan03/16/30, All Humor 39, Blazing 03/18/44, Dynamic Comics 19, Exposed 002/024. 8 others are boxed, e.g. Dynamic Comics p33/p34, where the outer splash box contains the inset panels. | Our rule boxes a splash | **Excluded** (`unboxed_splash`); the boxed splashes are kept |
| D3 | **Unframed art regions are not boxed** (portrait vignettes, title headers, open splash tops) | 71 pages have a character box centred outside every panel (`characters_outside_panels`). 48 of 52 **48 Famous Americans** pages (a **test** book) have an unboxed portrait vignette at the top left. Also The Berrys title strips and Abbott and Costello p003 | Detections of these regions count as false positives against DCM772. Concentrated in the test set (51 of 71). | Kept, flagged per page. Report test metrics with and without flagged pages; the owner audit checks them. |
| D4 | Ambiguous non-story pages | 8 pages: text stories with framed illustrations, puzzle pages, a framed house ad, one-page feature pages | Neither rule set settles them | **Excluded** (`ambiguous`) |
| D5 | Tightness: consistent | Over 3,422 measured edges, the frame line lies a median of **0.18% of page height inside** the box edge; 70% are within ±0.3%. Adjacent boxes overlap slightly across narrow gutters: 384 overlapping pairs, median overlap 1.4% of the smaller box. | Matches our tight-rectangle rule, with a box roughly a frame-line width larger | None |
| D6 | Bleeds: rare, not snapped | Only 42 of 4,470 panels are within 0.6% of the page edge; 2 touch it. Golden Age scans include the paper margin. | Negligible | Not snapped. The converter keeps DCM772 geometry. |
| D7 | Captions and titles: consistent | Captions inside frames lie inside panel boxes. Caption columns, strip headers ("WASH TUBBS … By Leslie Turner") and logos outside frames are not boxed. | None | None |
| D8 | Box order is annotation order, not reading order | e.g. Abbott and Costello p005 boxes 28, 30, 29 … | DCM772 cannot score reading order | Detection metrics only |

The other 78 panel-less pages (covers, ads, text, songs, poems, a photographed index card) are true non-panel pages and are kept as background images. The review is in `~/panel-reader-eval/datasets/dcm772/splits/page-review-v1.json` (sha256 `27e4eb01…b51c`); the converter refuses to run if any panel-less page is unreviewed.

**Leakage checks:**
- 0 byte-identical pages across groups.
- A 256-bit dHash over all 748 kept pages found no cross-group pair closer than 69/256 bits, so there are no near-duplicates.
- DCM772 × Comiman has 0 shared books (p3w2).

**Not checked:**
- Partial omissions on pages that do have panel boxes, beyond the D3 flag and the 52 viewed test overlays.
- Train and valid pages were not viewed one by one.
- There is no inter-annotator measurement.
