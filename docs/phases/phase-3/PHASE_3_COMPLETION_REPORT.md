# Phase 3 Completion Report: Western Comic Panel Detection (C1)

**Status:** Phase 3 work is complete and recorded. A trained candidate (C1, YOLO11s-seg) was selected for `comic` under the pre-registered rule and integrated for personal, localhost use. **Release is not approved**: it is the owner's decision, and one performance budget is not met and several are borderline or unmeasured (§4). Everything here is a measurement on 5 Golden-Age books, on Linux Chromium, on a noisy host, against gate thresholds that are still proposed.

[Documentation index](../../README.md) · [Model comparison](./MODEL_COMPARISON.md) · [Evaluation report](./MODEL_EVALUATION_REPORT.md) · [ONNX export and parity validation](./ONNX_EXPORT_VALIDATION.md) · [Release manifest](./MODEL_RELEASE_MANIFEST.md) · [Registry design](./MODEL_REGISTRY_DESIGN.md) · [Owner decisions](./OWNER_DECISIONS.md) · [Phase 2 completion report](../phase-2/PHASE_2_COMPLETION_REPORT.md)

## 1. What Phase 3 set out to do

Phase 2 left `comic` pages on the structural detector (B0), because the only browser model was Manga-only. Phase 3 asked whether a model trained on Western comics beats what is already in the repository, and, if so, how to ship it without weakening the trust boundary. The owner fixed the scope: Western `comic` first, personal use only, Manga keeps B1 (decisions 1 and 2).

## 2. What was done

| Area | Result | Evidence |
|---|---|---|
| Data and split | DCM772 re-split by book (v2): 5 test books, 191 clear pages and 3 ambiguous. Owner audit of the test labels passed, 38 of 38 (decision 21) | [Dataset split spec](./DATASET_SPLIT_SPEC.md), [dataset quality report](./DATASET_QUALITY_REPORT.md) |
| Evaluation harness | `evaluate_detections.py` v1, ported from the Phase 2 scorer, with a seeded page bootstrap. Verified against the Phase 2 scorer on 120 randomised pages | [Evaluation report](./MODEL_EVALUATION_REPORT.md) §2 |
| Baselines | B0 (F1 0.257) and B1 out of domain (F1 0.970) scored on the same test set | [Evaluation report](./MODEL_EVALUATION_REPORT.md) §3–§4 |
| Training | C1 and C2 trained on Kaggle (about 1.8 GPU-hours in total), owner-approved per step (decisions 22–28) | [Kaggle training guide](./KAGGLE_TRAINING_GUIDE.md) |
| Selection | Pre-registered rule, valid-only thresholds, one logged test read per candidate. **C1 selected, C2 not** | [Model comparison](./MODEL_COMPARISON.md) |
| Integration | Model registry (`models/registry.json`) with Go and TypeScript pin tables, a manifest v2, per-content-type opt-in, a per-model confidence floor in the Go route, the YOLO letterbox and decoder in the browser worker, and an offline installer | [Registry design](./MODEL_REGISTRY_DESIGN.md), [release manifest](./MODEL_RELEASE_MANIFEST.md) |
| Parity | Browser output equals the Python reference on 131 of 131 pages (§3) | [ONNX export validation](./ONNX_EXPORT_VALIDATION.md) |
| Performance | End-to-end gate 4 protocol measured for C1 (§4) | §4 below |
| Security review | Read-only review found 2 medium and 2 low findings plus 2 informational. F1 to F4 were fixed and F6 was shown to be already mitigated (§5) | §5 below |

## 3. Quality result

On the frozen test set, clear stratum (191 pages, 1,067 boxes):

| | B0 | B1 | **C1** | C2 |
|---|---|---|---|---|
| F1 [95% CI] | 0.257 [0.189, 0.328] | 0.970 [0.957, 0.980] | **0.981 [0.972, 0.989]** | 0.984 [0.977, 0.990] |
| Precision / recall | 0.471 / 0.177 | 0.949 / 0.992 | 0.986 / 0.977 | 0.984 / 0.984 |
| No-edit page rate | 0.105 | 0.764 | 0.869 | 0.848 |
| Non-panel predictions per page | 3.24 | 1.40 | 0.00 | 0.28 |

- **Selected:** C1, the only candidate with a reason to switch (download size 40.8 MB against 120.6 MB, and first-run memory 0.55× B1's). The decision trace, clause by clause, is in [MODEL_COMPARISON.md](./MODEL_COMPARISON.md) §2.
- **Latency did not pass as a reason.** C1's model forward pass is about 7% slower than B1's (p50 1.066×).
- **C1's F1 gain over B1 is not established** (ΔF1 +0.011, CI lower bound −0.00001). C1's practical advantage is fewer false positives (15 against 57), none on the 25 non-panel pages, and a smaller model. It misses more panels than B1 (25 against 9).
- **Browser/Python parity:** 131 of 131 pages equal, minimum matched IoU 0.99999911.

## 4. Gate 4: end-to-end performance (C1; B1 measured in the same harness for reference)

Budgets are the **proposed, unapproved** Phase 2 budgets; there is no C1-specific budget table. The flow timed replays the `App.tsx` browser path (fetch, decode, the real inference worker, the pre-submit filters, and a submit to the real Go route) on 30 DCM772 **valid** pages, in a production Vite build with the production CSP, 28 fresh Chromium launches. It is a **scripted replay, not UI-click driven**, so editor and reader rendering are not measured.

| Budget | C1 measured | B1 (same harness) | Status |
|---|---|---|---|
| Model download ≤ 128 MiB | 38.9 MiB (40,774,824 B) | 115 MiB | **Met** (loopback; real network time and the disclosure UI not assessed) |
| Cold init p95 ≤ 15 s | p50 7.34 s, p95 7.75 s (n = 11, so p95 is the maximum) | p50 16.4 s, p95 19.7 s | **Met** (about 2× margin) |
| Warm init (cached) p95 ≤ 6 s | 1.14 to 1.27 s (n = 3) | 2.39 to 2.53 s | **Met** (n = 3 is too few for a p95) |
| Warm per page, inference and decode p50 ≤ 6 s | p50 5.48 s, p95 5.89 s (n = 203) | p50 5.16 s, p95 5.47 s | **Borderline** at p50 (9% margin; per-launch p50 4.53 to 5.67 s). The p95 ≤ 10 s budget is met |
| WebGPU p95 ≤ 2 s | not run | | **Not measured** (WebGPU is disabled by design) |
| Cold first-run RSS delta ≤ 1.0 GiB (target ≤ 768 MiB) | 564 to 612 MiB (n = 11) | 906 to 1,025 MiB | **Met**, including the target |
| Warm-cache first-run RSS delta | 719, 757, 759 MiB (n = 3) | 614 to 622 MiB | **Borderline** against the 768 MiB target (about 1% margin on one run); cause not investigated |
| Retained memory after dispose within 10% of baseline | PSS +26.0 to +33.5% after 8 s (n = 6); +231% after six terminated workers | +29.6 to +34.4%; +416% | **Not met as defined in this harness, and not specific to C1** (see below) |
| Cancel to UI idle ≤ 1 s | cancel to promise rejection 0.1 to 0.4 ms (n = 6) | 0.1 to 0.3 ms | **Met as measured** (the rejection only; UI repaint is not measured). The next request after a cancel pays 7.3 to 9.9 s to rebuild the session |
| 0 crashes or errors over 30 sequential runs | 0 launch failures and 0 worker, inference or timeout errors in 274 requests | 0 in 274 | **Met** for crashes and hangs |
| At least 30 warm runs over at least 10 pages per device and provider | 30 distinct pages, 6 launches | same | **Met on count**; one device and one provider only |

**Open question: the retained-memory definition.** The baseline in this harness is a blank page before the app and the WASM runtime load, so runtime residency cannot be separated from a leak. B1 shows the same pattern, and worse after terminated workers, so this is **not a C1 regression**. Phase 2 measured −25 to +9% on a different day, and the difference is unexplained. The budget needs a definition (a baseline, a settle time, and what counts as retained) from the lead or owner before it can be called met or not met for either model.

Other measurements:
- Submit to the Go route: p50 17 ms, p95 44 ms.
- Preprocess on these 1.2 to 2 MP pages: C1 letterbox p50 51 ms, against 90 ms for B1's Pillow-exact resize. **Not measured at 14 MP**, so large-page cost for C1 is unknown.
- C1 against B1 steady inference and decode: p50 1.06×, p95 1.08×.
- The host was **not quiet**: load 1.8 to 6.6, MemAvailable 0.46 to 3.0 GB (the checklist asks for 6 GiB), 17 to 19 GB of swap in use. Read every latency as an upper-noise, single-host observation.

**Behaviour finding, handled by the owner (decision 32).** On pages that already had frames, C1 found no panels on 2 of the 30 valid pages at the 0.6 threshold, and the Go route rejected the empty result (`409 empty_candidates`). The frontend now shows "No panels found on this page with <model>; your existing frames were kept." and keeps the frames. The API is unchanged.

## 5. Security review

A read-only review of the uncommitted C1 integration confirmed the safeguards that matter: the exact identity triple, the stored content-type gate, per-model confidence floor and candidate cap, code-pinned registry tables (never fetched at runtime), hash verification of model bytes on both cache and network paths, input checks in the decoder, and an installer hardened against symlinks and oversize files. Findings and their state:

| Finding | Severity | State |
|---|---|---|
| F1: C1 licence and notice files missing, and no notices entry | Medium (licence compliance) | **Fixed**: both files added (hashes in the [release manifest](./MODEL_RELEASE_MANIFEST.md)), a C1 section added to `THIRD_PARTY_NOTICES.md`, and the installer refuses to install while a registry-listed licence file is missing |
| F2: "localhost only" is not technically enforced | Medium (policy-only control) | **Partly addressed**: a build-time **warning** for `personal-only` models. It does not stop a build or a host. The control is still policy |
| F3: Python bytecode caches untracked and not ignored | Low | **Fixed**: `__pycache__/` ignored |
| F4: installer hangs on a FIFO source | Low | **Fixed**: opened non-blocking and refused as a non-regular file, with a test |
| F5: C1 provenance is self-asserted | Informational | Accepted: integrity rests on the pinned sha256 |
| F6: a sub-pixel candidate would reject a whole submission | Informational | **Already mitigated** by the shared pre-submit filter in `App.tsx`, with a regression test added |

The review did not run the app in a browser under the production CSP, did not review the numerics of the letterbox and decoder, and did not verify the DCM772 link target.

## 6. Decisions taken in Phase 3

[OWNER_DECISIONS.md](./OWNER_DECISIONS.md) rows 22–28 (Kaggle), 29 (selection), 30 (C1 for `comic`), 31 (rollback target, localhost only, box-only, identity, preference keys, aspect bound) and 32 (empty-result message).

## 7. What is met and what is not

**Met**
- A candidate (C1) passed every clause of the pre-registered selection rule on the frozen test set.
- Browser output equals the Python reference on 131 pages, with the real worker in Chromium.
- The editor journey on a Comic book saved C1 frames with the right provenance, and a rollback rehearsal worked on a scratch copy.
- Licence and notice files for C1 exist and are linked; the F1 to F4 security findings are fixed.
- The download, cold init, warm init, first-run memory, cancel and crash-free budgets are met for C1 as measured.

**Not met, borderline or unmeasured**
- **Release approval: not granted.** It is the owner's decision.
- **Warm-per-page p50:** borderline (5.48 s against 6 s). **Warm-cache first-run memory:** borderline against the 768 MiB target.
- **Retained memory:** not met as defined, and the definition is an open question that affects B1 too.
- **WebGPU:** not measured. **Other browsers, Windows and macOS, minimum-spec devices, real network download:** not measured.
- **Large pages (14 MP class) for C1:** not measured. **UI-driven reader and editor journey and React rendering cost:** not measured.
- **AGPL-3.0 and DCM772 licence review:** not done. **Localhost-only:** a policy, not enforced.
- **The Go-side rollback** (revoking `comic-c1`) was not rehearsed.
- **Mask and polygon output:** not shipped. Polygon quality is unmeasured, because the test labels are boxes.
- **The 29 local Phase 2 pages** were not part of the C1 parity run.
- **`browser_parity_verified`** in the C1 manifest file still reads `false`.

## 8. Limits to carry into any decision

- **5 Golden-Age test books.** Newer comics, colour styles, scans of lower quality and other layouts are untested. The non-panel result rests on 25 pages.
- **Linux Chromium only**, on one i7-8650U host with 16 GB, WASM provider.
- **A noisy host**, so latency and memory are single-host upper-noise numbers, and the memory verdict rests on a small number of clean launches.
- **Gate thresholds are still proposed** (decision 8). Judging C1 against them is a recommendation, not an adopted criterion.
- **No multiplicity correction** across the two candidate comparisons, and a single test read per candidate with no repeat.
- **Pre-registration timing** rests on file times, not a commit (see [MODEL_COMPARISON.md](./MODEL_COMPARISON.md) §4). `test-reads.log` holds only the two candidate reads.
- **B1's training data** was not audited for overlap with DCM772.

## 9. Verification recorded

Rerun for this report on 2026-12-07 (documentation task, no code changed):
- `cd frontend && npm run -s test:inference`: 175 tests, 175 pass, 0 fail.
- `/tmp/panel-reader-phase1-venv/bin/python -B -m unittest discover -s tests` (in `ai-service`): Ran 243 tests, OK (skipped 1).
- `python3 -B -m unittest discover -s scripts/tests`: Ran 22 tests, OK.
- `cd backend && go test ./...`: ok for both packages (cached results).
- `sha256sum -c` for the pre-registration sidecar, both lock records, and `scores.sha256` (the three score files, the five comparison files, and both candidate prediction files): all OK.
- The system `python3` runs the `ai-service` discovery with 2 import errors (`test_gemini`, `test_roboflow`) because it lacks the service dependencies; that is an environment limit.

Recorded by the lead on 2026-12-07 and not rerun here: `cd frontend && npm run build` OK.

## 10. Next steps for the owner

1. Decide whether to approve release of C1 for personal `comic` use, knowing the limits in §7 and §8.
2. Decide the retained-memory definition, then rerun that one budget for B1 and C1.
3. Decide whether the 29-page Phase 2 set and a large-page (14 MP class) measurement are required before sign-off.
4. Before any sharing or hosting: the AGPL-3.0 and DCM772 licence review, and a technical control (a failing build guard) if the localhost-only rule must hold.
5. Have the code owners update `browser_parity_verified` and its test if the parity result is accepted.
