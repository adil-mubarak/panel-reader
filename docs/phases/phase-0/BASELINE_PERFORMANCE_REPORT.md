# Baseline Performance Report

**Run date:** 2026-12-04
**Data:** Synthetic pages only; no private comic content or model weights were used.

## Measured synthetic Go/API workload

The performance agent built the current Go server to `/tmp`, used a temporary SQLite/storage root, disabled the external AI URL, and generated a six-page CBZ with 1400×2000 synthetic grayscale noise pages and white gutters. The compressed CBZ was 16,268,841 bytes. This measures the current structural detector path, not hosted AI or browser ONNX inference.

| Measurement | Observed value |
|---|---:|
| Upload response | 188.10 ms |
| Upload through import-ready polling | 1,764.90 ms |
| Six imported pages | 6 |
| Eight page-detection calls, first batch | median 228 ms; range 155–326 ms |
| Eight page-detection calls, later batch | median 345 ms; range 233–439 ms |
| Server RSS during import | peak 67,892 KiB across 34 samples |
| Server RSS during later detection batch | first sample 30,196 KiB; peak 31,184 KiB across 38 samples |
| Ten page-image GETs | median 8.78 ms; range 4.48–13.20 ms; response size 2,710,592 bytes |

These are single-host synthetic samples, not service-level objectives. Import completion was polled every 50 ms, so the 1,764.90 ms value is approximate. The two detection batches show noisy observed spread, not a controlled before/after comparison. The audit did not capture an authoritative browser reader-render timing or WebGPU/WASM inference measurement. The synthetic pages do not represent real comic layouts or image encodings.

## Reproduction outline

1. Build backend with `go build -o /tmp/panel-reader-baseline ./cmd/server`; point `PANEL_READER_STORAGE` and `PANEL_READER_DATABASE` to a fresh temporary directory and bind to an unused loopback port (the recorded run used `127.0.0.1:18378`).
2. Set `PANEL_READER_AI_URL` empty to isolate structural detection.
3. Generate a deterministic six-page 1400×2000 CBZ using synthetic pages; upload through `/api/v1/comics` and poll until import is ready.
4. Record upload response, import completion, page-detection request latency, and server RSS at a fixed sampling interval. Repeat warm and cold batches separately.
5. Request a page image 10 times and record response bytes and latency. Do not use user archives for the baseline.

Recorded environment: Go `go1.27.3-X:nodwarf5` linux/amd64, Python 3.14.0, Pillow 13.0.0. `pdftocairo` and Chromium were installed. The Python driver used `urllib`; no benchmark script was added to the repository.

## Missing measurements and next benchmark procedure

Page-render timing in the browser and peak browser memory were not established. Headless Chromium DOM-dump attempts left the async timing output waiting, so those numbers were excluded. For a trustworthy future baseline, serve the actual frontend through the Vite proxy, import the same deterministic synthetic CBZ, and use a fixed Chromium/browser version. Capture 20 cold page changes with cache disabled and 20 warm changes. Record image request completion separately from `HTMLImageElement.decode()` and the following two `requestAnimationFrame` callbacks; measure reader navigation end-to-end in DevTools Performance. Record hardware/OS, viewport, cache state, and browser process memory; report median and p95 for cold and warm runs. For ONNX, add model load time, warm-up, per-page end-to-end inference, peak memory, WebGPU and WASM provider, output parity, and fallback rates on each agreed target device.

No accuracy or production-performance claim can be inferred from this synthetic baseline.
