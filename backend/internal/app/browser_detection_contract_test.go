package app

import (
	"archive/zip"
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

const browserDetectionTestPath = "/api/v1/comics/browser-test/pages/1/browser-detection"

// browserPageState is the persisted state that a rejected browser-detection
// request must leave untouched.
type browserPageState struct {
	Revision, FrameCount, SetupComplete int
	ReviewStatus, Sources, Versions     string
}

func loadBrowserPageState(t *testing.T, a *App) browserPageState {
	t.Helper()
	var state browserPageState
	if err := a.db.QueryRow(`SELECT pg.revision,pg.frame_setup_complete,pg.review_status,COUNT(p.id),COALESCE(GROUP_CONCAT(p.source),''),COALESCE(GROUP_CONCAT(p.model_version),'') FROM pages pg LEFT JOIN panels p ON p.page_id=pg.id WHERE pg.comic_id='browser-test' AND pg.number=1 GROUP BY pg.id`).
		Scan(&state.Revision, &state.SetupComplete, &state.ReviewStatus, &state.FrameCount, &state.Sources, &state.Versions); err != nil {
		t.Fatal(err)
	}
	return state
}

func browserErrorCode(t *testing.T, response *httptest.ResponseRecorder) string {
	t.Helper()
	var body struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
		t.Fatalf("error body is not JSON: %v (%s)", err, response.Body.String())
	}
	return body.Error.Code
}

func postRawBrowserDetection(a *App, path, body string) *httptest.ResponseRecorder {
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, path, strings.NewReader(body)))
	return response
}

func validBrowserDetectionJSON(t *testing.T) string {
	t.Helper()
	request := validBrowserDetectionRequest()
	request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
	body, err := json.Marshal(request)
	if err != nil {
		t.Fatal(err)
	}
	return string(body)
}

func TestSubmitBrowserDetectionRejectsMalformedBodiesWithoutMutation(t *testing.T) {
	valid := validBrowserDetectionJSON(t)
	tests := []struct {
		name string
		body string
	}{
		{name: "empty body", body: ``},
		{name: "invalid json", body: `{"revision":0,`},
		{name: "json array", body: `[]`},
		{name: "json null", body: `null`},
		{name: "unknown top-level field", body: strings.Replace(valid, `"revision":0`, `"revision":0,"source":"manual"`, 1)},
		{name: "unknown candidate field", body: strings.Replace(valid, `"confidence":0.8`, `"confidence":0.8,"queryIndex":3`, 1)},
		{name: "polygon candidate field", body: strings.Replace(valid, `"confidence":0.8`, `"confidence":0.8,"polygon":[]`, 1)},
		{name: "trailing json value", body: valid + `{}`},
		{name: "string revision", body: strings.Replace(valid, `"revision":0`, `"revision":"0"`, 1)},
		{name: "fractional revision", body: strings.Replace(valid, `"revision":0`, `"revision":0.5`, 1)},
		{name: "string coordinate", body: strings.Replace(valid, `"x":0.1`, `"x":"0.1"`, 1)},
		{name: "null candidate", body: strings.Replace(valid, `"candidates":[`, `"candidates":[null,`, 1)},
		{name: "missing model identity", body: strings.Replace(valid, `"modelId":"forkger/manga-panel-rfdetr",`, ``, 1)},
		{name: "oversized body", body: strings.Replace(valid, `"revision":0`, `"revision":0`+strings.Repeat(" ", 1<<20), 1)},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			before := loadBrowserPageState(t, a)
			response := postRawBrowserDetection(a, browserDetectionTestPath, test.body)
			if response.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			if code := browserErrorCode(t, response); code != "invalid_detection" {
				t.Fatalf("error code = %q, want invalid_detection", code)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected body changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionRejectsBoundaryViolationsWithoutMutation(t *testing.T) {
	tests := []struct {
		name     string
		mutate   func(*browserDetectionRequest)
		wantCode string
	}{
		{name: "negative revision", mutate: func(r *browserDetectionRequest) { r.Revision = -1 }, wantCode: "invalid_detection"},
		{name: "zero width", mutate: func(r *browserDetectionRequest) { r.ImageWidth = 0 }, wantCode: "invalid_detection"},
		{name: "negative height", mutate: func(r *browserDetectionRequest) { r.ImageHeight = -1200 }, wantCode: "invalid_detection"},
		{name: "swapped dimensions", mutate: func(r *browserDetectionRequest) { r.ImageWidth, r.ImageHeight = r.ImageHeight, r.ImageWidth }, wantCode: "image_dimensions_mismatch"},
		{name: "empty coordinate space", mutate: func(r *browserDetectionRequest) { r.CoordinateSpace = "" }, wantCode: "invalid_detection"},
		{name: "short model digest", mutate: func(r *browserDetectionRequest) { r.ModelSHA256 = r.ModelSHA256[:12] }, wantCode: "invalid_detection"},
		{name: "full model revision", mutate: func(r *browserDetectionRequest) { r.ModelRevision = "0f3e11d3e14dc1cea57a19add50bc020247b5c7d" }, wantCode: "invalid_detection"},
		{name: "negative x", mutate: func(r *browserDetectionRequest) { r.Candidates[0].X = -.01 }, wantCode: "invalid_detection"},
		{name: "negative y", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Y = -.01 }, wantCode: "invalid_detection"},
		{name: "right edge overflow", mutate: func(r *browserDetectionRequest) { r.Candidates[0].X, r.Candidates[0].Width = .5, .5000001 }, wantCode: "invalid_detection"},
		{name: "bottom edge overflow", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Y, r.Candidates[0].Height = .9, .2 }, wantCode: "invalid_detection"},
		{name: "pixel coordinates", mutate: func(r *browserDetectionRequest) { r.Candidates[0].X, r.Candidates[0].Width = 10, 200 }, wantCode: "invalid_detection"},
		{name: "zero height", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Height = 0 }, wantCode: "invalid_detection"},
		{name: "negative width", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Width = -.1 }, wantCode: "invalid_detection"},
		{name: "negative confidence", mutate: func(r *browserDetectionRequest) { r.Candidates[0].Confidence = -.01 }, wantCode: "invalid_detection"},
		{name: "invalid later candidate", mutate: func(r *browserDetectionRequest) {
			r.Candidates = append(r.Candidates, browserDetectionCandidate{X: .2, Y: .2, Width: .9, Height: .1, Confidence: .5})
		}, wantCode: "invalid_detection"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			before := loadBrowserPageState(t, a)
			request := validBrowserDetectionRequest()
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .8}}
			test.mutate(&request)
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if response.Code != http.StatusBadRequest {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			if code := browserErrorCode(t, response); code != test.wantCode {
				t.Fatalf("error code = %q, want %q", code, test.wantCode)
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected request changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionAcceptsExactPageEdges(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	request := validBrowserDetectionRequest()
	request.Candidates = []browserDetectionCandidate{
		{X: 0, Y: 0, Width: 1, Height: 1, Confidence: browserDetectionMinConfidence},
		{X: .3, Y: .25, Width: .7, Height: .75, Confidence: 1},
	}
	response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
	if response.Code != http.StatusOK {
		t.Fatalf("edge candidates status = %d, body = %s", response.Code, response.Body.String())
	}
}

func TestSubmitBrowserDetectionRejectsUnknownPages(t *testing.T) {
	tests := []struct {
		name, path, wantCode string
		wantStatus           int
	}{
		{name: "zero page", path: "/api/v1/comics/browser-test/pages/0/browser-detection", wantStatus: http.StatusBadRequest, wantCode: "invalid_page"},
		{name: "non-numeric page", path: "/api/v1/comics/browser-test/pages/one/browser-detection", wantStatus: http.StatusBadRequest, wantCode: "invalid_page"},
		{name: "missing page", path: "/api/v1/comics/browser-test/pages/2/browser-detection", wantStatus: http.StatusNotFound, wantCode: "not_found"},
		{name: "missing comic", path: "/api/v1/comics/other/pages/1/browser-detection", wantStatus: http.StatusNotFound, wantCode: "not_found"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			response := postRawBrowserDetection(a, test.path, validBrowserDetectionJSON(t))
			if response.Code != test.wantStatus {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			if code := browserErrorCode(t, response); code != test.wantCode {
				t.Fatalf("error code = %q, want %q", code, test.wantCode)
			}
		})
	}
}

func TestSubmitBrowserDetectionRevisionAndManualFrameSemantics(t *testing.T) {
	candidates := []browserDetectionCandidate{{X: .5, Y: .1, Width: .4, Height: .4, Confidence: .7}}
	t.Run("stale revision after accepted submission", func(t *testing.T) {
		a := newBrowserDetectionTestApp(t, "manga", "ltr")
		request := validBrowserDetectionRequest()
		request.Candidates = candidates
		if first := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request); first.Code != http.StatusOK {
			t.Fatalf("first submission status = %d, body = %s", first.Code, first.Body.String())
		}
		before := loadBrowserPageState(t, a)
		request.Candidates = []browserDetectionCandidate{{X: 0, Y: 0, Width: .2, Height: .2, Confidence: .9}}
		stale := submitBrowserDetectionRequest(t, a, browserDetectionTestPath+"?reset=true", request)
		if stale.Code != http.StatusConflict || browserErrorCode(t, stale) != "revision_conflict" {
			t.Fatalf("stale submission status = %d, body = %s", stale.Code, stale.Body.String())
		}
		if after := loadBrowserPageState(t, a); after != before || after.Revision != 1 {
			t.Fatalf("stale submission changed state: before %#v after %#v", before, after)
		}
	})
	t.Run("stale revision is rejected before manual reset", func(t *testing.T) {
		a := newBrowserDetectionTestApp(t, "manga", "ltr")
		if _, err := a.db.Exec(`UPDATE panels SET source='manual'; UPDATE pages SET revision=4`); err != nil {
			t.Fatal(err)
		}
		before := loadBrowserPageState(t, a)
		request := validBrowserDetectionRequest()
		request.Revision, request.Candidates = 3, candidates
		response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath+"?reset=true", request)
		if response.Code != http.StatusConflict || browserErrorCode(t, response) != "revision_conflict" {
			t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
		}
		if after := loadBrowserPageState(t, a); after != before {
			t.Fatalf("stale reset changed state: before %#v after %#v", before, after)
		}
	})
	t.Run("manual_edited frames are protected", func(t *testing.T) {
		a := newBrowserDetectionTestApp(t, "manga", "ltr")
		pageID := browserTestPageID(t, a)
		extra := defaultFrame(2)
		extra.X, extra.Y, extra.Width, extra.Height = .5, .5, .2, .2
		if err := insertFrame(t.Context(), a.db, pageID, &extra); err != nil {
			t.Fatal(err)
		}
		if _, err := a.db.Exec(`UPDATE panels SET source='manual_edited' WHERE id=?`, extra.ID); err != nil {
			t.Fatal(err)
		}
		before := loadBrowserPageState(t, a)
		request := validBrowserDetectionRequest()
		request.Candidates = candidates
		for _, path := range []string{browserDetectionTestPath, browserDetectionTestPath + "?reset=false", browserDetectionTestPath + "?reset=1"} {
			response := submitBrowserDetectionRequest(t, a, path, request)
			if response.Code != http.StatusConflict || browserErrorCode(t, response) != "manual_frames" {
				t.Fatalf("%s status = %d, body = %s", path, response.Code, response.Body.String())
			}
		}
		if after := loadBrowserPageState(t, a); after != before || after.Sources != "detected,manual_edited" {
			t.Fatalf("blocked submission changed state: before %#v after %#v", before, after)
		}
		reset := submitBrowserDetectionRequest(t, a, browserDetectionTestPath+"?reset=TRUE", request)
		if reset.Code != http.StatusOK {
			t.Fatalf("reset status = %d, body = %s", reset.Code, reset.Body.String())
		}
		if after := loadBrowserPageState(t, a); after.Revision != 1 || after.FrameCount != 1 || after.Sources != "detected" || after.Versions != browserDetectionModelVersion {
			t.Fatalf("reset state = %#v", after)
		}
	})
	t.Run("empty result cannot clear manual frames even with reset", func(t *testing.T) {
		a := newBrowserDetectionTestApp(t, "manga", "ltr")
		if _, err := a.db.Exec(`UPDATE panels SET source='manual'`); err != nil {
			t.Fatal(err)
		}
		before := loadBrowserPageState(t, a)
		response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath+"?reset=true", validBrowserDetectionRequest())
		if response.Code != http.StatusConflict || browserErrorCode(t, response) != "empty_candidates" {
			t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
		}
		if after := loadBrowserPageState(t, a); after != before {
			t.Fatalf("empty reset changed state: before %#v after %#v", before, after)
		}
	})
}

func TestSubmitBrowserDetectionPersistsProvenanceThroughFramesAndExport(t *testing.T) {
	a := newBrowserImageTestApp(t, "", 0)
	request := validBrowserDetectionRequest()
	request.ImageWidth, request.ImageHeight = 2, 3
	request.Candidates = []browserDetectionCandidate{
		{X: .05, Y: .55, Width: .9, Height: .4, Confidence: .61},
		{X: .05, Y: .05, Width: .9, Height: .4, Confidence: .93},
	}
	response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
	if response.Code != http.StatusOK {
		t.Fatalf("submission status = %d, body = %s", response.Code, response.Body.String())
	}

	frames := httptest.NewRecorder()
	a.Handler().ServeHTTP(frames, newLocalRequest(http.MethodGet, "/api/v1/comics/browser-test/pages/1/frames", nil))
	if frames.Code != http.StatusOK {
		t.Fatalf("frames status = %d, body = %s", frames.Code, frames.Body.String())
	}
	var stored framesResponse
	if err := json.Unmarshal(frames.Body.Bytes(), &stored); err != nil {
		t.Fatal(err)
	}
	if stored.Revision != 1 || len(stored.Frames) != 2 || stored.DetectionReport.AICandidateCount != 2 || stored.ReviewStatus == "" {
		t.Fatalf("stored frames = %#v", stored)
	}
	wantConfidence := []float64{.93, .61}
	for i, frame := range stored.Frames {
		if frame.Order != i+1 || frame.Name != "Detected panel "+string(rune('1'+i)) || frame.Source != "detected" || frame.Confidence != wantConfidence[i] ||
			frame.ModelVersion != browserDetectionModelVersion || frame.ShapeType != "rectangle" || frame.FrameType != "panel" || !frame.IsEnabled || len(frame.Polygon) != 0 {
			t.Fatalf("stored frame %d = %#v", i, frame)
		}
	}

	approve := httptest.NewRecorder()
	a.Handler().ServeHTTP(approve, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/pages/1/approve", nil))
	if approve.Code != http.StatusOK {
		t.Fatalf("approve status = %d, body = %s", approve.Code, approve.Body.String())
	}
	export := httptest.NewRecorder()
	a.Handler().ServeHTTP(export, newLocalRequest(http.MethodGet, "/api/v1/comics/browser-test/training-export?format=coco", nil))
	if export.Code != http.StatusOK {
		t.Fatalf("export status = %d, body = %s", export.Code, export.Body.String())
	}
	archive, err := zip.NewReader(bytes.NewReader(export.Body.Bytes()), int64(export.Body.Len()))
	if err != nil {
		t.Fatal(err)
	}
	var coco struct {
		Annotations []struct {
			Attributes struct {
				Source       string  `json:"source"`
				Confidence   float64 `json:"confidence"`
				ModelVersion string  `json:"modelVersion"`
			} `json:"attributes"`
		} `json:"annotations"`
	}
	for _, file := range archive.File {
		if file.Name != "annotations.json" {
			continue
		}
		reader, err := file.Open()
		if err != nil {
			t.Fatal(err)
		}
		err = json.NewDecoder(reader).Decode(&coco)
		reader.Close()
		if err != nil {
			t.Fatal(err)
		}
	}
	if len(coco.Annotations) != 2 {
		t.Fatalf("exported annotations = %#v", coco.Annotations)
	}
	for i, annotation := range coco.Annotations {
		if annotation.Attributes.Source != "detected" || annotation.Attributes.Confidence != wantConfidence[i] || annotation.Attributes.ModelVersion != browserDetectionModelVersion {
			t.Fatalf("exported annotation %d attributes = %#v", i, annotation.Attributes)
		}
	}
}

func TestBrowserDetectionCoexistsWithServerDetection(t *testing.T) {
	for _, test := range []struct {
		name        string
		detectorURL string
		wantVersion string
	}{
		{name: "structural server detector", wantVersion: "structural"},
		{name: "external ai-service detector", detectorURL: "detector", wantVersion: "roboflow/"},
	} {
		t.Run(test.name, func(t *testing.T) {
			detectorURL := ""
			if test.detectorURL != "" {
				detector := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
					_, _ = io.WriteString(w, `{"width":2,"height":3,"modelVersion":"test-model","panels":[{"confidence":0.9,"boundingBox":{"x":0,"y":0,"width":0.4,"height":0.8}}]}`)
				}))
				t.Cleanup(detector.Close)
				detectorURL = detector.URL
			}
			a := newBrowserImageTestApp(t, detectorURL, time.Second)

			// Server detection first, then a browser submission replaces those detected frames.
			server := httptest.NewRecorder()
			a.Handler().ServeHTTP(server, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/pages/1/detect", nil))
			if server.Code != http.StatusOK {
				t.Fatalf("server detect status = %d, body = %s", server.Code, server.Body.String())
			}
			var serverResult framesResponse
			if err := json.Unmarshal(server.Body.Bytes(), &serverResult); err != nil {
				t.Fatal(err)
			}
			if serverResult.Revision != 1 || len(serverResult.Frames) == 0 {
				t.Fatalf("server detect result = %#v", serverResult)
			}
			for _, frame := range serverResult.Frames {
				if !strings.Contains(frame.ModelVersion, test.wantVersion) || strings.HasPrefix(frame.ModelVersion, "browser/") {
					t.Fatalf("server frame model version = %q, want %q", frame.ModelVersion, test.wantVersion)
				}
			}

			request := validBrowserDetectionRequest()
			request.Revision, request.ImageWidth, request.ImageHeight = 1, 2, 3
			request.Candidates = []browserDetectionCandidate{{X: .1, Y: .1, Width: .8, Height: .8, Confidence: .75}}
			browser := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if browser.Code != http.StatusOK {
				t.Fatalf("browser status after server detect = %d, body = %s", browser.Code, browser.Body.String())
			}

			// Server detection then replaces browser frames and still honors manual protection.
			again := httptest.NewRecorder()
			a.Handler().ServeHTTP(again, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/pages/1/detect", nil))
			if again.Code != http.StatusOK {
				t.Fatalf("server detect after browser status = %d, body = %s", again.Code, again.Body.String())
			}
			if state := loadBrowserPageState(t, a); state.Revision != 3 || strings.Contains(state.Versions, "browser/") {
				t.Fatalf("state after server re-detect = %#v", state)
			}
			if _, err := a.db.Exec(`UPDATE panels SET source='manual'`); err != nil {
				t.Fatal(err)
			}
			blocked := httptest.NewRecorder()
			a.Handler().ServeHTTP(blocked, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/pages/1/detect", nil))
			if blocked.Code != http.StatusConflict {
				t.Fatalf("server detect with manual frames status = %d, body = %s", blocked.Code, blocked.Body.String())
			}
		})
	}
}

func browserTestPageID(t *testing.T, a *App) int64 {
	t.Helper()
	var pageID int64
	if err := a.db.QueryRow(`SELECT id FROM pages WHERE comic_id='browser-test' AND number=1`).Scan(&pageID); err != nil {
		t.Fatal(err)
	}
	return pageID
}

// newBrowserImageTestApp creates a 2x3 Manga page backed by a real image file so
// server detection and training export can run against the same page.
func newBrowserImageTestApp(t *testing.T, detectorURL string, timeout time.Duration) *App {
	t.Helper()
	storage := t.TempDir()
	imagePath := filepath.Join(storage, "comics", "browser-test", "pages", "0001.png")
	if err := os.MkdirAll(filepath.Dir(imagePath), 0o750); err != nil {
		t.Fatal(err)
	}
	if err := writeTestImage(imagePath, pngImage(t)); err != nil {
		t.Fatal(err)
	}
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), PanelDetectorURL: detectorURL, PanelDetectorTimeout: timeout}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	now := time.Now().UTC().Format(time.RFC3339Nano)
	if _, err := a.db.Exec(`INSERT INTO comics(id,title,status,page_count,created_at,content_type,reading_direction) VALUES('browser-test','Test','ready',1,?,'manga','rtl'); INSERT INTO pages(comic_id,number,image_path,width,height,media_type) VALUES('browser-test',1,'comics/browser-test/pages/0001.png',2,3,'image/png')`, now); err != nil {
		t.Fatal(err)
	}
	return a
}
