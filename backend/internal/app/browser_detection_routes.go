package app

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"

	"github.com/go-chi/chi/v5"
)

const (
	browserDetectionModelID       = "forkger/manga-panel-rfdetr"
	browserDetectionModelRevision = "0f3e11d"
	browserDetectionModelSHA256   = "38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29"
	browserDetectionModelVersion  = "browser/" + browserDetectionModelID + "@" + browserDetectionModelRevision + "+sha256:" + browserDetectionModelSHA256
	// browserDetectionMaxCandidates is the hard request cap; each registry entry
	// may lower it with its own MaxCandidates.
	browserDetectionMaxCandidates = 300
	// browserDetectionMinConfidence is the manga-b1 entry's floor and matches its
	// manifest/decoder panel threshold; the browser decoder never emits
	// candidates below it. Other entries carry their own floor.
	browserDetectionMinConfidence = 0.4
	// browserDetectionMinSidePixels is the smallest accepted candidate side, in
	// stored page pixels.
	browserDetectionMinSidePixels = 1.0
	// browserDetectionMaxAspect is the largest accepted max(w/h, h/w) of the
	// stored page; wider or taller pages would be stretched too far by the
	// square model input.
	browserDetectionMaxAspect = 2.0
)

type browserDetectionCandidate struct {
	X          float64 `json:"x"`
	Y          float64 `json:"y"`
	Width      float64 `json:"width"`
	Height     float64 `json:"height"`
	Confidence float64 `json:"confidence"`
}

type browserDetectionRequest struct {
	Revision        int                         `json:"revision"`
	ImageWidth      int                         `json:"imageWidth"`
	ImageHeight     int                         `json:"imageHeight"`
	CoordinateSpace string                      `json:"coordinateSpace"`
	ModelID         string                      `json:"modelId"`
	ModelRevision   string                      `json:"modelRevision"`
	ModelSHA256     string                      `json:"modelSha256"`
	Candidates      []browserDetectionCandidate `json:"candidates"`
}

// decodeStrict decodes exactly one JSON object with no unknown fields. Custom
// UnmarshalJSON methods do not inherit the caller's DisallowUnknownFields, so
// the request types below enforce it themselves.
func decodeStrict(data []byte, target any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(target); err != nil {
		return err
	}
	if decoder.Decode(&struct{}{}) != io.EOF {
		return errors.New("unexpected trailing JSON")
	}
	return nil
}

var errMissingBrowserDetectionField = errors.New("browser detection field is missing or null")

// UnmarshalJSON requires every candidate key, so an omitted confidence or
// coordinate is rejected instead of silently becoming zero.
func (c *browserDetectionCandidate) UnmarshalJSON(data []byte) error {
	var wire struct {
		X          *float64 `json:"x"`
		Y          *float64 `json:"y"`
		Width      *float64 `json:"width"`
		Height     *float64 `json:"height"`
		Confidence *float64 `json:"confidence"`
	}
	if err := decodeStrict(data, &wire); err != nil {
		return err
	}
	if wire.X == nil || wire.Y == nil || wire.Width == nil || wire.Height == nil || wire.Confidence == nil {
		return errMissingBrowserDetectionField
	}
	*c = browserDetectionCandidate{X: *wire.X, Y: *wire.Y, Width: *wire.Width, Height: *wire.Height, Confidence: *wire.Confidence}
	return nil
}

// UnmarshalJSON requires every top-level key of the approved request body.
func (r *browserDetectionRequest) UnmarshalJSON(data []byte) error {
	var wire struct {
		Revision        *int                         `json:"revision"`
		ImageWidth      *int                         `json:"imageWidth"`
		ImageHeight     *int                         `json:"imageHeight"`
		CoordinateSpace *string                      `json:"coordinateSpace"`
		ModelID         *string                      `json:"modelId"`
		ModelRevision   *string                      `json:"modelRevision"`
		ModelSHA256     *string                      `json:"modelSha256"`
		Candidates      *[]browserDetectionCandidate `json:"candidates"`
	}
	if err := decodeStrict(data, &wire); err != nil {
		return err
	}
	if wire.Revision == nil || wire.ImageWidth == nil || wire.ImageHeight == nil || wire.CoordinateSpace == nil ||
		wire.ModelID == nil || wire.ModelRevision == nil || wire.ModelSHA256 == nil || wire.Candidates == nil || *wire.Candidates == nil {
		return errMissingBrowserDetectionField
	}
	*r = browserDetectionRequest{
		Revision: *wire.Revision, ImageWidth: *wire.ImageWidth, ImageHeight: *wire.ImageHeight, CoordinateSpace: *wire.CoordinateSpace,
		ModelID: *wire.ModelID, ModelRevision: *wire.ModelRevision, ModelSHA256: *wire.ModelSHA256, Candidates: *wire.Candidates,
	}
	return nil
}

func (a *App) submitBrowserDetection(w http.ResponseWriter, r *http.Request) {
	number, err := strconv.Atoi(chi.URLParam(r, "pageNumber"))
	if err != nil || number < 1 {
		writeError(w, http.StatusBadRequest, "invalid_page", "Page number is invalid.")
		return
	}

	var request browserDetectionRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil || decoder.Decode(&struct{}{}) != io.EOF {
		writeError(w, http.StatusBadRequest, "invalid_detection", "A revision, image dimensions, coordinate space, model identity, and candidates are required.")
		return
	}
	model, known := lookupBrowserModel(request.ModelID, request.ModelRevision, request.ModelSHA256)
	if request.Revision < 0 || request.ImageWidth <= 0 || request.ImageHeight <= 0 || request.CoordinateSpace != "normalized_page" ||
		!known || request.Candidates == nil || len(request.Candidates) > min(model.MaxCandidates, browserDetectionMaxCandidates) {
		writeError(w, http.StatusBadRequest, "invalid_detection", "Browser detection metadata or candidate count is invalid.")
		return
	}
	for _, candidate := range request.Candidates {
		if !finite(candidate.X, candidate.Y, candidate.Width, candidate.Height, candidate.Confidence) ||
			candidate.X < 0 || candidate.Y < 0 || candidate.Width <= 0 || candidate.Height <= 0 ||
			candidate.X+candidate.Width > 1 || candidate.Y+candidate.Height > 1 ||
			candidate.Confidence < model.MinConfidence || candidate.Confidence > 1 ||
			candidate.Width*float64(request.ImageWidth) < browserDetectionMinSidePixels || candidate.Height*float64(request.ImageHeight) < browserDetectionMinSidePixels {
			writeError(w, http.StatusBadRequest, "invalid_detection", "Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between "+
				strconv.FormatFloat(model.MinConfidence, 'f', -1, 64)+" and 1.")
			return
		}
	}

	tx, err := a.db.BeginTx(r.Context(), nil)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detections.")
		return
	}
	defer tx.Rollback()

	var pageID int64
	var revision, width, height int
	var contentType, direction, imagePath string
	err = tx.QueryRowContext(r.Context(), `SELECT p.id,p.revision,p.width,p.height,p.image_path,c.content_type,c.reading_direction FROM pages p JOIN comics c ON c.id=p.comic_id WHERE p.comic_id=? AND p.number=?`, chi.URLParam(r, "comicID"), number).
		Scan(&pageID, &revision, &width, &height, &imagePath, &contentType, &direction)
	if errors.Is(err, sql.ErrNoRows) {
		writeError(w, http.StatusNotFound, "not_found", "Page not found.")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not load page.")
		return
	}
	// The stored content type gates the model: a page may only receive frames
	// from an entry that lists its type, checked before any write.
	if !model.supportsContentType(contentType) {
		writeError(w, http.StatusBadRequest, "invalid_content_type", "This browser model does not support "+contentType+" pages.")
		return
	}
	if !a.checkBrowserInferencePage(w, imagePath, width, height) {
		return
	}
	if request.ImageWidth != width || request.ImageHeight != height {
		writeError(w, http.StatusBadRequest, "image_dimensions_mismatch", "Submitted image dimensions do not match the stored page.")
		return
	}
	if request.Revision != revision {
		writeError(w, http.StatusConflict, "revision_conflict", "Frames have changed; reload the latest revision.")
		return
	}

	var existingFrames, manual int
	err = tx.QueryRowContext(r.Context(), `SELECT COUNT(*),COUNT(CASE WHEN source IN ('manual','manual_edited') THEN 1 END) FROM panels WHERE page_id=?`, pageID).Scan(&existingFrames, &manual)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not check existing frames.")
		return
	}
	if len(request.Candidates) == 0 && existingFrames > 0 {
		writeError(w, http.StatusConflict, "empty_candidates", "An empty browser detection result cannot replace existing frames.")
		return
	}
	if manual > 0 && !queryReset(r) {
		writeError(w, http.StatusConflict, "manual_frames", "Page contains manual or manually edited frames; use reset=true to replace them.")
		return
	}

	frames := make([]Panel, len(request.Candidates))
	for i, candidate := range request.Candidates {
		frame := defaultFrame(i + 1)
		frame.X, frame.Y, frame.Width, frame.Height = candidate.X, candidate.Y, candidate.Width, candidate.Height
		frame.Confidence, frame.ModelVersion = candidate.Confidence, model.ModelVersion()
		frames[i] = frame
	}
	sortDetectedPanels(frames, direction)

	if _, err = tx.ExecContext(r.Context(), `DELETE FROM panels WHERE page_id=?`, pageID); err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detections.")
		return
	}
	for i := range frames {
		frames[i].ID = 0
		if err = insertFrame(r.Context(), tx, pageID, &frames[i]); err != nil {
			writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detections.")
			return
		}
	}
	report := buildDetectionReport(frames)
	reportJSON, err := json.Marshal(report)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detection report.")
		return
	}
	if _, err = tx.ExecContext(r.Context(), `UPDATE pages SET revision=revision+1,frame_setup_complete=1,review_status=?,detection_report_json=? WHERE id=?`, reviewStatusForReport(report), reportJSON, pageID); err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detection report.")
		return
	}
	if err = tx.Commit(); err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not save browser detections.")
		return
	}
	writeJSON(w, http.StatusOK, framesResponse{Revision: revision + 1, Frames: frames, ReviewStatus: reviewStatusForReport(report), DetectionReport: report})
}

// checkBrowserInferencePage applies the browser-inference raster rules to the
// stored page and writes a 422 (or 500 for unreadable storage) when the page is
// not eligible. Stored dimensions are trusted; the file is read for EXIF
// orientation and color model because neither is recorded at import.
func (a *App) checkBrowserInferencePage(w http.ResponseWriter, imagePath string, width, height int) bool {
	if width <= 0 || height <= 0 || float64(max(width, height))/float64(min(width, height)) > browserDetectionMaxAspect {
		writeError(w, http.StatusUnprocessableEntity, "unsupported_aspect", "On-device detection supports pages up to a 2:1 aspect ratio; use server detection for this page.")
		return false
	}
	path, err := a.safeStoredPath(imagePath)
	if err == nil {
		err = checkBrowserInferencePageFile(path)
	}
	switch {
	case err == nil:
		return true
	case errors.Is(err, errUnsupportedOrientation), errors.Is(err, errOrientationUnverifiable):
		writeError(w, http.StatusUnprocessableEntity, "unsupported_orientation", "On-device detection does not support rotated or flipped pages (EXIF orientation); use server detection for this page.")
	case errors.Is(err, errUnsupportedColorModel):
		writeError(w, http.StatusUnprocessableEntity, "unsupported_color_model", "On-device detection does not support CMYK pages; use server detection for this page.")
	default:
		a.logger.Error("browser detection page check failed", "error", err)
		writeError(w, http.StatusInternalServerError, "storage_error", "Could not read the stored page image.")
	}
	return false
}
