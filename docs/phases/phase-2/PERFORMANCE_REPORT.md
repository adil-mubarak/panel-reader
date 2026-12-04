# Browser Inference Performance Report

**Status:** One Chromium/WASM worker benchmark on a synthetic fixture is recorded below. Representative quality, integrated-reader behavior, WebGPU, and supported-device coverage remain pending; this single-host result is not a release performance approval.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Candidate sizing

The supplied model-card description lists the Manga-only, box-only `forkger/manga-panel-rfdetr` candidate at approximately 121 MB. `make browser-model` succeeded; the ONNX file measured 120,592,688 bytes and matched SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`. The fetcher caps model downloads at 128 MiB. This is an artifact size, not a browser transfer measurement.

## Required measurement protocol

Record the exact model/manifest digest, browser and version, operating system, device/CPU/GPU, runtime/provider, and test image dimensions. Report model transfer separately from local file selection, integrity check and session setup; measure cold and warm runs; report sample count, p50/p95 inference time, peak memory, failures, and fallback behavior. Include target-device classes and representative Manga pages only where their use is authorized.

WebGPU and WASM results must be reported separately, including whether WebGPU actually ran the model or merely exposed a browser API. Synthetic fixtures provide runtime/performance evidence only, not accuracy or production performance evidence.

## Synthetic CPU smoke result

The actual hash-verified ONNX artifact ran with ONNX Runtime 1.22.1 on `CPUExecutionProvider` using the Python reference runner. Input was one generated 1000x1500 synthetic Manga-like page; the runner returned four panel candidates. This confirms that the artifact and Python reference path executed for this synthetic input. This Python-only run does not establish representative accuracy or production performance. No timing or memory measurement was supplied.

ONNX Runtime Web 1.31.1 on Node.js 26.12.0 also loaded the model with the WASM CPU provider and returned input/output names and shapes. This smoke had no timing or memory measurements and is not a Chromium/browser inference result.

## Chromium WASM worker benchmark

The reported run exercised the actual `MangaInferenceWorker` with ONNX Runtime Web 1.31.1 in Chromium 155.0.8059.84 on Linux x86_64, with an Intel i7-8650U and 8 logical CPUs. The WebGPU API returned no adapter, so all measurements below are WASM CPU. This reports an API result on this host; it does not establish WebGPU absence on loopback or other devices.

The synthetic checked-in fixture was `manga_rtl_four_panels.png` (1000x1500, 5,748 bytes, SHA-256 `674fd1c85aeb385014da884c75da8baaca9821c83248085dc3863d226a485772`). The model artifact was 120,592,688 bytes with verified SHA-256 `38d42cd9717359914aa40376ec554c7741e4abf37c989ce8a16e6c7c9bc37a29`.

| Measurement | Result |
|---|---:|
| Cold request | 11,986.3 ms |
| Acquisition + hash + cache | 1,088.6 ms |
| Session setup | 3,761.9 ms |
| Preprocessing | 95.5 ms |
| Inference + decode | 7,015.5 ms |
| Five warmups, p50 / p95 | 5,040.9 / 5,406.4 ms |
| 30 sequential runs, p50 / p95 | 5,478.1 / 6,583.9 ms |
| 30-run range | 4,475.6–7,017.9 ms |
| Chromium process-tree RSS delta | 935,560 KiB (~914 MiB) |
| Chromium process-tree peak RSS | 1,894,576 KiB |
| Provider | WASM CPU; WebGPU API returned no adapter |

RSS is a process-tree measure and shared mappings may be counted more than once. The host was under swap pressure, and Vite hot reload added noise. Treat these figures as an observed smoke benchmark on this host, not clean device baselines or a supported-device budget. The worker smoke does not exercise the integrated reader/editor submission flow. A separate one-fixture Python/browser comparison measured box parity (mean IoU 0.997404; maximum normalized-coordinate delta 0.000640), but neither that synthetic comparison nor this noisy benchmark establishes representative Manga accuracy.

## Browser/device coverage status

| Measurement | Result |
|---|---|
| Exact model bytes and SHA-256 | 120,592,688 bytes; expected SHA-256 verified |
| Chromium 155.0.8059.84 / Linux x86_64 / i7-8650U | Measured once; host was under swap pressure and Vite hot reload added noise |
| Browser model acquisition + hash + cache | 1,088.6 ms; artifact is 120,592,688 bytes |
| Session setup and cold request | 3,761.9 ms / 11,986.3 ms |
| Warm inference p50/p95 | Five warmups: 5,040.9 / 5,406.4 ms; 30 sequential: 5,478.1 / 6,583.9 ms |
| Memory | RSS delta 935,560 KiB (~914 MiB); peak 1,894,576 KiB; shared maps may double count |
| WASM/WebGPU | WASM CPU ran; WebGPU API returned no adapter on this host |
| Integrated reader/editor and representative Manga workload | Pending |

No performance budget or supported-device claim is approved. Release remains gated on clean measurements across owner-approved target devices and authorized representative workloads.
