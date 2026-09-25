# Relationship Quest evaluation service

`eval-svc` is the independent evaluation control plane for Relationship Quest. It owns
score definitions, human annotation queues, judge verification and reports, paired
statistics, and reference-dataset synchronization. The installed package has no Python or
filesystem dependency on `relationship-quest-chat`.

The migration provenance, preserved historical commands, and archived limitations are in
[MIGRATION.md](MIGRATION.md). The serialized runtime adapter and its supported request
contract are documented in [RUNTIME-JOBS.md](RUNTIME-JOBS.md). The frozen TURN schemas,
offline workflow, explicit remote execution boundaries, calibration limits, and operational
retry procedure are documented in [EVALUATION-METHOD.md](EVALUATION-METHOD.md).

## Setup

Python 3.12 and uv are required.

```bash
uv sync --locked
uv run relationship-quest-eval --help
```

Copy `.env.example` to a file outside version control and pass that exact path with
`--env-file`. The CLI never searches for a chat `.env` and never falls back to a generic
`.env`. Supplying the three `LANGFUSE_*` variables directly in the process environment is
also supported.

## Maintained commands

| Command | Purpose | Remote writes |
| --- | --- | --- |
| `sync-langfuse-score-configs` | Reconcile the versioned score catalog | Requires `--execute` |
| `sync-langfuse-annotation-queue` | Reconcile the transcript-review queue | Requires `--execute` |
| `push-annotation-queue` | Populate the review queue from completed run artifacts | Requires `--execute` |
| `judge-report` | Read judge scores and build per-run verdicts | Read only |
| `verify-judge-evaluators` | Compare hosted judges with packaged definitions | Read only |
| `sync-langfuse-live-play-reference` | Build or sync an observational live-play mirror | Requires `--execute` |
| `turn-validate` | Validate one frozen TURN item and complete JudgeSpec | None |
| `turn-evaluate` | Plan or explicitly execute one reserved Judge attempt | Model call requires `--execute` |
| `turn-report` | Build a deterministic report over a frozen item universe | None |
| `judge-calibrate` | Compare separately trusted HUMAN and Judge records | None |
| `turn-publish-score` | Plan or explicitly submit one acknowledged score event | Langfuse write requires `--execute` |

Run write commands without `--execute` first. Their JSON plan performs no remote access.
For external datasets and run artifacts, pass explicit paths such as `--source-dir` and
`--run`; datasets and archived experiments are deliberately absent from the wheel and
container image. Packaged judge definitions are immutable runtime resources so the
installed verification command works from any current directory.

Historical validation, prompt sync, generation, A/B, and chapter live commands are
archive-only because they depended on chat internals. Invoking an old command returns an
actionable migration response without importing archive code. The evaluation service does
not reproduce the production prompt compiler and does not claim arbitrary prompt, content,
or history injection support.

Evaluation results are observations. They do not promote authored content automatically;
the existing authoring workflow remains the release owner.

## Verification

```bash
./scripts/gate_evaluation.sh
```

The gate runs the provider-free test suite, lint, wheel build, package-content checks, and
the full synthetic offline workflow from an installed wheel in a separate working directory.
The container proof is `./scripts/gate_evaluation_container.sh IMAGE` after building the
service image.

## Reply Suggestions Evidence

추천 발화 평가는 serialized artifact만 읽는 offline 명령으로 시작한다. 외부 모델이나 운영
대화 원장을 호출하지 않는다. batch schema는 `reply-suggestion-evaluation-batch-v1`이며
`expectedSampleIds`와 `samples`를 함께 저장해 계획된 실패 표본도 분모에 남긴다.

```bash
relationship-quest-eval reply-suggestions-validate --records batch.json
relationship-quest-eval reply-suggestions-report --records batch.json --output report.json
```

각 sample은 `reply-suggestion-evaluation-v1`, sampleId·model·locale·chapterMode·mode,
basedOnTurnNo·current(user/character)·suggestionSetId·latencyMs·usage·result를 담는다.
provenance에는 sourceCommit·contentRevision·profileRevision·modelConfigRevision·inputDigest·
startingStateDigest가 필요하다. ready는 replies 세 개와 failureCode null, unavailable은 빈
replies와 failureCode를 남긴다. cold와 prefetch 지연을 나누고 누락된 지연의 수를 표시한다.

사람 판정은 humanReview(reviewerId·rubricRevision·recordedAt·usableSet)로 별도 연결한다.
후보별 scoreAssessments는 candidateIndex 0~2, 서로 다른 isolationRunId, 동일한
startingStateDigest, evaluatorRevision, gainedAffinity를 요구한다. 평가는 기존 격리 runtime
계약에서 수집해야 하며 이 명령은 입력 근거의 진위를 독립적으로 입증하지 않는다.

구조 통과율 99%, 사람 usable-set 95%, 후보 positive-gain 90%, cold API-ready p95 1.5초는
목표다. 이 구현의 mock 테스트는 실제 모델 품질이나 지연 실측이 아니다. 계획된 300세트와
FREE_CHAT 표본 수집, 사람 검토, 후보별 독립 상태 평가는 아직 별도 실행해야 한다.
