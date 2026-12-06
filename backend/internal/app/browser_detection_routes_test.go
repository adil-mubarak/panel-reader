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

// browserDetectionRequestFor returns a valid empty request carrying a pinned
// entry's identity triple.
func browserDetectionRequestFor(model browserModel) browserDetectionRequest {
	request := validBrowserDetectionRequest()
	request.ModelID, request.ModelRevision, request.ModelSHA256 = model.ModelID, model.Revision, model.SHA256
	return request
}

func browserErrorBody(t *testing.T, response *httptest.ResponseRecorder) (code, message string) {
	t.Helper()
	var body struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
		} `json:"error"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
		t.Fatalf("error body is not JSON: %v (%s)", err, response.Body.String())
	}
	return body.Error.Code, body.Error.Message
}

func TestSubmitBrowserDetectionPersistsComicModelCandidatesInReadingOrder(t *testing.T) {
	comic := browserModelByKey(t, "comic-c1")
	a := newBrowserDetectionTestApp(t, "comic", "ltr")
	request := browserDetectionRequestFor(comic)
	// Submitted out of reading order: bottom row first, right panel before left.
	request.Candidates = []browserDetectionCandidate{
		{X: .1, Y: .6, Width: .8, Height: .3, Confidence: .7},
		{X: .55, Y: .1, Width: .35, Height: .4, Confidence: .95},
		{X: .1, Y: .1, Width: .35, Height: .4, Confidence: .61},
	}
	response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
	if response.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
	var result framesResponse
	if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	wantX := []float64{.1, .55, .1}
	wantY := []float64{.1, .1, .6}
	if result.Revision != 1 || len(result.Frames) != len(wantX) {
		t.Fatalf("response = %#v", result)
	}
	for i, frame := range result.Frames {
		if frame.X != wantX[i] || frame.Y != wantY[i] || frame.Order != i+1 {
			t.Errorf("frame %d at (%v, %v) order %d; want (%v, %v) order %d", i, frame.X, frame.Y, frame.Order, wantX[i], wantY[i], i+1)
		}
		if frame.ModelVersion != comic.ModelVersion() || frame.Source != "detected" || frame.ShapeType != "rectangle" || frame.FrameType != "panel" {
			t.Errorf("frame %d metadata = %#v", i, frame)
		}
	}
	if state := loadBrowserPageState(t, a); state.Revision != 1 || state.FrameCount != 3 ||
		state.Versions != strings.Join([]string{comic.ModelVersion(), comic.ModelVersion(), comic.ModelVersion()}, ",") {
		t.Fatalf("persisted state = %#v", state)
	}
}

func TestSubmitBrowserDetectionGatesModelByStoredContentType(t *testing.T) {
	manga := browserModelByKey(t, "manga-b1")
	comic := browserModelByKey(t, "comic-c1")
	tests := []struct {
		name        string
		model       browserModel
		contentType string
	}{
		{"comic model on manga page", comic, "manga"},
		{"comic model on webtoon page", comic, "webtoon"},
		{"manga model on comic page", manga, "comic"},
		{"manga model on webtoon page", manga, "webtoon"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, test.contentType, "ltr")
			before := loadBrowserPageState(t, a)
			request := browserDetectionRequestFor(test.model)
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			code, message := browserErrorBody(t, response)
			if response.Code != http.StatusBadRequest || code != "invalid_content_type" {
				t.Fatalf("status = %d, body = %s; want 400 invalid_content_type", response.Code, response.Body.String())
			}
			if want := "This browser model does not support " + test.contentType + " pages."; message != want {
				t.Errorf("message = %q, want %q", message, want)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected request changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionAppliesPerModelConfidenceFloor(t *testing.T) {
	manga := browserModelByKey(t, "manga-b1")
	comic := browserModelByKey(t, "comic-c1")
	const phase2Message = "Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between 0.4 and 1."
	tests := []struct {
		name        string
		model       browserModel
		contentType string
		confidence  float64
		wantMessage string // empty means accepted
	}{
		{"comic below floor", comic, "comic", .59, "Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between 0.6 and 1."},
		{"comic at floor", comic, "comic", .6, ""},
		{"comic manga floor no longer enough", comic, "comic", .4, "Candidates must be finite, within normalized page bounds, at least one page pixel per side, and have confidence between 0.6 and 1."},
		// The manga-b1 message is part of the Phase 2 400 body and must not change.
		{"manga below floor", manga, "manga", .39, phase2Message},
		{"manga at floor", manga, "manga", .4, ""},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, test.contentType, "ltr")
			before := loadBrowserPageState(t, a)
			request := browserDetectionRequestFor(test.model)
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: test.confidence}}
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if test.wantMessage == "" {
				if response.Code != http.StatusOK {
					t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
				}
				return
			}
			code, message := browserErrorBody(t, response)
			if response.Code != http.StatusBadRequest || code != "invalid_detection" || message != test.wantMessage {
				t.Fatalf("status = %d, body = %s; want 400 invalid_detection %q", response.Code, response.Body.String(), test.wantMessage)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected request changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionRejectsMixedIdentityTriples(t *testing.T) {
	manga := browserModelByKey(t, "manga-b1")
	comic := browserModelByKey(t, "comic-c1")
	tests := []struct {
		name   string
		mutate func(*browserDetectionRequest)
	}{
		{"comic id with manga digest", func(r *browserDetectionRequest) { r.ModelSHA256 = manga.SHA256 }},
		{"comic id with manga revision", func(r *browserDetectionRequest) { r.ModelRevision = manga.Revision }},
		{"manga id with comic revision and digest", func(r *browserDetectionRequest) { r.ModelID = manga.ModelID }},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "comic", "ltr")
			before := loadBrowserPageState(t, a)
			request := browserDetectionRequestFor(comic)
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			test.mutate(&request)
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if response.Code != http.StatusBadRequest || browserErrorCode(t, response) != "invalid_detection" {
				t.Fatalf("status = %d, body = %s; want 400 invalid_detection", response.Code, response.Body.String())
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected request changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionHonoursModelStatus(t *testing.T) {
	comic := browserModelByKey(t, "comic-c1")
	for _, test := range []struct {
		status   browserModelStatus
		wantCode int
	}{
		{browserModelDeprecated, http.StatusOK},
		{browserModelRevoked, http.StatusBadRequest},
	} {
		t.Run(string(test.status), func(t *testing.T) {
			model := comic
			model.Status = test.status
			withBrowserModels(t, []browserModel{browserModelByKey(t, "manga-b1"), model})
			a := newBrowserDetectionTestApp(t, "comic", "ltr")
			before := loadBrowserPageState(t, a)
			request := browserDetectionRequestFor(comic)
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if response.Code != test.wantCode {
				t.Fatalf("status = %d, body = %s; want %d", response.Code, response.Body.String(), test.wantCode)
			}
			if test.wantCode == http.StatusOK {
				if state := loadBrowserPageState(t, a); state.Versions != comic.ModelVersion() {
					t.Fatalf("deprecated model stored versions %q", state.Versions)
				}
				return
			}
			if browserErrorCode(t, response) != "invalid_detection" {
				t.Fatalf("body = %s; want invalid_detection", response.Body.String())
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("revoked identity changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionAppliesPerModelCandidateCap(t *testing.T) {
	comic := browserModelByKey(t, "comic-c1")
	capped := comic
	capped.MaxCandidates = 2
	withBrowserModels(t, []browserModel{capped})
	a := newBrowserDetectionTestApp(t, "comic", "ltr")
	request := browserDetectionRequestFor(comic)
	candidate := browserDetectionCandidate{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}
	request.Candidates = []browserDetectionCandidate{candidate, candidate, candidate}
	response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
	if response.Code != http.StatusBadRequest || browserErrorCode(t, response) != "invalid_detection" {
		t.Fatalf("status = %d, body = %s; want 400 invalid_detection", response.Code, response.Body.String())
	}
	request.Candidates = request.Candidates[:2]
	if response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request); response.Code != http.StatusOK {
		t.Fatalf("at-cap status = %d, body = %s", response.Code, response.Body.String())
	}
}

// The Phase 2 raster rules (aspect ≤ 2.0, EXIF orientation 1, no CMYK) apply
// unchanged to comic pages submitted with the comic model.
func TestSubmitBrowserDetectionEdgeRulesApplyToComicPages(t *testing.T) {
	comic := browserModelByKey(t, "comic-c1")
	baseline := readEdgeFixture(t, "baseline_rgb.jpg")
	cases := []struct {
		name          string
		contents      []byte
		width, height int
		wantCode      string
	}{
		{"baseline RGB JPEG", baseline, 1000, 1500, ""},
		{"orientation 6", readEdgeFixture(t, "exif_orientation_6.jpg"), 1500, 1000, "unsupported_orientation"},
		{"CMYK JPEG", readEdgeFixture(t, "cmyk.jpg"), 1000, 1500, "unsupported_color_model"},
		{"aspect exactly 2.0", headerOnlyPNG(1000, 2000), 1000, 2000, ""},
		{"aspect above 2.0", headerOnlyPNG(2001, 1000), 2001, 1000, "unsupported_aspect"},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			a := newEdgeRuleApp(t, test.contents, test.width, test.height)
			if _, err := a.db.Exec(`UPDATE comics SET content_type='comic',reading_direction='ltr' WHERE id='browser-test'`); err != nil {
				t.Fatal(err)
			}
			before := loadBrowserPageState(t, a)
			request := browserDetectionRequestFor(comic)
			request.ImageWidth, request.ImageHeight = test.width, test.height
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if test.wantCode == "" {
				if response.Code != http.StatusOK {
					t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
				}
				return
			}
			if response.Code != http.StatusUnprocessableEntity || browserErrorCode(t, response) != test.wantCode {
				t.Fatalf("status = %d, body = %s; want 422 %s", response.Code, response.Body.String(), test.wantCode)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected detection changed state: before %#v after %#v", before, after)
			}
		})
	}
}
