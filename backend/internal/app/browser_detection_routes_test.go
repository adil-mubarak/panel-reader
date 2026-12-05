package app

import (
	"bytes"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestSubmitBrowserDetectionPersistsAllowlistedMangaCandidates(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "rtl")
	request := validBrowserDetectionRequest()
	request.Candidates = []browserDetectionCandidate{
		{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8},
		{X: .6, Y: .1, Width: .3, Height: .3, Confidence: .9},
	}
	response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", request)
	if response.Code != http.StatusOK {
		t.Fatalf("browser detection status = %d, body = %s", response.Code, response.Body.String())
	}
	var result framesResponse
	if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	if result.Revision != 1 || len(result.Frames) != 2 || result.Frames[0].X != .6 || result.Frames[1].X != .1 {
		t.Fatalf("browser detection response = %#v", result)
	}
	for i, frame := range result.Frames {
		if frame.Order != i+1 || frame.Source != "detected" || frame.ModelVersion != browserDetectionModelVersion || frame.FrameType != "panel" || frame.ShapeType != "rectangle" {
			t.Fatalf("frame %d metadata = %#v", i, frame)
		}
	}
	if result.DetectionReport.AICandidateCount != 2 || result.DetectionReport.PanelCount != 2 {
		t.Fatalf("detection report = %#v", result.DetectionReport)
	}
	reloaded := httptest.NewRecorder()
	a.Handler().ServeHTTP(reloaded, newLocalRequest(http.MethodGet, "/api/v1/comics/browser-test/pages", nil))
	if reloaded.Code != http.StatusOK {
		t.Fatalf("reload pages status = %d, body = %s", reloaded.Code, reloaded.Body.String())
	}
	var pages []Page
	if err := json.Unmarshal(reloaded.Body.Bytes(), &pages); err != nil {
		t.Fatal(err)
	}
	if len(pages) != 1 || !pages[0].FrameSetupComplete {
		t.Fatalf("reloaded page setup state = %#v", pages)
	}
	var revision int
	var reviewStatus string
	var reportJSON string
	if err := a.db.QueryRow(`SELECT revision,review_status,detection_report_json FROM pages WHERE comic_id='browser-test' AND number=1`).Scan(&revision, &reviewStatus, &reportJSON); err != nil {
		t.Fatal(err)
	}
	var persistedReport DetectionReport
	if err := json.Unmarshal([]byte(reportJSON), &persistedReport); err != nil {
		t.Fatal(err)
	}
	if revision != 1 || persistedReport.AICandidateCount != 2 || reviewStatus != reviewStatusForReport(persistedReport) {
		t.Fatalf("persisted revision/review/report = %d/%q/%#v", revision, reviewStatus, persistedReport)
	}
}

func TestSubmitBrowserDetectionAcceptsCandidateLimit(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	request := validBrowserDetectionRequest()
	request.Candidates = make([]browserDetectionCandidate, browserDetectionMaxCandidates)
	for i := range request.Candidates {
		request.Candidates[i] = browserDetectionCandidate{X: .1, Y: .1, Width: .2, Height: .2, Confidence: .5}
	}
	response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", request)
	if response.Code != http.StatusOK {
		t.Fatalf("candidate limit status = %d, body = %s", response.Code, response.Body.String())
	}
	var result framesResponse
	if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	if len(result.Frames) != browserDetectionMaxCandidates {
		t.Fatalf("frame count = %d, want %d", len(result.Frames), browserDetectionMaxCandidates)
	}
}

func TestSubmitBrowserDetectionEmptyResultPreservesExistingFrames(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	request := validBrowserDetectionRequest()
	response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", request)
	if response.Code != http.StatusConflict {
		t.Fatalf("empty result status = %d, body = %s", response.Code, response.Body.String())
	}
	var body struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body.Error.Code != "empty_candidates" {
		t.Fatalf("error code = %q, want empty_candidates", body.Error.Code)
	}
	var revision, count int
	var source string
	var x, y, width, height float64
	if err := a.db.QueryRow(`SELECT pg.revision,COUNT(p.id),MIN(p.source),MIN(p.x),MIN(p.y),MIN(p.width),MIN(p.height) FROM pages pg LEFT JOIN panels p ON p.page_id=pg.id WHERE pg.comic_id='browser-test' AND pg.number=1 GROUP BY pg.id`).Scan(&revision, &count, &source, &x, &y, &width, &height); err != nil {
		t.Fatal(err)
	}
	if revision != 0 || count != 1 || source != "detected" || x != .1 || y != .1 || width != .2 || height != .2 {
		t.Fatalf("empty result changed stored frame/revision: revision=%d count=%d source=%q geometry=(%v,%v,%v,%v)", revision, count, source, x, y, width, height)
	}
}

func TestSubmitBrowserDetectionAllowsEmptyResultWithoutExistingFrames(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	if _, err := a.db.Exec(`DELETE FROM panels WHERE page_id=(SELECT id FROM pages WHERE comic_id='browser-test' AND number=1)`); err != nil {
		t.Fatal(err)
	}
	response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", validBrowserDetectionRequest())
	if response.Code != http.StatusOK {
		t.Fatalf("empty result on empty page status = %d, body = %s", response.Code, response.Body.String())
	}
	var result framesResponse
	if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	if result.Revision != 1 || len(result.Frames) != 0 || !containsWarning(result.DetectionReport.Warnings, "no_panels") {
		t.Fatalf("empty detection result = %#v", result)
	}
}

func TestSubmitBrowserDetectionRejectsInvalidMetadataAndCandidates(t *testing.T) {
	tests := []struct {
		name   string
		mutate func(*browserDetectionRequest)
	}{
		{name: "model id", mutate: func(r *browserDetectionRequest) { r.ModelID = "other/model" }},
		{name: "model revision", mutate: func(r *browserDetectionRequest) { r.ModelRevision = "latest" }},
		{name: "model digest", mutate: func(r *browserDetectionRequest) { r.ModelSHA256 = strings.ToUpper(r.ModelSHA256) }},
		{name: "coordinate space", mutate: func(r *browserDetectionRequest) { r.CoordinateSpace = "image_pixels" }},
		{name: "image dimensions", mutate: func(r *browserDetectionRequest) { r.ImageWidth++ }},
		{name: "out of bounds", mutate: func(r *browserDetectionRequest) { r.Candidates[0].X = 1.1 }},
		{name: "non-positive geometry", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Width = 0 }},
		{name: "confidence", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Confidence = 1.01 }},
		{name: "missing candidates", mutate: func(r *browserDetectionRequest) { r.Candidates = nil }},
		{name: "too many candidates", mutate: func(r *browserDetectionRequest) {
			r.Candidates = make([]browserDetectionCandidate, browserDetectionMaxCandidates+1)
		}},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			request := validBrowserDetectionRequest()
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			test.mutate(&request)
			response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", request)
			if response.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			var revision int
			var source, modelVersion string
			if err := a.db.QueryRow(`SELECT pg.revision,p.source,p.model_version FROM pages pg JOIN panels p ON p.page_id=pg.id WHERE pg.comic_id='browser-test'`).Scan(&revision, &source, &modelVersion); err != nil {
				t.Fatal(err)
			}
			if revision != 0 || source != "detected" || modelVersion != "" {
				t.Fatalf("invalid request changed stored state: revision=%d source=%q modelVersion=%q", revision, source, modelVersion)
			}
		})
	}
}

func TestSubmitBrowserDetectionRejectsNonFiniteJSONNumber(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	body := `{"revision":0,"imageWidth":800,"imageHeight":1200,"coordinateSpace":"normalized_page","modelId":"forkger/manga-panel-rfdetr","modelRevision":"0f3e11d","modelSha256":"38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29","candidates":[{"x":1e999,"y":0,"width":0.5,"height":0.5,"confidence":0.9}]}`
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/pages/1/browser-detection", strings.NewReader(body)))
	if response.Code != http.StatusBadRequest {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
}

func TestSubmitBrowserDetectionRequiresMangaAndMatchingRevision(t *testing.T) {
	tests := []struct {
		name        string
		contentType string
		revision    int
		wantStatus  int
		wantCode    string
	}{
		{name: "non-manga", contentType: "comic", revision: 0, wantStatus: http.StatusBadRequest, wantCode: "invalid_content_type"},
		{name: "revision conflict", contentType: "manga", revision: 1, wantStatus: http.StatusConflict, wantCode: "revision_conflict"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, test.contentType, "ltr")
			request := validBrowserDetectionRequest()
			request.Revision = test.revision
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			response := submitBrowserDetectionRequest(t, a, "/api/v1/comics/browser-test/pages/1/browser-detection", request)
			if response.Code != test.wantStatus {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			var body struct {
				Error struct {
					Code string `json:"code"`
				} `json:"error"`
			}
			if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			if body.Error.Code != test.wantCode {
				t.Fatalf("error code = %q, want %q", body.Error.Code, test.wantCode)
			}
		})
	}
}

func TestSubmitBrowserDetectionProtectsManualFramesUnlessReset(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	if _, err := a.db.Exec(`UPDATE panels SET source='manual' WHERE page_id=(SELECT id FROM pages WHERE comic_id='browser-test' AND number=1)`); err != nil {
		t.Fatal(err)
	}
	request := validBrowserDetectionRequest()
	request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
	path := "/api/v1/comics/browser-test/pages/1/browser-detection"
	blocked := submitBrowserDetectionRequest(t, a, path, request)
	if blocked.Code != http.StatusConflict {
		t.Fatalf("manual frame status = %d, body = %s", blocked.Code, blocked.Body.String())
	}
	var revision int
	var source string
	if err := a.db.QueryRow(`SELECT pg.revision,p.source FROM pages pg JOIN panels p ON p.page_id=pg.id WHERE pg.comic_id='browser-test' AND pg.number=1`).Scan(&revision, &source); err != nil {
		t.Fatal(err)
	}
	if revision != 0 || source != "manual" {
		t.Fatalf("blocked request changed state: revision=%d source=%q", revision, source)
	}

	reset := submitBrowserDetectionRequest(t, a, path+"?reset=true", request)
	if reset.Code != http.StatusOK {
		t.Fatalf("reset status = %d, body = %s", reset.Code, reset.Body.String())
	}
	if err := a.db.QueryRow(`SELECT pg.revision,p.source FROM pages pg JOIN panels p ON p.page_id=pg.id WHERE pg.comic_id='browser-test' AND pg.number=1`).Scan(&revision, &source); err != nil {
		t.Fatal(err)
	}
	if revision != 1 || source != "detected" {
		t.Fatalf("reset state = revision %d, source %q", revision, source)
	}
}

func validBrowserDetectionRequest() browserDetectionRequest {
	return browserDetectionRequest{
		Revision:        0,
		ImageWidth:      800,
		ImageHeight:     1200,
		CoordinateSpace: "normalized_page",
		ModelID:         browserDetectionModelID,
		ModelRevision:   browserDetectionModelRevision,
		ModelSHA256:     browserDetectionModelSHA256,
		Candidates:      []browserDetectionCandidate{},
	}
}

func newBrowserDetectionTestApp(t *testing.T, contentType, direction string) *App {
	t.Helper()
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db")}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	// The route reads the stored file's header (orientation, color model), so
	// back the page with a header-only PNG of the stored size.
	imagePath := filepath.Join(storage, "comics", "browser-test", "pages", "0001.png")
	if err := os.MkdirAll(filepath.Dir(imagePath), 0o750); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(imagePath, headerOnlyPNG(800, 1200), 0o600); err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC().Format(time.RFC3339Nano)
	if _, err := a.db.Exec(`INSERT INTO comics(id,title,status,page_count,created_at,content_type,reading_direction) VALUES('browser-test','Test','ready',1,?,?,?); INSERT INTO pages(comic_id,number,image_path,width,height,media_type) VALUES('browser-test',1,'comics/browser-test/pages/0001.png',800,1200,'image/png')`, now, contentType, direction); err != nil {
		t.Fatal(err)
	}
	var pageID int64
	if err := a.db.QueryRow(`SELECT id FROM pages WHERE comic_id='browser-test' AND number=1`).Scan(&pageID); err != nil {
		t.Fatal(err)
	}
	frame := defaultFrame(1)
	frame.X, frame.Y, frame.Width, frame.Height = .1, .1, .2, .2
	if err := insertFrame(t.Context(), a.db, pageID, &frame); err != nil {
		t.Fatal(err)
	}
	return a
}

func submitBrowserDetectionRequest(t *testing.T, a *App, path string, request browserDetectionRequest) *httptest.ResponseRecorder {
	t.Helper()
	body, err := json.Marshal(request)
	if err != nil {
		t.Fatal(err)
	}
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, path, bytes.NewReader(body)))
	return response
}
