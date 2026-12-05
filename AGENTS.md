# Panel Reader Engineering Instructions

## Project overview

Panel Reader is a local-first comic archive and PDF reader. It imports CBZ, CBR, and PDF files, prepares page images, detects and edits reading frames, supports panel/page/vertical reading, saves progress, and exports approved pages for AI training.

The root `README.md` is the primary project overview. Inspect it and the implementation before changing behavior; documentation may lag code.

## Technology stack

- Frontend: React, TypeScript, Vite, and CSS in `frontend/`.
- Backend: Go HTTP API using Chi, SQLite through `modernc.org/sqlite`, and `rardecode` in `backend/`.
- PDF rendering: external Poppler `pdftocairo` executable.
- AI service: Python, FastAPI, Uvicorn, Pillow, PyYAML, and Roboflow Inference SDK in `ai-service/`.
- Optional local inference/training: Ultralytics, PyTorch, and torchvision.
- Infrastructure and workflows: Docker Compose and the root `Makefile`.
- Runtime comic files and SQLite data are local filesystem data, normally under `storage/`.

## Repository architecture

- `frontend/src/`: reader UI, frame editor, browser-side camera geometry, and API integration.
- `backend/cmd/server/`: Go server entry point and environment configuration.
- `backend/internal/app/`: HTTP routes, imports, SQLite persistence, frame workflows, structural detection, and external detector integration.
- `ai-service/app/`: internal FastAPI inference endpoint and provider selection.
- `ai-service/*.py`: training, validation, dataset normalization, and export preparation tools.
- `compose*.yaml`, `Makefile`, `.env.example`: local development and AI-service orchestration.
- `.codex/agents/`: repository-scoped Codex specialist agent definitions.
- `.claude/agents/`: Claude Code subagent mirrors of the Codex specialists (see `docs/team/AGENT_TEAM.md`).

The Go backend is the trusted owner of persisted comic data and validates external detector responses before accepting detections. Keep API and geometry contracts consistent across frontend, backend, and AI service.

## Engineering principles

- Inspect existing code, tests, documentation, and `git status` before modifying files.
- Preserve user changes and never overwrite unrelated uncommitted work.
- Make small, reviewable changes and avoid unnecessary rewrites or dependencies.
- Preserve backward compatibility where practical; never silently change public API, stored data, or coordinate contracts.
- Never invent APIs, database fields, configuration keys, or functions. Verify them in the code or authoritative documentation.
- Validate external input and handle errors explicitly.
- Preserve user data. Do not delete or rewrite comic archives, storage data, databases, model files, or datasets unless the user explicitly requests it.
- Never hardcode credentials or expose secret values in output.
- Do not commit generated datasets, large model files, user comic archives, local databases, or secret/environment files unless explicitly intended by the user.
- Follow the repository's existing style and patterns unless an approved design calls for a change.

## Code quality and naming

- Keep changes cohesive and limited to task-owned files. Ask before editing files outside assigned ownership.
- Use clear names that match surrounding code: idiomatic Go names, Python `snake_case`, and TypeScript/React `camelCase` for values and `PascalCase` for components/types.
- Keep service responsibilities explicit. Do not move trusted persistence or policy decisions into the AI service.
- Document non-obvious algorithms, data contracts, and migration behavior where useful; avoid comments that merely restate code.
- Treat frame geometry consistently. Confirm whether values are normalized, page/image pixels, or viewport coordinates before changing calculations.

## Testing and verification

- Run checks that cover the change and report the exact commands and results. Do not claim tests passed unless they were executed successfully.
- Backend suite: `make test` or `cd backend && go test ./...`.
- Frontend production/type build: `cd frontend && npm run build`.
- Python suite: `cd ai-service && python -m unittest discover -s tests` (as CI runs it), or `PYTHONPATH=ai-service python -m unittest discover -s ai-service/tests` from the repository root, when Python dependencies are available. Running discovery from the root without `PYTHONPATH` fails with import errors.
- For image detection or geometry changes, add or update focused regression tests and report any image datasets or cases not covered.
- If a check fails before the change or for an unrelated environment reason, report that baseline/limitation; do not disguise or silently repair unrelated failures.
- Do not weaken tests to make a change pass. Do not run expensive model training or download model weights unless explicitly requested.

## Security requirements

- Treat comic uploads, archive entries, filenames, image dimensions, detector responses, and filesystem paths as untrusted.
- Preserve archive path validation, entry/count/size limits, extraction limits, and safe storage boundaries.
- Consider archive bombs, decompression/resource exhaustion, oversized images, malformed polygons, and path traversal for import/detection changes.
- Do not expose AI service endpoints or local files beyond the intended boundary. The Go backend must validate complete AI responses before persistence.
- Never print, copy, or commit secrets. `.env.example` may contain placeholders only; do not edit actual `.env` files.
- Security reviews are read-only by default. Report proposed security-sensitive changes and their impact; implement them only within explicit task authorization.

## Documentation requirements

- Keep `README.md`, API/setup guidance, and architecture descriptions accurate when behavior or developer workflows change.
- Clearly label optional hosted and local AI paths, external prerequisites, and licensing considerations.
- Never describe planned or partially implemented behavior as complete.
- Use `docs/team/AGENT_TEAM.md` for team roles, ownership, and delegation workflow.

## Git workflow

- Inspect `git status --short` before Git operations and preserve all pre-existing changes.
- Do not force-push, force-delete, delete branches, merge pull requests, or publish releases without explicit user approval.
- Never commit secrets, generated sensitive data, large model weights, training datasets, or user comic archives unless explicitly intended.
- Keep commits and pull request descriptions focused and truthful. Do not claim unrun checks passed.

## Agent coordination

- The root Codex session is the lead orchestrator. Delegate only when subtasks are independent and delegation improves speed or quality.
- Give each agent an explicit deliverable, file ownership boundary, dependencies, and verification expectations.
- Do not permit simultaneous edits to the same files. Coordinate cross-layer work around agreed API, data, and geometry contracts.
- Use the System Architect for material architecture/API/schema decisions before implementation.
- Use QA for independent behavior-focused verification and Security for relevant read-only audits.
- Specialists must report: task, areas inspected, files modified, implementation summary, commands/tests and results, issues, remaining work, and decisions/dependencies needed.
- The orchestrator reviews the combined diff, resolves conflicting results, performs final verification, and reports limitations. Never infer completion from an agent's status alone.
- Custom agents inherit parent-session permissions and tools. Their role instructions do not grant extra filesystem or approval rights.

## Definition of Done

A task is complete only when:

- The authorized implementation or requested deliverable is complete.
- Relevant checks pass, or any baseline/environment limitation is explained precisely.
- Existing behavior has not regressed based on appropriate verification.
- Security implications are reviewed where relevant.
- Documentation is updated when needed.
- There are no unexplained build or test failures.
- The final report lists changes, verification, limitations, and remaining work.
