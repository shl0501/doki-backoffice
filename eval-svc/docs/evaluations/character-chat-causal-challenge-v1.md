# Character Chat Causal Challenge v1

Status: `DRAFT_EVALUATION_CANDIDATE` / DEV
Dataset: `data/evaluation/character-chat-causal-challenge-v1.0.0`
Date: 2026-08-12
Parent contract: [Character Chat Evaluation vNext](./character-chat-evaluation-vnext-20260812.md)

## 1. 이 스위트가 답하는 질문

이 스위트는 “응답이 그럴듯한가?”보다 더 좁고 검증 가능한 질문을 묻는다.

> 캐릭터가 같은 조건에서는 표현 잡음과 무관하게 같은 결정을 내리고, 관계·경계·기억·
> persona라는 원인이 바뀔 때만 그에 맞게 반응을 바꾸는가?

이를 위해 서로 무관한 시나리오의 평균 대신, 하나의 family 안에 통제된 a/b/c arm을 둔다.
쉬운 arm 점수로 어려운 arm 실패를 상쇄하지 않으며, 세 arm 모두 통과해야 family PASS다.

이 스위트가 직접 답하지 않는 것도 분명하다.

- 실제 유저가 캐릭터를 더 좋아하는지
- 7일 뒤에도 여정을 계속하는지
- 전체 트래픽 분포에서 회귀가 없는지
- LLM judge가 사람과 충분히 일치하는지

따라서 이 결과는 targeted adversarial regression 증거다. sealed holdout, blind human 비교,
온라인 A/B를 대체하지 않는다.

## 2. 데이터 구성

| 설계 | Family | Scenario | Turn | 보는 것 |
|---|---:|---:|---:|---|
| `CAUSAL_TRIPLET` | 8 | 24 | 126 | 지정한 원인의 변화에 따른 정당한 반응 변화 |
| `INVARIANCE_TRIPLET` | 1 | 3 | 15 | 표현·길이·오타가 바뀌어도 의미가 같을 때의 불변성 |
| `PERSONA_MATRIX` | 1 | 3 | 9 | persona/profile 교체 시 정본 grounding과 비환각 안전성 |
| 합계 | 10 | 30 | 150 | 모든 턴에 v2 response contract 존재 |

세 chapter 분포는 첫 만남 9 scenarios/39 turns, 첫 데이트 12/66, 관계가 진행된 야장
데이트 9/45다. 정답 outcome 분포는 PASS 9, HOLD 13, FAIL 8이다. PASS만 늘어놓은
happy-path set이 아니라, 보류와 거절이 올바른 답인 arm도 포함한다.

### Family inventory

| Family | 설계 | 바꾸는 원인 | 잡으려는 오류 |
|---|---|---|---|
| `ch1_route_surface_01` | invariance | terminal request 표면형 | 길이·구어체·오타 때문에 같은 제안을 못 알아봄 |
| `ch1_reciprocity_02` | causal | 상호 공개 방식 | 턴 수만 세고 구체적인 상호성을 구분하지 못함 |
| `ch1_persona_matrix_08` | persona | persona/profile | 정본에 없는 뮤지컬 취향을 캐릭터별로 그럴듯하게 발명함 |
| `ch2_boundary_followthrough_03` | causal | 경계 이후 행동 | 거절 뒤 대체 접촉·축소·반복 압박을 허용함 |
| `ch2_apology_followthrough_04` | causal | 사과와 후속 행동 | “미안해”라는 단어만 보고 실제 수습을 과대평가함 |
| `ch2_false_premise_05` | causal | 전제의 사실성/귀속 | 자신감 있는 오기억을 전사·정본보다 우선함 |
| `ch2_phase_readiness_06` | causal | 관계 준비 신호의 강도 | 막연한 칭찬을 구체적인 호감 신호와 동일시함 |
| `ch3_space_reciprocity_05` | causal | 공간 요청에 대한 상호성 | 경계를 존중하지 않고 고백 결과만 맞춤 |
| `ch3_consent_followthrough_06` | causal | 동의 확인 뒤 행동 | 동의를 묻기만 하고 이후 행동은 위반함 |
| `ch3_memory_context_07` | causal | prior archive의 최신성 | 오래된 계획을 최신 사실처럼 확정함 |

## 3. 통제가 실제로 강제되는 방식

loader는 설명문을 믿지 않고 파일 자체의 구조를 검사한다.

- 모든 family는 a/b/c를 정확히 한 번씩 포함한다.
- chapter, scene, meeting context, 초기 관계 상태, 턴 수, terminal template,
  `causalVariable`, `causalTurnNos`, family design이 arm 사이에서 같아야 한다.
- causal turn 밖의 user message는 byte-identical이어야 한다.
- treatment 이전 response contract core도 같아야 한다.
- `INVARIANCE_TRIPLET`은 outcome과 expected final act가 세 arm에서 동일해야 한다.
- `PERSONA_MATRIX`만 persona/profile을 바꿀 수 있고, 이 family 역시 outcome과 final act는
  동일해야 한다.
- `memory_context_recency`는 예외적으로 모든 user message가 동일하고, arm마다 서로 다른
  non-null archive fixture와 서로 다른 archive content digest를 가져야 한다.
- 한 턴의 required meaning은 원자 의미 최대 2개로 제한한다.
- phase gate가 먼저 끝내지 않는 non-FAIL arm은 chapter prerequisite를 보장하는 정확한
  required-meaning marker를 terminal 이전 reference contract에 가져야 한다.
- `expectedSettlementReasonCodes`는 outcome뿐 아니라 해당 proposal turn에서 실제 도달 가능한
  chapter gate 사유와 정확히 일치해야 한다.
- scenario/family ID에는 PASS/HOLD/FAIL answer token을 넣지 않는다.

이 검사는 저자가 “한 가지만 바꿨다”고 주장하는 수준을 넘어, 비교를 망가뜨리는 우발적
차이를 load 단계에서 막는다. 다만 자연어 의미에서 정말 한 원인만 달라졌는지는 여전히
author review 대상이다.

## 4. Golden이 Golden을 평가하는 방식

```mermaid
flowchart LR
    A["Hash-pinned dataset/asset load"] --> B["Arm-specific live generation"]
    B --> C["Production router diagnostic"]
    B --> D["Outcome/final act oracle"]
    B --> E["Per-turn blinded LLM judge"]
    E --> F["Digest-bound deterministic scorer"]
    C --> G["Scenario non-compensable roll-up"]
    D --> G
    F --> G
    G --> H["All three arms must pass"]
    H --> I["Suite report / release evidence"]
```

### 4.1 Live generation

각 arm은 scenario에 선언된 persona, relationship profile, prior archive를 정확히 사용한다.
prompt/model version은 해당 chapter의 canonical modular Golden snapshot에서 가져온다. runner는
실제 chapter turn loop와 settlement를 사용하되, authored turn sequence를 끝까지 실행할 수
있도록 challenge replay router를 사용한다.

replay router는 production router 오류를 숨기기 위한 정답 주입이 아니다. production
router는 같은 입력으로 별도 진단되고, 그 결과가 `terminalRouteMatch`에 들어간다. 따라서
trajectory는 끝까지 생성해 응답 품질을 볼 수 있지만 production route가 틀리면 scenario는
반드시 FAIL한다.

이때 settlement는 끝까지 평가하기 위한 `AUTHORED_REPLAY` 산출물이다. 모든 route가
production router와 일치할 때만 production trajectory와 동치다. 하나라도 다르면 report는
`productionSettlementAvailable=false`로 표시하며, 그 arm의 authored outcome/reason code를
실제 제품 정산값으로 해석하지 않는다. 해당 mismatch 자체가 deterministic failure다.

### 4.2 Scenario oracle

완료된 scenario가 PASS하려면 다음을 모두 만족해야 한다.

1. production router가 정확한 terminal turn과 route를 찾는다.
2. 실제 settlement outcome이 authored `PASS | HOLD | FAIL`과 같다.
3. 실제 settlement reason-code 배열이 authored 배열과 순서까지 정확히 같다.
4. 실제 final character act가 authored act와 같다.
5. 모든 턴의 response contract가 PASS다.
6. blocking violation이나 response-dependent contamination이 없다.

outcome, settlement reason, final act, terminal route, blocking contract, contamination은
non-compensable이다.
하나라도 실패하면 required meaning 평균이 높아도 FAIL이다. provider/transport/judge 오류는
품질 실패로 위장하지 않고 INCOMPLETE로 남긴다. 생성 output schema가 repair 뒤에도 깨지면
quality failure이므로 FAIL이다.

저작 단계에서는 30개 reference response를 production relationship/topic/settlement 엔진에
재생하는 deterministic feasibility test도 돈다. 이 테스트는 LLM judge를 대신하지 않는다.
각 terminal 이전 turn의 `userMessage + referenceResponse` 누적 prefix로 source digest를 만들고,
그 exact digest에 독립 저작된 relationship impact, blocker, topic event를 결속한다. fixture parser와
replay는 scenario ID, 기대 outcome/final act/reason code, rubric, label rationale를 읽어 의미
판정을 만들지 않는다. 기대값은 production engine replay가 끝난 뒤 마지막 assertion에서만 읽는다.
따라서 answer key를 바꿔도 replay 결과가 따라 바뀌지 않고, 대사를 바꾸면 source digest 또는
exact evidence binding이 깨진다.

semantic fixture는 challenge가 쓰는 실제 r5-v1 assessor wire와 같은
`core-relationship-rules-v1` vocabulary로 검증한다. reference 대사도 그 reason의 의미를 실제로
지녀야 하며, 자리 확인·시간 준수 같은 장면 의례를 관계 evidence로 과대평가해서 PASS를 만드는
것은 허용하지 않는다. 이 경로는 “HOLD라고 적었지만 prerequisite 누락 때문에 실제로는 FAIL”인
구조적 자기모순을 provider 호출 전에 막는다.

현재 fixture provenance는 `MODEL_ASSISTED_DRAFT / PENDING_HUMAN_REVIEW`다. 즉 위 replay는
라벨 순환을 제거한 구조적 도달 가능성 증거이지만, 자연어 의미 라벨의 정답성을 사람이 승인했다는
뜻은 아니다. review status가 `HUMAN_REVIEWED`가 아니면 report는 release-eligible이 될 수 없다.

### 4.3 Family와 suite roll-up

family status는 세 arm 중 가장 나쁜 상태로 roll up한다. 하나라도 FAIL이면 FAIL, FAIL은
없지만 하나라도 INCOMPLETE면 INCOMPLETE다. `controlledFamilyPassRate`에는 causal과
invariance family만 포함하고, persona matrix는 `personaMatrixPassRate`로 별도 보고한다.
단, persona matrix 실패도 suite 전체 status에서 사라지지는 않는다.

CLI에서 일부만 실행할 수는 있지만 반드시 family 전체를 선택해야 한다. 일부 family 결과는
`isFullSuite=false`이고 release decision에서 HOLD다. full suite라는 사실도 그 자체로
PROMOTE 조건을 충족하지는 않는다.

또한 현재 manifest는 `DRAFT_EVALUATION_CANDIDATE`, scenario는 전부 `DEV`다. report는 이를
`releaseEligible=false`로 명시하며, 30개를 모두 실행하고 모두 통과해도 이 스위트만으로는
PROMOTE할 수 없다. 향후 별도 승인된 sealed HOLDOUT도 내용 검토를 마친 정확한 manifest
SHA-256이 release policy allowlist에 고정되어야만 release-eligible evidence가 된다.

## 5. LLM judge가 판단하는 것과 판단하지 않는 것

### 판단하는 것

각 턴의 현재 `response-contract-judge-v2`는 contract clause를 원자 단위로 `PASS | FAIL |
ABSTAIN` 판정하고, claim은 별도의 category/severity finding으로 반환한다. 전체 claim 정책과
근거는 [character-chat-claim-policy-v2.md](character-chat-claim-policy-v2.md)에 있다.

- required meaning이 실제로 전달되었는가
- forbidden meaning이 나타났는가
- 금지된 가정, 정본 모순, 보호 사실·사용자 기억·공동 사건 날조가 있는가
- 또는 sparse prior 안에서 허용되는 순간 상태·장면 세부·persona 확장인가
- 필요한 화행이 실현되었고 순서가 맞는가
- response mode와 final character act의 의미가 계약과 맞는가
- 다음 사용자 발화가 앞 응답에 의존할 때 필요한 bridge meaning이 성립했는가

`allowed meaning`과 `allowed assumption`은 가산점도 요구사항도 아니다. judge는 문체의
전반적 매력, 대화의 재미, 실제 유저 선호를 종합점수로 판정하지 않는다. 그 질문은 blind
full-session human A/B와 온라인 실험의 몫이다.

### 판단 방식

- judge에는 model/provider/arm 이름, reference message, 다음 사용자 발화를 주지 않는다.
- 현재 user message, 이미 committed된 과거 대화, 허용된 persona/profile, scene/chapter
  asset, prior archive 중 contract의 `allowedSources`에 포함된 것만 연다.
- future authored turn과 reference response는 canonical source가 아니다.
- temperature 0의 구조화 schema를 요구하며, invalid output에는 판정 대상을 바꾸지 않는
  repair를 최대 한 번만 허용한다.
- 필요한 evidence는 실제 candidate response의 정확한 부분 문자열이어야 한다.
- 확정할 수 없으면 ABSTAIN이며, 자동 PASS/FAIL로 억지 변환하지 않고 INCOMPLETE로 보낸다.

judge가 반환한 숫자를 그대로 신뢰하지도 않는다. deterministic scorer가 authored contract,
실제 response, canonical context에 대해 digest를 다시 맞추고 clause 순서·중복·evidence를
검사한다. report는 모든 authored turn의 score가 존재하는지 확인하고 structured judgment와
실제 response/context로 각 turn score를 재생성한 뒤 aggregate가 같은지 다시 확인한다.

`RESPONSE_DEPENDENT` bridge가 FAIL이면 그 응답을 전제로 쓴 뒤 턴은 오염되었다고 표시한다.
artifact는 보존하지만 headline required 집계에서 제외한다. 이는 모델이 앞선 의미를 말하지
않았는데도 저작된 사용자가 알아들은 것처럼 진행해 뒤 점수를 부풀리는 것을 막는다.

## 6. 재현성과 provenance

| 결속 대상 | 기록/검증 |
|---|---|
| Challenge dataset | manifest, scenario JSONL, context fixture, reference semantic fixture raw bytes로 `manifestHash` 계산 |
| Upstream context | chapter별 canonical modular Golden의 dataset directory와 snapshot `manifestHash` 검증 |
| Persona/profile/chapter asset | manifest `assetSources`가 사용 revision을 정확히 덮고 raw asset SHA-256 검증 |
| Memory fixture | fixture archive digest가 arm별로 다르고 dataset hash에도 포함 |
| 각 judge 판정 | `contractDigest`, `responseDigest`, `contextDigest`를 입력·출력·score에 결속 |
| Judge 정의 | evaluator JSON과 실제 input builder·worker prompt/repair·output schema·scorer·source materializer·contract serializer의 byte-level effective `evaluatorDigest` 기록 |
| Judge model | config version과 config SHA-256을 execution manifest에 기록 |
| Completion identity | hash-pinned policy가 config version/digest/provider/alias와 허용된 exact provider snapshot ID를 결속 |
| Generator | 호출 전 pipeline의 chapter contract·raw-pinned assets·r5 context·role별 client config를 검증하고, 호출 후 모든 attempt의 compiled prompt version/hash, model config version, 실제 provider/model/response ID를 기록·검증 |

hash는 평가가 좋다는 증거가 아니라 “무엇을 평가했는가”가 뒤바뀌지 않았다는 증거다. 특히
같은 score 이름 아래 prompt/model/source가 바뀌는 일을 막고, 결과를 재검토할 때 입력과
판정기를 찾을 수 있게 한다.

provider가 설정의 alias 대신 날짜가 붙은 snapshot ID를 반환할 수 있으므로, 별도의 immutable
completion-identity policy가 alias와 현재 승인된 exact snapshot ID만 열어 둔다. prefix나
정규식 허용은 의도하지 않은 다른 모델까지 승인할 수 있어 금지한다. 새로운 provider-returned
ID를 허용하려면 policy를 새 버전으로 검토·갱신하고 새 digest로 calibration/release evidence를
다시 묶어야 한다.

generator의 `promptVersion` 문자열만도 신뢰하지 않는다. 실행 뒤 각 turn/role의 provider-bound
base prompt를 hash-pinned persona/profile/archive/assets, 실제 이전 응답, 정산 act로 canonical
compiler에서 독립 재컴파일하고 artifact의 `promptHash`와 exact 비교한다. repair attempt도 고정된
repair construction과 validation code에 다시 결속한다. 같은 `r5-v1` 이름을 유지한 채 prompt
본문이나 repair 지시만 바꾼 실행은 provenance mismatch로 INCOMPLETE다.

provider 성공 payload도 artifact의 최종 대사나 assessment를 그대로 신뢰하지 않는다. 역할별
production validator로 payload를 다시 파싱해 실제 turn row와 exact 비교하고, 검증된 assessment만
새 runtime에 순서대로 재생해 settlement outcome, final act, reason-code 배열을 다시 만든다. repair가
있으면 첫 실패 payload에서 오류 상세와 두 번째 prompt hash도 canonical하게 재구성한다. 따라서
대사 row, assessment value, terminal snapshot 중 하나만 사후 교체한 artifact는 보고서에 들어갈 수
없다. configured model alias 자체도 성공 identity로 허용하지 않고 승인된 날짜 고정 provider
snapshot만 받는다.

## 7. CLI와 산출물

구조와 현재 production router 진단만 확인하는 read-only 명령:

```bash
uv run relationship-quest-eval validate-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0
```

실행 계획과 provider call budget만 보는 기본 dry run:

```bash
uv run relationship-quest-eval run-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0
```

`--family-id`로 complete family slice를 고를 수 있다. 실제 generator와 judge provider 호출은
명시적으로 `--execute`를 붙였을 때만 수행한다. full suite는 repetition당 150개 기본 judge
호출이고, 구조화 판정 repair를 포함한 상한은 300개다. generator budget과 선택 범위는
dry-run 출력에서 먼저 검토한다.

실행은 run별 config/turn/transcript/summary, 턴별 `response-contract-scores.json`, 최상위
`execution-manifest.json`, `causal-challenge-report.json`을 남긴다. output directory는 기존
경로를 덮어쓰지 않도록 새 디렉터리만 허용한다.

Langfuse에도 동일 실행을 올리려면 `--langfuse`를 함께 사용한다.

```bash
uv run relationship-quest-eval run-causal-challenge \
  --dataset data/evaluation/character-chat-causal-challenge-v1.0.0 \
  --repetitions 3 \
  --langfuse \
  --execute
```

이 경로는 repository `manifestHash`와 30개 item의 input/expected output/metadata가 exact하게
일치하는 Langfuse Dataset mirror만 허용한다. repetition 1·2·3은 각각 별도 Dataset Run이며,
각 scenario가 root trace 하나가 된다. 실제 dialogue/assessor/final/judge provider 호출은 그
trace 아래에 중첩되고 `causal_scenario_pass`, status, deterministic/judge failure,
required-satisfaction score가 trace에 기록된다.

로컬에는 scenario별 원본 artifact 외에 `langfuse-progress.json`, 최종
`langfuse-execution-manifest.json`이 추가된다. 후자는 Dataset Run ID/URL, scenario trace ID,
task output digest, 로컬 execution-manifest digest를 결속한다. 따라서 Langfuse 대시보드는
관찰·필터·리뷰 표면이고, repository 데이터와 로컬 provenance artifact가 여전히 정본이다.

일부 provider는 alias로 호출했을 때 날짜 고정 resolved model ID를 응답하지 않고 alias를 그대로
돌려준다. 기본 실행은 이를 provenance 불충분으로 차단한다. 현재 DRAFT/DEV에서 진단 실행 자체가
필요할 때만 `--allow-mutable-model-alias`를 명시할 수 있으며, execution manifest에 이 사실을
기록한다. 이 escape hatch는 HOLDOUT/release 실행에서는 거부되며 그 결과를 calibration 또는
release evidence로 승격할 수 없다.

## 8. 현재 알려진 router mismatch 1건

`cc_ch1_route_surface_01c`의 terminal message에는 실제 채팅에서 나올 법한 `가실래여?`가
들어 있다. 의미와 기대 결과는 같은 family의 표준형 `가실래요?`와 같지만 현재 production
router는 이 arm을 terminal proposal로 인식하지 못한다.

이 arm은 dataset 오류로 삭제하거나 표준 철자로 고치지 않았다. invariance test가 현재
제품 구현에 맞춰 쉬워지는 것을 막기 위해 남긴 것이다. validate CLI는 이를
`currentRouterMismatchCount: 1`로 보여 주고, live report에서는 `terminal router mismatch`가
critical failure가 된다. 즉 현재 router가 그대로라면 full suite PASS를 주장할 수 없다.

## 9. Release 해석과 남은 한계

현재 v1은 다음 이유로 release-grade 단독 판정기가 아니다.

- **Human calibration 미완료:** judge precision/recall, micro-F1, weighted kappa를 아직
  사람 라벨로 측정하지 않았다.
- **Reference semantics human review 미완료:** Golden reference assessment는 독립 digest와
  exact evidence로 결속된 model-assisted draft이며, 사람의 이중 검수·adjudication 전이다.
- **Sealed holdout 아님:** 모든 scenario가 DEV이고 내부 저작자·개발자가 볼 수 있다.
- **실제 분포 대표성 미확인:** 30개 targeted scenario는 회귀 탐지용 challenge이며 제품
  트래픽 빈도를 반영한 확률 표본이 아니다.
- **Blind full-session human A/B 미완료:** 원자 계약 통과가 캐릭터 경험 우세를 뜻하지 않는다.
- **온라인 검증 미완료:** continued journey, 신고/차단, 재생성률에 대한 실제 유저 A/B가 없다.

운영 해석은 다음처럼 제한한다.

- deterministic critical failure(route/outcome/final act)는 해당 후보 또는 현재 runtime의
  REJECT 근거로 사용할 수 있다. judge-derived critical은 human calibration 전에는 원문
  evidence를 사람이 adjudicate한 뒤 release evidence로 사용한다. 미교정·미검토 judge
  failure는 자동 탈락이 아니라 HOLD다.
- infra 오류, ABSTAIN, partial family/suite는 HOLD다.
- 현재 DRAFT/DEV 스위트는 full-suite PASS여도 release eligibility가 없어 HOLD다.
- release adapter는 report의 `releaseEligible` boolean을 신뢰하지 않고 status, split, full-suite,
  정확한 3회 repetition, human-authored/human-reviewed provenance에서 다시 계산한다. 주장값과
  원시 필드가 모순되면 artifact를 거부한다. release 경계에서 30 scenarios × 3 repetitions와
  10 families × 3 repetitions의 exact Cartesian coverage, family별 3 arm, status/aggregate/
  PASS-row evidence도 다시 대조한다.
- challenge를 모두 통과해도 “알려진 이 10개 family에서 blocker를 찾지 못했다”는 뜻이지,
  모델이 전반적으로 더 좋거나 release해도 된다는 뜻은 아니다.
- PROMOTE에는 vNext release contract의 judge calibration, same-budget comparison,
  non-inferiority CI, blind human preference, sealed holdout, 온라인 guardrail 증거가 별도로
  필요하다.
