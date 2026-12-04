# Auto Detect AI Startup Handoff

## Finding

The Auto detect button is wired correctly in the frontend. Playwright with a synthetic comic fixture observed exactly one `POST /api/v1/comics/synthetic-qa/pages/1/detect`; a mocked HTTP 500 was shown in the editor as an error. The test did not call the Go backend or a hosted provider.

The local Go API was running and healthy, but its process did not have `PANEL_READER_AI_URL` or `PANEL_READER_AI_STORAGE_ROOT`; the standard `make run backend` target does not set them, so it uses the built-in detector path. The detector service was already running and its health endpoint reported Gemini `gemini-4-hydrogen` configured. Hosted AI requires the detector container and the `backend-ai` target.

## Resolution

The DevOps engineer clarified the AI-enabled startup sequence in `README.md`. The default `make run backend` now sets `PANEL_READER_AI_URL=http://127.0.0.1:8090` and `PANEL_READER_AI_STORAGE_ROOT=/data`; `make run backend-ai` remains an alias, and `make run backend-structural` explicitly starts AI-free. Make help and the README describe these choices. The guide shows provider selection, including Gemini settings, without exposing a real key.

The misconfigured Go API process was replaced with the corrected default backend in the persistent workspace pane. The API is healthy on port `8080` and has both detector URL and `/data` mapping configured. The AI service remains healthy on port `8090` with Gemini selected.

Start the AI service, Go API, and frontend in separate terminals:

```sh
make ai-build
make run ai
```

```sh
make run backend-ai
```

```sh
make run frontend
```

For Gemini, configure `PANEL_AI_PROVIDER=gemini`, `GEMINI_API_KEY`, and `GEMINI_MODEL=gemini-4-hydrogen` in the ignored local `.env`. The API key remains private in that file.

## Verification and limitations

- QA used Playwright and system Chromium with synthetic data and mocked API responses; the click emitted the expected detector POST and the error path rendered correctly.
- `make -n run backend-ai` confirmed the Go command receives the detector URL and `/data` mapping.
- `make -n run backend` and `make -n run backend-ai` show the AI defaults; `make -n run backend-structural` clears them; override dry-run preserves custom values.
- The live API health endpoint returned `ok`; the Gemini service health endpoint returned `ok` with `gemini-4-hydrogen` configured.
- `git diff --check` passed.
- No live backend-to-AI inference was executed. The actual Gemini request, key validity, and provider response remain unverified.

## Follow-up: hosted inference timeout

The user's live backend log confirms that the Auto detect request reached the Go API with the detector URL configured. The external detector request then exceeded the Go HTTP client's 30-second timeout while waiting for response headers, after which the backend returned its structural fallback. This explains why the page was saved with `structural/v1` even though the AI service was running.

The backend detector timeout default is now 120 seconds, configurable with `PANEL_READER_AI_TIMEOUT` (for example, `make backend PANEL_READER_AI_TIMEOUT=180s`). Restart the Go backend after updating; the AI container does not need a restart for this Go-side change. The real `.env` was not read or modified as part of this fix.

Verification for the timeout change: `GOCACHE=/tmp/panel-reader-go-cache make test` passed, `git diff --check` passed, and `make -n backend` showed the 120-second timeout passed to the Go server. A new live Gemini inference after the longer timeout remains to be confirmed by the user; the test suite does not contact Gemini or prove provider latency.

## Gemini rate-limit diagnosis and handling

Playwright exercised the existing comic `comic_d1f32830bd4c6d31dd74a65e`, page 3. The earlier live run returned one `structural/v1` full-page frame after the Go timeout. With the rebuilt instrumented AI image, the page request reached `panel-ai`; the Gemini SDK then raised `RateLimitError` after about 6.4 seconds. The health endpoint had reported Gemini 4 Hydrogen configured, which verifies configuration only and not model quota.

Gemini requests now use low thinking, stateless interactions (`store=false`), one SDK attempt, and a bounded 100-second client timeout. Logs show inference start/completion/failure metadata without image paths, raw exception text, or API keys. Rate-limit exceptions are mapped to HTTP 429 with a safe quota message. When an external detector fails, single-page Auto detect also adds `ai_unavailable_structural_fallback` to the existing detection report warning, so the UI identifies the structural fallback.

The provider rejection is account/project quota state, not a prompt or page-3 geometry issue. Google says rate limits vary by model and usage tier and apply per project; check the project's active [Gemini API rate limits](https://aistudio.google.com/docs/rate-limits) in AI Studio. Until the quota allows requests, the app will continue to show structural fallback frames rather than Gemini panels.

Verification: all 33 AI-service unit tests passed; the full Go backend suite passed, including the new fallback-warning regression. The final live AI log showed a provider rate-limit error, and the rebuilt AI container and restarted Go backend are running with the changes.

The final scripted Playwright check did not select page 3 as intended: the UI page-number control remained on page 1. It triggered Auto detect on page 1 instead, and the request also fell back after a Gemini `InternalServerError`. Reading-progress PUTs were blocked. This page-1 detection replaced its previous automatic frames with the structural fallback; its exact prior automatic frames were not captured, so they cannot be restored from this test. Earlier Playwright runs did exercise page 3 and confirmed its timeout/rate-limit behavior.
