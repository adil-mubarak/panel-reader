# Browser Model Manifest Specification

**Status:** Manifest and artifact hash/size are recorded; one synthetic fixture passed browser/Python box-parity thresholds. Representative validation and release evidence remain pending.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Candidate identity

The architect-approved candidate is `forkger/manga-panel-rfdetr`. The supplied model-card description is Manga-only, box-only, approximately 121 MB, Apache-2.0, with Manga109-s attribution. `frontend/public/models/manga-panel-rfdetr.v1.json` records its source revision, artifact name, measured size, SHA-256, input/output contract, and attribution. The reported `make browser-model` run installed the ONNX file, upstream `LICENSE`, and `NOTICE`; its measured size was 120,592,688 bytes and its SHA-256 matched `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. The model binary is generated/ignored, not committed. Python reference execution and a Chromium WASM worker run on the same checked-in synthetic fixture produced four detections each and passed the recorded box-parity thresholds; representative quality remains unverified.

## Required manifest evidence

The frontend has a manifest validator and worker that consume the versioned manifest. The following table separates declared contract from recorded Python and Chromium worker evidence; parity was measured on one synthetic fixture, while broader runtime and reader integration remain pending:

| Information | Required evidence | Current state |
|---|---|---|
| Model identifier and immutable version | Model card and source revision | Declared in manifest: `forkger/manga-panel-rfdetr`, revision `0f3e11d`; full source revision pinned by fetch script |
| Artifact location, exact bytes, and SHA-256 | Measured artifact and reproducible digest | Fetch and Chromium worker run used 120,592,688 bytes; expected SHA-256 verified by the worker before session creation |
| Task and supported content | Model card and evaluation scope | Manga-only object detection; box-only |
| Input shape, layout, color order, range, resize/padding, and normalization | Export/runtime inspection and parity evidence | Manifest declares `[1,3,576,576]` FP32 RGB NCHW, stretch resize, bilinear resampling, and normalization; Python/Chromium worker boxes passed thresholds on one synthetic fixture; broader parity pending |
| Output tensor names, shapes, box coordinate convention, class mapping, and confidence semantics | Artifact inspection and reference inference | Python reference validated `dets` `[1,300,4]` and `labels` `[1,300,5]`, decoded panel class channel 1 at threshold 0.4; synthetic browser box parity passed, but raw confidence ordering differs |
| Runtime, provider, and compatible versions | Executed browser/device matrix | Node 26.12.0 metadata smoke and Chromium 155.0.8059.84 worker benchmark used ONNX Runtime Web 1.31.1 WASM CPU; WebGPU returned no adapter on the benchmark host; supported-device matrix pending |
| Model/software license and required attribution | Exact model-card/license text and distribution review | Apache-2.0 and Manga109-s attribution per supplied model-card description; review pending |
| Training/evaluation data provenance and rights | Model-card lineage and owner review | Manga109-s attribution is noted; underlying data rights review pending |

The manifest must not be considered verified until each artifact-bound field is supported by recorded evidence. A SHA-256 digest establishes byte identity only; it does not establish provenance or permission to use or distribute the artifact.

## Compatibility with current code

The frontend worker decodes the declared tensor outputs into panel candidates, and the geometry helper maps normalized top-left `x`, `y`, `width`, `height`, and confidence values to rectangle frames. Frontend inference contract tests/build passed, and the Chromium worker run verified manifest/model loading, hash verification, ONNX session setup, preprocessing and inference execution. Python/browser box parity passed on one synthetic fixture (mean IoU 0.997404, maximum coordinate delta 0.000640); raw confidence values and candidate order differ. The App/editor flow is not covered by that worker run, and representative accuracy remains unverified.

## Validation status

The reported artifact fetch/hash verification, Python ONNX execution, Node WASM CPU model-metadata smoke, Chromium WASM worker smoke, and one-fixture synthetic Python/browser box-parity comparison are complete for the recorded artifact. `npm run test:inference` and `npm run build` passed. Integrated reader execution, parity on authorized representative pages, supported-browser/device validation, legal/provenance review, and representative quality remain **pending**. A SHA-256 digest establishes byte identity, not provenance or permission to use or distribute the artifact.
