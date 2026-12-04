# Gemini Panel Detection: Request Review and Improvement Plan

**Status:** Research and proposed plan; no prompt or application behavior was changed for this review.

## Summary

The project already sends Gemini an explicit task prompt and a page image. The active model ID, `gemini-4-hydrogen`, is listed in Google's current Gemini API model documentation and supports image input. The prompt tells it to find comic panels and return normalized boxes. It does not provide examples, define ambiguous layout cases in detail, or ask for a calibrated confidence score.

The JSON schema constrains response shape; it cannot guarantee that the boxes are semantically correct. The backend validates returned geometry and fuses detections with its own structural detector. When the external detector call fails, the backend logs a warning and silently falls back to structural detections from the user's perspective. That fallback can make a completed Auto detect action look like Gemini ran even when Gemini returned no result.

## What the current request sends

In `ai-service/app/main.py`, `ModelRuntime.detect_gemini` sends one request per page through `client.interactions.create`:

1. **Model:** `GEMINI_MODEL`, defaulting to `gemini-4-hydrogen`.
2. **Text input:** the prompt below.
3. **Image input:** the page bytes, Base64 encoded, with the detected image MIME type.
4. **Response format:** JSON with `panels`, each containing a four-integer `box_2d` and numeric `confidence`.

The request has no system instruction, previous interaction, conversation history, or panel examples. Each page is a standalone task. The AI service currently passes the comic content type to this method; reading order is handled by the Go backend after inference.

Current prompt, condensed only for display:

> Detect distinct comic panel frames. Exclude speech balloons, individual characters, text, and the whole page. Treat a borderless panel as a panel when its scene is visually distinct. Return coordinates as `[ymin, xmin, ymax, xmax]`, integers from 0 to 1000; give a rough confidence from 0 to 1; include the page content type; return at most 500 panels.

The service converts those coordinates to normalized page boxes and rejects malformed, out-of-range, empty, or excessive results. The Go backend validates the external response again before using it.

## Research findings

- Google's current model list identifies `gemini-4-hydrogen` as a Gemini 4 model with image modality. The official image-understanding guide demonstrates this exact model in an object-detection request and uses `[ymin, xmin, ymax, xmax]` coordinates scaled from 0 to 1000. The project's model ID and coordinate convention therefore match current official examples.
- Google's structured-output guide describes JSON Schema as a way to constrain response format, and recommends client-side validation for values and semantic errors. Structured output helps ensure JSON shape; it does not prove that a box is a real panel.
- Google's prompt guidance recommends clear, specific task instructions and iterative evaluation. The panel prompt is explicit about exclusions, but leaves several comic-layout decisions open.
- This repository does not yet contain a labeled Gemini evaluation set or recorded live Gemini results. It is not yet possible to claim the current prompt/model is accurate or inaccurate from source inspection alone.

## Recommended plan

### 1. Make the inference outcome observable

Before prompt tuning, make it easy to tell whether Gemini was called, succeeded, returned zero boxes, or failed and triggered structural fallback.

- Record provider, model, duration, request outcome, candidate count, and a request/correlation ID in backend/service logs.
- Keep logs free of API keys, page bytes, model prompt contents that contain user data, and raw model output.
- Preserve the structural fallback, but surface provider failure/fallback distinctly in the detection report or editor. A successful structural fallback must not be presented as proof that Gemini succeeded.
- Return a clear, actionable provider error category for configuration, transport, API rejection, invalid JSON, and invalid geometry.

### 2. Establish a trustworthy baseline

- Build a small, authorized, labeled test set split by comic/book, not by page, to avoid testing on near-duplicate pages from the same source.
- Include regular grids, variable panel sizes, thick/thin gutters, borderless transitions, inset panels, splash pages, double-page spreads, webtoon strips, rotated pages, and low-quality scans.
- Record per-page source dimensions and expected boxes; keep images out of Git unless explicitly licensed and intended for that purpose.
- Measure panel precision/recall at selected IoU thresholds, missed/extra panel counts, ordering after backend sorting, invalid-output rate, latency, and cost. Treat Gemini confidence as an uncalibrated estimate until measured.

### 3. Version and compare prompt variants

Keep the current prompt as the baseline and test one change at a time. Candidate clarifications should define:

- What qualifies as one panel, including distinct scenes with no drawn border.
- Whether gutters and page margins belong outside the returned box.
- How to treat inset/overlapping panels, splash pages, captions, and full-page illustrations.
- That every real panel should be returned once, while speech balloons, characters, text regions, gutters, and decorative elements are not panels.
- How to handle uncertain or absent panel boundaries without inventing frames.
- That coordinates are image-relative `[ymin, xmin, ymax, xmax]` in `[0, 1000]`; reading order is assigned by the backend.

Use examples only when they are drawn from authorized or synthetic pages and represent cases in the evaluation set. Version prompt changes in `modelVersion` or equivalent metadata so results can be compared and existing saved frames remain attributable.

### 4. Tighten format guidance without relying on it for accuracy

- Add schema descriptions for the coordinate order, coordinate scale, and confidence meaning.
- Consider constraining `box_2d` to exactly four integers and confidence to `[0,1]` in the output schema where supported; retain the existing Python and Go validation regardless.
- Keep the 500-panel cap as application-side resource validation. Avoid adding large schema bounds without testing schema compilation and response behavior.
- Validate duplicate boxes, implausible tiny frames, margins, and ordering with measured thresholds; do not silently discard legitimate unusual layouts.

### 5. Run controlled evaluation before rollout

- A/B the baseline prompt against each candidate on the same held-out-by-comic set.
- Compare Gemini against Roboflow and the structural detector using the same labels and page preprocessing.
- Review failures in the frame editor and track the cause: model miss, boundary ambiguity, image quality, response parsing, or structural fusion.
- Adopt a prompt only if it improves measured panel quality without unacceptable latency, cost, or failure rates. Keep the provider and prompt configurable/versioned.

### 6. Add deterministic regression coverage

- Unit-test the exact prompt inputs and output schema using a mocked Gemini SDK response.
- Cover empty panels, four-coordinate geometry, out-of-range coordinates, confidence boundaries, invalid MIME types, API failures, and malformed responses.
- Add Go contract tests proving the detector failure/fallback is reported and valid Gemini provenance survives fusion.
- Keep CI tests mocked; run real provider smoke tests only on authorized, synthetic/rights-cleared pages with explicit cost and data-use awareness.

## Acceptance criteria

- A developer or user can distinguish “Gemini succeeded,” “Gemini returned no panels,” “Gemini failed and structural fallback ran,” and “Gemini was not configured.”
- Prompt/model variants are evaluated against a versioned, authorized labeled set with recorded metrics and representative failure examples.
- All model output remains validated by the AI service and trusted Go backend.
- Any adopted prompt change has regression tests and is attributable in stored detection provenance.
- No real comic page or API key is written into logs, tests, or the repository.

## Official references

- [Gemini API models](https://ai.google.dev/gemini-api/docs/models)
- [Gemini image understanding and object detection](https://ai.google.dev/gemini-api/docs/image-understanding)
- [Gemini structured outputs](https://ai.google.dev/gemini-api/docs/structured-output)
- [Gemini prompt design strategies](https://ai.google.dev/gemini-api/docs/prompting-strategies)
