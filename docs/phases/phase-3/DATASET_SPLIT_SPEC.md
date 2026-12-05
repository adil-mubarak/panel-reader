# Dataset Split Specification (group split for approved-page exports)

**Status:**
- Implemented in `ai-service/prepare_approved_export.py` and `ai-service/validate_dataset.py`, with unit tests. Architect-approved (proposal addendum A1), including the required changes S1 (frozen holdout), S2 (export manifest v2) and S3 (group-key warning).
- The v2 export fixtures follow the contract in proposal A2 as confirmed by Backend. They have **not** been run against the real Go v2 export, which Backend is implementing in parallel.
- No app-export dataset has been prepared: the owner library holds one approved page in one comic.
- DCM772 has been converted and split by book. Split v1 (§9) is **superseded** by the pre-registered split v2 (§10).
- No training has been run.

[Documentation index](../../README.md) · [Dataset quality audit](./DATASET_QUALITY_REPORT.md) · [Evaluation methodology proposal](./EVALUATION_METHODOLOGY_PROPOSAL.md) · [Owner decisions](./OWNER_DECISIONS.md)

## 1. Rule

Pages are assigned to splits by **group**, never page by page. A group is the unit that must not straddle splits. Each export's group is chosen in this order:

1. `--group-map` entry for its `comicId` (`groupSource: "group-map"`);
2. the export manifest's `seriesKey`, when present and non-null (`"seriesKey"`). Backend has not added it yet (proposal A2 LATER);
3. otherwise the `comicId` (`"comicId"`).

`comicId` is a random per-import ID, not a title key (proposal §3.1). Whenever any export is grouped by `comicId`:
- the tool prints `WARNING: comicId is not a title key; multi-volume titles may leak (grouped by comicId: …)` to stderr;
- `split-manifest.json` records `groupKeyWarning: "comicId is not a title key; multi-volume titles may leak"`.

Every page of a group lands in exactly one split.

## 2. Inputs

- **Exports:** one Go training export per comic, `GET /api/v1/comics/{id}/training-export?format=yolo`, **manifest v2**. Pass them with `prepare_approved_export.py --source A.zip --source B.zip …`.
- **Options:**
  - `--group-map groups.json`: a JSON object of `comicId → groupId`. Every key must be among the exports.
  - `--holdout holdout.json`: the frozen holdout (§3.2). Requires `--test-fraction 0`.
  - `--seed` (default 42), `--val-fraction` (default 0.1), `--test-fraction` (default 0.1; 0 omits the random test split).

### 2.1 Export ZIP checks (untrusted input)

- **ZIP limits:** at most 20,000 entries, at most 100 MiB per entry, at most 4 GiB uncompressed in total. No absolute, `..` or backslash entry names.
- **Manifest required:** `manifest.json` must exist. Its absence means a truncated export, since Backend writes the manifest last and never after an I/O error.
- **Manifest v2 (S2):**
  - `schemaVersion` is an integer ≥ 2. Absent, 1, string or boolean values are rejected, because older exports label `full_page`/`focus`/`speech`/`object` frames as panels.
  - `classPolicy` = `"panel-only/v1"`, and `format` = `"yolo"`.
  - `comicId`, and `seriesKey` when present, match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$` without `..`.
  - `contentSha256` is 64 lowercase hex.
- **Per page, defense in depth on top of Go:**
  - `reviewStatus` must be `"approved"`, and `orientation` must be `1`. `0` (unreadable), other values and a missing field are rejected.
  - `sha256` is lowercase hex and **equals the SHA-256 of the image bytes** in the ZIP.
  - `labels[]` is a list whose length equals the number of non-blank lines in `labels/<stem>.txt`. Each entry's 1-based `line` equals that label's line number, and each `frameType` is `"panel"`.
- **Images and pages match:** the ZIP's `images/*` and the manifest's `pages[].image` must be the same set. Each image has `labels/<stem>.txt`; nested paths and duplicate stems are rejected.
- **Empty label file:** a label file holding only `"\n"` with `labels: []` is a negative page (owner decision 14) and is accepted.
- **All pages skipped:** an export with `pages: []` and no images, where every approved page was skipped (`skippedPages[]`), is accepted with a warning. It contributes nothing to any split.

### 2.2 Cross-export checks

The run fails when:
- the same ZIP is given twice (compared by SHA-256), or two exports share a `comicId`;
- a group-map key is not among the exports;
- **two exports with the same `contentSha256` land in different groups**, for example one archive imported twice;
- **a byte-identical page image occurs in two different groups**.

In both of the last two cases, merge the comics with `--group-map`.

## 3. Assignment

### 3.1 Algorithm (`sorted-groups/seeded-shuffle/greedy-fill-valid-then-test/v1`)

For the groups that are **not** pinned by a holdout:
1. Sort the group IDs and shuffle them with `random.Random(seed)`.
2. Fill **valid** in that order until it holds at least `max(1, round(pages × val_fraction))` pages. It always gets at least one group.
3. Fill **test** the same way. This happens only without `--holdout` and with `--test-fraction > 0`.
4. All remaining groups go to **train**.

A held-out split never takes the last group needed by a later split.

**Minimum groups (not counting pinned groups):** 3 with a random test split, otherwise 2. With fewer, the run stops before writing and names the groups it found. Fractions must satisfy `0 < val < 1`, `0 ≤ test < 1` and `val + test < 1`.

Groups are indivisible, so `actualFractions` can differ a lot from `requestedFractions` when there are few groups. Both are recorded. Proposal S4, a warning for a dominant group, is LATER.

### 3.2 Frozen holdout (`--holdout`, S1)

```json
{"schemaVersion": 1, "name": "BJ-v1", "version": "1",
 "testGroups": ["<group IDs pinned to test>"],
 "pageSha256": ["<page image SHA-256s never allowed in train or valid>"]}
```

**File validation:**
- `name` and `version` are required non-empty strings;
- group IDs follow the §2.1 pattern and SHA-256s are lowercase hex;
- the lists contain no duplicates, and at least one list is non-empty;
- the file is at most 64 MiB.

**Rules:**
- **Pinned groups are the test split and are never shuffled.** The result does not depend on the seed or on which other comics are added. Every pinned group must be among the exports: a frozen test set is supplied in full or the run fails.
- New and unpinned groups fill only **valid** and **train**. `--test-fraction` must be 0, otherwise the run fails with "pass --test-fraction 0".
- **Blocklist:** if any page whose SHA-256 is listed in `pageSha256` would land in train or valid, the run fails before writing and lists the pages. Listed pages inside pinned test groups are allowed.
- **External test set** (for example Black Jack `BJ-v1`, which is not in the library export): use `testGroups: []` with that set's page hashes, and `--test-fraction 0`. No test split is written.
- The holdout file's SHA-256, `name`, `version`, `testGroups` and `pageSha256` are recorded in `split-manifest.json` under `holdout`.

## 4. Outputs

```
<output>/
  data.yaml                 # path, train: train/images, val: valid/images, [test: test/images], names: {0: panel}
  split-manifest.json
  train|valid|test/images/<comicId>__<original image name>
  train|valid|test/labels/<comicId>__<original stem>.txt
```

- File names carry a `<comicId>__` prefix because every export names its pages `page-NNNN`.
- `test/` exists only when there is a test split.
- **Output safety:** a missing or empty output directory is used as is. An existing directory is replaced only if it contains `split-manifest.json`. Any other non-empty path is refused and left untouched.
- Warnings, such as the S3 comicId warning and all-pages-skipped exports, are printed to stderr as `WARNING: …` and recorded in the manifest.

### `split-manifest.json` (schemaVersion 3)

| Field | Meaning |
|---|---|
| `schemaVersion` | `3` (2 was the pre-S1/S2/S3 version) |
| `splitLevel` | `"group"`. The validator rejects any other value. |
| `groupKey` | `"comicId"`, `"seriesKey"`, `"group-map"`, or `"mixed"`, across exports that have pages |
| `groupKeyWarning` | The S3 warning text when any export is grouped by `comicId`, otherwise `null` |
| `warnings` | All warnings printed during the run |
| `algorithm`, `seed` | Exact reproduction inputs |
| `requestedFractions`, `actualFractions`, `counts` | Requested valid/test fractions, the per-split page fractions achieved, and pages per split |
| `groups` | `{split: [groupId, …]}` |
| `groupPageCounts`, `groupMap` | Pages per group, and the map used (`{}` if none) |
| `holdout` | `null`, or `{path, sha256, name, version, testGroups, pageSha256}` |
| `sourceExports[]` | One entry per export; fields below |
| `images` | `{"<split>/images/<file>": {…}}`; fields below |

Each `sourceExports[]` entry holds:
- `path`, ZIP `sha256`, `comicId`, `group` (`null` if no pages), `groupSource` and `pages`;
- the export's `schemaVersion`, `classPolicy`, `contentSha256` and `seriesKey`;
- `title`, `contentType` and `readingDirection`;
- `skippedPages`, and the full original `exportManifest`.

Each `images` entry holds:
- `group`, `comicId`, `sourceImage`, `sha256` and `page`;
- `reviewStatus`, `orientation`, `revision`, `mediaType` and `excludedFrames`;
- `labels`: the per-line provenance `{line, frameId, frameType, shapeType, source, confidence, modelVersion}`, copied from the export.

## 5. Validation (`validate_dataset.py`)

`validate_dataset()` (run by `train.py` before training) reports these errors in addition to the label and class checks:

1. **Any dataset:** byte-identical images in more than one split (SHA-256 of file contents).
2. **With `split-manifest.json` at the dataset root:**
   - the file must be readable JSON with `splitLevel: "group"`; legacy page-level manifests are rejected;
   - every image must be recorded with a group, and no group may be in two splits;
   - **every `sourceExports[]` entry must have `classPolicy: "panel-only/v1"`.** Datasets prepared from pre-v2 exports, including all datasets made by the schemaVersion 2 tool, are rejected and must be re-exported and re-prepared;
   - every image's `labels` provenance must exist and contain only `frameType: "panel"`;
   - **with a `holdout` record:** no train or val image may have a SHA-256 listed in `holdout.pageSha256`, and the set of groups in test must equal `holdout.testGroups` exactly.

Errors start with `leakage:` or `labels:`. Any error makes `train.py` exit with status 2 before Ultralytics is imported.

**Not detected:** re-encoded or resized near-duplicates (S5, LATER), and the same title imported as different comics without `seriesKey`, `--group-map`, matching `contentSha256` or byte-identical pages.

## 6. Compatibility changes

| Before | After |
|---|---|
| Single `--source`; pages shuffled individually | Repeatable `--source`; whole groups assigned. A single export fails (1 group < 3). |
| Any export with a `manifest.json` accepted | **Only manifest v2 with `classPolicy: panel-only/v1`.** Pages must be approved, orientation 1, hash- and provenance-consistent. |
| Output names `page-NNNN.*` | `<comicId>__page-NNNN.*` |
| Existing output path always deleted | Only a prior prepared dataset is replaced |
| Test split always random | Random, omitted (`--test-fraction 0`), or frozen (`--holdout`) |
| `split-manifest.json` v1 (page-level) and v2 (group, p3w1) | v3 (§4). The validator rejects v1 (page-level) and v2 (no `classPolicy`) datasets. |
| Validator: labels and classes only | Also leakage, class-policy, provenance and holdout checks (§5) |

`prepare(source, output, seed)` still accepts a single `Path`. No Makefile target calls this script.

## 7. Tests

`ai-service/tests/test_prepare_approved_export.py` has 39 tests. Its fixtures follow the A2 v2 export contract as confirmed by Backend: 1-based `line`, `skippedPages[{page, reason, …}]`, `excludedFrames` always present, an empty label file of `"\n"` with `labels: []`, and `pages: []` when every page is skipped. Everything is generated in temporary directories with no binary fixtures.

- **Group split and safety (12 tests).**
- **Manifest v2, S2 (6 tests):**
  - v1, unversioned, string and boolean `schemaVersion` rejected;
  - `classPolicy` rejection;
  - non-approved and orientation 0/6/missing pages rejected;
  - provenance mismatches: non-panel frame type, count, line, image hash, missing labels;
  - negative pages and provenance copied;
  - exports with every page skipped.
- **Group key, S3 (3 tests):** the comicId warning on stderr and in the manifest; `seriesKey` default grouping; `--group-map` overrides `seriesKey`, and a null `seriesKey` falls back to `comicId`.
- **Frozen holdout, S1 (7 tests):**
  - **the test split survives adding a comic**, with identical test files and the holdout hash recorded;
  - pinned groups are stable across seeds;
  - **a holdout page hash in train or valid is rejected**;
  - an external hash-only holdout;
  - holdout pages allowed inside pinned groups;
  - misuse errors;
  - the `--holdout` CLI flag.
- **Validator (11 tests):** byte identity with and without a manifest; group in two splits; unrecorded image; legacy manifest; unreadable manifest; **dataset from a pre-v2 export**; non-panel provenance; holdout page in train; test groups ≠ pinned groups.

`ai-service/tests/test_validate_dataset.py` fixtures write distinct placeholder bytes per split, because identical files are cross-split duplicates.

Run: `cd ai-service && /tmp/panel-reader-phase1-venv/bin/python -m unittest discover -s tests`.

## 8. Open items

- Run against a real Go v2 export once Backend lands it (contract confirmed by message, not by execution).
- `seriesKey` in the export (A2 LATER). Until then, title-level grouping needs `--group-map`.
- S4: a warning for a dominant held-out group. S5: perceptual-hash near-duplicates.
- A versioned holdout file for the external Black Jack test set (`BJ-v1`): listing its page SHA-256s is an evaluation-owner task. This tool only consumes the file.

## 9. DCM772 split v1 (p3w4): SUPERSEDED

> **Superseded before any model run by v2 (§10), owner decision 18.** The reason is size only: v1's test set held 35% of kept pages. v1's files are kept unchanged under `splits/v1/`, together with `SUPERSEDED.json` and `SUPERSEDED.md`, and the converter refuses to write there. Do not train or evaluate on v1. Sections 9.1–9.2 (conversion and groups) still apply to v2.

**Tool:** `ai-service/scripts/dcm772_to_yolo.py`, with tests in `ai-service/tests/test_dcm772_to_yolo.py` (20 tests on synthetic fixtures). No dataset files are in the repository. **Output** (outside the repo, never committed): `~/panel-reader-eval/datasets/dcm772/splits/v1/`. Label findings are in [DATASET_QUALITY_REPORT §7](./DATASET_QUALITY_REPORT.md#7-dcm772-label-audit-p3w4).

### 9.1 Conversion
- Class 8 → class 0 `panel`; all other classes are dropped. Boxes are validated (`0 ≤ x1 < x2 ≤ W`, `0 ≤ y1 < y2 ≤ H`) and normalized by the matched image's stored size.
- Pages with an EXIF orientation other than 1, or more than 60 MP, are refused.
- `detect/`: `0 cx cy w h`.
- `seg/`: a 4-point rectangle polygon, accepted by `validate_dataset.py` and `train.py`.
- Both formats hold copies of the same images; the raw tree is never linked or modified.
- Negative pages get an empty label file.
- A page review (§7.2 of the quality report) is required for every panel-less page. Only `negative` pages are kept; `missing_panels`, `unboxed_splash` and `ambiguous` pages are excluded and listed in `excludedPages`.

### 9.2 Groups
- A group is the DCM772 book folder, slugged to a group ID.
- Strip collections are merged: the three Wash Tubbs folders become `Wash_Tubbs`, and Ben Webster F and G become `Ben_Webster_Sunday`.
- 27 books make 24 groups. Byte-identical pages across groups are refused.

### 9.3 Test selection procedure (`dcm772/eligible-groups/density-tertiles/seeded-sample/v1`)
This was fixed before any model was run on DCM772.
1. **Eligible groups:** at least 10 kept pages. That gives 20; All Top, Ben Webster, Joe Palooka and Secret Agent X-9 always train.
2. **Strata:** sort eligible groups by panel density (panels per kept page; ties by ID) and cut them into tertiles of 7/7/6. Publisher is not usable: every DCM772 book is from a different publisher.
3. **Test:** draw 6 groups, 2 per tertile, with `random.Random("20261206:test")`.
4. **Valid:** draw 3 groups, 1 per tertile, from the remainder with `random.Random("20261206:valid")`. Everything else trains.
5. **Frozen:** `holdout.json` records the test groups and the SHA-256 of **every image of the test books**, with or without ground truth (290). Re-running into the same output requires `--holdout holdout.json`, which pins the same test groups and refuses changed test pages or holdout pages in train/valid.

**Result** (run 2026-12-05T17:13:04Z):

| Split | Groups | Kept pages | Panels | Negatives |
|---|---|---|---|---|
| test | 48 Famous Americans, Animal Comics 001, Exposed 1, Love Experiences 016, Swift Morgan PD, Wash Tubbs (3 folders) | 259 | 1,602 | 18 |
| valid | All Humor 01, America's Greatest 001, Billy the Kid 01 | 84 | 479 | 5 |
| train | the other 15 groups | 405 | 2,389 | 55 |

- 24 pages are excluded: 5 test, 3 valid, 16 train.
- The test set is 6 of 24 groups (8 of 27 folders) but **35% of kept pages**, because the draw included the two largest groups. This is recorded, not re-drawn; see the open items.
- `holdout.json` sha256: `927ad7a6f8117db71c7eda66b1a63dcfe14d393b056bb94aee88f545491060b3`. It is also in `holdout.json.sha256` and every `split-manifest.json`.
- `holdout-hashonly.json`: the same 290 hashes with `testGroups: []`. Pass it to `prepare_approved_export.py --holdout` so no DCM772 test page imported into the library can reach train or valid. This only catches byte-identical pages.
- `validate_dataset.py --data …/seg/data.yaml` → errors=0. The `split-manifest.json` is validator-compatible: group split, `classPolicy panel-only/v1`, panel-only provenance, holdout record. The `detect/` format is not accepted by the segmentation validator.

### 9.4 Owner audit
- `audit/`: 52 overlays, 20% of the kept test pages, allocated per test group by largest remainder and seeded.
- Each overlay shows numbered boxes, where the number is the label line.
- `audit/AUDIT.md` is the checklist.

### 9.5 Open items
- **Decision:** accept a test set holding 35% of kept pages, or pre-register v2 with a page-share cap before any model runs.
- **Decision:** whether to score D3-flagged pages, such as 48 Famous Americans, or to relabel them under our rules.
- Owner audit of the 52 overlays; then possibly relabel D1/D2 pages instead of excluding them.

## 10. DCM772 split v2 (pre-registered, p3w5): CURRENT

Owner decisions 18 (size), 19 (strata) and 20 (exclusions). Conversion, page review and groups are as in §9.1–9.2. **Output:** `~/panel-reader-eval/datasets/dcm772/splits/v2/`, never committed.

### 10.1 Pre-registration
- `splits/PREREGISTRATION-v2.md` (sha256 `30dc29b980117bb2081e71952b15a86750d56548f87b7e5de4dbd0bb95ec2f38`) was written **before** the draw.
- It records the procedure, the parameters, the page-review sha256 and the converter's sha256 (`8e63f2b5…6c17`).
- `dcm772_to_yolo.py --procedure v2` refuses a fresh draw unless the pre-registration names the running converter's exact sha256. So neither the code nor the procedure can change between registration and draw.
- The draw was run once.

### 10.2 Procedure (`dcm772/eligible-groups/density-tertiles/seeded-round-robin-accept-skip/v2`, seed 20261207)
1. K = kept pages over all groups. The test page bounds are lower = max(100, ⌈0.20·K⌉) and upper = ⌊0.30·K⌋.
2. Eligible groups have at least 10 kept pages. They are sorted by panel density and cut into tertiles (low, mid, high), as in v1.
3. **Test.** For attempt a = 1…100:
   1. Shuffle each tertile with `Random("20261207:test:attempt<a>")` and interleave them round-robin (low, mid, high, low, …).
   2. Walk the order:
      - **skip** a group if its tertile already has 2 test groups;
      - **skip** a group if it would push the test total above the upper bound;
      - otherwise **accept**;
      - **stop** at ≥ 5 groups **and** ≥ the lower bound of pages.
   3. The first attempt that stops is the draw. If none stops, nothing is drawn. With 5 groups and a cap of 2, every tertile gives 1–2 groups.
4. **Valid:** 1 group per tertile from the remaining eligible groups, with `Random("20261207:valid")`. Every other group trains.
5. **Strata (decision 19):** a kept page is `ambiguous` if it carries the D3 flag `characters_outside_panels` (a character box centred outside every panel box), otherwise `clear`. The **primary test score uses clear pages only**; ambiguous pages are reported separately and are not decision-bearing.
6. **Owner audit:** 20% of the **clear** kept test pages, allocated per group by largest remainder and drawn with `Random(20261207)`.

The trace (`candidateOrder`, every accept/skip step, bounds and attempt) is in `split-manifest.json` → `selection.testDraw`.

### 10.3 Result (run 2026-12-05)
**Attempt 1 did not stop.** It accepted 48 Famous Americans, Animal Comics, Dynamic Comics and Buster Brown (4 groups, 213 pages); every later candidate was skipped by the page cap or the tertile cap. **Attempt 2** accepted its first five candidates.

| Split | Groups | Kept pages | Clear / ambiguous | Panels | Negatives |
|---|---|---|---|---|---|
| test | Adventures Into Darkness, Alic1136, Atomic Attack 05, Buster Brown 001 (low ×2), Dynamic Comics 01 (high) | **194 (25.9% of 748)** | 191 / 3 | 1,085 | 25 |
| valid | 48 Famous Americans, Abbott and Costello 001, Blazing Comics 01 | 122 | 71 / 51 | 669 | 8 |
| train | the other 16 groups (including Animal Comics, Wash Tubbs, Exposed, Love Experiences, Swift Morgan) | 432 | 415 / 17 | 2,716 | 45 |

The tertiles contribute 2 low, 2 mid and 1 high (Adventures Into Darkness and Alic1136 are the mid-tertile groups). 9 test pages are excluded by the review (2 `missing_panels`, 1 `unboxed_splash`, 6 `ambiguous`).

**Holdout:**
- `holdout.json` sha256: `53aeee3fad7e48deaf4bc79a5e67f829e5df31a5bc1b48265f5b08536434c48c` (also in `holdout.json.sha256` and the manifests).
- It records 5 test groups and 213 image hashes, covering every image of the 5 test books.
- `testPageStrata` lists the 191 clear and 3 ambiguous test page hashes.
- `preregistration` gives the file's path and sha256 and the converter's sha256.
- `holdout-hashonly.json` is for `prepare_approved_export.py --holdout`.

**Checks:**
- `validate_dataset.py --data …/v2/seg/data.yaml` → errors=0 (train 432, val 122, test 194).
- `load_holdout` → OK.
- **Audit:** 38 overlays, all of them clear pages, in `v2/audit/` with `AUDIT.md`.

**Note:** with 48 Famous Americans now in valid, the **ambiguous test stratum has only 3 pages**. Its separate score is therefore not informative for v2. Valid holds most ambiguous pages (51).

