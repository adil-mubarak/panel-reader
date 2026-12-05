# Panel Reader Agent Team

This repository defines 13 project-scoped Codex agents in `.codex/agents/`. They inherit the parent Codex session's model, tools, sandbox, permissions, provider, and authentication unless an agent definition explicitly sets a supported behavior option. The project config enables delegation and caps concurrent spawned agent threads at six; the root coordinator is not counted in that cap.

`AGENTS.md` contains the shared engineering rules, repository architecture, test commands, security requirements, Git policy, and Definition of Done. It applies to all work in this repository.

## Team roster and ownership

| Agent | Responsibility | Primary ownership / boundary |
|---|---|---|
| Lead Orchestrator | Requirement analysis, task breakdown, delegation, dependency coordination, integration, verification, and delivery report. | Coordinates all areas; assigns explicit file ownership and prevents conflicting edits. |
| System Architect | Overall architecture, service boundaries, API/schema contracts, technical debt, and design review. | Architecture review across all services; produces designs and decisions, not default feature implementation. |
| Research Analyst | Evidence-based research on technologies, official docs, maintenance, licenses, image processing, performance, and alternatives. | Read-only research; does not independently change architecture or code. |
| Backend Engineer | Go API, Chi routes, SQLite persistence, imports, file storage, frames, progress, approvals, detection orchestration, and exports. | `backend/`; coordinate cross-service contract changes. |
| Frontend Engineer | React/TypeScript/Vite reader, state, API integration, interactions, accessibility, responsive behavior, and tests. | `frontend/`; coordinate API and geometry contracts. |
| AI/ML Engineer | Python/FastAPI, Roboflow, local YOLO, model selection, dataset workflows, training, evaluation, and tests. | `ai-service/`; model output remains untrusted until Go validates it. |
| Image Processing Engineer | Decoding/preprocessing, rendering integration, gutter and panel detection, geometry, coordinates, scaling, accuracy, and performance. | Specialist across Go detection and frontend camera geometry. Edits files owned by another engineer only when explicitly assigned and coordinated. |
| QA/Test Engineer | Behavior-based unit, integration, component, contract, regression, and end-to-end verification. | Tests and quality reviews across services; production fixes remain with the feature owner unless assigned. |
| Security Engineer | Threat modeling and audit of uploads, archives, paths, resource limits, API, storage, dependencies, AI exposure, secrets, and Docker. | Read-only by default; sensitive remediations require explicit authorization. |
| DevOps Engineer | Compose, containers, Make, CI, environment docs, logging, monitoring, packaging, and deployment workflows. | Assigned infrastructure/configuration files; never adds credentials or real `.env` files. |
| GitHub Manager | Git hygiene, change summaries, PR/issue/release drafts, and merge-conflict investigation. | Git collaboration artifacts; no force pushes, branch deletion, merge, release, or commit without explicit authorization. |
| Performance Engineer | Profiling and measurement of import, rendering, memory, preloading, navigation, detection, and inference. | Measurement and targeted recommendations; code edits coordinated with area owners. |
| Documentation Engineer | README, architecture/API/database, onboarding, environment, testing, deployment, changelog, and release docs. | Assigned documentation; verifies claims against implementation. |

The primary ownership areas describe defaults, not permission escalation. The task must still assign concrete files; ask before changing files outside the assignment. A specialist may recommend work across boundaries without taking ownership of another specialist's implementation.

## Delegation workflow

1. **Understand the request.** The root session reads `AGENTS.md`, `docs/team/AGENT_TEAM.md`, `README.md`, relevant implementation/tests, and `git status`.
2. **Decide whether delegation helps.** Keep small tasks in the root session. Delegate only bounded, independent workstreams; parallel agents are not mandatory.
3. **Review design when needed.** Route material architecture, API, database, geometry, or cross-service decisions to the System Architect before implementation.
4. **Assign explicit work.** For each agent, specify objective, expected deliverable, exact owned files/areas, dependencies, whether edits are allowed, checks to run, and report format.
5. **Prevent collisions.** One implementation owner per file at a time. Agree shared API and coordinate contracts before cross-layer work. Reviewers should not edit the implementation under review.
6. **Implement and coordinate.** The owning specialist makes a focused change and communicates any discoveries affecting other tasks. QA and Security perform independent review when relevant.
7. **Integrate and verify.** The root session inspects the combined diff, resolves conflicts, runs final checks, records limitations, and produces the user report. Agent completion alone is not proof of completion.

Suggested flow:

```text
User request
  -> Root orchestrator and repository inspection
  -> System Architect review when the change affects design/contracts
  -> Bounded task breakdown and ownership assignment
  -> Specialist implementation
  -> QA review and Security review when relevant
  -> Root integration and final verification
  -> User report
```

For cross-layer changes, settle the API, database, and coordinate/data contract first. QA and Security should review independently where possible, with findings returned to the implementation owner and root orchestrator.

## Required agent report

Every delegated agent returns:

- Task assigned.
- Repository areas inspected.
- Files modified (or explicitly “none”).
- Implementation/review summary.
- Tests or checks executed, with exact commands and results.
- Issues discovered and evidence.
- Remaining work or untested areas.
- Dependencies, risks, or decisions required.

## How to invoke agents

Start a task in Codex with a direct instruction to use the relevant project agent by its `name`, for example:

```text
Use backend_engineer to implement the requested API change in backend/internal/app. Assign QA to review the behavior and tests. Have the root orchestrator integrate and verify the final diff.
```

For review-only work, say so explicitly:

```text
Have security_engineer perform a read-only archive-import threat review. Do not change files. Return concrete findings and evidence.
```

Codex's subagent tools are supplied by the active harness/session; agent TOML files define identity, selection description, and instructions. If the active client/session does not expose subagents, the files alone cannot create runtime delegation. Check the active Codex version and client support before diagnosing an unavailable agent.

## Claude Code agents

`.claude/agents/` mirrors the Codex specialists as Claude Code subagents (Markdown with YAML frontmatter). Each file keeps the same instructions as its `.codex/agents/*.toml` source, uses a hyphenated name (for example `backend-engineer` for `backend_engineer`), and adds the required report format.

Differences from the Codex setup:

- There is no `lead-orchestrator` subagent. Claude Code subagents cannot spawn other subagents, so the main Claude Code session acts as the lead orchestrator.
- `security-engineer` and `research-analyst` are denied the `Edit`, `Write`, and `NotebookEdit` tools to enforce their read-only roles. Other agents inherit the parent session's tools, model, and permissions.
- Claude Code has no equivalent of the `max_concurrent_threads_per_session` setting in `.codex/config.toml`. The orchestrator limits parallel delegation itself.
- Each agent sets `model:` to balance token use against quality. `opus` is used for roles that make design or security decisions or write subtle, high-risk code: `system-architect`, `security-engineer`, `backend-engineer`, `frontend-engineer`, `image-processing-engineer`, and `ai-ml-engineer`. `sonnet` is used for plan-driven roles whose output the orchestrator verifies: `qa-test-engineer`, `performance-engineer`, `research-analyst`, `devops-engineer`, `documentation-engineer`, and `github-manager`. For an unusually hard task in a Sonnet role, switch that session to Opus with `/model opus`.

Invoke one by name, for example: `Use the backend-engineer agent to ...`. When an agent's role changes, update the `.codex/agents/` and `.claude/agents/` files together.

## How to extend the team

1. Confirm the need is a distinct, repeatable responsibility that does not duplicate an existing owner.
2. Add one standalone `.codex/agents/<agent-file>.toml` with unique `name`, a selection-focused `description`, and detailed `developer_instructions`.
3. Define precise ownership, boundaries, coordination needs, and report expectations. Avoid model overrides unless there is a compelling, verified reason; agents otherwise inherit the parent session's model and permissions.
4. Update this roster and workflow, then validate the TOML, uniqueness, ownership overlap, and Codex compatibility.
5. Keep the concurrency limit in `.codex/config.toml` sized for the project; raise it only when simultaneous independent tasks justify the coordination cost.
