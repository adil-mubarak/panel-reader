# Inference Benchmark

## Host and method

Host: Linux x86_64, Intel Core i7-8650U, 8 logical CPUs, 15 GiB RAM; Chromium 155.0.8059.84; Node 26.12.0. Chromium exposed `navigator.gpu` on loopback but returned no adapter, so WebGPU measurements are not possible on this host.

Use a fixed model SHA, fixed synthetic input SHA, and clean browser profile. Report ONNX bytes separately from transfer bytes. Measure session initialization separately from model acquisition. Run five warmups, then at least 30 sequential inferences; report first-run, p50, and p95. Sample renderer/browser process-tree RSS before load through inference and report peak delta. `performance.measureUserAgentSpecificMemory()` is optional when cross-origin isolation is enabled and does not measure GPU memory reliably. The recorded run measured end-to-end time per inference button action; it did not split preprocessing, ONNX execution, and postprocessing timings.

## Results

| Metric | WASM | WebGPU |
|---|---:|---:|
| ONNX artifact size | 11,719,608 bytes (shared model) | 11,719,608 bytes (shared model) |
| Model transfer | Local file picker; no HTTP model download | Not available on host |
| Local verification + session setup | 1,576.9 ms | Not available on host |
| Runtime WASM transfer | 29,521,271 bytes in 109.6 ms on loopback | Not available on host |
| End-to-end inference p50/p95 | 810.3 / 967.8 ms | Not available on host |
| Peak browser process-tree RSS delta | 455,315,456 bytes (~434 MiB) | Not available on host |

WASM measurements used a fresh headless Chromium profile, selected the local 11,719,608-byte ONNX file, measured setup through verified session creation, ran five warmups followed by 30 sequential inferences on the Western fixture, and sampled total Chromium process-tree RSS every 100 ms from before model selection through the measured runs. The 30 per-run end-to-end times ranged from 654.0 to 1,221.5 ms; session setup includes local file read/hash and session creation. The app also fetched one 29,520,971-byte ONNX Runtime Web JSEP WASM asset from the loopback Vite server. Model weights themselves were not downloaded over HTTP. One browser console 404 was the missing `/favicon.ico`; inference had no page errors.

Python CPU reference on the Western synthetic fixture (one observed run after a warmed process, not a benchmark series): PyTorch load 115.128 ms and prediction 1,782.767 ms; exported ONNX load 0.348 ms and prediction 236.888 ms. Both returned zero detections. These timings are diagnostic only; they do not substitute for browser measurements or establish panel quality.

No values are inferred from the `.pt` checkpoint size or CPU export timings. Generic COCO inference is not a panel-quality benchmark.
