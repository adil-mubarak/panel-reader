package app

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/go-chi/chi/v5"
)

func (a *App) approvePage(w http.ResponseWriter, r *http.Request)   { a.setApproval(w, r, true) }
func (a *App) unapprovePage(w http.ResponseWriter, r *http.Request) { a.setApproval(w, r, false) }

func (a *App) setApproval(w http.ResponseWriter, r *http.Request, approve bool) {
	number, err := strconv.Atoi(chi.URLParam(r, "pageNumber"))
	if err != nil || number < 1 {
		writeError(w, 400, "invalid_page", "Page number is invalid.")
		return
	}
	var pageID int64
	var current, reportJSON string
	err = a.db.QueryRowContext(r.Context(), `SELECT id,review_status,detection_report_json FROM pages WHERE comic_id=? AND number=?`, chi.URLParam(r, "comicID"), number).Scan(&pageID, &current, &reportJSON)
	if errors.Is(err, sql.ErrNoRows) {
		writeError(w, 404, "not_found", "Page not found.")
		return
	}
	if err != nil {
		writeError(w, 500, "database_error", "Could not update page review status.")
		return
	}
	status := current
	if approve {
		var valid int
		err = a.db.QueryRowContext(r.Context(), `SELECT COUNT(*) FROM panels WHERE page_id=? AND is_enabled=1 AND ((shape_type='rectangle' AND width>0 AND height>0) OR (shape_type='polygon' AND json_array_length(polygon_json)>=3))`, pageID).Scan(&valid)
		if err == nil && valid == 0 {
			writeError(w, 400, "invalid_frames", "At least one enabled valid frame is required.")
			return
		}
		status = "approved"
	} else {
		var report DetectionReport
		_ = json.Unmarshal([]byte(reportJSON), &report)
		status = reviewStatusForReport(report)
		var manual int
		_ = a.db.QueryRowContext(r.Context(), `SELECT COUNT(*) FROM panels WHERE page_id=? AND source IN ('manual','manual_edited')`, pageID).Scan(&manual)
		if manual > 0 {
			status = "manually_corrected"
		}
	}
	if err == nil {
		_, err = a.db.ExecContext(r.Context(), `UPDATE pages SET review_status=? WHERE id=?`, status, pageID)
	}
	if err != nil {
		writeError(w, 500, "database_error", "Could not update page review status.")
		return
	}
	writeJSON(w, 200, map[string]any{"page": number, "reviewStatus": status})
}

type exportPage struct {
	ID                    int64
	Number, Width, Height int
	Revision              int
	Path, MediaType       string
	ReviewStatus          string
}

// Training export manifest v2 (docs/phases/phase-3/EVALUATION_METHODOLOGY_PROPOSAL.md,
// "Addendum: export contract"). v2 only adds keys; v1 keys, file names, the
// YOLO line format, and the COCO category are unchanged.
const (
	trainingExportSchemaVersion = 2
	trainingExportClassPolicy   = "panel-only/v1"
	skipReasonNoPanelFrames     = "no_panel_frames"
	skipReasonOrientation       = "exif_orientation"
)

func (a *App) trainingExport(w http.ResponseWriter, r *http.Request) {
	format := strings.ToLower(r.URL.Query().Get("format"))
	if format != "yolo" && format != "coco" {
		writeError(w, 400, "invalid_format", "format must be yolo or coco.")
		return
	}
	comicID := chi.URLParam(r, "comicID")
	// All pages are loaded because contentSha256 covers every page of the
	// comic; only approved pages are exported (owner decision 13).
	rows, err := a.db.QueryContext(r.Context(), `SELECT id,number,width,height,revision,image_path,media_type,review_status FROM pages WHERE comic_id=? ORDER BY number`, comicID)
	if err != nil {
		writeError(w, 500, "database_error", "Could not export training data.")
		return
	}
	var pages []exportPage
	approved := 0
	for rows.Next() {
		var p exportPage
		err = rows.Scan(&p.ID, &p.Number, &p.Width, &p.Height, &p.Revision, &p.Path, &p.MediaType, &p.ReviewStatus)
		pages = append(pages, p)
		if p.ReviewStatus == "approved" {
			approved++
		}
	}
	err = errors.Join(err, rows.Err(), rows.Close())
	if err != nil {
		writeError(w, 500, "database_error", "Could not export training data.")
		return
	}
	if approved == 0 {
		writeError(w, 404, "no_approved_pages", "No approved pages are available for export.")
		return
	}
	var title, contentType, direction string
	if err := a.db.QueryRowContext(r.Context(), `SELECT title,content_type,reading_direction FROM comics WHERE id=?`, comicID).Scan(&title, &contentType, &direction); err != nil {
		writeError(w, 500, "database_error", "Could not export training data.")
		return
	}
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s-%s-training.zip"`, comicID, format))
	zw := zip.NewWriter(w)
	manifest := map[string]any{
		"format": format, "comicId": comicID, "normalization": "coordinates are normalized to [0,1]",
		"schemaVersion": trainingExportSchemaVersion, "title": title, "contentType": contentType, "readingDirection": direction,
		"coordinateSpace": "normalized_page", "classPolicy": trainingExportClassPolicy,
	}
	err = a.writeTrainingExport(r.Context(), zw, format, pages, manifest)
	if closeErr := zw.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		// Headers are already sent. The missing manifest.json marks the ZIP as
		// incomplete for consumers.
		a.logger.Warn("training export interrupted", "error", err)
	}
}

// writeTrainingExport writes images, labels, and (for COCO) annotations.json,
// then manifest.json last. Any error stops the export before the manifest is
// written.
func (a *App) writeTrainingExport(ctx context.Context, zw *zip.Writer, format string, pages []exportPage, manifest map[string]any) error {
	manifestPages := []any{}
	skippedPages := []any{}
	cocoImages, cocoAnnotations := []map[string]any{}, []map[string]any{}
	annotationID := 1
	pageHashes := make(map[int]string, len(pages))
	for _, p := range pages {
		if p.ReviewStatus != "approved" {
			continue
		}
		frames, err := loadFrames(ctx, a.db, p.ID)
		if err != nil {
			return err
		}
		// Decision 12: only enabled panel frames become labels; other enabled
		// frames are counted by type. Disabled frames are ignored.
		var labelFrames []Panel
		excluded := map[string]int{}
		enabled := 0
		for _, f := range frames {
			if !f.IsEnabled {
				continue
			}
			enabled++
			if f.FrameType == "panel" {
				labelFrames = append(labelFrames, f)
			} else {
				excluded[f.FrameType]++
			}
		}

		path, err := a.safeStoredPath(p.Path)
		if err != nil {
			return err
		}
		imageName := fmt.Sprintf("images/page-%04d%s", p.Number, filepath.Ext(p.Path))
		var orientation int
		var skip map[string]any
		sum, err := withStoredPage(path, func(header []byte, rest io.Reader, hash io.Writer) error {
			orientation = pageOrientationFromHeader(header)
			switch {
			case orientation != 1:
				// Labels on EXIF-oriented pages are misaligned (Phase 2 backlog B1).
				skip = map[string]any{"page": p.Number, "reason": skipReasonOrientation, "orientation": orientation}
			case enabled > 0 && len(labelFrames) == 0:
				// Decision 14: non-panel-only pages are not negatives.
				skip = map[string]any{"page": p.Number, "reason": skipReasonNoPanelFrames, "excludedFrames": excluded}
			}
			var dst io.Writer = io.Discard
			if skip == nil {
				entry, err := zw.Create(imageName)
				if err != nil {
					return err
				}
				dst = entry
			}
			_, err := io.Copy(io.MultiWriter(dst, hash), io.MultiReader(bytes.NewReader(header), rest))
			return err
		})
		if err != nil {
			return err
		}
		pageHashes[p.Number] = sum
		if skip != nil {
			skippedPages = append(skippedPages, skip)
			continue
		}

		labels := make([]map[string]any, 0, len(labelFrames))
		for i, f := range labelFrames {
			labels = append(labels, map[string]any{"line": i + 1, "frameId": f.ID, "frameType": f.FrameType, "shapeType": f.ShapeType, "source": f.Source, "confidence": f.Confidence, "modelVersion": f.ModelVersion})
		}
		if format == "yolo" {
			lines := make([]string, 0, len(labelFrames))
			for _, f := range labelFrames {
				fields := []string{"0"}
				for _, pt := range framePolygon(f) {
					fields = append(fields, strconv.FormatFloat(pt.X, 'f', 6, 64), strconv.FormatFloat(pt.Y, 'f', 6, 64))
				}
				lines = append(lines, strings.Join(fields, " "))
			}
			entry, err := zw.Create(fmt.Sprintf("labels/page-%04d.txt", p.Number))
			if err != nil {
				return err
			}
			if _, err := io.WriteString(entry, strings.Join(lines, "\n")+"\n"); err != nil {
				return err
			}
		} else {
			cocoImages = append(cocoImages, map[string]any{"id": p.Number, "file_name": imageName, "width": p.Width, "height": p.Height, "sha256": sum, "orientation": orientation})
			for _, f := range labelFrames {
				pts := framePolygon(f)
				segmentation := make([]float64, 0, len(pts)*2)
				for _, pt := range pts {
					segmentation = append(segmentation, pt.X*float64(p.Width), pt.Y*float64(p.Height))
				}
				cocoAnnotations = append(cocoAnnotations, map[string]any{"id": annotationID, "image_id": p.Number, "category_id": 1, "segmentation": [][]float64{segmentation}, "bbox": []float64{f.X * float64(p.Width), f.Y * float64(p.Height), f.Width * float64(p.Width), f.Height * float64(p.Height)}, "area": frameArea(f) * float64(p.Width*p.Height), "iscrowd": 0, "attributes": map[string]any{"source": f.Source, "confidence": f.Confidence, "modelVersion": f.ModelVersion, "frameId": f.ID, "frameType": f.FrameType, "shapeType": f.ShapeType}})
				annotationID++
			}
		}
		manifestPages = append(manifestPages, map[string]any{
			"page": p.Number, "image": imageName, "width": p.Width, "height": p.Height,
			"sha256": sum, "reviewStatus": p.ReviewStatus, "revision": p.Revision, "mediaType": p.MediaType,
			"orientation": orientation, "excludedFrames": excluded, "labels": labels,
		})
	}

	// contentSha256 identifies the comic's page content, not just the export.
	content := sha256.New()
	for _, p := range pages {
		sum, ok := pageHashes[p.Number]
		if !ok {
			path, err := a.safeStoredPath(p.Path)
			if err != nil {
				return err
			}
			if sum, err = withStoredPage(path, func(header []byte, rest io.Reader, hash io.Writer) error {
				_, err := io.Copy(hash, io.MultiReader(bytes.NewReader(header), rest))
				return err
			}); err != nil {
				return err
			}
		}
		fmt.Fprintf(content, "%d:%s\n", p.Number, sum)
	}

	classes := map[string]string{"0": "panel"}
	if format == "coco" {
		classes = map[string]string{"1": "panel"}
		entry, err := zw.Create("annotations.json")
		if err != nil {
			return err
		}
		if err := json.NewEncoder(entry).Encode(map[string]any{
			"images": cocoImages, "annotations": cocoAnnotations,
			"categories": []map[string]any{{"id": 1, "name": "panel"}},
		}); err != nil {
			return err
		}
	}
	manifest["classes"] = classes
	manifest["contentSha256"] = hex.EncodeToString(content.Sum(nil))
	manifest["pages"] = manifestPages
	manifest["skippedPages"] = skippedPages
	entry, err := zw.Create("manifest.json")
	if err != nil {
		return err
	}
	return json.NewEncoder(entry).Encode(manifest)
}

// openExportPage opens stored pages for training export. Tests replace it to
// inject read errors that a regular file cannot produce.
var openExportPage = func(path string) (io.ReadCloser, error) { return os.Open(path) }

// withStoredPage opens a stored page, reads its leading header bytes (at most
// maxOrientationScanBytes), and calls use with the header, the rest of the
// file, and a SHA-256 writer. It returns the lowercase hex SHA-256 of what use
// wrote to the hash writer.
func withStoredPage(path string, use func(header []byte, rest io.Reader, hash io.Writer) error) (string, error) {
	file, err := openExportPage(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	header := make([]byte, maxOrientationScanBytes)
	n, err := io.ReadFull(file, header)
	if err != nil && !errors.Is(err, io.EOF) && !errors.Is(err, io.ErrUnexpectedEOF) {
		return "", err
	}
	hash := sha256.New()
	if err := use(header[:n], file, hash); err != nil {
		return "", err
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}

func framePolygon(f Panel) []Point {
	if f.ShapeType == "polygon" && len(f.Polygon) >= 3 {
		return f.Polygon
	}
	return []Point{{f.X, f.Y}, {f.X + f.Width, f.Y}, {f.X + f.Width, f.Y + f.Height}, {f.X, f.Y + f.Height}}
}
