# Persona r5 Phase 2 — Langfuse Evaluation Readiness (2026-08-09)

- 상태: **`READY_LOCAL`**
- 기준 commit: `68b11b0b04e538aebb85be9738515da64099d94a`
- 구현 브랜치: `codex/persona-r5-carryover`
- 워크트리: `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover`
- 정본 계획: `docs/superpowers/plans/2026-08-09-persona-r5-phase-2-langfuse-evaluation-readiness.md`
- 직전 인수인계: `docs/evaluations/persona-r5-phase-2-provider-handoff-20260809.md`

`READY_LOCAL`은 원격 sync와 provider 실행에 필요한 코드·명령·payload가 존재하고 deterministic
stub과 fake Langfuse client로 같은 경로가 검증됐다는 뜻이다. Langfuse remote version,
DatasetRun, trace, score가 실제로 생성됐거나 감사됐다는 뜻이 **아니다**. `READY_REMOTE`나
`EVALUATED`로 올리려면 Phase 3의 별도 승인과 read-back 증거가 선행돼야 한다.

## 1. 원격 영향 0건 선언

Phase 2 전 구간에서 다음은 **0건**이다.

| 항목 | 건수 |
| --- | --- |
| Langfuse 원격 read | 0 |
| Langfuse 원격 write(prompt·dataset·score·queue·evaluator) | 0 |
| 생성된 remote artifact(prompt version, DatasetRun, trace, score) | 0 |
| provider(Gemini/OpenAI-compatible) 호출 | 0 |
| `production` label 생성·이동·수정 | 0 |
| 기존 r4 Ch1/Ch2 managed definition·label 변경 | 0 |
| 기존 versioned Golden dataset/manifest/scenario 수정 | 0 |
| dependency(`pyproject.toml`, `uv.lock`) 변경 | 0 |

증거는 §4의 network-blocked 전체 스위트 실행이다. `socket.connect`/`create_connection`과
`dotenv.load_dotenv`를 프로세스 차원에서 차단한 상태로 655개 테스트가 전부 통과했다 —
어떤 테스트도 자격 증명을 읽거나 밖으로 나가지 않는다.

## 2. Task 4 — dataset/experiment readiness

신규 파일: `src/relationship_quest_chat/evaluation/r5_langfuse_gateway.py`,
`tests/test_r5_langfuse_gateway.py`(26개).
최소 변경: `src/relationship_quest_chat/evaluation/langfuse_gateway.py`의 `run_experiment` 하나.

| 계약 | 구현 | 고정 테스트 |
| --- | --- | --- |
| journey snapshot → dataset mirror(후보 설정 불포함) | `build_journey_dataset_mirror(snapshot)` | mirror payload에 `han-seoyun-musical-r4/r5`, transcript policy, candidate label이 없음 |
| dataset 이름 | `core-cross-chapter-journey-v1-dev` | `journey_dataset_name` |
| item id 단일 출처 | `CrossChapterJourneySnapshot.dataset_item_id(journey_id)`만 사용 | 14개 id가 snapshot 값과 동일 |
| metadata 타입 | dataset/item 값 전부 scalar string, 중첩 pin은 canonical JSON string | 값 타입 전수 검사 |
| sync idempotence | `CREATED → UNCHANGED` | remote metadata/item drift는 첫 write·flush 이전에 실패 |
| hosted experiment 입력 | `hosted_items()`가 원격 item 객체 자체를 반환 | `data`의 각 원소가 fake dataset의 동일 객체(`is`) |
| legacy trace 기본값 | `evaluate-golden-case` / `["golden-evaluation","core-dev"]` 불변 | `propagate_attributes` 인자 기록 비교 |
| journey trace 정체성 | `evaluate-cross-chapter-journey`, tags 3종, `environment=evaluation` | 동일 |
| 동시성 | `max_concurrency=1` | plan과 `run_experiment` 인자 |
| remote 상태 | `remotePromptVersions`/`remoteDatasetRunId`/`remoteDatasetRunUrl` = `null`, `remoteLinkVerified` = `false` | `JourneyExperimentPlan.as_dict()` |
| task output | journey/chapter/attempt/run/session/turn id, outcome·reason code, settlement/archive digest·count, prompt hash, final stage, 상대 artifact ref | 원문 전사·prompt 본문·assessment evidence 미포함 |
| deterministic evaluator | `journey_contract_pass`, `journey_archive_chain_pass`, `journey_arm_pin_parity` 3종만 | score config를 읽지도 만들지도 않음(`config_id` 부재) |
| implicit sync 금지 | 실행은 `get_dataset`만 수행 | fake의 `create_prompt`/`get_prompt`는 호출 시 즉시 실패하도록 고정 |

추가로 `run_journey_experiment(..., journey_ids=...)`가 명시적으로 지정한 journey만 실행한다.
Phase 3의 "제한된 provider smoke 승인" gate가 전체 비교와 분리돼야 하기 때문이다.

`run_experiment` 변경은 keyword-only 기본값 추가뿐이다. 기존 호출부
(`evaluation/live.py`)는 인자를 하나도 바꾸지 않았고 legacy trace name/tag가 그대로임을
테스트가 고정한다.

## 3. Task 5 — CLI, artifact, integrated local acceptance

신규 파일: `tests/test_r5_evaluation_cli.py`(15개).
변경: `src/relationship_quest_chat/evaluation/cli.py`,
`src/relationship_quest_chat/evaluation/cross_chapter_live.py`(call budget 함수 추가).

명령 4개는 승인 gate가 서로 독립이다.

| 명령 | execute flag | 원격 접근 |
| --- | --- | --- |
| `plan-r5-langfuse-evaluation` | **없음**(항상 dry-run) | 항상 0 |
| `sync-r5-langfuse-prompts` | `--execute` | flag 없으면 0 |
| `sync-r5-journey-dataset` | `--execute` | flag 없으면 0 |
| `run-r5-journey-experiment` | `--execute` | flag 없으면 0 |

- 자격 증명으로 가는 유일한 통로는 `cli._r5_langfuse_gateway`다. 이 함수를 부르지 않는 경로는
  dotenv load·client 생성·network가 구조적으로 불가능하다. dry-run 테스트는 `.env` 값이
  환경에 있어도 이 seam·`from_environment`·`build_author_client`가 한 번도 호출되지 않음을
  sentinel로 고정한다. sentinel은 `cli` 모듈이 import 시점에 만든 `build_author_client`
  바인딩 자체를 치환하며, 그 바인딩이 실제로 잡혔는지를 별도 테스트가 검사한다 — factory
  모듈만 패치하면 이 단언이 전부 공허해지기 때문이다(독립 review 지적, 2026-08-09 수정).
- 빈 label과 `production` label은 client 생성 **이전**에 거부된다. 새 definition을 명명하는
  두 label(`--candidate-label`, `--baseline-label`)은 순수 local builder
  (`build_repository_some_date_prompt_definitions` / `build_repository_modular_prompt_definitions`)가
  검증하고, `build_journey_experiment_plan`이 같은 규칙을 다시 확인한다. 기존 r4 Ch1/Ch2
  binding을 **조회만** 하는 `--baseline-existing-label`도 `_assert_non_production_label`로
  같은 gate를 통과한다(독립 review 지적, 2026-08-09 추가).
- dry-run은 artifact 경로를 출력하지만 파일이나 디렉터리를 만들지 않는다.
- `run-r5-journey-experiment`의 dry-run budget은 `--journey-id` 선택에 맞춰 축소된다. journey
  1개 smoke는 74(최대 148)로 표시되며 suite 전체 수치로 승인받지 않는다(독립 review 지적,
  2026-08-09 수정).
- execute 경로는 injected fake client로만 검증했다. prompt sync는 12개 `CREATED`,
  dataset sync는 `CREATED → UNCHANGED`, experiment는 `create_dataset`/`create_prompt`를
  한 번도 호출하지 않는다.

`plan-r5-langfuse-evaluation` 실측 출력(2026-08-09):

```text
runStatus                        DRY_RUN
readinessStatus                  READY_LOCAL
executionAuthorized              false
remoteAccessAttempted            false
candidateId                      han-seoyun-persona-r5-carryover-v1
journeyCount                     14
armCount                         2
promptBindingCount               18
newPromptDefinitionCount         12   (r4 Ch3 mirror 3 + r5 candidate 9)
plannedDatasetName               core-cross-chapter-journey-v1-dev
plannedExperimentName            Relationship Quest persona r5 cross-chapter journey
plannedRunNames.baseline         persona-r5-cross-chapter-candidate-v1-baseline
plannedRunNames.candidate        persona-r5-cross-chapter-candidate-v1-candidate
remotePromptVersions             null
remoteDatasetRunId               null
remoteDatasetRunUrl              null
remoteLinkVerified               false
nextGate                         APPROVE_REMOTE_SYNC
```

### 3.1 두 arm 기준 call budget

```text
dialogue                          608
assessor                          608
finalDialogue                      56
total                            1272
maximum with one repair per call 2544
```

이 값은 추정이 아니라 pinned suite의 순수 함수다. journey loader가 PASS attempt를 항상
마지막으로 강제하고 비-PASS 뒤 downstream chapter를 금지하므로, 저작된 31개 attempt는 arm마다
정확히 한 번씩 실행된다. arm당 dialogue/assessor 304, final 28이다.

## 4. 검증

```bash
cd /Users/johnhuh619/.codex/worktrees/persona-r5-carryover
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
# 658 passed

.venv/bin/ruff check .
# All checks passed

git diff --check
# clean
```

targeted:

```text
tests/test_cross_chapter_journey.py                  13 passed
tests/test_r5_evaluation_candidate.py                10 passed
tests/test_cross_chapter_live.py                     24 passed
tests/test_langfuse_some_date_prompt_gateway.py       4 passed
tests/test_langfuse_modular_prompt_gateway.py        12 passed
tests/test_r5_langfuse_gateway.py                    26 passed
tests/test_r5_evaluation_cli.py                      18 passed
ch1+ch2+ch3 live runners                              8 passed
prompt frames + split/modular prompting              56 passed
legacy langfuse gateway + live runner + CLI          14 passed
```

external-call-zero 감사(전체 스위트를 network·dotenv 차단 상태로 재실행):

```bash
# socket.connect / socket.connect_ex / socket.create_connection / dotenv.load_dotenv 를
# 전부 AssertionError 로 치환한 플러그인을 붙여 실행
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<plugin dir> \
  .venv/bin/python -m pytest -p no:cacheprovider -p nonet -q
# 658 passed
```

### 4.1 독립 review (2026-08-09)

Task 4·5를 6개 관점(Task 4 계약, Task 5 계약, no-external-call 안전, 일반 버그, 테스트 정직성,
미실행 provider 배선)으로 병렬 리뷰한 뒤 각 발견을 별도 에이전트가 반증 시도했다. 후보 15건 중
중복 제거 후 상위 8건을 검증했고 **코드 결함으로 확정된 것은 0건**이다. 문서 정밀도 지적 2건과
운영 지적 1건은 아래처럼 반영했다.

| 지적 | 처리 |
| --- | --- |
| `build_author_client` sentinel이 `cli` 모듈 바인딩에 걸리지 않아 "provider 호출 0회" 단언이 공허 | fixture가 `cli.build_author_client`를 직접 치환하도록 수정하고, 그 바인딩이 실제로 잡혔는지 검사하는 테스트 추가 |
| `--baseline-existing-label`이 label gate를 통과하지 않음 | `_assert_non_production_label`로 client 생성 전 검증 추가 |
| `--journey-id` smoke의 dry-run budget이 suite 전체 수치 | budget을 선택 journey로 축소(1개 smoke = 74 / 최대 148) |

리뷰어가 독립적으로 재실행한 pytest·ruff·`git diff --check` 결과는 이 문서 §4와 일치했다.

## 5. 불변 자산 재확인

| 항목 | 값 | 상태 |
| --- | --- | --- |
| Journey suite | `core-cross-chapter-journey-v1` | 불변 |
| Journey composite hash | `d22b8a55e07a0e106dff5a1279862f022d57b3af45cd9d6f226214b448e42330` | 불변 |
| Journey count | `14` | 불변 |
| Arm manifest | `persona-r5-cross-chapter-candidate-v1` | 불변 |
| Arm manifest SHA-256 | `0b5f76935f8666400a172e43196fa8106a84236468f1dd0a555e7a4b127057aa` | 불변 |
| Frozen legacy r4 fixture SHA-256 | `4f97d35eac4f2e2d3bf9405136b98a1586ce6c0172a7fd84b0add24592e2706c` | 불변 |
| r4 persona raw SHA-256 | `a801be4a9509e3703b578b35752f6dcaa72259b65cfd42ac8cbe5432eb86b9b5` | 불변 |
| `langfuse` pin | `4.14.2` | 불변 |

Phase 2 Task 4·5에서 tracked 파일 수정은 2개뿐이다 —
`src/relationship_quest_chat/evaluation/cli.py`,
`src/relationship_quest_chat/evaluation/langfuse_gateway.py`.
`data/` 아래 기존 versioned asset은 하나도 건드리지 않았다.

## 6. 남은 위험과 Phase 3 gate

Phase 2가 **증명하지 못한 것**을 분명히 남긴다.

1. fake/recording client는 experiment invocation, dataset item input, task output,
   evaluator score payload의 **계약**까지만 증명한다. 실제 DatasetRun ↔ dataset item link와
   trace ingestion은 원격 read-back에서만 증명된다.
2. 세 챕터의 대사·평가 품질은 전혀 측정되지 않았다. Task 5의 execute 검증은 deterministic
   stub runtime이며 모델을 부르지 않는다.
3. 원격 prompt numeric version은 아직 존재하지 않는다. manifest와 plan은 이를 `null`로
   정직하게 표기한다. Phase 3 결과 artifact가 실제 값을 채운다.
4. `run-r5-journey-experiment --execute`의 provider 배선(`cli._r5_attempt_runtime_factory`)은
   코드로 존재하지만 한 번도 실행된 적 없다. 첫 실행은 Phase 3의 제한된 smoke여야 한다.

Phase 3 승인 순서는 계획 §10을 그대로 따른다.

1. 대상 Langfuse host/project와 credentials 확인
2. `sync-r5-langfuse-prompts --execute` — r4 Ch3 mirror 3 + r5 candidate 9,
   각각 non-production label(`persona-r5-evaluation-baseline` /
   `persona-r5-evaluation-candidate`)
3. `sync-r5-journey-dataset --execute` — `core-cross-chapter-journey-v1-dev`
4. remote prompt/dataset parity read-back — **5번보다 반드시 먼저.** managed prompt와
   repository wire가 1 byte라도 다르면 verifier가 즉시 `LangfuseSplitPromptError`로 끊는데,
   그 신호는 provider를 쓰기 전에 받는 게 싸다.
5. `run-r5-journey-experiment --arm candidate --journey-id <one> --execute` 제한 smoke
6. 전체 2-arm 실행과 비용 한도 승인(§3.1 budget)
7. DatasetRun/trace/generation/token/score read-back 감사
8. human/existing judge review와 candidate promotion 결정
9. production label 또는 product backend 연결 승인

### 6.1 운영 주의 (독립 review가 짚은 것)

- **5번 smoke와 6번 전체 실행은 `--output`을 서로 다르게 준다.** 기본 output root는
  `evaluation-runs/<runName>`이고 attempt 디렉터리는 uuid5로 결정론적이다. 같은 root로 두 번
  돌리면 `split chapter output already exists: .../candidate/FIRST_MEETING_CAFE/<uuid>`로
  중단된다. 덮어쓰기를 막는 올바른 guard지만, 운영자가 모르면 6번에서 놀란다.
- **6번 승인 근거는 §3.1의 1272/2544를 쓴다.** 5번 smoke의 dry-run은 선택한 journey만
  계산해 74/148을 출력하므로 둘을 섞지 않는다.
- **완주 판정은 stdout이 아니라 7번 read-back으로 한다.** 명령이 출력하는
  `runStatus: COMPLETED`의 `journeyCount`는 *요청한* 개수다. 개별 item이 실패해도 그 실패는
  DatasetRun 쪽에 ERROR로 기록되고 stderr로 나가므로, stdout만 보고 성공을 판단하면 안 된다.
  fix/r5-eval-observability 이후로는 명령이 `runStatus: COMPLETED_WITH_ERRORS`와
  `itemSuccessCount`/`itemFailedCount`를 함께 출력하고 item 실패가 하나라도 있으면 종료
  코드도 0이 아니게 되지만, read-back은 여전히 완주 판정의 최종 근거다.

### 6.2 결정 (2026-08-09): journey hosted experiment 평가 보류

사용자 결정으로 journey(3챕터 연속)를 hosted dataset experiment로 평가하는 경로를 당분간
보류한다. 평가는 챕터별 live 러너(세션·per-turn trace, `environment=evaluation`)로 수행하고,
3챕터 결과 대조는 사람이 직접 한다. LLM-as-a-judge를 도입해도 최종 점수 확인과 human
annotation이 뒤따르므로 hosted 비교 뷰의 부재는 수용한다.

이 결정의 파생 효과:

- 위 Phase 3 순서의 5~7(제한 smoke 제외 hosted experiment 전체 실행·read-back)은 보류
  상태가 된다.
- `run_experiment` 경계의 environment 강제 문제는 결정 불요로 해소된다 — SDK 4.14.2는
  experiment span의 environment를 `sdk-experiment`로 무조건 강제하며(`_client/client.py:
  2979-2987·2995`, `_client/propagation.py:534-540`, 전파값 폐기 실증 완료) 지원되는
  override가 없다. hosted experiment를 재개할 때 이 제약을 다시 판단한다.
- journey 러너 자체는 실험 B(carryover A/B)의 in-process archive 체인용으로 유지한다.
  archive는 직렬화 artifact에서 재구성할 수 없으므로(설계 금지) with-memory arm은 이 체인이
  유일한 경로다. 착수 전 선행 배선 하나: 러너가 챕터 실행에 `langfuse_gateway`를 전달해
  챕터별 세션이 남게 한다(기존 "journey per-turn trace 미생성" 결함의 축소판).
- 원격에 이미 생성된 journey dataset(`core-cross-chapter-journey-v1-dev`)·prompt 12종·
  DatasetRun은 non-production label 그대로 보존한다(이동·삭제 금지 관례).

이 문서가 커버하는 범위에서 commit, push, PR, remote sync, provider 실행은 수행하지 않았다.
