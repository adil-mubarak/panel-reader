package app

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// browserModelManifestPath is the frontend's checked-in model manifest, relative
// to the repository root.
var browserModelManifestPath = filepath.Join("frontend", "public", "models", "manga-panel-rfdetr.v1.json")

// findRepositoryFile walks up from the test's working directory (the package
// directory under `go test`) until it finds relative.
func findRepositoryFile(t *testing.T, relative string) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for {
		candidate := filepath.Join(dir, relative)
		if _, err := os.Stat(candidate); err == nil {
			return candidate
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatalf("could not find %s in any parent of the test working directory", relative)
		}
		dir = parent
	}
}

// TestBrowserDetectionModelIdentityMatchesFrontendManifest keeps the Go
// allowlist in step with the manifest the browser uses to build requests. The
// frontend sends model_id, source.file_commit, and lowercased source.sha256;
// a manifest bump without a matching Go change would otherwise surface only as
// a runtime 400 invalid_detection.
func TestBrowserDetectionModelIdentityMatchesFrontendManifest(t *testing.T) {
	path := findRepositoryFile(t, browserModelManifestPath)
	contents, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var manifest struct {
		ModelID string `json:"model_id"`
		Source  struct {
			FileCommit string `json:"file_commit"`
			SHA256     string `json:"sha256"`
		} `json:"source"`
	}
	if err := json.Unmarshal(contents, &manifest); err != nil {
		t.Fatalf("parse %s: %v", path, err)
	}
	if manifest.ModelID != browserDetectionModelID {
		t.Errorf("manifest model_id = %q, Go browserDetectionModelID = %q", manifest.ModelID, browserDetectionModelID)
	}
	if manifest.Source.FileCommit != browserDetectionModelRevision {
		t.Errorf("manifest source.file_commit = %q, Go browserDetectionModelRevision = %q", manifest.Source.FileCommit, browserDetectionModelRevision)
	}
	if got := strings.ToLower(manifest.Source.SHA256); got != browserDetectionModelSHA256 {
		t.Errorf("manifest source.sha256 (lowercased) = %q, Go browserDetectionModelSHA256 = %q", got, browserDetectionModelSHA256)
	}
	if !regexp.MustCompile(`^[a-f0-9]{64}$`).MatchString(browserDetectionModelSHA256) {
		t.Errorf("Go browserDetectionModelSHA256 = %q is not a lowercase SHA-256 digest", browserDetectionModelSHA256)
	}
	want := "browser/" + manifest.ModelID + "@" + manifest.Source.FileCommit + "+sha256:" + strings.ToLower(manifest.Source.SHA256)
	if browserDetectionModelVersion != want {
		t.Errorf("Go browserDetectionModelVersion = %q, want %q", browserDetectionModelVersion, want)
	}
}
