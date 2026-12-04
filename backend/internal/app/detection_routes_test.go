package app

import (
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestDetectPageReportsExternalDetectorFallback(t *testing.T) {
	for _, test := range []struct {
		name             string
		detectorURL      string
		wantFallbackWarn bool
		wantAICandidates int
	}{
		{name: "configured detector unavailable", detectorURL: "http://127.0.0.1:1", wantFallbackWarn: true},
		{name: "structural only mode", detectorURL: ""},
		{name: "configured detector succeeds", wantAICandidates: 2},
	} {
		t.Run(test.name, func(t *testing.T) {
			var detector *httptest.Server
			if test.wantAICandidates > 0 {
				detector = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
					_, _ = io.WriteString(w, `{"width":2,"height":3,"modelVersion":"test-model","panels":[{"confidence":0.9,"boundingBox":{"x":0,"y":0,"width":0.4,"height":0.8}},{"confidence":0.95,"boundingBox":{"x":0.6,"y":0.2,"width":0.4,"height":0.8}}]}`)
				}))
				defer detector.Close()
			}
			detectorURL := test.detectorURL
			if detector != nil {
				detectorURL = detector.URL
			}

			storage := t.TempDir()
			imagePath := filepath.Join(storage, "comics", "test", "pages", "0001.png")
			if err := os.MkdirAll(filepath.Dir(imagePath), 0o750); err != nil {
				t.Fatal(err)
			}
			if err := writeTestImage(imagePath, pngImage(t)); err != nil {
				t.Fatal(err)
			}
			a, err := New(Config{
				StorageRoot:          storage,
				DatabasePath:         filepath.Join(storage, "test.db"),
				PanelDetectorURL:     detectorURL,
				PanelDetectorTimeout: time.Second,
			}, slog.New(slog.NewTextHandler(io.Discard, nil)))
			if err != nil {
				t.Fatal(err)
			}
			defer a.Close()

			createdAt := time.Now().UTC().Format(time.RFC3339Nano)
			if _, err := a.db.Exec(`INSERT INTO comics(id,title,status,page_count,created_at) VALUES('test','Test','ready',1,?); INSERT INTO pages(comic_id,number,image_path,width,height,media_type) VALUES('test',1,'comics/test/pages/0001.png',2,3,'image/png')`, createdAt); err != nil {
				t.Fatal(err)
			}

			response := httptest.NewRecorder()
			a.Handler().ServeHTTP(response, httptest.NewRequest(http.MethodPost, "/api/v1/comics/test/pages/1/detect", nil))
			if response.Code != http.StatusOK {
				t.Fatalf("detect status = %d, body = %s", response.Code, response.Body.String())
			}
			var result framesResponse
			if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil {
				t.Fatal(err)
			}
			gotFallbackWarning := containsWarning(result.DetectionReport.Warnings, "ai_unavailable_structural_fallback")
			if gotFallbackWarning != test.wantFallbackWarn {
				t.Fatalf("warnings = %v, want fallback warning %t", result.DetectionReport.Warnings, test.wantFallbackWarn)
			}
			if result.DetectionReport.AICandidateCount != test.wantAICandidates {
				t.Fatalf("AI candidates = %d, want %d; model versions: %#v", result.DetectionReport.AICandidateCount, test.wantAICandidates, result.Frames)
			}
		})
	}
}
