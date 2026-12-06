package app

import "slices"

// browserModelStatus is a registry entry's lifecycle state. Only identities
// whose entry is active or deprecated are accepted by the browser-detection
// route; revoked and unknown identities are rejected before any write.
type browserModelStatus string

const (
	browserModelActive     browserModelStatus = "active"
	browserModelDeprecated browserModelStatus = "deprecated"
	browserModelRevoked    browserModelStatus = "revoked"
)

// browserModel is one pinned on-device panel model. The submitted
// (modelId, modelRevision, modelSha256) triple selects an entry, and the entry
// decides which stored content types it may write frames for, its confidence
// floor, and its candidate cap.
type browserModel struct {
	Key           string
	Status        browserModelStatus
	ModelID       string
	Revision      string
	SHA256        string
	ContentTypes  []string
	MinConfidence float64
	MaxCandidates int
}

// ModelVersion is the provenance string stored in panels.model_version. The
// format is unchanged from Phase 2: browser/<modelId>@<revision>+sha256:<sha256>.
func (m browserModel) ModelVersion() string {
	return "browser/" + m.ModelID + "@" + m.Revision + "+sha256:" + m.SHA256
}

// supportsContentType reports whether the entry may write frames for a page of
// the given stored comics.content_type.
func (m browserModel) supportsContentType(contentType string) bool {
	return slices.Contains(m.ContentTypes, contentType)
}

// browserModels is the trusted allowlist of browser models. It is pinned in
// code rather than read from served configuration (security finding F4), and
// tests require it to equal models/registry.json, the build-time source of
// truth. Rolling a model back means changing its status here and in the
// registry, then rebuilding.
var browserModels = []browserModel{
	{
		Key:           "manga-b1",
		Status:        browserModelActive,
		ModelID:       browserDetectionModelID,
		Revision:      browserDetectionModelRevision,
		SHA256:        browserDetectionModelSHA256,
		ContentTypes:  []string{"manga"},
		MinConfidence: browserDetectionMinConfidence,
		MaxCandidates: browserDetectionMaxCandidates,
	},
	{
		// The revision is the first 7 hex digits of the training provenance.json
		// SHA-256 (OWNER_DECISIONS 31, Q3); the C1 model has no git commit.
		Key:           "comic-c1",
		Status:        browserModelActive,
		ModelID:       "panel-reader/comic-panel-yolo11s-seg",
		Revision:      "a06a192",
		SHA256:        "d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9",
		ContentTypes:  []string{"comic"},
		MinConfidence: 0.6,
		MaxCandidates: browserDetectionMaxCandidates,
	},
}

// lookupBrowserModel returns the pinned entry for an exact identity triple. It
// reports false for an unknown triple (including a mix of two entries' fields)
// and for a revoked entry. Comparison is exact and case-sensitive.
func lookupBrowserModel(modelID, revision, sha256 string) (browserModel, bool) {
	for _, model := range browserModels {
		if model.ModelID == modelID && model.Revision == revision && model.SHA256 == sha256 {
			if model.Status != browserModelActive && model.Status != browserModelDeprecated {
				return browserModel{}, false
			}
			return model, true
		}
	}
	return browserModel{}, false
}
