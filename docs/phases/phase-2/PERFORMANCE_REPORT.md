# Browser Inference Performance Report

**Status:** Measured on **this Linux host only** (one device class), production build, Chromium/WASM. These results do not cover other devices or browsers. The budgets quoted below are **PROPOSED** by the system architect (system-architect-p2w1 §4.3) and have not been approved. No supported-device claim is made. Detection quality is out of scope here.

[Documentation index](../../README.md) · [Phase 2 status and gates](./PHASE_2_COMPLETION_REPORT.md)

## Superseded earlier numbers

The earlier single-run figures (cold request 11,986.3 ms, warm p50/p95 5,478.1/6,583.9 ms, RSS delta ~914 MiB, on a 1000x1500 synthetic fixture) are **superseded**. They were taken before the Pillow-exact banded resize, the Blob decode, the white composite, the aspect pre-check and the 120 s deadline, under Vite hot reload and swap pressure. Do not compare them with the numbers below.

## Setup (what was actually run)

| Item | Value |
|---|---|
| Host | Intel i7-8650U (4 cores / 8 threads), 16 GB RAM, Linux 7.2.15, Chromium 155.0.8059.84 headless, `crossOriginIsolated` = false, `hardwareConcurrency` = 8 |
| Provider | WASM only. `WEBGPU_EXECUTION_PROVIDER_ENABLED = false` in `model-store.ts`, so every run reports `provider: "wasm"`; **WebGPU was not measured** (disabled by design) |
| Build | `vite build` of a scratch benchmark page that imports the repo's unmodified inference modules and Vite config, served by `vite preview` on 4174 (production CSP active). No dev server, no HMR |
| Flow timed | the app's path: 120 s deadline, `fetch` of page bytes, Blob, `decodeRawPageBitmap`, `MangaInferenceWorker.run` (Pillow-exact resize, ORT WASM session, decode). The submit to the Go route is **not** included |
| Model | 120,592,688 bytes, SHA-256 `38d42cd9...7a29` (manifest pin) |
| Pages | 30 distinct Black Jack pages (3143x4445, about 14 MP JPEG; none overlap the GT set) plus 3 local left-to-right pages (1988x3057, 1988x3056, 3975x3057). One comic family, so valid for timing and memory only |
| Code state | SHA-256 of the inference sources, `App.tsx`, `vite.config.ts` and the manifest were identical before and after the session. Git HEAD moved during the session; the pinned files did not change |
| Runs | S1 cold x3, S2 warm-cache x3 (each: 1 cold + 5 warmups + 30 Black Jack runs + 6 local runs), S5a x5, S5b x3, S6 x3, S7 x1 = 18 browser launches; 0 launch failures, 0 retries |
| Statistics | nearest-rank percentiles (p95 of n=30 is the 29th value) |

**Host was not quiet.** The other agents were stopped, but the user's own applications kept running. Load average 2.1-5.2 during the scenarios (8.7 at the end), MemAvailable 1.2-4.1 GB, 17.6-18.8 GB of swap in use, memory pressure (PSI some avg10) up to 8.8 %, and 8,600-385,000 swap-in pages per launch. Treat latencies as an upper-noise, single-host observation, not a clean device baseline.
Start of session: load 2.32, MemAvailable 3,129 MB, swap used 18.1 GB, PSI some avg10 0.67. End: load 8.72, MemAvailable 3,861 MB, swap 18.9 GB, PSI some avg10 0.30.

## Results versus the PROPOSED budgets

| PROPOSED budget (architect §4.3) | Measured on this host | Status vs proposal |
|---|---|---|
| Model download ≤ 128 MiB | artifact 120,592,688 B = 115.0 MiB. Bytes on the wire from `vite preview` (gzip): model 111,690,977 B, ORT WASM 6,973,745 B (the `jsep` build), JS 5,081 B | within the proposal |
| Disclosure of ~121 MB before first run | UI behavior, not measured here | not assessed |
| Cold init (fetch + hash + cache + session) p95 ≤ 15 s | n=15 cold starts (S1 3, S5a 5, S5b 3, S6 recovery 3, S7 1): p50 16.5 s, p95 21.4 s, min 14.4 s, max 21.4 s (acquire p50/p95 11.8/15.1 s; session p50/p95 5.3/6.4 s). Loopback transfer, noisy host | **exceeds** the proposed p95 here, and 14 of 15 starts exceeded 15 s; the "min-spec" class was not identified |
| Warm init (cached) p95 ≤ 6 s | n=3: 2.2, 3.3, 5.0 s (S2 first request, Cache Storage hit, re-hash + session). Too few samples for a p95; max 5.0 s | max within the proposal |
| Inference + decode per page, WASM, warm: p50 ≤ 6 s, p95 ≤ 10 s | worker inference + decode, n=180 (30 pages x 6 launches): p50 4.89 s, p95 6.48 s, max 11.77 s. Whole request incl. page fetch, decode and resize: p50 5.46 s, p95 7.09 s, max 12.63 s | p50 and p95 within; one outlier above 10 s |
| WebGPU inference p95 ≤ 2 s | not applicable: WebGPU disabled by design | **not measured** |
| Peak memory: process-tree RSS delta in first run ≤ 1.0 GiB (target ≤ 768 MiB) | cold first run: RSS delta 915-1,005 MiB over the Chromium baseline before page load (n=14 cold launches; peak RSS 1.9-2.0 GB); PSS delta 999-1,091 MiB (peak PSS 1.4-1.5 GB). Warm-cache first run: RSS delta 583-588 MiB (PSS 576-580 MiB) | RSS delta just under 1.0 GiB, above the 768 MiB target; PSS (shared pages split) exceeds 1 GiB. Which metric the budget means should be confirmed |
| Retained memory after worker dispose within 10 % of baseline | PSS 8 s after `dispose()` vs the Chromium baseline before load: -25 % to +9 % for the 17 launches other than S7 (16 of them below baseline) | within, except S7 (below) |
| Cancel latency ≤ 1 s to UI idle | cancel to promise rejection 0.2-0.5 ms (n=6, cancel during preprocessing and during inference); this does not include UI repaint | within, as measured in the harness |
| 0 crashes or errors over 30 sequential runs | 0 failed requests and 0 crashes across 216 steady-state runs + 30 warmups + 15 cold starts (excluding the deliberate S6 timeouts and S7 cancels) | within |
| >= 30 warm runs over >= 10 distinct pages, per device/provider | 30 distinct pages x 6 launches, but **one device, one provider, one comic family** | the matrix (Windows/macOS, Firefox) is **not covered** |

## Detail

**Latency per page (steady state, WASM, this host).**

| Pooled over | n | total p50 / p95 / max (s) | inference + decode p50 / p95 (s) | resize + tensor p50 / p95 (s) |
|---|---:|---|---|---|
| Black Jack pages, 3143x4445 | 180 | 5.46 / 7.09 / 12.63 | 4.89 / 6.48 | 0.35 / 0.57 |
| Local pages (1988x3057, 1988x3056, 3975x3057) | 36 | 5.77 / 7.43 / 7.87 | 5.30 / 6.35 | 0.25 / 0.48 |
| Warmups on the first page | 30 | 5.54 / 6.30 / 6.41 | 4.94 / 5.73 | 0.35 / 0.50 |

The per-launch p50 of the 30 Black Jack runs ranged from 5.04 to 5.77 s and the p95 from 5.61 to 8.19 s. Model input is fixed at 576x576, so the page size mostly affects fetch, decode and resize. Page fetch is about 20 ms at p50 (loopback), page decode about 140 ms.

**Resize cost.** The Pillow-exact banded resize took 0.35 s at p50 on a 14 MP page, which is 6.4 % of the request total (0.25 s and 4.4 % on the local pages). It is not the bottleneck; the ORT WASM run (about 4.9 s) is. During steady state the renderer process used about 100 % of one core (99-100 % in the three S2 runs) and the GPU process 0 %. That is consistent with single-threaded WASM, but thread count was not read directly, so it remains **unverified**. There are no COOP/COEP headers (`crossOriginIsolated` = false).

**Cold start and cache.** The first request on a fresh profile took 22.0-30.4 s (S1, n=3), of which acquire (download + hash + cache) was 10.0-15.1 s and session creation 5.3-6.3 s. With the model in Cache Storage (S2) the first request took 8.0-11.0 s: acquire 0.7-2.0 s (the worker still reads and re-hashes the whole 120 MB on session creation) and session 1.5-3.1 s. S2 made no model network request; the only request was a 127-byte revalidation of the ORT WASM file. Over loopback the transfer itself is nearly free, so real download time on a network is **not measured**.

**Download size.** The build ships two ORT WASM variants, but only `ort-wasm-simd-threaded.jsep` was fetched (6,973,745 B gzip; about 29.5 MB raw) even though the provider was WASM. `vite preview` compresses responses; a production static host may differ.

**Memory.**

| Quantity | Cold first run (S1/S5/S6) | Warm-cache first run (S2) |
|---|---|---|
| Peak process-tree PSS | 1,358-1,522 MiB | 1,012-1,019 MiB |
| Peak process-tree RSS | 1,871-2,036 MiB | 1,537-1,552 MiB |
| Steady-state PSS during runs (median) | about 910 MiB | about 910 MiB |

The cold peak is about 500 MiB higher than the warm peak, which is the first-use download, hash and cache copies of the 120 MB model; that is a likely explanation but the individual copies were not separated. Baseline Chromium (page not yet loaded) was 422-476 MiB PSS (one run at 358).

## Stress and failure scenarios

**S5a (5 cold starts at the host's natural pressure) and S5b (3 cold starts with Chromium alone in a cgroup, MemoryHigh 2400M / MemoryMax 3G).** All 8 completed with no error, no hang and no unresponsive page (0 stalled evaluations). First-request totals 21.2-26.9 s (S5a) and 23.0-26.1 s (S5b). **The cgroup limit was never reached** (peak PSS about 1.5 GB, peak RSS about 2.0 GB, both under the 2.4 GB cap), so S5b did not impose memory pressure beyond the host's own; it did not exercise the memory-limit path. Minimum host MemAvailable during S5a/S5b was 2.3-3.1 GB.

**The QA-reported first-run hang was not reproduced.** Across 15 cold starts (S1, S5a, S5b, S6 recovery, S7) with host MemAvailable as low as 1.8 GB and PSI some avg10 up to 6.4 % in cold-start scenarios, there was no stall. The earlier observation remains unexplained: it was made against live Vite source while inference files were being edited, so it may not be a memory effect. No timing claim about it is made here.

**S6 (forced deadline).** With `timeoutMs = 3000` on a cold profile, all 3 runs rejected at 3,000 ms (lateness under 5 ms) with a "timed out after 3 s" error and the worker stopped, then a fresh worker completed the request (recovery 21.0, 26.2, 25.4 s: the aborted download was not cached, so the full download repeated). The default 120 s deadline was **not** exercised. In this harness the phase named in the message ("decoding the page image") did not match the last worker phase ("downloading") because the harness does not call `setPhase` from worker progress the way `App.tsx` does; the phase wording in the real app path is not tested here.

**S7 (cancel).** 3 cancels during preprocessing and 3 during inference: the request promise rejected 0.2-0.5 ms after `abort()`. Because cancel terminates the worker, the next request must recreate the session from Cache Storage: 9.7-21.1 s total (acquire 0.9-1.7 s, session 1.6-8.9 s, inference 6.5-10.3 s, on a host with load up to 5.2). In that launch, 6 terminated-and-recreated workers left a peak PSS of 2,855 MiB and **PSS 8 s after dispose of 1,105 MiB vs a 423 MiB baseline (+161 %)**. Two evaluation stalls were seen, and the host was under swap pressure, so whether this is memory not yet reclaimed after `worker.terminate()` or a real leak is **unproven** (single launch, one 8 s settle).

## Not measured

- WebGPU (disabled by design), other browsers, Windows/macOS, Safari, mobile, or any min-spec device. Device coverage is pending: every device and browser other than this host remains to be run by the owner.
- Real network download time, a production static host's compression and caching, and COOP/COEP thread behavior.
- The integrated reader/editor journey and the Go submit path.
- The 120 s default deadline firing, and the phase wording in the live app.
- A memory-limited cold start that actually reaches the limit.
- Detection quality or parity on these pages.

## Observations for the owners (unmeasured fixes, not recommendations to adopt yet)

1. Cold acquire (p50 11.8 s on loopback) suggests the streaming, chunk-collect, concatenate and hash path costs several seconds beyond the transfer; profiling inside the worker is needed before changing it.
2. A user cancel discards the whole ORT session, costing 10-20 s on the next run here; keeping the worker alive and aborting only the in-flight run is a possible alternative that needs frontend/architect review.
3. Whether to isolate the page (COOP/COEP) to allow multi-threaded WASM is a security/DevOps decision; its benefit is unmeasured.
4. The S7 retained-memory result should be rechecked on a quiet host with a longer settle time before it is treated as a leak.
