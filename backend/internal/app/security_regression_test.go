package app

import (
	"archive/zip"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// --- F1: Host allowlist (DNS rebinding) ---

func TestRequestGuardRejectsForgedHost(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	for _, test := range []struct {
		host string
		want int
	}{
		{host: "127.0.0.1:8080", want: http.StatusOK},
		{host: "127.0.0.1:5173", want: http.StatusOK},
		{host: "localhost:8080", want: http.StatusOK},
		{host: "LOCALHOST", want: http.StatusOK},
		{host: "[::1]:8080", want: http.StatusOK},
		{host: "attacker.example:8080", want: http.StatusMisdirectedRequest},
		{host: "attacker.example", want: http.StatusMisdirectedRequest},
		{host: "127.0.0.1.attacker.example", want: http.StatusMisdirectedRequest},
		{host: "localhost.attacker.example:8080", want: http.StatusMisdirectedRequest},
		{host: "0.0.0.0:8080", want: http.StatusMisdirectedRequest},
		{host: "", want: http.StatusMisdirectedRequest},
	} {
		t.Run(test.host, func(t *testing.T) {
			for _, path := range []string{"/api/v1/health", "/api/v1/comics", "/api/v1/comics/browser-test/pages/1/image"} {
				request := newLocalRequest(http.MethodGet, path, nil)
				request.Host = test.host
				response := httptest.NewRecorder()
				a.Handler().ServeHTTP(response, request)
				want := test.want // the test page is backed by a header-only PNG, so /image is 200
				if response.Code != want {
					t.Fatalf("%s with Host %q status = %d, want %d, body = %s", path, test.host, response.Code, want, response.Body.String())
				}
				if want == http.StatusMisdirectedRequest && browserErrorCode(t, response) != "invalid_host" {
					t.Fatalf("error body = %s", response.Body.String())
				}
			}
		})
	}
}

func TestRequestGuardRejectsForgedHostOnMutation(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	before := loadBrowserPageState(t, a)
	request := newLocalRequest(http.MethodPost, browserDetectionTestPath, strings.NewReader(validBrowserDetectionJSON(t)))
	request.Host = "rebound.attacker.example:8080"
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusMisdirectedRequest {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
	if after := loadBrowserPageState(t, a); after != before {
		t.Fatalf("forged host changed state: before %#v after %#v", before, after)
	}
}

func TestRequestGuardAcceptsConfiguredExtraHosts(t *testing.T) {
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), AllowedHosts: []string{"Reader.LAN", "[fd00::5]"}}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	for host, want := range map[string]int{
		"reader.lan:8080": http.StatusOK,
		"reader.lan":      http.StatusOK,
		"[fd00::5]:8080":  http.StatusOK,
		"127.0.0.1:8080":  http.StatusOK,
		"other.lan:8080":  http.StatusMisdirectedRequest,
	} {
		request := newLocalRequest(http.MethodGet, "/api/v1/comics", nil)
		request.Host = host
		response := httptest.NewRecorder()
		a.Handler().ServeHTTP(response, request)
		if response.Code != want {
			t.Errorf("Host %q status = %d, want %d", host, response.Code, want)
		}
	}
	// An extra Host does not by itself allow that host as a browser Origin.
	request := newLocalRequest(http.MethodPost, "/api/v1/comics/missing/pages/1/approve", nil)
	request.Host = "reader.lan:8080"
	request.Header.Set("Origin", "http://reader.lan:5173")
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusForbidden {
		t.Fatalf("unconfigured origin status = %d, body = %s", response.Code, response.Body.String())
	}
}

// --- R1: mutating requests accept only explicitly allowlisted origins ---

func TestRequestGuardAcceptsOnlyAllowlistedOrigins(t *testing.T) {
	storage := t.TempDir()
	a, err := New(Config{
		StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"),
		AllowedHosts:   []string{"reader.lan"},
		AllowedOrigins: []string{"HTTP://Reader.LAN:5173/", "https://reader.lan", "http://[fd00::5]:5173", "not an origin", "http://x.lan/path"},
	}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	for origin, want := range map[string]int{
		"http://localhost:5173":     http.StatusNotFound, // default Vite origin; passes the guard
		"http://127.0.0.1:5173":     http.StatusNotFound, // default Vite origin
		"http://reader.lan:5173":    http.StatusNotFound, // configured, case and trailing slash normalized
		"https://reader.lan:443":    http.StatusNotFound, // default port normalized
		"http://[fd00::5]:5173":     http.StatusNotFound,
		"http://localhost:3000":     http.StatusForbidden, // another local app
		"http://127.0.0.1:8080":     http.StatusForbidden,
		"http://[::1]:5173":         http.StatusForbidden,
		"https://localhost:5173":    http.StatusForbidden, // scheme must match
		"http://reader.lan:8080":    http.StatusForbidden, // port must match
		"http://reader.lan":         http.StatusForbidden,
		"http://x.lan":              http.StatusForbidden, // invalid configured entry is ignored
		"http://localhost:5173/app": http.StatusForbidden, // browsers never send a path
		"null":                      http.StatusForbidden,
	} {
		request := newLocalRequest(http.MethodPost, "/api/v1/comics/missing/pages/1/approve", nil)
		request.Header.Set("Origin", origin)
		response := httptest.NewRecorder()
		a.Handler().ServeHTTP(response, request)
		if response.Code != want {
			t.Errorf("Origin %q status = %d, want %d, body = %s", origin, response.Code, want, response.Body.String())
		}
	}
	// Same-origin and non-browser requests without an Origin header still work.
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, "/api/v1/comics/missing/pages/1/approve", nil))
	if response.Code != http.StatusNotFound {
		t.Fatalf("no-Origin mutation status = %d, body = %s", response.Code, response.Body.String())
	}
}

// --- F2: Origin and Content-Type enforcement (CSRF) ---

func TestRequestGuardRejectsCrossOriginMutations(t *testing.T) {
	for _, test := range []struct {
		origin string
		want   int
	}{
		{origin: "http://127.0.0.1:5173", want: http.StatusOK},
		{origin: "http://localhost:5173", want: http.StatusOK},
		{origin: "http://[::1]:5173", want: http.StatusForbidden},
		{origin: "http://localhost:3000", want: http.StatusForbidden},
		{origin: "http://127.0.0.1:8080", want: http.StatusForbidden},
		{origin: "https://evil.example", want: http.StatusForbidden},
		{origin: "http://localhost.evil.example", want: http.StatusForbidden},
		{origin: "null", want: http.StatusForbidden},
		{origin: "file://", want: http.StatusForbidden},
		{origin: "chrome-extension://localhost", want: http.StatusForbidden},
	} {
		t.Run(test.origin, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			before := loadBrowserPageState(t, a)
			request := newLocalRequest(http.MethodPost, browserDetectionTestPath, strings.NewReader(validBrowserDetectionJSON(t)))
			request.Header.Set("Origin", test.origin)
			response := httptest.NewRecorder()
			a.Handler().ServeHTTP(response, request)
			if response.Code != test.want {
				t.Fatalf("status = %d, want %d, body = %s", response.Code, test.want, response.Body.String())
			}
			if test.want == http.StatusForbidden {
				if browserErrorCode(t, response) != "invalid_origin" {
					t.Fatalf("error body = %s", response.Body.String())
				}
				if after := loadBrowserPageState(t, a); after != before {
					t.Fatalf("cross-origin request changed state: before %#v after %#v", before, after)
				}
			}
		})
	}
}

func TestRequestGuardRejectsCrossOriginBodylessAndUploadMutations(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	for _, test := range []struct{ method, path string }{
		{http.MethodPost, "/api/v1/comics/browser-test/pages/1/approve"},
		{http.MethodPost, "/api/v1/comics/browser-test/pages/1/detect"},
		{http.MethodDelete, "/api/v1/comics/browser-test"},
		{http.MethodPost, "/api/v1/comics"},
	} {
		request := newLocalRequest(test.method, test.path, nil)
		request.Header.Set("Origin", "https://evil.example")
		if test.path == "/api/v1/comics" {
			request.Header.Set("Content-Type", "multipart/form-data; boundary=x")
		}
		response := httptest.NewRecorder()
		a.Handler().ServeHTTP(response, request)
		if response.Code != http.StatusForbidden {
			t.Fatalf("%s %s status = %d, body = %s", test.method, test.path, response.Code, response.Body.String())
		}
	}
	var count int
	if err := a.db.QueryRow(`SELECT COUNT(*) FROM comics WHERE id='browser-test'`).Scan(&count); err != nil || count != 1 {
		t.Fatalf("cross-origin delete removed comic: count=%d err=%v", count, err)
	}
	// A cross-origin GET is not blocked by the guard; CORS controls whether the page can read it.
	request := newLocalRequest(http.MethodGet, "/api/v1/comics", nil)
	request.Header.Set("Origin", "https://evil.example")
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusOK || response.Header().Get("Access-Control-Allow-Origin") != "http://localhost:5173" {
		t.Fatalf("cross-origin GET status = %d, ACAO = %q", response.Code, response.Header().Get("Access-Control-Allow-Origin"))
	}
}

func TestJSONMutationRoutesRequireJSONContentType(t *testing.T) {
	routes := []struct{ method, path, body string }{
		{http.MethodPost, browserDetectionTestPath, ""},
		{http.MethodPut, "/api/v1/comics/browser-test/pages/1/frames", `{"revision":0,"frames":[]}`},
		{http.MethodPut, "/api/v1/comics/browser-test/pages/1/panels", `{"panels":[]}`},
		{http.MethodPut, "/api/v1/comics/browser-test/progress", `{"page":1,"frame":0,"mode":"page","direction":"ltr"}`},
		{http.MethodPut, "/api/v1/comics/browser-test", `{"contentType":"comic"}`},
	}
	for _, route := range routes {
		for _, contentType := range []string{"", "text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", "application/jsonp"} {
			t.Run(route.method+" "+route.path+" "+contentType, func(t *testing.T) {
				a := newBrowserDetectionTestApp(t, "manga", "ltr")
				before := loadBrowserPageState(t, a)
				body := route.body
				if body == "" {
					body = validBrowserDetectionJSON(t)
				}
				request := newLocalRequest(route.method, route.path, strings.NewReader(body))
				request.Header.Del("Content-Type")
				if contentType != "" {
					request.Header.Set("Content-Type", contentType)
				}
				response := httptest.NewRecorder()
				a.Handler().ServeHTTP(response, request)
				if response.Code != http.StatusUnsupportedMediaType || browserErrorCode(t, response) != "unsupported_media_type" {
					t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
				}
				var contentTypeValue string
				if err := a.db.QueryRow(`SELECT content_type FROM comics WHERE id='browser-test'`).Scan(&contentTypeValue); err != nil {
					t.Fatal(err)
				}
				if after := loadBrowserPageState(t, a); after != before || contentTypeValue != "manga" {
					t.Fatalf("rejected content type changed state: before %#v after %#v content_type %q", before, after, contentTypeValue)
				}
			})
		}
	}
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	request := newLocalRequest(http.MethodPost, browserDetectionTestPath, strings.NewReader(validBrowserDetectionJSON(t)))
	request.Header.Set("Content-Type", "Application/JSON; charset=utf-8")
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusOK {
		t.Fatalf("JSON with charset status = %d, body = %s", response.Code, response.Body.String())
	}
}

// --- F7 (partial): nosniff on JSON responses ---

func TestJSONResponsesSetNoSniff(t *testing.T) {
	a := newBrowserDetectionTestApp(t, "manga", "ltr")
	for _, path := range []string{"/api/v1/health", "/api/v1/comics", "/api/v1/comics/missing"} {
		response := httptest.NewRecorder()
		a.Handler().ServeHTTP(response, newLocalRequest(http.MethodGet, path, nil))
		if got := response.Header().Get("X-Content-Type-Options"); got != "nosniff" {
			t.Fatalf("%s X-Content-Type-Options = %q", path, got)
		}
	}
	request := newLocalRequest(http.MethodGet, "/api/v1/health", nil)
	request.Host = "attacker.example"
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Header().Get("X-Content-Type-Options") != "nosniff" {
		t.Fatal("guard rejection missing nosniff")
	}
}

// --- F3: page pixel limits ---

// headerOnlyPNG returns a PNG whose IHDR claims the given size but contains no
// pixel data. DecodeConfig accepts it; a full decode would need width*height*4 bytes.
func headerOnlyPNG(width, height uint32) []byte {
	var output bytes.Buffer
	output.WriteString("\x89PNG\r\n\x1a\n")
	chunk := func(kind string, data []byte) {
		_ = binary.Write(&output, binary.BigEndian, uint32(len(data)))
		output.WriteString(kind)
		output.Write(data)
		_ = binary.Write(&output, binary.BigEndian, crc32.ChecksumIEEE(append([]byte(kind), data...)))
	}
	ihdr := make([]byte, 13)
	binary.BigEndian.PutUint32(ihdr[0:], width)
	binary.BigEndian.PutUint32(ihdr[4:], height)
	ihdr[8], ihdr[9] = 8, 6 // 8-bit RGBA
	chunk("IHDR", ihdr)
	chunk("IEND", nil)
	return output.Bytes()
}

func TestCheckPageDimensionsLimits(t *testing.T) {
	for _, test := range []struct {
		width, height int
		ok            bool
	}{
		{width: 1, height: 1, ok: true},
		{width: 6000, height: 10000, ok: true},   // exactly 60 MP
		{width: 6000, height: 10001, ok: false},  // just over 60 MP
		{width: 800, height: 65535, ok: true},    // tall webtoon strip at the side limit
		{width: 800, height: 65536, ok: false},   // over the side limit
		{width: 65536, height: 1, ok: false},     // degenerate wide strip
		{width: 40000, height: 40000, ok: false}, // 1.6 GP
		{width: 0, height: 10, ok: false},
	} {
		err := checkPageDimensions("page", test.width, test.height)
		if (err == nil) != test.ok {
			t.Errorf("checkPageDimensions(%d, %d) error = %v, want ok %t", test.width, test.height, err, test.ok)
		}
	}
}

func TestImportRejectsHeaderOnlyHugePNG(t *testing.T) {
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), MaxUpload: 1 << 20, MaxEntries: 20, MaxExtracted: 1 << 20, MaxFile: 1 << 20}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	huge := headerOnlyPNG(40000, 40000)

	// inspectPage (CBR and PDF path).
	path := filepath.Join(storage, "huge.png")
	if err := os.WriteFile(path, huge, 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := inspectPage(path, "huge.png", 1, "comics/x/pages/0001.png"); err == nil || !strings.Contains(err.Error(), "too large") {
		t.Fatalf("inspectPage error = %v", err)
	}

	// Full upload pipeline (CBZ path): the comic fails with a clear message.
	var archive bytes.Buffer
	zipWriter := zip.NewWriter(&archive)
	for name, contents := range map[string][]byte{"001.png": pngImage(t), "002.png": huge} {
		entry, err := zipWriter.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := entry.Write(contents); err != nil {
			t.Fatal(err)
		}
	}
	if err := zipWriter.Close(); err != nil {
		t.Fatal(err)
	}
	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	part, err := form.CreateFormFile("file", "Huge.cbz")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := part.Write(archive.Bytes()); err != nil {
		t.Fatal(err)
	}
	if err := form.Close(); err != nil {
		t.Fatal(err)
	}
	request := newLocalRequest(http.MethodPost, "/api/v1/comics", &body)
	request.Header.Set("Content-Type", form.FormDataContentType())
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusAccepted {
		t.Fatalf("upload status = %d, body = %s", response.Code, response.Body.String())
	}
	var comic Comic
	if err := json.Unmarshal(response.Body.Bytes(), &comic); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(5 * time.Second)
	for comic.Status != "failed" && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
		poll := httptest.NewRecorder()
		a.Handler().ServeHTTP(poll, newLocalRequest(http.MethodGet, "/api/v1/comics/"+comic.ID, nil))
		if err := json.Unmarshal(poll.Body.Bytes(), &comic); err != nil {
			t.Fatal(err)
		}
		if comic.Status == "ready" {
			t.Fatal("comic with a 1.6 GP page imported successfully")
		}
	}
	if comic.Status != "failed" || !strings.Contains(comic.ErrorMessage, "002.png is too large (40000 x 40000 pixels)") {
		t.Fatalf("comic = %#v", comic)
	}
	var pages int
	if err := a.db.QueryRow(`SELECT COUNT(*) FROM pages WHERE comic_id=?`, comic.ID).Scan(&pages); err != nil || pages != 0 {
		t.Fatalf("failed import stored %d pages (err %v)", pages, err)
	}
}

func TestDetectPanelsChecksDimensionsBeforeDecode(t *testing.T) {
	_, err := detectPanels(t.Context(), bytes.NewReader(headerOnlyPNG(40000, 40000)))
	if err == nil || !strings.Contains(err.Error(), "too large") {
		t.Fatalf("detectPanels error = %v, want dimension rejection before decode", err)
	}
	// A normal image still decodes after the header pre-read.
	frames, err := detectPanels(t.Context(), bytes.NewReader(pngImage(t)))
	if err != nil || len(frames) == 0 {
		t.Fatalf("detectPanels on small image = %v, %v", frames, err)
	}
}

func TestPDFPageSizesErrorUsesRenderResolution(t *testing.T) {
	ok := "Pages:           2\nPage    1 size:  612 x 792 pts (letter)\nPage    1 rot:   0\nPage    2 size:  595.276 x 841.89 pts (A4)\n"
	if err := pdfPageSizesError(ok); err != nil {
		t.Fatalf("normal pages rejected: %v", err)
	}
	huge := ok + "Page    3 size:  14400 x 14400 pts\n"
	if err := pdfPageSizesError(huge); err == nil || !strings.Contains(err.Error(), "PDF page 3 is too large (32000 x 32000 pixels)") {
		t.Fatalf("huge PDF page error = %v", err)
	}
}

func TestRenderPDFRejectsHugePageBeforeRendering(t *testing.T) {
	for _, tool := range []string{"pdftocairo", "pdfinfo"} {
		if _, err := exec.LookPath(tool); err != nil {
			t.Skipf("%s is not installed", tool)
		}
	}
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), MaxEntries: 20, MaxExtracted: 1 << 20, MaxFile: 1 << 20}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	pdfPath := filepath.Join(storage, "huge.pdf")
	if err := os.WriteFile(pdfPath, minimalPDF([][2]int{{612, 792}, {14400, 14400}}), 0o600); err != nil {
		t.Fatal(err)
	}
	destination := filepath.Join(storage, "pages")
	start := time.Now()
	_, err = a.renderPDF(t.Context(), pdfPath, destination, "comic_test", func(int, string) {})
	if err == nil || !strings.Contains(err.Error(), "PDF page 2 is too large") {
		t.Fatalf("renderPDF error = %v", err)
	}
	if rendered, _ := filepath.Glob(filepath.Join(destination, "*.jpg")); len(rendered) != 0 {
		t.Fatalf("pages were rendered before the size check: %v", rendered)
	}
	if elapsed := time.Since(start); elapsed > 10*time.Second {
		t.Fatalf("size rejection took %s", elapsed)
	}
}

// minimalPDF writes a valid, content-free PDF with the given page sizes in points.
func minimalPDF(sizes [][2]int) []byte {
	objects := []string{"<< /Type /Catalog /Pages 2 0 R >>"}
	kids := make([]string, len(sizes))
	for i := range sizes {
		kids[i] = fmt.Sprintf("%d 0 R", i+3)
	}
	objects = append(objects, fmt.Sprintf("<< /Type /Pages /Kids [%s] /Count %d >>", strings.Join(kids, " "), len(sizes)))
	for _, size := range sizes {
		objects = append(objects, fmt.Sprintf("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] >>", size[0], size[1]))
	}
	var output bytes.Buffer
	output.WriteString("%PDF-1.4\n")
	offsets := make([]int, len(objects))
	for i, object := range objects {
		offsets[i] = output.Len()
		fmt.Fprintf(&output, "%d 0 obj\n%s\nendobj\n", i+1, object)
	}
	xref := output.Len()
	fmt.Fprintf(&output, "xref\n0 %d\n0000000000 65535 f \n", len(objects)+1)
	for _, offset := range offsets {
		fmt.Fprintf(&output, "%010d 00000 n \n", offset)
	}
	fmt.Fprintf(&output, "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n", len(objects)+1, xref)
	return output.Bytes()
}

// --- F6: browser candidate semantics ---

func TestSubmitBrowserDetectionRequiresEveryKey(t *testing.T) {
	valid := validBrowserDetectionJSON(t)
	var cases []struct{ name, body string }
	for _, key := range []string{"revision", "imageWidth", "imageHeight", "coordinateSpace", "modelId", "modelRevision", "modelSha256", "candidates"} {
		var object map[string]json.RawMessage
		if err := json.Unmarshal([]byte(valid), &object); err != nil {
			t.Fatal(err)
		}
		delete(object, key)
		omitted, _ := json.Marshal(object)
		object[key] = json.RawMessage("null")
		null, _ := json.Marshal(object)
		cases = append(cases, struct{ name, body string }{"omitted " + key, string(omitted)}, struct{ name, body string }{"null " + key, string(null)})
	}
	for _, key := range []string{"x", "y", "width", "height", "confidence"} {
		candidate := map[string]any{"x": .1, "y": .1, "width": .3, "height": .3, "confidence": .8}
		delete(candidate, key)
		omitted := strings.Replace(valid, `{"x":0.1,"y":0.1,"width":0.3,"height":0.3,"confidence":0.8}`, mustJSON(t, candidate), 1)
		candidate[key] = nil
		null := strings.Replace(valid, `{"x":0.1,"y":0.1,"width":0.3,"height":0.3,"confidence":0.8}`, mustJSON(t, candidate), 1)
		cases = append(cases, struct{ name, body string }{"omitted candidate " + key, omitted}, struct{ name, body string }{"null candidate " + key, null})
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			if test.body == valid {
				t.Fatal("test body was not mutated")
			}
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			before := loadBrowserPageState(t, a)
			response := postRawBrowserDetection(a, browserDetectionTestPath, test.body)
			if response.Code != http.StatusBadRequest || browserErrorCode(t, response) != "invalid_detection" {
				t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected body changed state: before %#v after %#v", before, after)
			}
		})
	}
}

func TestSubmitBrowserDetectionConfidenceAndMinimumSize(t *testing.T) {
	// The test page is 800 x 1200, so one pixel is 1/800 wide and 1/1200 tall.
	for _, test := range []struct {
		name      string
		candidate browserDetectionCandidate
		want      int
	}{
		{name: "below model threshold", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .399}, want: http.StatusBadRequest},
		{name: "zero confidence", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: .3, Height: .3, Confidence: 0}, want: http.StatusBadRequest},
		{name: "at model threshold", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: .3, Height: .3, Confidence: .4}, want: http.StatusOK},
		{name: "sub-pixel width", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: 1e-300, Height: .3, Confidence: .9}, want: http.StatusBadRequest},
		{name: "half-pixel height", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: .3, Height: .5 / 1200, Confidence: .9}, want: http.StatusBadRequest},
		{name: "one pixel square", candidate: browserDetectionCandidate{X: .1, Y: .1, Width: 1.0 / 800, Height: 1.0 / 1200, Confidence: .9}, want: http.StatusOK},
	} {
		t.Run(test.name, func(t *testing.T) {
			a := newBrowserDetectionTestApp(t, "manga", "ltr")
			before := loadBrowserPageState(t, a)
			request := validBrowserDetectionRequest()
			request.Candidates = []browserDetectionCandidate{test.candidate}
			response := submitBrowserDetectionRequest(t, a, browserDetectionTestPath, request)
			if response.Code != test.want {
				t.Fatalf("status = %d, want %d, body = %s", response.Code, test.want, response.Body.String())
			}
			if test.want != http.StatusOK {
				if after := loadBrowserPageState(t, a); after != before {
					t.Fatalf("rejected candidate changed state: before %#v after %#v", before, after)
				}
			}
		})
	}
}

func mustJSON(t *testing.T, value any) string {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

// --- R2: PDF import fails closed without a usable pdfinfo ---

// fakePopplerPath returns a PATH directory containing a fake pdftocairo that
// records any invocation and, when pdfinfoScript is non-empty, a fake pdfinfo.
func fakePopplerPath(t *testing.T, pdfinfoScript string) (string, string) {
	t.Helper()
	dir := t.TempDir()
	marker := filepath.Join(dir, "pdftocairo-ran")
	if err := os.WriteFile(filepath.Join(dir, "pdftocairo"), []byte("#!/bin/sh\ntouch "+marker+"\nexit 1\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	if pdfinfoScript != "" {
		if err := os.WriteFile(filepath.Join(dir, "pdfinfo"), []byte("#!/bin/sh\n"+pdfinfoScript+"\n"), 0o700); err != nil {
			t.Fatal(err)
		}
	}
	return dir, marker
}

func TestRenderPDFFailsClosedWithoutUsablePdfinfo(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("sh is required for the fake Poppler tools")
	}
	for _, test := range []struct {
		name, pdfinfo, wantErr string
	}{
		{name: "pdfinfo missing", wantErr: "PDF renderer unavailable"},
		{name: "pdfinfo fails", pdfinfo: "exit 1", wantErr: "could not be inspected"},
		{name: "no page count", pdfinfo: "echo 'Title: x'", wantErr: "could not be inspected"},
		{name: "page sizes missing", pdfinfo: "echo 'Pages:           2'", wantErr: "could not be inspected"},
		{name: "one of two page sizes", pdfinfo: "echo 'Pages:           2'; echo 'Page    1 size:  612 x 792 pts'", wantErr: "could not be inspected"},
		{name: "too many pages", pdfinfo: "echo 'Pages:           21'", wantErr: "too many pages"},
	} {
		t.Run(test.name, func(t *testing.T) {
			dir, marker := fakePopplerPath(t, test.pdfinfo)
			t.Setenv("PATH", dir)
			storage := t.TempDir()
			a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), MaxEntries: 20, MaxExtracted: 1 << 20, MaxFile: 1 << 20}, slog.New(slog.NewTextHandler(io.Discard, nil)))
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = a.Close() })
			pdfPath := filepath.Join(storage, "doc.pdf")
			if err := os.WriteFile(pdfPath, minimalPDF([][2]int{{612, 792}}), 0o600); err != nil {
				t.Fatal(err)
			}
			_, err = a.renderPDF(t.Context(), pdfPath, filepath.Join(storage, "pages"), "comic_test", func(int, string) {})
			if err == nil || !strings.Contains(err.Error(), test.wantErr) {
				t.Fatalf("renderPDF error = %v, want %q", err, test.wantErr)
			}
			if _, statErr := os.Stat(marker); !os.IsNotExist(statErr) {
				t.Fatal("pdftocairo ran although the PDF could not be size-checked")
			}
		})
	}
}

func TestPDFImportWithoutPdfinfoReportsClearError(t *testing.T) {
	if _, err := exec.LookPath("sh"); err != nil {
		t.Skip("sh is required for the fake Poppler tools")
	}
	dir, marker := fakePopplerPath(t, "")
	t.Setenv("PATH", dir)
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), MaxUpload: 1 << 20, MaxEntries: 20, MaxExtracted: 1 << 20, MaxFile: 1 << 20}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	part, err := form.CreateFormFile("file", "Doc.pdf")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := part.Write(minimalPDF([][2]int{{612, 792}})); err != nil {
		t.Fatal(err)
	}
	if err := form.Close(); err != nil {
		t.Fatal(err)
	}
	request := newLocalRequest(http.MethodPost, "/api/v1/comics", &body)
	request.Header.Set("Content-Type", form.FormDataContentType())
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, request)
	if response.Code != http.StatusAccepted {
		t.Fatalf("upload status = %d, body = %s", response.Code, response.Body.String())
	}
	var comic Comic
	if err := json.Unmarshal(response.Body.Bytes(), &comic); err != nil {
		t.Fatal(err)
	}
	for deadline := time.Now().Add(5 * time.Second); comic.Status != "failed" && time.Now().Before(deadline); {
		time.Sleep(10 * time.Millisecond)
		poll := httptest.NewRecorder()
		a.Handler().ServeHTTP(poll, newLocalRequest(http.MethodGet, "/api/v1/comics/"+comic.ID, nil))
		if err := json.Unmarshal(poll.Body.Bytes(), &comic); err != nil {
			t.Fatal(err)
		}
	}
	if comic.Status != "failed" || comic.ErrorMessage != "PDF support requires pdftocairo and pdfinfo from the poppler-utils package." {
		t.Fatalf("comic = %#v", comic)
	}
	if _, statErr := os.Stat(marker); !os.IsNotExist(statErr) {
		t.Fatal("pdftocairo ran without pdfinfo")
	}
}

// --- R3: detection on a pre-existing oversized page is a client error ---

func TestDetectOnOversizedStoredPageReturns422(t *testing.T) {
	for _, test := range []struct {
		name        string
		detectorURL bool
	}{
		{name: "structural detector"},
		{name: "external detector configured", detectorURL: true},
	} {
		t.Run(test.name, func(t *testing.T) {
			detectorCalls := 0
			detectorURL := ""
			if test.detectorURL {
				detector := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
					detectorCalls++
					http.Error(w, "unexpected", http.StatusInternalServerError)
				}))
				t.Cleanup(detector.Close)
				detectorURL = detector.URL
			}
			a := newBrowserImageTestApp(t, detectorURL, time.Second)
			// Simulate a page imported before the limits existed: oversized file and stored size.
			if err := os.WriteFile(filepath.Join(a.config.StorageRoot, "comics", "browser-test", "pages", "0001.png"), headerOnlyPNG(40000, 40000), 0o600); err != nil {
				t.Fatal(err)
			}
			if _, err := a.db.Exec(`UPDATE pages SET width=40000,height=40000`); err != nil {
				t.Fatal(err)
			}
			before := loadBrowserPageState(t, a)
			for _, path := range []string{"/api/v1/comics/browser-test/pages/1/detect", "/api/v1/comics/browser-test/detect"} {
				response := httptest.NewRecorder()
				a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, path, nil))
				if response.Code != http.StatusUnprocessableEntity || browserErrorCode(t, response) != "page_too_large" ||
					!strings.Contains(response.Body.String(), "Page 1 is too large (40000 x 40000 pixels)") {
					t.Fatalf("%s status = %d, body = %s", path, response.Code, response.Body.String())
				}
			}
			if after := loadBrowserPageState(t, a); after != before {
				t.Fatalf("rejected detection changed state: before %#v after %#v", before, after)
			}
			if detectorCalls != 0 {
				t.Fatalf("external detector was called %d times for an oversized page", detectorCalls)
			}
		})
	}
}

func TestDetectComicRejectsOversizedFileWithStaleStoredSize(t *testing.T) {
	a := newBrowserImageTestApp(t, "", 0)
	// The stored size is within limits but the file on disk is oversized.
	if err := os.WriteFile(filepath.Join(a.config.StorageRoot, "comics", "browser-test", "pages", "0001.png"), headerOnlyPNG(40000, 40000), 0o600); err != nil {
		t.Fatal(err)
	}
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/detect", nil))
	if response.Code != http.StatusUnprocessableEntity || browserErrorCode(t, response) != "page_too_large" {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
}

func TestRenderPDFImportsNormalPageWithRealPoppler(t *testing.T) {
	for _, tool := range []string{"pdftocairo", "pdfinfo"} {
		if _, err := exec.LookPath(tool); err != nil {
			t.Skipf("%s is not installed", tool)
		}
	}
	storage := t.TempDir()
	a, err := New(Config{StorageRoot: storage, DatabasePath: filepath.Join(storage, "test.db"), MaxEntries: 20, MaxExtracted: 10 << 20, MaxFile: 10 << 20}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = a.Close() })
	pdfPath := filepath.Join(storage, "letter.pdf")
	if err := os.WriteFile(pdfPath, minimalPDF([][2]int{{612, 792}, {396, 612}}), 0o600); err != nil {
		t.Fatal(err)
	}
	pages, err := a.renderPDF(t.Context(), pdfPath, filepath.Join(storage, "pages"), "comic_test", func(int, string) {})
	if err != nil {
		t.Fatal(err)
	}
	// 612 x 792 pt at 160 DPI is 1360 x 1760 px; 396 x 612 pt is 880 x 1360 px.
	if len(pages) != 2 || pages[0].Width != 1360 || pages[0].Height != 1760 || pages[1].Width != 880 || pages[1].Height != 1360 || pages[0].MediaType != "image/jpeg" {
		t.Fatalf("rendered pages = %#v", pages)
	}
}

// addBrowserTestPage adds page number to the browser-test comic, backed by contents.
func addBrowserTestPage(t *testing.T, a *App, number int, contents []byte) {
	t.Helper()
	relative := fmt.Sprintf("comics/browser-test/pages/%04d.png", number)
	if contents != nil {
		if err := os.WriteFile(filepath.Join(a.config.StorageRoot, relative), contents, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := a.db.Exec(`INSERT INTO pages(comic_id,number,image_path,width,height,media_type) VALUES('browser-test',?,?,2,3,'image/png')`, number, relative); err != nil {
		t.Fatal(err)
	}
}

func browserTestPageRevisions(t *testing.T, a *App) map[int]int {
	t.Helper()
	rows, err := a.db.Query(`SELECT number,revision FROM pages WHERE comic_id='browser-test'`)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	revisions := map[int]int{}
	for rows.Next() {
		var number, revision int
		if err := rows.Scan(&number, &revision); err != nil {
			t.Fatal(err)
		}
		revisions[number] = revision
	}
	return revisions
}

// A later page whose file is oversized while its stored size is stale must not
// let earlier pages be re-detected before the 422.
func TestDetectComicOversizedLaterFileDetectsNothing(t *testing.T) {
	a := newBrowserImageTestApp(t, "", 0)
	addBrowserTestPage(t, a, 2, headerOnlyPNG(40000, 40000)) // stored as 2 x 3
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/detect", nil))
	if response.Code != http.StatusUnprocessableEntity || !strings.Contains(response.Body.String(), "Page 2 is too large") {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
	var frames int
	if err := a.db.QueryRow(`SELECT COUNT(*) FROM panels`).Scan(&frames); err != nil {
		t.Fatal(err)
	}
	if revisions := browserTestPageRevisions(t, a); revisions[1] != 0 || revisions[2] != 0 || frames != 0 {
		t.Fatalf("page_too_large committed earlier pages: revisions %v, frames %d", revisions, frames)
	}
}

// Documented behavior (docs/phases/phase-0/CURRENT_API_CONTRACTS.md: "Each page
// is saved independently"): another failure midway keeps the pages already
// detected, each with exactly one revision increment, and leaves later pages
// untouched.
func TestDetectComicMidwayFailureKeepsEarlierPagesIndependently(t *testing.T) {
	a := newBrowserImageTestApp(t, "", 0)
	addBrowserTestPage(t, a, 2, nil) // stored page whose file is missing
	addBrowserTestPage(t, a, 3, pngImage(t))
	response := httptest.NewRecorder()
	a.Handler().ServeHTTP(response, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/detect", nil))
	if response.Code != http.StatusInternalServerError || browserErrorCode(t, response) != "detection_error" {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
	revisions := browserTestPageRevisions(t, a)
	if revisions[1] != 1 || revisions[2] != 0 || revisions[3] != 0 {
		t.Fatalf("revisions after midway failure = %v, want page 1 committed once and pages 2-3 untouched", revisions)
	}
	var page1Frames, laterFrames int
	if err := a.db.QueryRow(`SELECT COUNT(CASE WHEN pg.number=1 THEN 1 END),COUNT(CASE WHEN pg.number>1 THEN 1 END) FROM panels p JOIN pages pg ON pg.id=p.page_id`).Scan(&page1Frames, &laterFrames); err != nil {
		t.Fatal(err)
	}
	if page1Frames == 0 || laterFrames != 0 {
		t.Fatalf("frames after midway failure: page 1 = %d, later = %d", page1Frames, laterFrames)
	}
	// A retry after fixing the page continues from the current revisions.
	if err := os.WriteFile(filepath.Join(a.config.StorageRoot, "comics/browser-test/pages/0002.png"), pngImage(t), 0o600); err != nil {
		t.Fatal(err)
	}
	retry := httptest.NewRecorder()
	a.Handler().ServeHTTP(retry, newLocalRequest(http.MethodPost, "/api/v1/comics/browser-test/detect", nil))
	if retry.Code != http.StatusOK {
		t.Fatalf("retry status = %d, body = %s", retry.Code, retry.Body.String())
	}
	if revisions := browserTestPageRevisions(t, a); revisions[1] != 2 || revisions[2] != 1 || revisions[3] != 1 {
		t.Fatalf("revisions after retry = %v", revisions)
	}
}
