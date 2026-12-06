package app

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"slices"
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

// TestModelRegistryEntriesMatchManifests checks every registry entry against
// the frontend manifest it names. The browser builds its request identity from
// the manifest (model_id, source.file_commit, lowercased source.sha256), so a
// mismatch would only surface as a runtime 400 invalid_detection.
func TestModelRegistryEntriesMatchManifests(t *testing.T) {
	registry := loadModelRegistry(t)
	for _, entry := range registry.Entries {
		t.Run(entry.Key, func(t *testing.T) {
			if !strings.HasPrefix(entry.Manifest, "/models/") || strings.Contains(entry.Manifest, "..") || !strings.HasSuffix(entry.Manifest, ".json") {
				t.Fatalf("manifest path %q is not a same-origin /models/*.json path", entry.Manifest)
			}
			path := findRepositoryFile(t, filepath.Join("frontend", "public", filepath.FromSlash(strings.TrimPrefix(entry.Manifest, "/"))))
			contents, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			var manifest struct {
				SchemaVersion  int      `json:"schema_version"`
				ModelID        string   `json:"model_id"`
				Family         string   `json:"family"`
				ContentTypes   []string `json:"content_types"`
				OutputGeometry string   `json:"output_geometry"`
				Source         struct {
					Kind             string `json:"kind"`
					FileCommit       string `json:"file_commit"`
					File             string `json:"file"`
					SHA256           string `json:"sha256"`
					SizeBytes        int64  `json:"size_bytes"`
					ProvenanceSHA256 string `json:"provenance_sha256"`
					CheckpointSHA256 string `json:"checkpoint_sha256"`
				} `json:"source"`
				Licence struct {
					SPDX  string   `json:"spdx"`
					Files []string `json:"files"`
					Usage string   `json:"usage"`
				} `json:"licence"`
				Attribution  string `json:"attribution"`
				TrainingData struct {
					Attribution string `json:"attribution"`
				} `json:"training_data"`
				Decoding struct {
					Threshold float64         `json:"threshold"`
					NMS       json.RawMessage `json:"nms"`
				} `json:"decoding"`
			}
			if err := json.Unmarshal(contents, &manifest); err != nil {
				t.Fatalf("parse %s: %v", path, err)
			}
			if manifest.SchemaVersion != entry.ManifestSchema {
				t.Errorf("schema_version = %d, registry manifestSchema = %d", manifest.SchemaVersion, entry.ManifestSchema)
			}
			if manifest.ModelID != entry.ModelID || manifest.Source.FileCommit != entry.Revision || strings.ToLower(manifest.Source.SHA256) != entry.SHA256 {
				t.Errorf("manifest identity (%q, %q, %q), registry (%q, %q, %q)", manifest.ModelID, manifest.Source.FileCommit, manifest.Source.SHA256, entry.ModelID, entry.Revision, entry.SHA256)
			}
			if manifest.Source.File != entry.File || manifest.Source.SizeBytes != entry.SizeBytes {
				t.Errorf("manifest file/size (%q, %d), registry (%q, %d)", manifest.Source.File, manifest.Source.SizeBytes, entry.File, entry.SizeBytes)
			}
			if manifest.Decoding.Threshold != entry.MinConfidence {
				t.Errorf("manifest decoding.threshold = %v, registry minConfidence = %v", manifest.Decoding.Threshold, entry.MinConfidence)
			}
			switch entry.ManifestSchema {
			case 1:
				// v1 is the Phase 2 RF-DETR manifest: no NMS, attribution under training_data.
				if string(manifest.Decoding.NMS) != "false" {
					t.Errorf("v1 decoding.nms = %s, want false", manifest.Decoding.NMS)
				}
				if manifest.TrainingData.Attribution != entry.Licence.Attribution {
					t.Errorf("v1 training_data.attribution = %q, registry licence.attribution = %q", manifest.TrainingData.Attribution, entry.Licence.Attribution)
				}
			case 2:
				var nms struct {
					MaxDet int `json:"max_det"`
				}
				if err := json.Unmarshal(manifest.Decoding.NMS, &nms); err != nil {
					t.Fatalf("v2 decoding.nms: %v", err)
				}
				if nms.MaxDet != entry.MaxCandidates {
					t.Errorf("v2 decoding.nms.max_det = %d, registry maxCandidates = %d", nms.MaxDet, entry.MaxCandidates)
				}
				if manifest.Family != entry.Family || manifest.OutputGeometry != entry.OutputGeometry || !slices.Equal(manifest.ContentTypes, entry.ContentTypes) {
					t.Errorf("v2 family/output_geometry/content_types (%q, %q, %q), registry (%q, %q, %q)",
						manifest.Family, manifest.OutputGeometry, manifest.ContentTypes, entry.Family, entry.OutputGeometry, entry.ContentTypes)
				}
				if manifest.Source.Kind != entry.Source.Kind || manifest.Source.ProvenanceSHA256 != entry.Source.ProvenanceSHA256 || manifest.Source.CheckpointSHA256 != entry.Source.CheckpointSHA256 {
					t.Errorf("v2 source kind/provenance/checkpoint (%q, %q, %q), registry (%q, %q, %q)", manifest.Source.Kind, manifest.Source.ProvenanceSHA256, manifest.Source.CheckpointSHA256,
						entry.Source.Kind, entry.Source.ProvenanceSHA256, entry.Source.CheckpointSHA256)
				}
				if manifest.Licence.SPDX != entry.Licence.SPDX || !slices.Equal(manifest.Licence.Files, entry.Licence.Files) || manifest.Licence.Usage != entry.Licence.Usage ||
					manifest.Attribution != entry.Licence.Attribution {
					t.Errorf("v2 licence/attribution (%q, %q, %q, %q) does not mirror the registry licence %+v", manifest.Licence.SPDX, manifest.Licence.Files, manifest.Licence.Usage, manifest.Attribution, entry.Licence)
				}
			default:
				t.Errorf("unsupported manifestSchema %d", entry.ManifestSchema)
			}
		})
	}
}
