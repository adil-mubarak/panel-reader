package app

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"testing"
)

// browserModelRegistryPath is the checked-in build-time model registry,
// relative to the repository root.
var browserModelRegistryPath = filepath.Join("models", "registry.json")

var lowercaseSHA256 = regexp.MustCompile(`^[a-f0-9]{64}$`)

type registryEntry struct {
	Key            string   `json:"key"`
	Status         string   `json:"status"`
	ModelID        string   `json:"modelId"`
	Revision       string   `json:"revision"`
	SHA256         string   `json:"sha256"`
	SizeBytes      int64    `json:"sizeBytes"`
	File           string   `json:"file"`
	Manifest       string   `json:"manifest"`
	ManifestSchema int      `json:"manifestSchema"`
	Family         string   `json:"family"`
	OutputGeometry string   `json:"outputGeometry"`
	ContentTypes   []string `json:"contentTypes"`
	MinConfidence  float64  `json:"minConfidence"`
	MaxCandidates  int      `json:"maxCandidates"`
	Source         struct {
		Kind             string `json:"kind"`
		Repository       string `json:"repository"`
		ProvenanceSHA256 string `json:"provenanceSha256"`
		CheckpointSHA256 string `json:"checkpointSha256"`
	} `json:"source"`
	Licence struct {
		SPDX        string   `json:"spdx"`
		Files       []string `json:"files"`
		Attribution string   `json:"attribution"`
		Usage       string   `json:"usage"`
	} `json:"licence"`
}

type modelRegistry struct {
	RegistryVersion int               `json:"registryVersion"`
	Defaults        map[string]string `json:"defaults"`
	Entries         []registryEntry   `json:"entries"`
}

// loadModelRegistry parses models/registry.json strictly, so a new or renamed
// registry field fails here instead of being silently ignored by Go.
func loadModelRegistry(t *testing.T) modelRegistry {
	t.Helper()
	path := findRepositoryFile(t, browserModelRegistryPath)
	contents, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var registry modelRegistry
	decoder := json.NewDecoder(bytes.NewReader(contents))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&registry); err != nil {
		t.Fatalf("parse %s: %v", path, err)
	}
	if registry.RegistryVersion != 1 {
		t.Fatalf("registryVersion = %d, want 1", registry.RegistryVersion)
	}
	return registry
}

// withBrowserModels replaces the pinned table for one test. Tests in this
// package do not run in parallel, so the swap cannot leak into another test.
func withBrowserModels(t *testing.T, models []browserModel) {
	t.Helper()
	previous := browserModels
	browserModels = models
	t.Cleanup(func() { browserModels = previous })
}

func browserModelByKey(t *testing.T, key string) browserModel {
	t.Helper()
	for _, model := range browserModels {
		if model.Key == key {
			return model
		}
	}
	t.Fatalf("pinned browser model %q not found", key)
	return browserModel{}
}

// TestBrowserModelTableMatchesRegistry keeps the Go allowlist equal to
// models/registry.json: same keys in the same order, and the same identity,
// status, content types, confidence floor and candidate cap for each.
func TestBrowserModelTableMatchesRegistry(t *testing.T) {
	registry := loadModelRegistry(t)
	if len(registry.Entries) != len(browserModels) {
		t.Fatalf("registry has %d entries, Go table has %d", len(registry.Entries), len(browserModels))
	}
	for i, entry := range registry.Entries {
		model := browserModels[i]
		if model.Key != entry.Key {
			t.Errorf("entry %d key: Go %q, registry %q", i, model.Key, entry.Key)
			continue
		}
		if string(model.Status) != entry.Status {
			t.Errorf("%s status: Go %q, registry %q", entry.Key, model.Status, entry.Status)
		}
		if model.ModelID != entry.ModelID || model.Revision != entry.Revision || model.SHA256 != entry.SHA256 {
			t.Errorf("%s identity: Go (%q, %q, %q), registry (%q, %q, %q)", entry.Key, model.ModelID, model.Revision, model.SHA256, entry.ModelID, entry.Revision, entry.SHA256)
		}
		if !slices.Equal(model.ContentTypes, entry.ContentTypes) {
			t.Errorf("%s contentTypes: Go %q, registry %q", entry.Key, model.ContentTypes, entry.ContentTypes)
		}
		if model.MinConfidence != entry.MinConfidence {
			t.Errorf("%s minConfidence: Go %v, registry %v", entry.Key, model.MinConfidence, entry.MinConfidence)
		}
		if model.MaxCandidates != entry.MaxCandidates {
			t.Errorf("%s maxCandidates: Go %d, registry %d", entry.Key, model.MaxCandidates, entry.MaxCandidates)
		}
	}
}

// TestModelRegistryRules enforces the registry rules from
// MODEL_REGISTRY_DESIGN §1.2, which are checked by tests rather than parsed at
// runtime.
func TestModelRegistryRules(t *testing.T) {
	registry := loadModelRegistry(t)
	validTypes := []string{"comic", "manga", "webtoon"}
	byKey := map[string]registryEntry{}
	triples := map[[3]string]string{}
	for _, entry := range registry.Entries {
		if _, duplicate := byKey[entry.Key]; duplicate || entry.Key == "" || entry.Key == "server" {
			t.Errorf("entry key %q is empty, reserved or duplicated", entry.Key)
		}
		byKey[entry.Key] = entry
		triple := [3]string{entry.ModelID, entry.Revision, entry.SHA256}
		if other, duplicate := triples[triple]; duplicate {
			t.Errorf("entries %q and %q share the identity triple %q", other, entry.Key, triple)
		}
		triples[triple] = entry.Key
		if !slices.Contains([]string{"active", "deprecated", "revoked"}, entry.Status) {
			t.Errorf("%s status %q is not active, deprecated or revoked", entry.Key, entry.Status)
		}
		if entry.ModelID == "" || entry.Revision == "" || !lowercaseSHA256.MatchString(entry.SHA256) {
			t.Errorf("%s identity (%q, %q, %q) is incomplete or the digest is not lowercase SHA-256", entry.Key, entry.ModelID, entry.Revision, entry.SHA256)
		}
		if len(entry.ContentTypes) == 0 {
			t.Errorf("%s lists no content types", entry.Key)
		}
		for _, contentType := range entry.ContentTypes {
			if !slices.Contains(validTypes, contentType) {
				t.Errorf("%s content type %q is not comic, manga or webtoon", entry.Key, contentType)
			}
		}
		if !(entry.MinConfidence > 0 && entry.MinConfidence <= 1) {
			t.Errorf("%s minConfidence %v is outside (0, 1]", entry.Key, entry.MinConfidence)
		}
		if entry.MaxCandidates < 1 || entry.MaxCandidates > browserDetectionMaxCandidates {
			t.Errorf("%s maxCandidates %d is outside [1, %d]", entry.Key, entry.MaxCandidates, browserDetectionMaxCandidates)
		}
		if entry.OutputGeometry != "box" {
			t.Errorf("%s outputGeometry %q: the browser-detection request is box-only", entry.Key, entry.OutputGeometry)
		}
	}
	for _, contentType := range validTypes {
		target, ok := registry.Defaults[contentType]
		if !ok {
			t.Errorf("defaults has no entry for %q", contentType)
			continue
		}
		if target == "server" {
			continue
		}
		entry, ok := byKey[target]
		if !ok || entry.Status != "active" || !slices.Contains(entry.ContentTypes, contentType) {
			t.Errorf("defaults.%s = %q must be \"server\" or an active entry that lists %q", contentType, target, contentType)
		}
	}
	for contentType := range registry.Defaults {
		if !slices.Contains(validTypes, contentType) {
			t.Errorf("defaults has unknown content type %q", contentType)
		}
	}
	if registry.Defaults["webtoon"] != "server" {
		t.Errorf("defaults.webtoon = %q; no browser model has been evaluated for webtoon", registry.Defaults["webtoon"])
	}
}

func TestBrowserModelTablePinsPhase2MangaIdentity(t *testing.T) {
	model := browserModelByKey(t, "manga-b1")
	if model.ModelID != browserDetectionModelID || model.Revision != browserDetectionModelRevision || model.SHA256 != browserDetectionModelSHA256 ||
		model.MinConfidence != browserDetectionMinConfidence || model.MaxCandidates != browserDetectionMaxCandidates || !slices.Equal(model.ContentTypes, []string{"manga"}) {
		t.Fatalf("manga-b1 entry drifted from the Phase 2 constants: %#v", model)
	}
	if model.ModelVersion() != browserDetectionModelVersion {
		t.Fatalf("manga-b1 ModelVersion() = %q, want %q", model.ModelVersion(), browserDetectionModelVersion)
	}
	comic := browserModelByKey(t, "comic-c1")
	if want := "browser/panel-reader/comic-panel-yolo11s-seg@a06a192+sha256:d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9"; comic.ModelVersion() != want {
		t.Fatalf("comic-c1 ModelVersion() = %q, want %q", comic.ModelVersion(), want)
	}
}

func TestLookupBrowserModel(t *testing.T) {
	manga := browserModelByKey(t, "manga-b1")
	comic := browserModelByKey(t, "comic-c1")
	for _, model := range []browserModel{manga, comic} {
		got, ok := lookupBrowserModel(model.ModelID, model.Revision, model.SHA256)
		if !ok || got.Key != model.Key {
			t.Errorf("lookup %s = (%q, %v), want the entry", model.Key, got.Key, ok)
		}
	}
	rejected := []struct {
		name                   string
		modelID, revision, sha string
	}{
		{"unknown id", "other/model", manga.Revision, manga.SHA256},
		{"C1 id with B1 digest", comic.ModelID, comic.Revision, manga.SHA256},
		{"B1 id with C1 revision", manga.ModelID, comic.Revision, manga.SHA256},
		{"C1 identity with B1 revision", comic.ModelID, manga.Revision, comic.SHA256},
		{"uppercase digest", comic.ModelID, comic.Revision, "D9CBFD053FFEA0BD74A56471A1271EEF367762B7CE466C58C8199483EF5394E9"},
		{"empty", "", "", ""},
	}
	for _, test := range rejected {
		if got, ok := lookupBrowserModel(test.modelID, test.revision, test.sha); ok {
			t.Errorf("%s: lookup accepted %q", test.name, got.Key)
		}
	}
}

func TestLookupBrowserModelHonoursStatus(t *testing.T) {
	base := browserModelByKey(t, "comic-c1")
	for _, test := range []struct {
		status browserModelStatus
		want   bool
	}{
		{browserModelActive, true},
		{browserModelDeprecated, true},
		{browserModelRevoked, false},
		{browserModelStatus("unknown"), false},
		{browserModelStatus(""), false},
	} {
		model := base
		model.Status = test.status
		withBrowserModels(t, []browserModel{model})
		if _, ok := lookupBrowserModel(base.ModelID, base.Revision, base.SHA256); ok != test.want {
			t.Errorf("status %q: lookup ok = %v, want %v", test.status, ok, test.want)
		}
	}
}
