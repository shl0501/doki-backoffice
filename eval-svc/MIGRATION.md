# Evaluation ownership migration

Evaluation ownership moved from `relationship-quest-chat` to Backoffice `eval-svc` on
2026-09-08. Chat remains the production runtime owner for generation, relationship
assessment, finalization, content resolution, and serving regression coverage. Evaluation
results are observations; the existing authoring review and publication flow remains the
release owner.

## Active and historical locations

| Material | Active location | Historical location |
| --- | --- | --- |
| Maintained evaluation package | `eval-svc/src/relationship_quest_eval/` | `eval-svc/archive/chat-eval-20260908/packages/relationship-quest-eval/` |
| Maintained package tests | `eval-svc/tests/` | `eval-svc/archive/chat-eval-20260908/packages/relationship-quest-eval/tests/` |
| Versioned datasets | `eval-svc/data/evaluation/` | `eval-svc/archive/chat-eval-20260908/data/evaluation/` |
| Active judge definitions | `eval-svc/data/evaluators/` | `eval-svc/archive/chat-eval-20260908/data/evaluators/` |
| Evaluation records and runbooks | `eval-svc/docs/evaluations/` | Byte-identical active copies from the pinned chat commit |
| Coupled scripts and frozen evidence | No active import or CLI surface | `eval-svc/archive/chat-eval-20260908/scripts/`, `tests/`, and `outputs/` |

The approved ownership design, literature review, and execution plan live in Backoffice at
`docs/superpowers/specs/2026-09-07-langfuse-character-improvement-system-design.md`,
`docs/superpowers/specs/2026-09-08-character-chat-evaluation-literature.md`, and
`docs/superpowers/plans/2026-09-08-evaluation-ownership-migration.md`.

The archive came from chat commit
`2022dbcebf6061b102a608196f6c105a31da0731`. Its `MANIFEST.tsv` contains one row per archived
file with the original chat-relative path and SHA-256 digest. The archived package and scripts
are intentionally excluded from package discovery, CI test collection, and the Docker image.

## Command disposition

The `relationship-quest-eval` distribution name remains the maintained Backoffice command.
Its maintained commands are:

- `sync-langfuse-score-configs`
- `sync-langfuse-annotation-queue`
- `push-annotation-queue`
- `judge-report`
- `verify-judge-evaluators`
- `sync-langfuse-live-play-reference`

These commands keep their explicit dry-run or execution boundaries. Credentials must be
provided through evaluation configuration. The service never discovers a chat `.env` and
never falls back to production credentials.

The following old command categories are archived because they import chat Python internals,
resolve chat-local content, or reproduce superseded experiments:

- Dataset and challenge validation: `validate-dataset`, `validate-chapter-dataset`,
  `validate-split-chapter-dataset`, and `validate-causal-challenge`.
- Direct generation and simulation: `evaluate`, `run-live`, `run-chapter-live`,
  `run-split-chapter-live`, `run-first-date-live`, `run-some-date-live`,
  `run-causal-challenge`, `run-ab`, `run-model-ab`, and `run-r5-journey-experiment`.
- Historical prompt, dataset, draft, and journey synchronization:
  `sync-langfuse-chapter-draft`, `import-langfuse-chapter-draft`,
  `sync-langfuse-first-date-prompts`, `sync-langfuse-first-date-dataset`,
  `sync-langfuse-dataset`, `sync-langfuse-prompts`, `sync-langfuse-split-prompts`,
  `sync-langfuse-split-dataset`, `plan-r5-langfuse-evaluation`,
  `sync-r5-langfuse-prompts`, and `sync-r5-journey-dataset`.
- Root experiment scripts: `evaluate_natural_dialogue.py`, `evaluate_turn_economy.py`,
  `prepare_turn_length_evaluation.py`, `evaluate_turn_regressions.py`,
  `evaluate_chapter_scene_memory.py`, and `sync_turn_economy_langfuse.py`.
- The chat-local `gate_evaluation.sh` command, which validated the old workspace package and
  its chat-local dataset paths.

Unsupported legacy subcommands return migration guidance from the maintained CLI; they do
not import the archive. To reproduce an old coupled run, use an isolated checkout of the exact
chat source commit and its historical dependency lock. The archive does not masquerade as an
installable compatibility package.

The active `run-runtime` command is the portable external runtime replacement for current
published-content observation. It calls the deployed chat API and observes canonical stored
responses. It supports published character and chapter content only. It does not inject
arbitrary prompts, candidate content, model settings, history, or transcripts, because the
current chat HTTP contract does not provide those capabilities.

## Preserved runtime behavior

Chat retains its production compiler, content source, runtime fixtures, and serving tests.
The active regression coverage includes `test_served_wire_snapshot.py`,
`test_archived_dialogue_reference.py`, `test_session_opening_prompt.py`, actor/compiler tests,
and transcript/carryover tests. The three removed root `test_*_evaluation.py` modules and the
pure `test_chapter_draft_golden_datasets.py` validator remain byte-for-byte in the archive.

No evaluation result promotes content automatically. Any candidate still passes through the
Backoffice authoring review and publication workflow.
