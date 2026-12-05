package app

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math/rand"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"sort"
	"strings"
	"testing"
	"time"
)

// exportFixture is a comic with one page per export rule:
//
//	1 approved: 2 panels (rect, polygon), 1 disabled panel, and one enabled frame of each non-panel type
//	2 approved: only an enabled full_page frame                 -> skipped no_panel_frames
//	3 approved: only a disabled panel                           -> exported as an empty negative
//	4 approved: JPEG with EXIF orientation 6                    -> skipped exif_orientation (6)
//	5 approved: unrecognised bytes (orientation unreadable)     -> skipped exif_orientation (0)
//	6 manually_corrected                                        -> not exported; still in contentSha256
type exportFixture struct {
	app      *App
	storage  string
	logs     *bytes.Buffer
	files    map[int][]byte
	panelIDs []int64 // page 1 label frames, in expected line order
}

func newExportFixture(t *testing.T) *exportFixture {
	t.Helper()
	storage := t.TempDir()
	logs := &bytes.Buffer{}
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db")}, slog.New(slog.NewTextHandler(logs, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	now := time.Now().UTC().Format(time.RFC3339Nano)
	if _, err := a.db.Exec(`INSERT INTO comics(id,title,status,page_count,created_at,content_type,reading_direction) VALUES('exp','Export Title','ready',6,?,'manga','rtl')`, now); err != nil {
		t.Fatal(err)
	}
	fixture := &exportFixture{app: a, storage: storage, logs: logs, files: map[int][]byte{}}
	pages := []struct {
		number int
		ext    string
		data   []byte
		status string
	}{
		{1, ".png", pngImage(t), "approved"},
		{2, ".png", headerOnlyPNG(2, 3), "approved"},
		{3, ".gif", []byte("GIF89a\x02\x00\x03\x00 page three"), "approved"},
		{4, ".jpg", readEdgeFixture(t, "exif_orientation_6.jpg"), "approved"},
		{5, ".png", []byte("not an image header"), "approved"},
		{6, ".png", headerOnlyPNG(2, 3), "manually_corrected"},
	}
	pageIDs := map[int]int64{}
	for _, p := range pages {
		relative := fmt.Sprintf("comics/exp/pages/%04d%s", p.number, p.ext)
		full := filepath.Join(storage, relative)
		if err := os.MkdirAll(filepath.Dir(full), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, p.data, 0o600); err != nil {
			t.Fatal(err)
		}
		fixture.files[p.number] = p.data
		result, err := a.db.Exec(`INSERT INTO pages(comic_id,number,image_path,width,height,media_type,review_status,revision) VALUES('exp',?,?,2,3,'image/png',?,?)`, p.number, relative, p.status, p.number+10)
		if err != nil {
			t.Fatal(err)
		}
		pageIDs[p.number], _ = result.LastInsertId()
	}
	nextOrder := map[int]int{}
	add := func(page int, frameType string, enabled bool, mutate func(*Panel)) int64 {
		t.Helper()
		nextOrder[page]++ // reading order = insertion order (unique per page)
		frame := defaultFrame(nextOrder[page])
		frame.FrameType, frame.IsEnabled = frameType, enabled
		frame.X, frame.Y, frame.Width, frame.Height = .1, .2, .3, .4
		if mutate != nil {
			mutate(&frame)
		}
		if err := insertFrame(t.Context(), a.db, pageIDs[page], &frame); err != nil {
			t.Fatal(err)
		}
		return frame.ID
	}
	// Page 1, inserted in an order that interleaves excluded frames.
	add(1, "full_page", true, nil)
	first := add(1, "panel", true, func(f *Panel) {
		f.Source, f.Confidence, f.ModelVersion = "detected", .9, "browser/test@1"
		f.X, f.Y, f.Width, f.Height = .5, .1, .4, .3
	})
	add(1, "focus", true, nil)
	add(1, "panel", false, nil)
	add(1, "speech", true, nil)
	second := add(1, "panel", true, func(f *Panel) {
		f.Source, f.ShapeType = "manual", "polygon"
		f.Polygon = []Point{{.05, .6}, {.45, .6}, {.25, .95}}
	})
	add(1, "object", true, nil)
	fixture.panelIDs = []int64{first, second}
	add(2, "full_page", true, nil)
	add(3, "panel", false, nil)
	add(4, "panel", true, nil)
	add(5, "panel", true, nil)
	add(6, "panel", true, nil)
	return fixture
}

func (f *exportFixture) export(t *testing.T, format string) (*httptest.ResponseRecorder, map[string][]byte) {
	t.Helper()
	response := httptest.NewRecorder()
	f.app.Handler().ServeHTTP(response, newLocalRequest(http.MethodGet, "/api/v1/comics/exp/training-export?format="+format, nil))
	if response.Code != http.StatusOK {
		t.Fatalf("export %s: %d %s", format, response.Code, response.Body.String())
	}
	zr, err := zip.NewReader(bytes.NewReader(response.Body.Bytes()), int64(response.Body.Len()))
	if err != nil {
		t.Fatal(err)
	}
	files := map[string][]byte{}
	for _, entry := range zr.File {
		rc, err := entry.Open()
		if err != nil {
			t.Fatal(err)
		}
		data, err := io.ReadAll(rc)
		rc.Close()
		if err != nil {
			t.Fatal(err)
		}
		files[entry.Name] = data
	}
	return response, files
}

type exportLabel struct {
	Line         int     `json:"line"`
	FrameID      int64   `json:"frameId"`
	FrameType    string  `json:"frameType"`
	ShapeType    string  `json:"shapeType"`
	Source       string  `json:"source"`
	Confidence   float64 `json:"confidence"`
	ModelVersion string  `json:"modelVersion"`
}

type exportManifestV2 struct {
	Format           string            `json:"format"`
	ComicID          string            `json:"comicId"`
	Normalization    string            `json:"normalization"`
	SchemaVersion    int               `json:"schemaVersion"`
	Title            string            `json:"title"`
	ContentType      string            `json:"contentType"`
	ReadingDirection string            `json:"readingDirection"`
	CoordinateSpace  string            `json:"coordinateSpace"`
	ClassPolicy      string            `json:"classPolicy"`
	Classes          map[string]string `json:"classes"`
	ContentSHA256    string            `json:"contentSha256"`
	Pages            []struct {
		Page           int            `json:"page"`
		Image          string         `json:"image"`
		Width          int            `json:"width"`
		Height         int            `json:"height"`
		SHA256         string         `json:"sha256"`
		ReviewStatus   string         `json:"reviewStatus"`
		Revision       int            `json:"revision"`
		MediaType      string         `json:"mediaType"`
		Orientation    int            `json:"orientation"`
		ExcludedFrames map[string]int `json:"excludedFrames"`
		Labels         []exportLabel  `json:"labels"`
	} `json:"pages"`
	SkippedPages []map[string]any `json:"skippedPages"`
}

func decodeExportManifest(t *testing.T, files map[string][]byte) exportManifestV2 {
	t.Helper()
	data, ok := files["manifest.json"]
	if !ok {
		t.Fatal("manifest.json missing")
	}
	var manifest exportManifestV2
	if err := json.Unmarshal(data, &manifest); err != nil {
		t.Fatal(err)
	}
	return manifest
}

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func sortedNames(files map[string][]byte) []string {
	names := make([]string, 0, len(files))
	for name := range files {
		names = append(names, name)
	}
	sort.Strings(names)
	return names
}

var yoloLinePattern = regexp.MustCompile(`^0( -?[0-9]+\.[0-9]{6})+$`)

func TestTrainingExportV2YOLO(t *testing.T) {
	f := newExportFixture(t)
	_, files := f.export(t, "yolo")
	wantNames := []string{"images/page-0001.png", "images/page-0003.gif", "labels/page-0001.txt", "labels/page-0003.txt", "manifest.json"}
	if got := sortedNames(files); !reflect.DeepEqual(got, wantNames) {
		t.Fatalf("zip entries = %v, want %v", got, wantNames)
	}
	m := decodeExportManifest(t, files)

	// Legacy v1 keys keep their names and values.
	if m.Format != "yolo" || m.ComicID != "exp" || m.Normalization != "coordinates are normalized to [0,1]" {
		t.Fatalf("legacy keys changed: %+v", m)
	}
	// New top-level keys.
	if m.SchemaVersion != 2 || m.Title != "Export Title" || m.ContentType != "manga" || m.ReadingDirection != "rtl" ||
		m.CoordinateSpace != "normalized_page" || m.ClassPolicy != "panel-only/v1" || !reflect.DeepEqual(m.Classes, map[string]string{"0": "panel"}) {
		t.Fatalf("v2 top-level keys wrong: %+v", m)
	}
	if !regexp.MustCompile(`^[0-9a-f]{64}$`).MatchString(m.ContentSHA256) {
		t.Fatalf("contentSha256 = %q", m.ContentSHA256)
	}

	// Skipped pages, in page order, with their reasons.
	wantSkipped := []map[string]any{
		{"page": float64(2), "reason": "no_panel_frames", "excludedFrames": map[string]any{"full_page": float64(1)}},
		{"page": float64(4), "reason": "exif_orientation", "orientation": float64(6)},
		{"page": float64(5), "reason": "exif_orientation", "orientation": float64(0)},
	}
	if !reflect.DeepEqual(m.SkippedPages, wantSkipped) {
		t.Fatalf("skippedPages = %#v, want %#v", m.SkippedPages, wantSkipped)
	}

	if len(m.Pages) != 2 || m.Pages[0].Page != 1 || m.Pages[1].Page != 3 {
		t.Fatalf("exported pages = %+v", m.Pages)
	}
	for _, page := range m.Pages {
		if page.Image != fmt.Sprintf("images/page-%04d%s", page.Page, map[int]string{1: ".png", 3: ".gif"}[page.Page]) || page.Width != 2 || page.Height != 3 {
			t.Fatalf("legacy page keys changed: %+v", page)
		}
		if page.SHA256 != sha256Hex(files[page.Image]) || page.SHA256 != sha256Hex(f.files[page.Page]) {
			t.Fatalf("page %d sha256 %s does not match exported bytes", page.Page, page.SHA256)
		}
		if page.ReviewStatus != "approved" || page.Revision != page.Page+10 || page.MediaType != "image/png" || page.Orientation != 1 {
			t.Fatalf("page %d metadata = %+v", page.Page, page)
		}
	}

	// Page 1: only enabled panels are labels; each other enabled type is counted.
	page1 := m.Pages[0]
	if want := map[string]int{"full_page": 1, "focus": 1, "speech": 1, "object": 1}; !reflect.DeepEqual(page1.ExcludedFrames, want) {
		t.Fatalf("excludedFrames = %v, want %v", page1.ExcludedFrames, want)
	}
	lines := strings.Split(strings.TrimSuffix(string(files["labels/page-0001.txt"]), "\n"), "\n")
	if len(lines) != 2 || len(page1.Labels) != len(lines) {
		t.Fatalf("label lines = %q, labels = %+v", lines, page1.Labels)
	}
	wantLabels := []exportLabel{
		{Line: 1, FrameID: f.panelIDs[0], FrameType: "panel", ShapeType: "rectangle", Source: "detected", Confidence: .9, ModelVersion: "browser/test@1"},
		{Line: 2, FrameID: f.panelIDs[1], FrameType: "panel", ShapeType: "polygon", Source: "manual"},
	}
	if !reflect.DeepEqual(page1.Labels, wantLabels) {
		t.Fatalf("labels = %+v, want %+v", page1.Labels, wantLabels)
	}
	// Line order matches labels: line 1 is the 4-point rectangle at x=.5,
	// line 2 the 3-point polygon.
	if lines[0] != "0 0.500000 0.100000 0.900000 0.100000 0.900000 0.400000 0.500000 0.400000" ||
		lines[1] != "0 0.050000 0.600000 0.450000 0.600000 0.250000 0.950000" {
		t.Fatalf("label lines = %q, labels = %+v", lines, page1.Labels)
	}
	for _, line := range lines {
		if !yoloLinePattern.MatchString(line) {
			t.Fatalf("YOLO line format changed: %q", line)
		}
	}

	// Page 3: no enabled frames, exported as an explicit negative.
	if string(files["labels/page-0003.txt"]) != "\n" || len(m.Pages[1].Labels) != 0 || len(m.Pages[1].ExcludedFrames) != 0 {
		t.Fatalf("negative page: label %q, manifest %+v", files["labels/page-0003.txt"], m.Pages[1])
	}
	if !strings.Contains(string(files["manifest.json"]), `"labels":[]`) || !strings.Contains(string(files["manifest.json"]), `"excludedFrames":{}`) {
		t.Fatalf("empty labels/excludedFrames must serialize as [] and {}: %s", files["manifest.json"])
	}
}

func TestTrainingExportV2COCO(t *testing.T) {
	f := newExportFixture(t)
	_, files := f.export(t, "coco")
	wantNames := []string{"annotations.json", "images/page-0001.png", "images/page-0003.gif", "manifest.json"}
	if got := sortedNames(files); !reflect.DeepEqual(got, wantNames) {
		t.Fatalf("zip entries = %v, want %v", got, wantNames)
	}
	m := decodeExportManifest(t, files)
	if m.Format != "coco" || m.SchemaVersion != 2 || !reflect.DeepEqual(m.Classes, map[string]string{"1": "panel"}) || len(m.SkippedPages) != 3 {
		t.Fatalf("manifest = %+v", m)
	}
	var coco struct {
		Images      []map[string]any `json:"images"`
		Annotations []struct {
			ID         int            `json:"id"`
			ImageID    int            `json:"image_id"`
			CategoryID int            `json:"category_id"`
			Attributes map[string]any `json:"attributes"`
		} `json:"annotations"`
		Categories []map[string]any `json:"categories"`
	}
	if err := json.Unmarshal(files["annotations.json"], &coco); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(coco.Categories, []map[string]any{{"id": float64(1), "name": "panel"}}) {
		t.Fatalf("COCO category changed: %v", coco.Categories)
	}
	if len(coco.Images) != 2 {
		t.Fatalf("images = %v", coco.Images)
	}
	for _, image := range coco.Images {
		name := image["file_name"].(string)
		if image["sha256"] != sha256Hex(files[name]) || image["orientation"] != float64(1) || image["width"] != float64(2) || image["height"] != float64(3) {
			t.Fatalf("COCO image = %v", image)
		}
	}
	if len(coco.Annotations) != 2 {
		t.Fatalf("annotations = %+v", coco.Annotations)
	}
	for i, annotation := range coco.Annotations {
		label := m.Pages[0].Labels[i]
		attrs := annotation.Attributes
		if annotation.ID != i+1 || annotation.ImageID != 1 || annotation.CategoryID != 1 ||
			attrs["frameId"] != float64(f.panelIDs[i]) || attrs["frameType"] != "panel" || attrs["shapeType"] != label.ShapeType ||
			attrs["source"] != label.Source || attrs["confidence"] != label.Confidence || attrs["modelVersion"] != label.ModelVersion ||
			label.Line != i+1 || label.FrameID != f.panelIDs[i] {
			t.Fatalf("annotation %d = %+v, label = %+v", i, annotation, label)
		}
	}
}

func TestTrainingExportV2ContentSHA256(t *testing.T) {
	f := newExportFixture(t)
	want := sha256.New()
	for page := 1; page <= 6; page++ {
		fmt.Fprintf(want, "%d:%s\n", page, sha256Hex(f.files[page]))
	}
	wantHex := hex.EncodeToString(want.Sum(nil))
	_, yolo := f.export(t, "yolo")
	_, coco := f.export(t, "coco")
	_, again := f.export(t, "yolo")
	for name, files := range map[string]map[string][]byte{"yolo": yolo, "coco": coco, "repeat": again} {
		if got := decodeExportManifest(t, files).ContentSHA256; got != wantHex {
			t.Fatalf("%s contentSha256 = %s, want %s", name, got, wantHex)
		}
	}

	// Review state and frames do not change content identity.
	if _, err := f.app.db.Exec(`UPDATE pages SET review_status='approved' WHERE comic_id='exp' AND number=6`); err != nil {
		t.Fatal(err)
	}
	if _, err := f.app.db.Exec(`DELETE FROM panels`); err != nil {
		t.Fatal(err)
	}
	if _, files := f.export(t, "yolo"); decodeExportManifest(t, files).ContentSHA256 != wantHex {
		t.Fatal("contentSha256 changed when only review state or frames changed")
	}

	// Changing the bytes of a page that is not exported still changes it.
	if err := os.WriteFile(filepath.Join(f.storage, "comics/exp/pages/0005.png"), []byte("other bytes"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, files := f.export(t, "yolo"); decodeExportManifest(t, files).ContentSHA256 == wantHex {
		t.Fatal("contentSha256 did not change when a skipped page's bytes changed")
	}
}

func TestTrainingExportV2AllPagesSkippedStillWritesManifest(t *testing.T) {
	f := newExportFixture(t)
	if _, err := f.app.db.Exec(`UPDATE pages SET review_status='manually_corrected' WHERE number IN (1,3)`); err != nil {
		t.Fatal(err)
	}
	_, files := f.export(t, "yolo")
	m := decodeExportManifest(t, files)
	if len(m.Pages) != 0 || len(m.SkippedPages) != 3 || len(files) != 1 {
		t.Fatalf("files = %v, manifest = %+v", sortedNames(files), m)
	}
	if !strings.Contains(string(files["manifest.json"]), `"pages":[]`) {
		t.Fatalf("pages must serialize as []: %s", files["manifest.json"])
	}
}

// Any error while building the ZIP must stop the export before manifest.json,
// so consumers can detect an incomplete export by its absence.
func TestTrainingExportV2ErrorsOmitManifest(t *testing.T) {
	for name, breakFixture := range map[string]func(*testing.T, *exportFixture){
		"unreadable approved image": func(t *testing.T, f *exportFixture) {
			path := filepath.Join(f.storage, "comics/exp/pages/0003.gif")
			if err := os.Remove(path); err != nil {
				t.Fatal(err)
			}
			if err := os.Mkdir(path, 0o750); err != nil { // open succeeds, read fails
				t.Fatal(err)
			}
		},
		"missing non-exported page for contentSha256": func(t *testing.T, f *exportFixture) {
			if err := os.Remove(filepath.Join(f.storage, "comics/exp/pages/0006.png")); err != nil {
				t.Fatal(err)
			}
		},
		"missing skipped page": func(t *testing.T, f *exportFixture) {
			if err := os.Remove(filepath.Join(f.storage, "comics/exp/pages/0004.jpg")); err != nil {
				t.Fatal(err)
			}
		},
	} {
		for _, format := range []string{"yolo", "coco"} {
			t.Run(name+"/"+format, func(t *testing.T) {
				f := newExportFixture(t)
				breakFixture(t, f)
				_, files := f.export(t, format)
				if _, ok := files["manifest.json"]; ok {
					t.Fatalf("manifest.json written despite an error; entries %v", sortedNames(files))
				}
				if _, ok := files["annotations.json"]; ok {
					t.Fatalf("annotations.json written despite an error; entries %v", sortedNames(files))
				}
				if !strings.Contains(f.logs.String(), "training export interrupted") {
					t.Fatalf("error not logged: %s", f.logs.String())
				}
			})
		}
	}
}

// failingResponseWriter accepts limit bytes and then fails every write.
type failingResponseWriter struct {
	header  http.Header
	written bytes.Buffer
	limit   int
}

func (w *failingResponseWriter) Header() http.Header { return w.header }
func (w *failingResponseWriter) WriteHeader(int)     {}
func (w *failingResponseWriter) Write(p []byte) (int, error) {
	if room := w.limit - w.written.Len(); room < len(p) {
		if room > 0 {
			w.written.Write(p[:room])
		}
		return max(room, 0), errors.New("client went away")
	}
	return w.written.Write(p)
}

// When the client connection fails, writeTrainingExport returns the error
// instead of continuing, and manifest.json never reaches the client.
func TestTrainingExportV2WriterFailureStopsBeforeManifest(t *testing.T) {
	f := newExportFixture(t)
	// A large approved page forces the ZIP writer to flush mid-export.
	// Pseudo-random filler does not deflate, so the ZIP really is large.
	filler := make([]byte, 256<<10)
	rand.New(rand.NewSource(3)).Read(filler)
	large := append([]byte("GIF89a\x02\x00\x03\x00"), filler...)
	if err := os.WriteFile(filepath.Join(f.storage, "comics/exp/pages/0003.gif"), large, 0o600); err != nil {
		t.Fatal(err)
	}
	// Find where manifest.json starts in a successful export. Write failures
	// at or before that offset must keep it from the client. A failure after
	// the manifest header is written cannot be undone and is not tested.
	ok := httptest.NewRecorder()
	f.app.Handler().ServeHTTP(ok, newLocalRequest(http.MethodGet, "/api/v1/comics/exp/training-export?format=yolo", nil))
	manifestAt := bytes.Index(ok.Body.Bytes(), []byte("manifest.json"))
	if manifestAt < 256<<10 {
		t.Fatalf("manifest offset %d: large page not exported", manifestAt)
	}
	for _, limit := range []int{0, 100, 4096, 64 << 10, 200 << 10, manifestAt - 4096, manifestAt} {
		f.logs.Reset()
		w := &failingResponseWriter{header: http.Header{}, limit: limit}
		f.app.Handler().ServeHTTP(w, newLocalRequest(http.MethodGet, "/api/v1/comics/exp/training-export?format=yolo", nil))
		if bytes.Contains(w.written.Bytes(), []byte("manifest.json")) {
			t.Fatalf("limit %d: manifest.json reached the client after a write failure", limit)
		}
		if !strings.Contains(f.logs.String(), "client went away") {
			t.Fatalf("limit %d: write failure not reported: %s", limit, f.logs.String())
		}
	}
}

// failAfterReader returns data and then a read error, like a file that fails
// partway through (past the orientation header window).
type failAfterReader struct{ data []byte }

func (r *failAfterReader) Read(p []byte) (int, error) {
	if len(r.data) == 0 {
		return 0, errors.New("disk read failed")
	}
	n := copy(p, r.data)
	r.data = r.data[n:]
	return n, nil
}
func (r *failAfterReader) Close() error { return nil }

// A read error in the middle of an exported image must stop the export: the
// truncated image must not be accompanied by a manifest.
func TestTrainingExportV2MidFileReadErrorOmitsManifest(t *testing.T) {
	f := newExportFixture(t)
	original := openExportPage
	t.Cleanup(func() { openExportPage = original })
	openExportPage = func(path string) (io.ReadCloser, error) {
		if strings.HasSuffix(path, "0003.gif") {
			return &failAfterReader{data: append([]byte("GIF89a\x02\x00\x03\x00"), make([]byte, 100<<10)...)}, nil
		}
		return original(path)
	}
	for _, format := range []string{"yolo", "coco"} {
		f.logs.Reset()
		_, files := f.export(t, format)
		if _, ok := files["manifest.json"]; ok {
			t.Fatalf("%s: manifest.json written after a mid-file read error; entries %v", format, sortedNames(files))
		}
		if !strings.Contains(f.logs.String(), "disk read failed") {
			t.Fatalf("%s: read error not reported: %s", format, f.logs.String())
		}
	}
}
