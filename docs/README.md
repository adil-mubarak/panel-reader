# Panel Reader Documentation Index

Use this page to find project guidance and the audit and browser-inference migration records. Phase reports describe the state and evidence available when they were reviewed; the completion report for each phase is the status authority.

## Project and contributor guidance

- [Project overview, setup, and development](../README.md)
- [Repository engineering rules](../AGENTS.md)
- [Agent team roles and workflow](./team/AGENT_TEAM.md)
- [AI service providers and local model setup](../ai-service/README.md)

## Phase 0 — Repository baseline

**Status:** Baseline review approved for Phase 1 planning, subject to the listed decision gates.

1. [Repository audit](./phases/phase-0/REPOSITORY_AUDIT.md)
2. [Current architecture](./phases/phase-0/CURRENT_ARCHITECTURE.md)
3. [Current API contracts](./phases/phase-0/CURRENT_API_CONTRACTS.md)
4. [Current AI pipeline](./phases/phase-0/CURRENT_AI_PIPELINE.md)
5. [Baseline test report](./phases/phase-0/BASELINE_TEST_REPORT.md)
6. [Baseline performance report](./phases/phase-0/BASELINE_PERFORMANCE_REPORT.md)
7. [Security audit](./phases/phase-0/SECURITY_AUDIT.md)
8. [Migration gap analysis](./phases/phase-0/MIGRATION_GAP_ANALYSIS.md)
9. [Phase 0 completion report](./phases/phase-0/PHASE_0_COMPLETION_REPORT.md)

## Phase 1 — Browser inference proof of concept

**Status:** Technical runtime-feasibility POC approved. Production reader integration was not approved.

1. [ONNX export report](./phases/phase-1/ONNX_EXPORT_REPORT.md)
2. [Browser inference POC report](./phases/phase-1/BROWSER_INFERENCE_POC_REPORT.md)
3. [Image preprocessing specification](./phases/phase-1/IMAGE_PREPROCESSING_SPEC.md)
4. [Model I/O contract](./phases/phase-1/MODEL_IO_CONTRACT.md)
5. [Browser compatibility report](./phases/phase-1/BROWSER_COMPATIBILITY_REPORT.md)
6. [Inference benchmark](./phases/phase-1/INFERENCE_BENCHMARK.md)
7. [Python/browser comparison](./phases/phase-1/PYTHON_BROWSER_COMPARISON.md)
8. [POC implementation handoff](../poc/browser-inference/IMPLEMENTATION_HANDOFF.md)
9. [Phase 1 completion report](./phases/phase-1/PHASE_1_COMPLETION_REPORT.md)

## Phase 2 — Browser inference production integration

**Status:** The implementation is complete, and all six release gates have been measured. Gates 1, 2, 5 and 6 are met, gate 3 (quality) is partially met, and gate 4 (performance) is not met. Release approval is not granted, and browser inference remains an experimental opt-in. See the [Phase 2 completion report](./phases/phase-2/PHASE_2_COMPLETION_REPORT.md) first.

### Design and contracts

- [Browser inference implementation](./phases/phase-2/BROWSER_INFERENCE_IMPLEMENTATION.md)
- [Model manifest specification](./phases/phase-2/MODEL_MANIFEST_SPEC.md)
- [Frame provenance specification](./phases/phase-2/FRAME_PROVENANCE_SPEC.md)
- [Updated API documentation](./phases/phase-2/UPDATED_API_DOCUMENTATION.md)

### Verification and risk

- [Frontend tests and historical synthetic Python/browser parity](./phases/phase-2/FRONTEND_TEST_REPORT.md) (current parity results are in the [model manifest specification](./phases/phase-2/MODEL_MANIFEST_SPEC.md#parity-evidence-gate-2))
- [Backend compatibility](./phases/phase-2/BACKEND_COMPATIBILITY_REPORT.md)
- [Manga quality evaluation (gate 3)](./phases/phase-2/QUALITY_REPORT.md)
- [Performance measurements](./phases/phase-2/PERFORMANCE_REPORT.md)
- [Read-only security review](./phases/phase-2/SECURITY_REVIEW.md)
- [Phase 2 completion report and gate decisions](./phases/phase-2/PHASE_2_COMPLETION_REPORT.md)

## Phase 3 — Western comic detection (C1)

**Status:** C1 (YOLO11s-seg) was selected for `comic` under a pre-registered rule and integrated for personal, localhost-only use. Release approval is not granted, and the evidence is limited to 5 Golden-Age books, Linux Chromium, and a noisy host, with proposed thresholds. See the [Phase 3 completion report](./phases/phase-3/PHASE_3_COMPLETION_REPORT.md) first.

### Results and release record

- [Phase 3 completion report](./phases/phase-3/PHASE_3_COMPLETION_REPORT.md)
- [Model comparison (B0, B1, C1, C2)](./phases/phase-3/MODEL_COMPARISON.md)
- [Model evaluation report](./phases/phase-3/MODEL_EVALUATION_REPORT.md)
- [ONNX export and browser parity validation](./phases/phase-3/ONNX_EXPORT_VALIDATION.md)
- [Model release manifest](./phases/phase-3/MODEL_RELEASE_MANIFEST.md)

### Method, design and decisions

- [Owner decisions](./phases/phase-3/OWNER_DECISIONS.md)
- [Evaluation methodology proposal](./phases/phase-3/EVALUATION_METHODOLOGY_PROPOSAL.md)
- [Candidate decision pre-registration](./phases/phase-3/CANDIDATE_DECISION_PREREGISTRATION.md)
- [Model registry design](./phases/phase-3/MODEL_REGISTRY_DESIGN.md)
- [Dataset split specification](./phases/phase-3/DATASET_SPLIT_SPEC.md) and [dataset quality report](./phases/phase-3/DATASET_QUALITY_REPORT.md)
- [Kaggle training guide](./phases/phase-3/KAGGLE_TRAINING_GUIDE.md)

## Other engineering plans and handoffs

- [Auto Detect handoff](./plans/AUTO_DETECT_HANDOFF.md)
- [Gemini panel detection plan](./plans/GEMINI_PANEL_DETECTION_PLAN.md)
- [Project improvement plan](./plans/PROJECT_IMPROVEMENT_PLAN.md)
- [Browser inference POC guide](../poc/browser-inference/README.md)
