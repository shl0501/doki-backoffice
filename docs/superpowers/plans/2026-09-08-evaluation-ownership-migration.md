# Evaluation ownership migration

> Implementation and initial review used isolated worktrees and remained uncommitted. After the initial handoff, the user explicitly authorized committing the migration and merging it into each repository's local `main`. Pushes remain outside this authorization.

**Goal:** Make chat-svc a runtime-only distribution and place maintained evaluation tooling and preserved experiment assets in Backoffice.

**Architecture:** An independent `backoffice/eval-svc` uv distribution owns offline reports, Langfuse judge/annotation integration and evaluation jobs. Runtime generation is accessed through a serialized contract; active evaluation code never imports chat application/domain/storage. Old coupled experiments are preserved with provenance outside the installed package. CLI/one-shot jobs are the initial adapter; an API, durable scheduler and common UI remain the next service layer.

**Stack:** Python 3.12, uv, pytest, ruff, Langfuse 4.14.2 (preserve existing version), httpx for the external runtime boundary.

**Spec:** `../specs/2026-09-07-langfuse-character-improvement-system-design.md`, particularly 10.1–10.3. The full quality-improvement system is a roadmap; this plan implements repository ownership and an independently executable evaluation entry point.

## Global Constraints

- Implement in the two migration worktrees, then integrate into local `main` under the subsequent user authorization. Preserve other branches and uncommitted user files.
- At initial handoff, no commits were authorized. The subsequent user request authorizes commits and local `main` merges; no pushes, deployments, paid model calls, Langfuse writes or production database access are authorized.
- Chat generation, relationship assessment, finalization, content resolution and serving regression tests remain in chat.
- No active `relationship_quest_chat` imports or Python/project dependency in the installed Backoffice evaluation package.
- Preserve versioned datasets, judge definitions, historical source and evidence byte-for-byte; record migration provenance and archived command limitations explicitly.
- Do not duplicate the production prompt compiler or claim existing HTTP supports arbitrary prompt/content/history injection.
- Secrets are explicit evaluation configuration; never discover chat `.env` or silently fall back to production credentials.
- Evaluation outcomes are observations, not automatic content promotion. Existing authoring remains the release owner.

## Task 1: Independent evaluation core

Create `eval-svc/pyproject.toml`, `uv.lock`, `src/relationship_quest_eval/`, `tests/`, `README.md`, `.env.example`, `Dockerfile`, `scripts/gate_evaluation.sh` and a path-filtered Backoffice CI workflow. Retain the distribution/command `relationship-quest-eval` to reduce migration friction.

Migrate the chat-free import closure: annotation_queue, judge_evaluators, judge_report, judge_scores, live_play_reference_gateway, paired_statistics, score_catalog, testing.langfuse_fakes. Replace chat-root path discovery with eval-owned explicit resource/configuration paths. Preserve evaluator definitions and 7 reusable test modules (104 source tests) with independent fixtures and without the old global conftest. Expose maintained CLI commands for score config/annotation queue sync, queue population, judge report, judge verification and live-play reference sync, retaining dry-run and explicit execution boundaries where applicable. Unsupported historical generation commands must give an actionable migration message, never load archived modules. Offline CLI help/tests and package build must work without a chat checkout.

## Task 2: Runtime contract and portable evaluation job

Implement an external runtime HTTP client and a one-shot CLI job using the current documented API, with a versioned JSON experiment manifest and immutable output artifact. Validate the manifest offline by default. Execute only with an explicit flag and explicitly configured isolated runtime target. Consume committed runtime output, never draft deltas; preserve runtime run/turn IDs and available revision/model provenance. Enforce bounded turns, timeout and no silent provider retry. Reject unsupported prompt/history/revision injection rather than ignoring it. Add fake HTTP contract tests and a provider-free cross-repository integration check against the actual runtime boundary. Output is an evaluation input artifact, not a quality PASS. Existing judge reporting consumes evaluated observations separately.

## Task 3: Preserve assets and retire chat evaluation ownership

Copy every tracked eval package source/test and the coupled root experiment scripts into `eval-svc/archive/chat-eval-20260908/` with a source commit/path/SHA-256 manifest. Keep this archive outside package discovery, CI collection and Docker image. Copy versioned evaluation/evaluator data and relevant tracked experiment evidence; identify active versus historical locations and commands. Copy the approved design/research documents into Backoffice.

After inventory hashes verify, remove the eval workspace member, evaluation-only data, root experiment scripts/tests/gate and env example from the chat worktree. Update chat pyproject/lock/Docker metadata, .dockerignore, README and current ownership notes. Keep runtime-owned fixtures and all serving tests that exercise runtime behavior. Resolve any fixtures used by retained tests with test-owned copies where needed. Update the boundary tests to catch eval dependencies in installed runtime and retain serving test coverage.

## Task 4: Integration verification and review

Run maintained Backoffice evaluation tests/lint, clean build/install smoke test without chat importability, CLI dry-run and HTTP failure-path tests. Run chat serving gate and relevant image/config checks after dependency removal. Verify archive hashes and scan active dependencies/imports in both directions. Review task diffs and then the combined migration. Record any deployment or historical capability limitations in the final migration README.

## Baseline evidence

Chat base: `2022dbc`. Backoffice base: `e6a65ed`. Before changes, selected serving/evaluation-script checks: 74 passed; old eval package suite: 908 passed. No live provider/network evaluation was executed.
