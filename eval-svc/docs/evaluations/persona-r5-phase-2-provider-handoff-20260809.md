# Persona r5 Phase 2 — Provider Handoff (2026-08-09)

## Handoff status

- Overall Phase 2 status: `IN_PROGRESS_LOCAL_HANDOFF`
- Completed and reviewed: Phase 2A Task 0~2, Phase 2B Task 3
- Not started: Phase 2B Task 4~5 production/tests
- Do **not** report `READY_LOCAL` until Task 4~5 and the final acceptance gate are green.
- Remote Langfuse reads/writes, provider calls, prompt/dataset sync, label changes, and hosted experiments performed so far: **0**

## Mandatory workspace and safety

- Work only in `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover`.
- Branch: `codex/persona-r5-carryover`
- Base HEAD: `68b11b0b04e538aebb85be9738515da64099d94a`
- The worktree intentionally contains uncommitted Phase 1, Phase 2, and user-owned changes. Do not reset, clean, restore, or overwrite them.
- The saved checkout `/Users/johnhuh619/projects/relationship-quest-chat` and all other worktrees are read-only comparison sources.
- Do not apply prototype stash `1e0645e85bbf0d41324a14f7156c19ac68b9fe97`.
- Keep r1~r4 assets/parsers/renderers/prompts/managed definitions and existing versioned evaluation assets immutable.
- Do not load dotenv, construct environment clients, access Langfuse remotely, call a model provider, sync prompts/datasets, or move/create labels.
- Fake/injected clients only. `production` labels must be rejected.

## Canonical documents

Read these completely before continuing:

1. `docs/superpowers/plans/2026-08-09-persona-r5-phase-2-langfuse-evaluation-readiness.md`
2. `docs/superpowers/plans/2026-08-09-persona-r5-phase-1-core-candidate.md`
3. `docs/superpowers/plans/2026-08-09-persona-r5-prior-successful-transcript-carryover.md`

When code and plans differ, preserve Phase 1 compatibility invariants and the latest confirmed Phase 2 decisions. Record the reason for any deviation.

## Verified checkpoint

Verification at handoff:

```text
613 passed in 2.36s
ruff: All checks passed
git diff --check: passed
```

Reproduce without caches or bytecode:

```bash
cd /Users/johnhuh619/.codex/worktrees/persona-r5-carryover
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
.venv/bin/ruff check .
git diff --check
```

Pinned local evidence:

- Journey suite: `core-cross-chapter-journey-v1`
- Journey composite hash: `d22b8a55e07a0e106dff5a1279862f022d57b3af45cd9d6f226214b448e42330`
- Journey count: `14`
- Arm manifest: `persona-r5-cross-chapter-candidate-v1`
- Arm manifest SHA-256: `0b5f76935f8666400a172e43196fa8106a84236468f1dd0a555e7a4b127057aa`
- Frozen legacy r4 fixture SHA-256: `4f97d35eac4f2e2d3bf9405136b98a1586ce6c0172a7fd84b0add24592e2706c`
- Langfuse dependency remains pinned to `4.14.2`; `pyproject.toml` and `uv.lock` are unchanged.

## Completed implementation

### Phase 2A — Task 0~2

- Strict cross-chapter journey loader and 14-item corpus: continuous HOLD→retry→DATING, recall/repair/scene-boundary probe, and 3 chapters × 4 negative matrix.
- Strict baseline/candidate arm loader with persona/profile/chapter/prompt/model/transcript pins.
- Pure local prompt blueprint preimages for r4 Ch3 3 + r5 candidate 9; all 18 arm prompt digests are repository-derived.
- Shared 3-chapter deterministic runner with PASS-only canonical archive chain, same quest lineage, stable run/session/turn identities, and source snapshot drift rejection.
- Ch2 T4 assessment barrier before response #5 beat resolution.
- Baseline legacy/no-archive path and candidate raw archive path both covered.
- External-call sentinel and provider/Langfuse zero-call acceptance.

Primary files:

- `src/relationship_quest_chat/evaluation/cross_chapter_journey.py`
- `src/relationship_quest_chat/evaluation/r5_candidate.py`
- `src/relationship_quest_chat/evaluation/local_prompt_blueprint.py`
- `src/relationship_quest_chat/evaluation/cross_chapter_live.py`
- `src/relationship_quest_chat/evaluation/some_date_chapter_live.py`
- `data/evaluation/core-cross-chapter-journey-v1/`
- `data/evaluation/persona-r5-cross-chapter-candidate-v1/`

### Phase 2B — Task 3

- r4 Ch3 local managed-prompt mirror: 3 definitions.
- r5 modular local managed prompts: 3 chapters × 3 roles = 9 definitions.
- Separate `prior_chapter_transcripts` and `current_history` placeholders.
- Local compiler ↔ blueprint ↔ fake managed compile exact role/content parity.
- Candidate persona/profile/transcript/schema/hash drift fails before author client calls.
- r4 Ch3 hash/schema drift fails before author calls.
- Collision-free, chapter-aware baseline 9 + candidate 9 binding index.
- Existing r4 Ch1/Ch2 definitions and digests remain unchanged.
- Independent Task 3 review found no remaining P0/P1.

Primary files:

- `src/relationship_quest_chat/adapters/observability/langfuse_some_date_prompt.py`
- `src/relationship_quest_chat/adapters/observability/langfuse_modular_prompt.py`
- `tests/test_langfuse_some_date_prompt_gateway.py`
- `tests/test_langfuse_modular_prompt_gateway.py`

## Exact remaining work

Keep this lean: implement only the canonical Task 4/5 acceptance contracts. Do not add a new evaluation framework.

### Task 4 — dataset/experiment readiness

Start with RED tests in `tests/test_r5_langfuse_gateway.py`, then create only `src/relationship_quest_chat/evaluation/r5_langfuse_gateway.py` plus the smallest backward-compatible change to the existing Langfuse gateway if needed.

Required minimum:

1. Pure journey snapshot → dataset mirror payload.
2. Dataset name `core-cross-chapter-journey-v1-dev`.
3. Item IDs must come only from `CrossChapterJourneySnapshot.dataset_item_id(journey_id)`; do not derive a second UUID formula.
4. Dataset/item metadata values are scalar strings; nested pins use canonical JSON strings.
5. Fake sync is `CREATED → UNCHANGED`; any remote metadata/item drift fails before the first write/flush.
6. Hosted experiment planning uses actual fake hosted item objects, not a local dict list.
7. Existing `LangfuseEvaluationGateway.run_experiment` legacy trace defaults remain unchanged; journey calls may explicitly override trace name/tags/environment.
8. `max_concurrency=1`.
9. Remote prompt versions, DatasetRun id/url, and link verification remain explicit `null`/`false` in local metadata.
10. Task output contains stable journey/chapter/attempt/run/session/turn identities, outcome/reason code, settlement/archive digests and counts, prompt hashes, final stage, and relative artifact refs. It must not copy raw transcript, prompt bodies, assessment evidence, or reason ledgers.
11. Deterministic fake evaluator payloads are limited to contract pass, archive-chain pass, and arm-pin parity. Do not read/create score configs.
12. Experiment execution must never perform implicit prompt or dataset sync.

Useful fixed decisions:

- Trace name: `evaluate-cross-chapter-journey`
- Tags: `golden-evaluation`, `cross-chapter-journey`, `experiment-arm:<arm>`
- Environment: `evaluation`
- Quality rubric status: planned for Phase 3, not executed in Phase 2.

At handoff, neither of these files exists:

- `src/relationship_quest_chat/evaluation/r5_langfuse_gateway.py`
- `tests/test_r5_langfuse_gateway.py`

### Task 5 — CLI, artifact, integrated local acceptance

Start with RED tests in `tests/test_r5_evaluation_cli.py`.

Required minimum:

1. Add `plan-r5-langfuse-evaluation` as an always-dry-run command. It has no execute flag and performs zero client/network/provider/file writes even when credentials exist.
2. Keep prompt sync, dataset sync, and hosted experiment execution as separate explicit commands/gates. Missing `--execute` means zero external calls.
3. Reject blank or `production` labels before constructing any external client.
4. Execute paths are tested only with injected fakes; experiment execution must not call sync/create.
5. Dry-run reports exact 14 journeys, 2 arms, 18 bindings, 12 new sync definitions, suite/arm hashes, names, output path, and remote-null state.
6. Exact total two-arm base budget:
   - dialogue: `608`
   - assessor: `608`
   - final dialogue: `56`
   - total: `1272`
   - maximum with one repair per call: `2544`
7. Reuse existing deterministic cross-runner tests; do not duplicate the full 14-journey matrix in CLI tests.
8. Add `docs/evaluations/persona-r5-langfuse-readiness-20260809.md` only after all gates pass. Its status must be exactly `READY_LOCAL` and explicitly state remote artifacts/provider calls/production label changes are zero.

At handoff, `tests/test_r5_evaluation_cli.py` does not exist and no Task 5 CLI code has been added.

## Suggested continuation order

1. Re-run the verified checkpoint above.
2. Task 4 RED tests.
3. Minimal Task 4 implementation.
4. Task 4 targeted tests plus existing Langfuse gateway regressions.
5. Independent Task 4 review.
6. Task 5 RED tests.
7. Minimal planner and injected-fake command gates.
8. Integrated local acceptance and readiness document.
9. Full pytest, ruff, `git diff --check`, immutable asset/dependency diff, and external-call-zero audit.

## Completion language

- Before Task 4/5 finish: use `IN_PROGRESS_LOCAL_HANDOFF` or equivalent.
- After all local gates finish: `READY_LOCAL` only.
- Never claim `READY_REMOTE` or `EVALUATED` without the separately approved Phase 3 remote execution and read-back evidence.

No commit, push, PR, remote sync, or provider execution has been performed for this handoff.
