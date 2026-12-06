# Phase 3 Model Release Manifest

**Status:** a record of what C1 is, what pins it, and how to install and roll it back. **It is not a release approval.** Release is the owner's decision and is not granted. C1 is for **personal use on localhost only** (owner decisions 2, 30 and 31). Hashes were recomputed on 2026-12-07 with `sha256sum` and `stat`.

[Documentation index](../../README.md) · [Model comparison](./MODEL_COMPARISON.md) · [ONNX export and parity validation](./ONNX_EXPORT_VALIDATION.md) · [Registry design](./MODEL_REGISTRY_DESIGN.md) · [Owner decisions](./OWNER_DECISIONS.md) · [Third-party notices](../../../THIRD_PARTY_NOTICES.md)

## 1. Scope

| Content type | Browser model | Registry key | Rollback target |
|---|---|---|---|
| `comic` | C1, YOLO11s-seg | `comic-c1` | **Server detection only** (decision 31, Q2). B1 is not added for `comic` |
| `manga` | B1, RF-DETR (unchanged from Phase 2) | `manga-b1` | Server detection |
| `webtoon` | none | none | Server detection |

C1 is box-only and rectangular. It is opt-in per content type, and server detection is used when no choice is saved. The model binaries are git-ignored and are not committed.

## 2. Model identities

| Field | C1 `comic-c1` | B1 `manga-b1` (reference) |
|---|---|---|
| Model ID | `panel-reader/comic-panel-yolo11s-seg` | `forkger/manga-panel-rfdetr` |
| Revision | `a06a192` (first 7 hex digits of the training `provenance.json` sha256; there is no git or Hugging Face commit) | `0f3e11d` |
| ONNX file | `frontend/public/models/comic-panel-yolo11s-seg-1024.onnx` | `frontend/public/models/manga-panel-rfdetr-med-576.onnx` |
| Size | 40,774,824 bytes | 120,592,688 bytes |
| SHA-256 | `d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9` | `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29` |
| Family, geometry | `yolo-seg`, box | `rfdetr-box`, box |
| Input | `[1, 3, 1024, 1024]`, letterbox pad 114, RGB / 255 | `[1, 3, 576, 576]`, stretch, ImageNet normalisation |
| Minimum confidence enforced by the Go route | 0.6 | 0.4 |
| Maximum candidates | 300 | 300 |
| Provenance sha256 | `a06a1927432c98483f57b24209856cd723d1a80021e91b932005e62475d3a68f` | none (Hugging Face source) |
| Checkpoint sha256 | `0b9a8c6b3b859b06a81fe46deda2b21396f8a49b61759fc060fcabe47fb86461` (`best.pt`, epoch 110) | n/a |
| Stored frame provenance | `browser/panel-reader/comic-panel-yolo11s-seg@a06a192+sha256:d9cbfd05…94e9` | unchanged from Phase 2 |
| Training data | DCM772 v2 train + valid; test books held out; leak check passed | Manga109-s, per its model card (not audited) |
| Training stack | ultralytics 8.3.230, torch 2.11.0+cu130, onnx 1.20.1, ONNX opset 17, Kaggle T4 | n/a |

**Pinning.** Identity is pinned in code, never fetched at runtime: Go `browserModels` (`backend/internal/app/browser_model_registry.go`), TypeScript `PINNED_BROWSER_MODELS` (`frontend/src/reader/inference/manifest.ts`), and the build-time source of truth `models/registry.json`. Tests require all three to be equal. The backend accepts a submission only for an exact, case-sensitive (model ID, revision, sha256) triple of an active entry, checks the stored content type of the page, and enforces that entry's confidence floor and candidate cap.

## 3. Licence and notice files

| File (`frontend/public/models/`) | Role | SHA-256 | Bytes |
|---|---|---|---|
| `LICENSE-ultralytics-AGPL-3.0` | AGPL-3.0 text, copied from the installed Ultralytics distribution licence | `0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0` | 34,523 |
| `NOTICE-comic-panel-yolo11s-seg` | C1 attribution and personal-use notice | `2b1e2a2faa387529d29952f500a07b4c517c04c0d2ca18b78bb9d3bae674ff44` | 1,789 |
| `LICENSE` | B1 licence (Apache-2.0) | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` | 11,358 |
| `NOTICE` | B1 notice | `07356fec65c96c22b2762cc6c7d965e38ce96c6adc9767dd297c2e82170f5aad` | 428 |

C1's licence position:
- **AGPL-3.0** from Ultralytics for the fine-tuned weights, and **no stated licence** for the DCM772 annotations.
- **Personal use only.** The app with C1 stays on localhost until an AGPL-3.0 and DCM772 licence review is done (decision 31, Q6). The Phase 2 legal-review waiver does not cover C1.
- **Not technically enforced.** `npm run build` copies an installed C1 file into `frontend/dist/models/`. A Vite plugin (`panel-reader-personal-only-model-warning`) only prints a **warning** at build time for any installed model whose registry entry says `usage: personal-only`. It never fails the build. Vite and the Go server bind to 127.0.0.1 by default, but flags and environment variables can widen that. **Do not host or share `frontend/dist` while C1 is installed.**
- Attribution shown in the editor and recorded in `THIRD_PARTY_NOTICES.md`. The DCM772 link target in the editor was not verified.

Related file hashes (for reproducing this manifest):

| File | SHA-256 |
|---|---|
| `models/registry.json` | `e7d361c5582e278be6d5ec3f8f274ee73e0cf7a7bb7cf42072753e6c2de6c5ff` |
| `frontend/public/models/comic-panel-yolo11s-seg.v2.json` (manifest schema 2) | `0c5e035b9b2770a0106ca62c0679b567df189a50a990e2e83cf01839b3cf1b81` |
| `scripts/install_local_browser_model.py` | `82d9a00933c24b47b9f46acbbf09fc781eb89f5724747e25b1917e13ff1de340` |
| `ai-service/scripts/evaluate_detections.py` (harness) | `e55057317ed9521a864cb3c281527c80be8691610fc3ddd5cc54a6e5925129db` |
| `ai-service/scripts/predict_yolo_seg_onnx.py` (locked inference) | `ba2e024f7225f1935d2c8fd5005e5d0dc4a42244d110584fd98ea04ee27388d7` |
| `ai-service/scripts/panel_predict_common.py` (locked) | `d1273784389bf70f16c7daa41c471f97134e345416b89c71af40f85910e33133` |
| `ai-service/scripts/yolo_seg_browser_reference.py` (parity reference) | `6e51790ed7f7142802299693301f1851af1642ced2f96eead80d28670c8a8229` |
| `ai-service/scripts/select_valid_threshold.py` (threshold tool) | `a449e7a89b75cbfc1c2548d52315d2a4e3d5d3b5a2d3844b9c22be4b7d9eff3f` |
| Candidate lock record C1 (outside the repository) | `826268adbc33cda71e0fd98197a1c5f36e21a68f6e52f0eff01e6d0013ea4edc` |
| Pre-registration (`CANDIDATE_DECISION_PREREGISTRATION.md`) | `9fbac9799416dbebaa3970c72115e97302f9ff8580a3012235848e6107aaf64c` (as recorded in the lock record; `sha256sum -c` of the sidecar passes) |

C2 (not selected, not shipped): ONNX `f1c5eacc249dde85c2a5591746e6f5b52a8031f3bc6143295c3de71d33c4717d`, 126,772,589 bytes; lock record `3e75565ad49b19ac4933182e444a3b178a998ba82a6e314e5dfc4852eed81551`.

## 4. Install (optional, offline)

C1 has no public download. Install the locally trained file from a path you hold:

```sh
make browser-model-comic SOURCE=/path/to/best.onnx
```

It runs `python3 scripts/install_local_browser_model.py --key comic-c1 --source <path>`. The script does no network access. It reads the file name, size and SHA-256 from `models/registry.json` and refuses anything that does not match. It also refuses a source that is a symlink or not a regular file (including a FIFO), a file over 64 MiB, and an install while a licence file named by the registry entry is missing next to the model. It writes through a temporary file in the destination directory and an atomic replace. Its own licence-file check runs only at install time, not on a model that is already installed.

Then opt in per content type in the editor (Comic provider choice). The choice is stored in browser `localStorage` under `panel-reader:auto-detect-provider:comic` (Manga uses `panel-reader:auto-detect-provider`). With no saved choice, server detection is used.

Checks after install:

```sh
sha256sum frontend/public/models/comic-panel-yolo11s-seg-1024.onnx   # expect d9cbfd05…94e9
stat -c %s frontend/public/models/comic-panel-yolo11s-seg-1024.onnx  # expect 40774824
```

The ONNX file sits in git-ignored paths; do not commit it. The worker re-verifies the sha256 of the model bytes before creating a session, on both the cache path and the network path.

## 5. Rollback (comic returns to server detection)

Rollback is a rebuild, not a runtime switch.

1. In `frontend/src/reader/inference/manifest.ts`, set `defaults.comic` to `"server"` in `PINNED_BROWSER_MODELS`. In `models/registry.json`, set `defaults.comic` to `"server"` as well.
2. Update the registry test that asserts the shipped default (`frontend/tests/model-registry.test.ts`, the `comic → C1` content-type case), so the pin table and registry stay equal. In the rehearsal, 8 of 9 tests passed and this was the single expected failure.
3. Run `cd frontend && npm run build` and `cd frontend && npm run test:inference`, then restart the preview or dev server.
4. Optional, to also refuse C1 submissions on the Go side: set `comic-c1` `Status` to `browserModelRevoked` in `browserModels`, and `status` to `"revoked"` in `models/registry.json` and in the TypeScript pin table, then `cd backend && go test ./...`. In the rehearsal the Go side was **not** exercised, so this step is untested. Without it, the route still accepts a C1 submission after a frontend rollback.
5. Existing C1 frames stay as stored (they keep the C1 `modelVersion`, and the stored JSON was byte-identical after the rehearsal). Users can re-run server detection per page; nothing is deleted.
6. The model file can remain on disk. After a revoke in the pin table, the model cache keeps only non-revoked pinned hashes, so a revoked model's cached copy is purged on a best-effort basis.

## 6. Verification state at the time of writing

| Check | Result |
|---|---|
| `cd frontend && npm run test:inference` | 175 of 175 pass (rerun 2026-12-07) |
| `cd frontend && npm run build` | OK (lead, 2026-12-07; not rerun for this document) |
| `cd backend && go test ./...` | ok (lead, 2026-12-07; a cached run was seen again for this document) |
| `ai-service`: `/tmp/panel-reader-phase1-venv/bin/python -B -m unittest discover -s tests` | 243 tests OK, 1 skipped (rerun 2026-12-07) |
| `python3 -B -m unittest discover -s scripts/tests` | 22 tests OK (rerun 2026-12-07) |
| `sha256sum -c` on the pre-registration sidecar, lock records and `scores.sha256` | all OK (2026-12-07) |

The same `ai-service` discovery with the system `python3` reports 2 import errors (`test_gemini`, `test_roboflow`), because that interpreter lacks the AI service dependencies. This is an environment limit, not a regression, and it is reported rather than hidden.

## 7. Not approved, not done

- **Release approval** is not granted.
- **AGPL-3.0 and DCM772 licence review** has not been done.
- **Sharing or hosting** of the model, the data, or a build that contains the model is not allowed.
- **Gate thresholds** used to judge C1 are still proposed (decision 8).
- The manifest flag `browser_parity_verified` is still `false` in the file, although the parity gate passed (see [ONNX_EXPORT_VALIDATION.md](./ONNX_EXPORT_VALIDATION.md) §5).
