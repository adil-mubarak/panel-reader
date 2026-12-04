package app

import (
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
	browserDetectionMaxCandidates = 300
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
	if request.Revision < 0 || request.ImageWidth <= 0 || request.ImageHeight <= 0 || request.CoordinateSpace != "normalized_page" ||
		request.ModelID != browserDetectionModelID || request.ModelRevision != browserDetectionModelRevision || request.ModelSHA256 != browserDetectionModelSHA256 ||
		request.Candidates == nil || len(request.Candidates) > browserDetectionMaxCandidates {
		writeError(w, http.StatusBadRequest, "invalid_detection", "Browser detection metadata or candidate count is invalid.")
		return
	}
	for _, candidate := range request.Candidates {
		if !finite(candidate.X, candidate.Y, candidate.Width, candidate.Height, candidate.Confidence) ||
			candidate.X < 0 || candidate.Y < 0 || candidate.Width <= 0 || candidate.Height <= 0 ||
			candidate.X+candidate.Width > 1 || candidate.Y+candidate.Height > 1 ||
			candidate.Confidence < 0 || candidate.Confidence > 1 {
			writeError(w, http.StatusBadRequest, "invalid_detection", "Candidate geometry and confidence must be finite and within normalized page bounds.")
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
	var contentType, direction string
	err = tx.QueryRowContext(r.Context(), `SELECT p.id,p.revision,p.width,p.height,c.content_type,c.reading_direction FROM pages p JOIN comics c ON c.id=p.comic_id WHERE p.comic_id=? AND p.number=?`, chi.URLParam(r, "comicID"), number).
		Scan(&pageID, &revision, &width, &height, &contentType, &direction)
	if errors.Is(err, sql.ErrNoRows) {
		writeError(w, http.StatusNotFound, "not_found", "Page not found.")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "database_error", "Could not load page.")
		return
	}
	if contentType != "manga" {
		writeError(w, http.StatusBadRequest, "invalid_content_type", "Browser detection is only supported for manga pages.")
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
		frame.Confidence, frame.ModelVersion = candidate.Confidence, browserDetectionModelVersion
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
