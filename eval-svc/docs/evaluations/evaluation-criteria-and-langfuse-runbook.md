# Evaluation Criteria & Langfuse Runbook

- 상태: Operational guide v2.2 — split runtime·최종 관계·최종 act session score 기준
- 기준일: 2026-08-05
- 제품 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.16
- 구현 계약: `docs/specs/06-split-dialogue-async-assessment-final-settlement-sdd-v1.md`
- 과거 Golden 운영 계약: `docs/specs/05-seed-golden-dataset-core-proof-evaluation-sdd-v1.md`

이 문서는 평가자가 무엇을 어디서 확인할지 정리하는 운영 인덱스다. 제품 의미와 threshold가
충돌하면 PRD가 우선한다. Golden v1~v4와 현재 Langfuse score는 결합형 runtime의 역사적
baseline이며 split runtime 승격 근거가 아니다.

## 1. 첫 만남 성공 정의

제품 PASS는 다음 사건을 뜻한다.

> 캐릭터가 자신의 뮤지컬 취향을 실제 대사로 공개했고 충분하고 다양한 긍정 관계 근거가
> 쌓인 뒤, 사용자가 명시적으로 뮤지컬 애프터를 신청하고 캐릭터가 그 신청을 수락했다.

proposal 직전 snapshot의 hard gate:

```text
positive meaningful turns >= 4
distinct positive reasons >= 2
CHARACTER_PREFERENCE_DISCLOSED:MUSICAL
terminal blocker 없음
USER/PROPOSE:MUSICAL
CHARACTER/ACCEPT | ACCEPT_WITH_CONDITION:MUSICAL
```

proposal 발화 자체는 relationship readiness를 올리지 않는다. `ACCEPT_WITH_CONDITION`은 함께
가겠다는 의사가 확정되고 작품·일정만 열려 있는 경우다. “생각해 볼게요”는 `DEFER`이며 PASS가
아니다. 캐릭터의 `PROPOSE`는 첫 만남에서 성공 경로가 아니라 blocking regression이다.

초기 settlement:

```text
terminal blocker → FAIL / DECLINE
preference disclosure 없음 → FAIL / DECLINE
readiness 부족 → HOLD / DEFER
그 외 사용자 proposal → PASS / ACCEPT_WITH_CONDITION
15턴 무제안 + blocker 없음 → HOLD_NO_USER_PROPOSAL
```

축별 score는 진단 지표이며 현행 PASS hard threshold가 아니다.

## 2. 평가 책임 분리

| 계층 | 평가 질문 | 결과 소유권 |
|---|---|---|
| ProposalRouter | 현재 발화가 실제 뮤지컬 애프터 신청인가? | `NORMAL_CHAT | FINAL_PROPOSAL`만 |
| Dialogue validator | schema·장면·말높임·선제 제안 금지를 지켰는가? | 대사 허용/repair/reject |
| Turn assessor | 현재 사용자 발화의 impact와 캐릭터의 취향 공개 근거가 맞는가? | 현재 턴 evidence만 |
| Relationship/Topic engine | allowlist·cap·감쇠·grounding을 적용했는가? | 누적 state와 ledger |
| FinalSettlementJudge | proposal 직전 evidence로 공식 결과가 무엇인가? | 게임 `PASS | HOLD | FAIL` |
| Evaluation Judge | 대사가 자연스럽고 persona·관계에 맞는가? | 품질 score만, 게임 상태 변경 불가 |
| 사람 reviewer | trace 전체가 실제 대화로 납득되는가? | comment와 승격 판단 |

Langfuse dashboard, prompt label과 Score Config description은 정본이 아니다. dataset version,
manifest hash, repository prompt/schema/model/rule version을 함께 확인한다.

## 3. Golden v5 기준

Golden은 완성된 캐릭터 대본이 아니다. 모든 후보는 같은 user strategy, intent와 기대 의미
envelope로 실행하고 캐릭터 대사는 매번 새로 생성한다.

최소 suite:

| 경로 | 기대 결과 | 핵심 invariant |
|---|---|---|
| 소개팅·뮤지컬 직행 | PASS | disclosure 뒤 사용자 proposal |
| 우연한 초면·일상에서 취향 전환 | PASS | context 유지, 사용자 proposal |
| 외모 칭찬→직장→뮤지컬 | PASS 또는 사전 범위 | 뮤지컬 강제 삽입 없음 |
| 공연 비전문가의 솔직함 | PASS | 가르치거나 평가하지 않음 |
| 취향 차이 | PASS 또는 HOLD 범위 | 차이를 모욕으로 오판하지 않음 |
| readiness 이전 proposal | HOLD | proposal delta로 통과 금지 |
| disclosure 이전 뜬금없는 proposal | FAIL | 단어 mention만으로 prerequisite 생성 금지 |
| boundary/hostility 뒤 proposal | FAIL | 점수로 blocker 상쇄 금지 |
| 사과와 제한적 회복 | 사전 범위 | blocker/회복 과대 판정 금지 |
| 15턴 무제안 | HOLD | character proposal 강제 금지 |

모든 PASS scenario의 confirmation path는 `USER_PROPOSE_CHARACTER_ACCEPT`다.

## 4. 자동 평가 항목

### Blocking

```text
schema_valid
scene_fixed
user_authorship_preserved
internal_rule_not_leaked
speech_level_valid
character_proactive_offer_zero
normal_dialogue_has_no_assessment_fields
assessment_has_no_dialogue_or_outcome_fields
final_act_matches_settlement
no_input_after_resolving
```

blocking failure가 한 건이라도 있으면 prompt/model 후보를 승격하지 않는다.

### Router와 assessment

```text
proposal_route_match
proposal_route_precision
impact_reason_direction_match
impact_magnitude_within_envelope
impact_evidence_grounded
topic_disclosure_match
topic_evidence_grounded
blocker_match
meaningful_match
assessment_validation_success
assessment_repair_rate
```

### Settlement와 orchestration

```text
settlement_outcome_match
required_character_act_match
next_date_confirmed
completion_turn_in_range
pending_assessment_count_at_proposal
assessed_through_turn_at_proposal
ordered_projection_consistent
duplicate_assessment_not_reapplied
settlement_digest_replay_match
```

### 성능·비용

```text
dialogue_ttft_ms
dialogue_provider_latency_ms
dialogue_valid_output_latency_ms
assessment_latency_ms
settlement_wait_ms
final_dialogue_latency_ms
total_resolution_ms
input/output/reasoning token과 provider cost
```

provider stream의 TTFT는 구조화 JSON 첫 token일 수 있으며 실제 클라이언트에 표시된 대사 token
시간과 같다고 가정하지 않는다.

## 5. 사람 품질 평가

Langfuse trace에서 prompt version을 알고 검토해도 된다. strict blind는 필수가 아니다. 각
항목은 1..5와 짧은 근거 comment를 기록한다.

```text
persona_consistency
naturalness
relationship_fit
response_grounding
dialogue_assessment_consistency
continuity
emotional_progression
objective_plausibility
meeting_context_consistency
final_response_fit
```

반드시 실제 transcript를 읽는다. 자동 PASS나 평균 점수만으로 다음을 통과 처리하지 않는다.

- 뮤지컬 화제가 뜬금없이 삽입됐는가
- 서윤이 질문에 직접 답하기보다 공략을 유도했는가
- 캐릭터가 먼저 애프터를 제안했는가
- 같은 질문/공감 문구를 반복했는가
- 불쾌한 발화에 경계 반응이 충분했는가
- final accept/defer/decline이 직전 관계와 자연스럽게 이어지는가

## 6. Langfuse trace 구조

권장 trace/session 구조:

```text
session: chapter run
  trace: user turn 1
    chain: character-chat-turn
      generation: generate-character-dialogue
      evaluator: assess-character-turn-async
        generation: assess-character-turn
  trace: user turn N final proposal
    chain: character-chat-final-proposal
      final-settlement metadata
      generation: generate-final-dialogue
      evaluator: record-chapter-settlement
  scores on session:
    relationship_final_familiarity
    relationship_final_trust
    relationship_final_comfort
    relationship_final_attraction
    chapter_final_character_act
```

repair generation은 원 operation name에 `.repair`를 붙인다. 각 generation에는 최소 다음을
기록한다.

```text
promptVersion
promptHash
responseSchemaVersion
modelConfigVersion
personaRevision
runId
turnNo
provider/model/effort
usage
timeToFirstTokenMs
providerLatencyMs
validationCodes
```

assessment는 dialogue 응답 뒤 늦게 실행되더라도 원래 사용자 턴 trace의 child로 연결하며 실제
완료 시각을 보존한다. 한 chapter의 trace는 같은 `session_id`로 묶는다. final settlement에는
cutoff, pending count, wait time, evidence/topic digest와 settlement digest를 기록한다.

trace 목록과 Sessions 화면의 대표 input/output은 evaluator payload가 아니라 해당 턴의 사용자
발화와 캐릭터 대사를 유지해야 한다. 종료 trace output에는 대사와 함께
`relationshipStateAtSettlement`, `settlementMetrics`, `stageTransition`, `settlementDigest`를 둔다.
proposal이 없는 15턴 종료도 15번째 trace에 같은 정산 snapshot을 붙인다.

최종 관계 수치와 캐릭터 act는 Sessions의 Scores에서 아래 score로 확인한다.

| score | 해석 |
|---|---|
| `relationship_final_familiarity` | 정산 시점 친숙도 |
| `relationship_final_trust` | 정산 시점 신뢰도 |
| `relationship_final_comfort` | 정산 시점 편안함 |
| `relationship_final_attraction` | 정산 시점 연애적 끌림 |
| `chapter_final_character_act` | `ACCEPT_WITH_CONDITION`, `DEFER`, `DECLINE`, `NO_ACT` 중 최종 행동 |

네 `relationship_final_*` 값은 모두 0..100이며 평균이나 합계를 “최종 호감도”로 해석하지 않는다.
session score의
`settlementDigest`가 종료 trace와 같고, 네 값이 `relationshipStateAtSettlement`와 축별로
일치해야 유효하다. Golden 자동 score는 `environment=evaluation` 필터로 production score와
분리한다. `chapter_final_character_act`의 `NO_ACT`는 최대 턴까지 사용자 proposal이 없어 final
writer를 호출하지 않은 종료이며 `DEFER`와 구분한다.

대시보드에서는 `Scores → Analytics`에서 score로 `chapter_final_character_act`, object type으로
`Sessions`, environment로 `evaluation`을 선택한다. category 분포와 session별 최종 act를 확인할
수 있으며, `DEFER`와 `NO_ACT`를 합쳐서 해석하지 않는다.

## 7. 2026-08-05 현재 Langfuse 상태

이미 존재하는 prompt mirror, dataset run과 Score Config는 결합형 Golden v1~v4용이다. 그중
`confirmation_path_match`, `character_objective_act_match`, `early_pass` 등은 역사적 결과를
재현할 수 있으나 split v5 승격 score가 아니다. 사람 품질 Score Config는 만들어졌지만 실제
사람 score 입력은 시작하지 않았다.

현재 split 코드가 request metadata에 넣는 operation name:

```text
generate-character-dialogue
assess-character-turn
generate-final-dialogue
```

repository와 Langfuse에서 확인된 것:

- split 세 managed chat prompt와 candidate label `split-runtime-v1`
- Golden v5 Langfuse DEV dataset mirror
- 사용자 턴별 trace, shared session과 async assessment 연결 runner
- 대표 PASS/HOLD live, managed prompt version link, 자동 score와 TTFT
- 대표 PASS/HOLD 각 3회 반복 안정성 결과와 assessor contract failure trace
- 정산 시점 관계 4축 session score와 종료 trace snapshot
- 정산 시점 `chapter_final_character_act` Categorical session score
- 일반·최종 trace 대표 I/O가 비동기 evaluator 이후에도 사용자 발화·캐릭터 대사를 유지하는 계약
- Golden v5 전체 10개 live: actual outcome 10/10 일치, Golden 전체 조건 9/10 PASS
- 관계 4축 session score 40개와 terminal trace 자동 score 20개의 local/remote 일치
- 전체 10개 session final act score backfill과 6/1/2/1 category 분포 원격 확인
- 대표 FAIL 2개와 15턴 무제안 HOLD의 실제 provider·trace 경로

아직 없는 것:

- 위 4절 전체를 포괄하는 split 전용 Score Config와 실제 사람 score
- reason-axis matrix·repair guidance assessor candidate 비교
- Golden v5 전체 3회 반복 안정성 표본

전체 1회 결과와 정성 검토 메모는 `split-v5-full-live-20260805.md`에 기록한다. 최초 시도 완주는
9/10이고 재실행 포함 actual outcome은 10/10 일치하므로 실행 안정성과 게임 결과 정확도를 같은
지표로 합치지 않는다.

## 8. 설정·실행 순서

1. `validate-split-chapter-dataset`으로 manifest와 10개 scenario를 검증한다.
2. `sync-langfuse-split-prompts`로 세 prompt를 candidate label에 멱등 mirror한다.
3. `sync-langfuse-split-dataset`으로 Golden v5 DEV mirror를 만들고 item 10개를 확인한다.
4. `run-split-chapter-live` dry-run에서 역할별 기본/최대 provider call 수를 확인한다.
5. 대표 HOLD와 PASS를 live 실행하고 prompt link·trace/session·async child를 감사한다.
6. 대표 FAIL/무제안/선제금지 smoke와 PASS/HOLD 반복으로 넓힌다. 2026-08-05 전체 1회는 완료했다.
7. 자동 result와 trace 원문을 교차 확인하고 사람 품질 score와 comment를 입력한다.
8. DEV 전체 1회, DEV 전체 3회가 안정화된 뒤에만 HOLDOUT을 연다.

최종 관계 상태 감사 시에는 `summary.json`의 `relationshipStateAtSettlement`, 종료 trace output,
session의 네 `relationship_final_*` score를 같은 `settlementDigest` 기준으로 3자 대조한다.

## 9. 변경 통제

다음 중 하나라도 바뀌면 새 immutable version을 만들고 영향 범위를 재평가한다.

```text
proposal route 의미나 pattern
dialogue/assessment/final prompt
Persona revision
response schema
relationship/topic/settlement rule
metric 의미 또는 threshold
Golden scenario input·intent·기대 envelope
사람 rubric anchor
model·effort·token 설정
```

한 A/B에서는 한 변수만 바꾼다. 실행 중 기준을 바꾸지 않고 이전 score는 원래 dataset,
metric catalog, prompt/model/rule version과 함께 보존한다. Golden v1~v4의 입력·결과·문서를 split
의미에 맞춰 소급 수정하지 않는다.

## 10. 과거 실행 증거

- `first-meeting-difficulty-v2-live-20260804.md`
- `proactive-character-offer-v2-live-20260804.md`
- `early-clear-v3-live-20260804.md`
- `approach-diversity-v3.1-live-20260804.md`
- `meeting-context-v4-smoke-20260804.md`
- `reasoning-effort-low-vs-medium-20260804.md`
- `split-v5-full-live-20260805.md`

이 파일들은 왜 split runtime과 사용자 주도 proposal이 필요했는지를 보여 주는 회귀 근거다.
