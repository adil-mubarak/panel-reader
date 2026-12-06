# Kaggle training guide (Phase 3, candidates C1 and C2)

Status: **prepared, not executed.** Nothing has been uploaded to Kaggle, and no kernel has been
pushed or run. Every step that sends data to Kaggle or spends GPU quota is marked
**OWNER APPROVAL**, and each one needs its own approval (owner decision 22).

## 1. What runs where

| Where | What |
| --- | --- |
| Panel Reader host | Builds the package and stages the kernels. Owns the frozen DCM772 v2 **test** split, which never leaves this host. Runs the final evaluation on CPU. |
| Kaggle (private) | Holds one private dataset (DCM772 v2 **train + valid** only) and trains two private GPU script kernels, C1 and C2. |

- **C1 – YOLO11-seg** (`ai-service/kaggle/c1_yolo11_seg.py`).
  - Ultralytics 8.3.230 on Kaggle (revised from 8.3.176 for Python 3.13; see Known limits). The local evaluation venv keeps 8.3.176.
  - Default size **s** (`yolo11s-seg.pt`) at imgsz 1024, 150 epochs, patience 40, batch 8. **n** is the cheaper fallback.
  - Trains on the rectangle polygon labels.
  - Licence: AGPL-3.0, private use only (decision 2).
- **C2 – RF-DETR** (`ai-service/kaggle/c2_rfdetr.py`).
  - rfdetr 1.13.0, released 2026-12-04. If the owner prefers a release with more field time, 1.12.1 can be pinned instead, but that pin is untested.
  - Default size **Medium** (576 px, the resolution of the Phase 2 browser RF-DETR preprocessing). Small (512) and Nano (384) are the fallbacks; all three are Apache-2.0.
  - Settings: 100 epochs, early-stopping patience 15, batch 4 × grad-accum 4.
  - Trains on the COCO box labels.

Selection between C1 and C2 uses only the pre-registered decision rule in
`EVALUATION_METHODOLOGY_PROPOSAL.md`, applied to local test-set results. Kaggle validation
metrics are for monitoring only.

## 2. Files

| File | Purpose |
| --- | --- |
| `ai-service/kaggle/package_dataset.py` | Builds the dataset folder from `splits/v2` train + valid. The leak check fails closed (see §3). |
| `ai-service/kaggle/dataset-metadata.template.json` | Private dataset metadata. `id` is filled from `--kaggle-user`. |
| `ai-service/kaggle/kaggle_runtime.py` | Shared standard-library runtime: package verification, deadline, metrics, hashing. Inlined into each kernel. |
| `ai-service/kaggle/c1_yolo11_seg.py`, `c2_rfdetr.py` | Candidate scripts. |
| `ai-service/kaggle/stage_kernel.py` | Writes a single-file kernel and its `kernel-metadata.json` into a new folder. Never pushes. |
| `ai-service/kaggle/kernel-metadata.template.json` | Kernel template: private, GPU, internet on (needed for the pinned pip installs and base-weight downloads). |
| `ai-service/tests/test_kaggle_package.py` | Unit tests: leak check, package verification, staging, and the kernel parent flow with training faked. |

## 3. Leak protection (fail closed)

`package_dataset.py` builds a blocklist from four sources:

- `holdout.json`, whose SHA-256 must match `holdout.json.sha256`. Its `pageSha256` (213 hashes, covering every image of the five test books) and its `testPageStrata`.
- Every `test` record in `split-manifest.json`, `seg/split-manifest.json` and `detect/split-manifest.json`.
- The SHA-256 of every file under `*/test/images/`.

It then runs these checks in order:

1. It copies only the train and valid records and re-hashes the **copied bytes**. Each hash must equal the manifest hash and must not be on the blocklist.
2. It runs the repository's `validate_dataset` on the source split (group split, holdout and polygon rules).
3. It writes the zip, then re-reads **every zip member**. Members must sit under `train/`, `valid/` or `data.yaml`, there must be no `test` directory, no member's hash may be on the blocklist, and the members must match the manifest exactly.
4. On any failure it deletes the whole output folder and exits with code 2.

On Kaggle, every kernel then:

- verifies each file against `PACKAGE_MANIFEST.json` (hash, exact file set, train/valid paths only);
- extracts the zip with path, count and size limits;
- refuses any test path.

## 4. One-time setup on the host (already done; read-only)

```bash
python3.12 -m venv ~/.cache/kaggle-venv
~/.cache/kaggle-venv/bin/pip install kaggle==2.2.5 six==1.17.0   # kaggle 2.2.5 imports six without declaring it
~/.cache/kaggle-venv/bin/kaggle --version                        # Kaggle CLI 2.2.5
~/.cache/kaggle-venv/bin/kaggle datasets list --mine             # read-only auth check
~/.cache/kaggle-venv/bin/kaggle quota                            # read-only: weekly GPU quota
```

Token lookup in kaggle 2.2.5 (`kaggle/api/kaggle_api_extended.py` `authenticate`, and
`kagglesdk/kaggle_env.py`), in this order:

1. `KAGGLE_API_V1_TOKEN_PATH`, only inside a Kaggle notebook.
2. The `KAGGLE_API_TOKEN` environment variable (the token, or a path to a file).
3. `~/.kaggle/access_token`.
4. `~/.kaggle/access_token.txt`.
5. The legacy `kaggle.json` (in `KAGGLE_CONFIG_DIR` or `~/.kaggle`), or `KAGGLE_USERNAME`/`KAGGLE_KEY`.
6. OAuth credentials.

On this host the CLI uses `~/.kaggle/access_token`. Only the CLI reads that file.

## 5. Step by step

Set the two values once per shell:

```bash
U=<kaggle-username>   # set by the owner; also used as the dataset/kernel owner
W=/home/adil/panel-reader-eval/work/kaggle
K=~/.cache/kaggle-venv/bin/kaggle
PY=/tmp/panel-reader-phase1-venv/bin/python
```

### Step 1: build the package (local, no approval needed)

```bash
$PY -I ai-service/kaggle/package_dataset.py \
  --split /home/adil/panel-reader-eval/datasets/dcm772/splits/v2 \
  --output $W/dataset --kaggle-user $U
```

- Expected output: train 432 images / 2,716 panels; valid 122 images / 669 panels; `leakCheck: passed`; 213 blocked hashes. The zip is about 402 MB.
- The owner reviews `$W/dataset/dataset-metadata.json`: title, private, licence `other`.
- The owner reviews `$W/dataset/PACKAGE_MANIFEST.json`: counts, `source`, `leakCheck`.

### Step 2: create the private dataset (**OWNER APPROVAL**: uploads DCM772 train + valid to Kaggle)

```bash
$K datasets create -p $W/dataset          # no -u: the dataset is created PRIVATE
$K datasets status $U/dcm772-v2-trainval  # read-only: wait for "ready"
```

[LEGAL] This is third-party hosting of DCM772 annotations, which carry no stated licence
(decision 16: personal use only; revisit before any sharing). The dataset must stay private.
Never pass `-u`/`--public`.

If the package is rebuilt (for example after a new split), upload it as a new version. **OWNER APPROVAL** is needed:

```bash
$K datasets version -p $W/dataset -m "rebuild: <reason>"
```

### Step 3: stage the kernels (local, no approval needed)

```bash
$PY -I ai-service/kaggle/stage_kernel.py --candidate c1 --kaggle-user $U --mode smoke --output $W/c1-smoke
$PY -I ai-service/kaggle/stage_kernel.py --candidate c2 --kaggle-user $U --mode smoke --output $W/c2-smoke
$PY -I ai-service/kaggle/stage_kernel.py --candidate c1 --kaggle-user $U --mode full  --output $W/c1-full
$PY -I ai-service/kaggle/stage_kernel.py --candidate c2 --kaggle-user $U --mode full  --output $W/c2-full
```

- Overrides use `--set key=value`. Only keys in the script's `DEFAULTS` are accepted, and types are checked. Examples:
  - `--set model=yolo11n-seg.pt`
  - `--set imgsz=1280`
  - `--set size=small`
  - `--set budget_hours=3.5`
- Each folder gets a `<folder>.stage.json` record next to it, holding the overrides and the script's SHA-256.
- The smoke and full stages of one candidate share a kernel id. Each push creates a new **version** of the same private kernel.

### Step 4: smoke runs (**OWNER APPROVAL** per push: about 0.2–0.4 GPU-h each)

```bash
$K kernels push -p $W/c1-smoke --accelerator NvidiaTeslaT4 -t 3600
$K kernels push -p $W/c2-smoke --accelerator NvidiaTeslaT4 -t 3600
$K kernels status $U/panel-reader-c1-yolo11-seg    # read-only
$K kernels status $U/panel-reader-c2-rfdetr        # read-only
```

- A smoke run trains 1 epoch on 16 train and 8 valid images, then exercises export and provenance.
- Check `train.log` and `provenance.json` in the output (Step 7) before the full runs.
- `NvidiaTeslaT4` means "GPU T4 x2" on Kaggle. The scripts train on one GPU (device 0).

### Step 5: full runs (**OWNER APPROVAL** per push)

```bash
$K kernels push -p $W/c1-full --accelerator NvidiaTeslaT4 -t 16200   # budget_hours 4.0 + 30 min
$K kernels push -p $W/c2-full --accelerator NvidiaTeslaT4 -t 18900   # budget_hours 5.0 + 15 min
```

Each kernel guards its own time:

- **Inside the session.** Training runs in a child process. When `budget_hours − reserve_minutes`
  (25 min) of wall-clock time has passed, the child gets SIGINT, then SIGKILL after 60 s. The
  kept reserve covers export and provenance.
- **Outside the session.** `-t` makes Kaggle stop the session as a backstop. Kaggle's own
  12-hour session limit also applies.

### Step 6: resume after a time-limited run (**OWNER APPROVAL** per push)

If `provenance.json` reports `"status": "time_limited"`, stage a resume kernel and push it:

```bash
$PY -I ai-service/kaggle/stage_kernel.py --candidate c1 --kaggle-user $U --mode full --resume --output $W/c1-resume1
$K kernels push -p $W/c1-resume1 --accelerator NvidiaTeslaT4 -t 16200
```

How resume works:

- `--resume` attaches the previous version of the same kernel as a kernel source (`kernel_sources`) and sets `resume_from=auto`.
- At run time the kernel looks for exactly one earlier `c1/train/weights/last.pt` (C1) or `c2/train/last.ckpt` (C2) under `/kaggle/input` and continues from it:
  - C1 uses Ultralytics `resume=True`;
  - C2 uses RF-DETR `resume=<last.ckpt>`.
- For C2, `last.ckpt` is saved every epoch.

Two limitations:

- If C2 stops on the deadline, `checkpoint_best_total.pth` is missing (it is written only when fit ends normally). The export then falls back to `checkpoint_best_ema.pth`, then `checkpoint_best_regular.pth`.
- Ultralytics refuses to resume a run that already finished all of its epochs.

### Step 7: download outputs (read-only, no upload; the owner approves the download location)

```bash
$K kernels output $U/panel-reader-c1-yolo11-seg -p $W/out/c1 -o
$K kernels output $U/panel-reader-c2-rfdetr     -p $W/out/c2 -o
# a specific version: $U/panel-reader-c1-yolo11-seg/<version>; only some files: --file-pattern 'provenance|onnx|best'
sha256sum $W/out/c1/c1/train/weights/best.pt   # compare with provenance.json "checkpoints"
```

Each run writes these files under `c1/` or `c2/`:

- `run-config.json`: config with the seed, pinned and installed versions, environment, script SHA-256, and package source.
- `pip-freeze.txt`, `pip-install.log`, `train.log`.
- `metrics.jsonl`: one line per epoch, from Ultralytics `results.csv` or Lightning `metrics.csv`.
- `input-package-manifest.json`.
- `provenance.json`: status, session hours, GPU, seed, base-weight source and SHA-256, dataset archive SHA-256 and leak-check result, the SHA-256 and size of every checkpoint, ONNX path/SHA-256/inputs/outputs or an export error, and licences.
- The ONNX model:
  - C1 exports with Ultralytics (`best.onnx`, opset 17, static imgsz, no onnxslim).
  - C2 exports with RF-DETR `export(format="onnx", opset_version=17)` into `c2/onnx/`.

Downloaded weights stay outside the repository (`$W/out`) and are never committed.

### Step 8: evaluate locally (CPU, host only)

Evaluate the downloaded checkpoint or ONNX on the frozen v2 test split, following
`EVALUATION_METHODOLOGY_PROPOSAL.md` (including its addendum). Before evaluating:

- confirm that `provenance.json` → `dataset.packageArchiveSha256` equals the local `PACKAGE_MANIFEST.json` `archiveSha256`;
- confirm that `leakCheck` is `passed`.

## 6. Expected GPU-hours (estimates, not measured)

These are rough estimates for a Kaggle T4. Nothing has been run. Smoke runs give the first real numbers.

| Run | Estimate |
| --- | --- |
| C1 smoke | 0.2–0.3 h (install, data check, 1 epoch, export) |
| C2 smoke | 0.2–0.4 h |
| C1 full (s, 1024, 150 epochs, 432 images) | 1.5–3 h; budget 4 h |
| C2 full (Medium, 576, up to 100 epochs with early stopping) | 1.5–4 h; budget 5 h |
| Total, including one resume each as a contingency | about 5–12 GPU-h |

`kaggle quota` on 2026-12-06 reported 30.00 GPU-hours per week (0 used; refresh 2026-12-12).
The brief assumed about 15, so the budgets above fit either figure.

## 7. Commands that need owner approval (complete list)

| # | Command | Effect |
| --- | --- | --- |
| A1 | `kaggle datasets create -p $W/dataset` | Uploads DCM772 v2 train + valid as a **private** dataset |
| A2 | `kaggle datasets version -p $W/dataset -m "<msg>"` | Uploads a rebuilt package (only if needed) |
| A3 | `kaggle kernels push -p $W/c1-smoke --accelerator NvidiaTeslaT4 -t 3600` | Uploads and runs the C1 smoke kernel |
| A4 | `kaggle kernels push -p $W/c2-smoke --accelerator NvidiaTeslaT4 -t 3600` | Uploads and runs the C2 smoke kernel |
| A5 | `kaggle kernels push -p $W/c1-full --accelerator NvidiaTeslaT4 -t 16200` | Full C1 training |
| A6 | `kaggle kernels push -p $W/c2-full --accelerator NvidiaTeslaT4 -t 18900` | Full C2 training |
| A7 | `kaggle kernels push -p $W/c{1,2}-resume<N> ...` | Each resume |
| A8 | `kaggle kernels output <kernel> -p $W/out/...` | Downloads trained weights to the host (no upload; approve the location) |

Read-only commands that need no approval: `kaggle datasets list --mine`, `kaggle datasets status`,
`kaggle kernels status`, `kaggle kernels list --mine`, `kaggle quota`.

## 8. Known limitations

- None of the training code has run on a GPU, on Kaggle, with ultralytics or rfdetr installed,
  or with base weights. Not exercised: Ultralytics and RF-DETR training/resume behaviour, the
  base-weight downloads, ONNX export, and the onnxruntime load check. The unit tests exercise the
  data, leak, staging, deadline and provenance paths with training faked.
- Kaggle may mount the dataset with the zip either kept or unpacked, and the mount depth under
  `/kaggle/input` varies. The kernels handle both layouts by searching up to four levels deep, and
  they copy the data to `/tmp` because `/kaggle/input` is read-only. The real mount has not been observed.
- `deterministic=True` (C1) and `seed` (C2) make reruns repeatable only as far as CUDA kernels allow.
  Bit-exact reruns on Kaggle GPUs are not guaranteed.
- **Pins revised 2026-12-06, after the first C2 smoke run failed.** The Kaggle image runs Python 3.13, and `onnx==1.17.0` has no cp313 wheel, so pip tried a source build and failed. Pins are now `onnx==1.20.1` (PyPI lists cp313 manylinux x86_64 wheels for 1.18.0 and later) and `ultralytics==8.3.230` (C1). Ultralytics 8.3.176 requires `onnx<1.18` for export; 8.3.200 and later require only `onnx>=1.12` on Linux. rfdetr 1.13.0's `[onnx]` extra accepts `onnx>=1.16,<2`. Both exports pin opset 17, so the newer onnx package does not change the exported opset. `onnxruntime==1.22.1` has a cp313 wheel and matches the repository's pin.
- C1 now trains with Ultralytics 8.3.230 on Kaggle, while the local evaluation venv and `requirements-local.txt` keep 8.3.176. Candidates are scored from their exported ONNX files, so the training-side version does not affect scoring.
- Only the top-level packages are pinned. Transitive dependencies (for example
  `pytorch_lightning`, `peft` and `roboflow` for rfdetr) and Kaggle's preinstalled torch are not
  pinned; each run records them in `pip-freeze.txt` and `run-config.json`.
