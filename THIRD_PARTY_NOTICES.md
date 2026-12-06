# Third-party notices

This file records third-party components used by Panel Reader's experimental, opt-in browser inference path, along with their licenses and attribution requirements.

> **Legal review status: formal review waived by the project owner (2026-12-05).** The owner accepted the license and dataset terms as researched (model Apache-2.0 with its NOTICE, Manga109-s attribution, RF-DETR Apache-2.0, onnxruntime-web MIT) and chose not to commission a formal legal review. These notices are provided for attribution and record-keeping; they are not legal advice and do not certify compliance. Release approval for browser inference is tracked separately in the Phase 2 completion report. See [Open questions](#open-questions-not-formally-reviewed).

The file covers only the browser-inference components (including the C1 comic model, whose licence status differs from the others; see its entry). Other application dependencies are not yet listed here.

## Manga Panel Detector (`forkger/manga-panel-rfdetr`)

- **Component:** Manga Panel Detector (RF-DETR-Medium), ONNX file `manga-panel-rfdetr-med-576.onnx`.
- **Source:** <https://huggingface.co/forkger/manga-panel-rfdetr>, pinned at revision `0f3e11d3e14dc1cea57a19add50bc020247b5c7d`.
- **Artifact identity:** 120,592,688 bytes, SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. Both values are recorded in `frontend/public/models/manga-panel-rfdetr.v1.json`.
- **License:** Apache License 2.0, as stated by the model card. The full license text is in [`frontend/public/models/LICENSE`](./frontend/public/models/LICENSE), copied from the upstream repository at the pinned revision.
- **Copyright:** Copyright 2026 forkger (from the upstream `NOTICE`).
- **How it is distributed:** The ONNX file is not committed to this repository; `.gitignore` excludes it. `make browser-model` downloads it into `frontend/public/models/` together with the upstream `LICENSE` and `NOTICE`. A frontend build (`npm run build`) copies all three files into `frontend/dist/models/`. Any build, container image, or host that serves the model therefore redistributes it.

### Upstream NOTICE

The upstream `NOTICE` must stay with the model in every format or conversion. A copy is in [`frontend/public/models/NOTICE`](./frontend/public/models/NOTICE). Its text is reproduced here:

```text
Manga Panel Detector (RF-DETR-Medium)
Copyright 2026 forkger
https://huggingface.co/forkger/manga-panel-rfdetr

This model was trained on the Manga109-s dataset.
http://www.manga109.org/

It is a fine-tune of RF-DETR by Roboflow, licensed under the Apache License 2.0.
https://github.com/roboflow/rf-detr

Anyone who redistributes this model, in any of its formats or converted to another
format, must keep this NOTICE with it.
```

### Requested attribution

The model card asks anyone who uses, republishes, or converts the model to keep the `NOTICE` file with it and to credit the model in their app or project. It gives this example wording, which Panel Reader also records in its model manifest:

> Panel detection by Manga Panel Detector (forkger), trained on Manga109-s

The Panel Reader UI displays this credit in the frame editor's browser-provider settings (the "Auto detect provider" panel in `frontend/src/reader/editor/FrameEditor.tsx`). The panel appears for Manga comics, whichever provider is selected. The credit links the model repository and Manga109. It also credits RF-DETR (Roboflow, Apache-2.0) and links the model `LICENSE` and `NOTICE` served from `/models/`. It refers to this file by name, but this file is not served with the built app. Legal review of whether this placement and wording meet the attribution requirements is **pending**.

The model card also asks users to cite the model, Manga109, and RF-DETR. See the Citation section of the [model card](https://huggingface.co/forkger/manga-panel-rfdetr) for the BibTeX entries.

## Manga109-s training data

According to the model card, the model was trained on Manga109-s (v2026): 87 volumes, 15,588 pages. The model repository states that it contains no Manga109-s images or annotations. Panel Reader does not include or redistribute any Manga109-s images or annotations.

- **Dataset:** Manga109-s. Project site: <https://manga109.github.io/manga109-project-website/en/>. The upstream `NOTICE` links <http://www.manga109.org/>. The Hugging Face dataset is <https://huggingface.co/datasets/hal-utokyo/Manga109-s> and access to it is gated.
- **Relevant terms:** The License section of the Manga109 project site lists using results of machine learning experiments, including for commercial use, as permitted under conditions. One condition is that published results, including pre-trained models, must clearly indicate the use of Manga109-s. Other conditions forbid redistributing the dataset and selling manga images with results.
- **Attribution:** This detection model was trained on the Manga109-s dataset.

The Manga109-s terms were read from the project website. The gated license text on Hugging Face has not been reviewed.

## RF-DETR (Roboflow)

- **Component:** RF-DETR, the detection architecture and base model that the Manga Panel Detector was fine-tuned from. Panel Reader does not include RF-DETR source code; this attribution applies through the fine-tuned weights.
- **Source:** <https://github.com/roboflow/rf-detr>
- **License:** Apache License 2.0. The repository README lists the RF-DETR-M (576x576) detection model under Apache 2.0, and the model card states the fine-tune uses RF-DETR Medium.

## ONNX Runtime Web (`onnxruntime-web`)

- **Component:** `onnxruntime-web` 1.31.1 and its dependency `onnxruntime-common` 1.31.1, pinned in `frontend/package.json` and `frontend/package-lock.json`.
- **Source:** <https://github.com/microsoft/onnxruntime>
- **License:** MIT, as declared in `frontend/package-lock.json` and in the npm registry metadata for 1.31.1.
- **How it is distributed:** A frontend build bundles ONNX Runtime Web JavaScript and WebAssembly files into `frontend/dist/assets/`.
- **Status:** The installed npm package does not include a `LICENSE` or third-party notices file. The MIT license text, its copyright line, and ONNX Runtime's own third-party notices for 1.31.1 have not yet been retrieved and reviewed. They must be added here before release.

## Interface fonts (Fraunces, Plus Jakarta Sans)

- **Components:** `@fontsource-variable/fraunces` 5.3.0 and `@fontsource-variable/plus-jakarta-sans` 5.3.0, pinned in `frontend/package.json` and `frontend/package-lock.json`.
- **Copyright:**
  - "Copyright 2020 The Fraunces Project Authors (github.com/undercasetype/Fraunces)".
  - "Copyright 2020 The Plus Jakarta Sans Project Authors (https://github.com/tokotype/PlusJakartaSans)".
- **License:** SIL Open Font License, Version 1.1. The full text ships in each package's `LICENSE` file.
- **How it is distributed:** a frontend build bundles the `.woff2` font files into `frontend/dist/assets/`. The fonts are served from the app's own origin, not from Google Fonts. OFL-1.1 allows bundling the fonts with software, provided the copyright notice and license are kept and the fonts are not sold on their own.

## Comic Panel Detector (`panel-reader/comic-panel-yolo11s-seg`, C1)

- **Component:** Comic Panel Detector, YOLO11s-seg fine-tuned on DCM772 annotations, ONNX file `comic-panel-yolo11s-seg-1024.onnx`. Used for Western `comic` pages in the opt-in browser inference path. Manga keeps the Manga Panel Detector above.
- **Source:** trained locally on Kaggle with the code in [`ai-service/kaggle/`](./ai-service/kaggle/). It has no public download URL. Revision `a06a192` is the first 7 hex digits of the training `provenance.json` SHA-256.
- **Artifact identity:** 40,774,824 bytes, SHA-256 `d9cbfd053ffea0bd74a56471a1271eef367762b7ce466c58c8199483ef5394e9`. Provenance SHA-256 `a06a1927432c98483f57b24209856cd723d1a80021e91b932005e62475d3a68f`; checkpoint (`best.pt`) SHA-256 `0b9a8c6b3b859b06a81fe46deda2b21396f8a49b61759fc060fcabe47fb86461`. The identity is recorded in `frontend/public/models/comic-panel-yolo11s-seg.v2.json` and `models/registry.json`.
- **License:** GNU Affero General Public License v3.0 (AGPL-3.0-only), inherited from Ultralytics YOLO11s-seg (<https://github.com/ultralytics/ultralytics>). The full text is in [`frontend/public/models/LICENSE-ultralytics-AGPL-3.0`](./frontend/public/models/LICENSE-ultralytics-AGPL-3.0), copied verbatim from the `ultralytics` 8.3.176 wheel metadata (file SHA-256 `0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0`). It was not downloaded.
- **Notice:** [`frontend/public/models/NOTICE-comic-panel-yolo11s-seg`](./frontend/public/models/NOTICE-comic-panel-yolo11s-seg) must stay with the model.
- **Training data:** DCM772 (annotations: <https://gitlab.univ-lr.fr/crigau02/dcm-dataset>; images: <https://github.com/nhuvan/dcm772>, pinned at `a0f1971a…`). The DCM772 annotations have **no stated licence**. Panel Reader does not include or redistribute DCM772 images or annotations.
- **Usage restriction:** **personal use only** (owner decisions 30 and 31). The app with this model stays localhost-only. Nothing technical enforces this: `npm run build` copies the installed ONNX into `frontend/dist/models/`, so serving `dist` beyond localhost would redistribute the model.
- **Corresponding source:** the training code is in `ai-service/kaggle/`; the provenance hashes above identify the exact run.
- **How it is distributed:** the ONNX file is not committed and is ignored by `.gitignore`. Install it offline with `make browser-model-comic SOURCE=/path/to/best.onnx`, which checks the pinned size and SHA-256. The licence and notice files are committed.

## Open questions (not formally reviewed)

- Whether the Manga109-s attribution condition binds downstream redistributors such as Panel Reader, and whether carrying the attribution forward is enough to satisfy it.
- Whether the Apache-2.0 grant for the weights interacts with the Manga109-s terms in a way that needs further review.
- The model's provenance is self-published by one Hugging Face account. Panel Reader has confirmed byte identity with the pinned upstream file, but not the claimed training lineage.
- The gated Hugging Face Manga109-s license text has not been reviewed.
- The ONNX Runtime Web MIT notice and third-party notices still need to be retrieved and added.
- The in-app credit's placement and wording are implemented but have not been legally reviewed or approved.
- **C1: an AGPL-3.0 and DCM772 licence review is required before any sharing or hosting.** That covers the AGPL-3.0 obligations for the fine-tuned weights and any hosted build, and the unstated DCM772 annotation licence. Until then the model is personal-use, localhost-only (owner decision 31). The Phase 2 review waiver above does not cover C1.
- C1's revision and provenance are self-asserted (a local training run), with no external origin to compare against. The pinned SHA-256 is the content identity.
