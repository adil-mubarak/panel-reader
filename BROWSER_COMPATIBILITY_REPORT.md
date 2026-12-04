# Browser Compatibility Report

Research reviewed 4 December 2026. The selected isolated package pins `onnxruntime-web` 1.31.1; actual model compatibility still requires execution tests.

## Documented support

The versioned [ONNX Runtime Web 1.31.1 README](https://github.com/microsoft/onnxruntime/blob/v1.31.1/js/web/README.md) documents WASM on listed Chrome/Edge, Safari, and Firefox targets. Its WebGPU table documents Chrome/Edge on Windows, Android, and macOS, while listed iOS, Safari, and Firefox targets are unsupported; Linux is not listed. WebGPU remains experimental in the pinned package. Browser API availability alone does not prove ORT support or successful execution of this model.

WASM supports the documented ONNX operator set broadly; WebGPU supports a smaller operator subset, and ORT may partition a graph among providers. The exported graph is ONNX opset 17 with 391 nodes: Add, Concat, Constant, Conv, ConvTranspose, Div, Gather, MatMul, MaxPool, Mul, Reshape, Resize, Shape, Sigmoid, Slice, Softmax, Split, Sub, and Transpose. These operators appear in the [v1.31.1 WebGPU operator list](https://github.com/microsoft/onnxruntime/blob/v1.31.1/js/web/docs/webgpu-operators.md); `Shape` is marked without a GPU kernel, so mixed-provider placement is expected. This is documentation-based only; the graph was not executed on WebGPU on this host. Multithreaded WASM depends on WebAssembly threads and `crossOriginIsolated`; COOP/COEP headers can affect other resources. WebGPU requires a secure context, normally HTTPS or a trusted loopback origin.

## Tested host

Chromium 155.0.8059.84, Linux x86_64, headless on loopback. The browser exposed WebGPU but returned no adapter; no valid Vulkan GPU or `/dev/dri` device was available. The POC created an ONNX Runtime Web WASM session and completed inference. It fetched `ort-wasm-simd-threaded.jsep.wasm` (29,520,971 bytes) from the local Vite server. WebGPU model execution remains untested and unavailable on this host.

## Sources and caveats

[ORT session options](https://onnxruntime.ai/docs/tutorials/web/env-flags-and-session-options.html), [ORT execution architecture](https://onnxruntime.ai/docs/reference/high-level-design.html), [W3C WebGPU](https://www.w3.org/TR/webgpu/), and [MDN secure contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Secure_Contexts). Ultralytics documents YOLO11 segmentation ONNX export at [its ONNX integration page](https://docs.ultralytics.com/integrations/onnx); that is not proof of WebGPU operator coverage. Ultralytics' [license position](https://www.ultralytics.com/license) and checkpoint/data distribution rights require project-owner review.
