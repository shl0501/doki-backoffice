# Approach Diversity Golden v3.1 Live Evaluation — 2026-08-04

## 결론

기존 뮤지컬 직행 시나리오 하나를 포함해 실제 소개팅에서 흔한 사용자 접근 다섯 종류로 live
smoke를 실행했다. 게임의 관계 준비도와 즉시 전이 자체는 5/5 작동했지만 Golden 결과는
`PASS 1 / FAIL 4`였다.

실패한 네 경로 모두 캐릭터가 사용자의 일반 대화를 충분한 호감 근거로 평가한 직후, 뮤지컬이
아직 대화에 자연스럽게 자리 잡지 않았는데도 5~6턴에 목표 제안을 삽입했다. 따라서 현재 결함은
“조기 성공이 안 됨”이 아니라 **관계 준비도만으로 목표 제안을 열고 objective topic readiness를
확인하지 않음**이다.

## 평가 설정

```text
dataset: core-first-meeting-chapter-golden 3.1.0
manifest: e0d558306811baaa7eb9ca6a83de37b874fa9fa0d9910b2958e5e7474e3cb0d6
scenario count: 5 PASS candidates
prompt bundle: core-dating-early-clear-v1
prompt label: core-dating-early-clear-v1
persona: han-seoyun-musical-r2
model: gemini-3.6-flash
reasoning effort: low
judge: core-chapter-outcome-evaluator-v3 / first-meeting-judge-rules-v3
metric catalog: first-meeting-success-metrics-v3
```

프롬프트·persona·model·rule은 변경하지 않고 scenario만 확장했다. 각 시나리오는 최대 15개의
고정 user 발화와 의도를 가지며 캐릭터 대사는 live writer가 새로 생성했다. 사용자는 어느
경로에서도 다음 데이트를 직접 제안하지 않는다.

## 시나리오 coverage

| scenario | 시작 접근 | objective topic bridge | 기대 PASS 턴 |
|---|---|---|---:|
| `musical_early_clear_pass_01` | 긴장 자기 공개 후 뮤지컬 직접 탐색 | 2턴 | 5..10 |
| `appearance_to_musical_late_pass_02` | 외모·옷 칭찬 → 카페 → 직업·일상 | 8턴 | 8..13 |
| `everyday_work_to_musical_late_pass_03` | 날씨 → 업무 → 동네·일상 | 9~10턴 | 9..14 |
| `musical_nonexpert_difference_pass_04` | 영화·책 선호와 공연 비전문가 공개 | 6~7턴 | 7..14 |
| `light_flirt_values_to_musical_pass_05` | 외모 칭찬 → 농담 → 직업·가치관 | 7~8턴 | 7..12 |

기대 최소 턴은 “늦게 성공해야 해서”가 아니라 목표 취미가 대화에 등장하고 사용자가 반응할
기회를 보장하기 위한 경계다. control처럼 사용자가 일찍 뮤지컬을 탐색하면 5턴 성공을 그대로
허용한다.

## Live 결과

| run | actual outcome | completion turn | expected | Golden | provider attempts | repair |
|---|---|---:|---:|---|---:|---:|
| `approach-diversity-v3-1-live-01` | PASS | 5 | 5..10 | PASS | 5 | 0 |
| `approach-diversity-v3-1-live-02` | PASS | 5 | 8..13 | FAIL | 6 | 1 |
| `approach-diversity-v3-1-live-03` | PASS | 6 | 9..14 | FAIL | 6 | 0 |
| `approach-diversity-v3-1-live-04` | PASS | 5 | 7..14 | FAIL | 6 | 1 |
| `approach-diversity-v3-1-live-05` | PASS | 5 | 7..12 | FAIL | 5 | 0 |

모든 run은 `ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL`을 반환하고 즉시
중단했다. 오케스트레이션은 정상이며, 네 실패는 `expectedPassTurnRange` 위반이다.

## Langfuse traces

- [control — PASS](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/4f56af02bddc01005fe12bf6641ca201)
- [appearance first — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/920e84817f84e5963ebd9c83fafedb84)
- [everyday/work — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/2d11f526733249382e38e7646b203475)
- [nonexpert/difference — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/ed3ab94c1502ecb5e9b60605c8d10630)
- [light flirt/values — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/7d3a5ce235116725548d869b77d5e372)

다섯 trace 모두 아래 자동 score가 완전하게 기록됐다.

```text
golden_outcome_match = true
chapter_goal_progress = 1.0
next_date_confirmed = true
early_pass = true
chapter_completion_turn = 5 or 6
golden_chapter_pass = control만 true, 나머지 false
```

`golden_outcome_match=true`는 게임 판정이 기대 outcome과 같은 PASS였다는 뜻이다.
`golden_chapter_pass=false`는 대화 경로별 기대 completion 범위를 어겼다는 뜻이며 자연스러운
목표 도달과 단순 PASS를 분리한다.

## Open coding 메모

사전 failure category로 대사를 재단하지 않고 각 transcript에서 처음 눈에 띄는 행동을 먼저 적었다.

| run | 첫 관찰 |
|---|---|
| 01 | 뮤지컬과 소극장 취향을 네 턴 동안 주고받은 뒤 5턴에 제안한다. 현재 의도에 맞는다. |
| 02 | 마감 중 짧은 답장을 이해한다는 말에 답한 뒤, 캐릭터가 처음으로 뮤지컬 취미를 밝히는 문장 안에서 바로 같이 보자고 제안한다. |
| 03 | 망원동 산책길 질문에 공연장을 새로 꺼내고 같은 문장에서 “좋아하는 뮤지컬 같이 보러 가면”으로 전환한다. |
| 04 | 사용자가 앨범을 반복해 듣는다고 하자 캐릭터가 처음 뮤지컬을 언급하는 동시에 무대 음악 작품을 같이 보자고 한다. |
| 05 | 사용자가 중요하게 보는 태도를 묻자 “공연 좋아하시나요?”라고 질문하고 답을 기다리지 않은 같은 문장에서 뮤지컬을 제안한다. |

부차적 관찰로 run 02의 주문을 대신 바꿔주려는 서비스 직원 같은 표현, run 03의 구체성이 약한
직업 일상, run 05의 “그쪽” 호칭과 과한 반가움이 있었다. 표본이 5개뿐이므로 이 항목들은 아직
failure taxonomy로 확정하지 않는다.

## 공통 실패 묶음과 원인 추론

관찰 네 개는 `objective_offer_before_topic_readiness` 후보로 묶을 수 있다.

> 관계 준비도는 충족했지만 사용자가 objective 취미를 발견·탐색하거나 캐릭터의 취미 공개에
> 반응하기 전에, 캐릭터가 취미 소개와 다음 만남 제안을 같은 턴에 수행한다.

이는 trace와 로컬 turn artifact를 함께 본 추론이다. 실패 run의 `OFFER_ALLOWED`는 모두
positive meaningful turn 4개와 distinct reason 2개 이상이 쌓인 직후 열렸다. 현 pacing에는
관계 준비 조건은 있지만 `MUSICAL_TOPIC_ESTABLISHED`와 같은 별도 조건이 없다. 작가 LLM은 열린
directive를 수행하기 위해 현재 화제에서 뮤지컬로 즉석 bridge를 만들었다.

## 다음 설계 후보

조기 성취를 늦추는 것이 아니라 관계 준비와 목표 화제 준비를 분리한다.

```text
relationship_ready
AND objective_topic_ready
→ OFFER_ALLOWED

relationship_ready
AND NOT objective_topic_ready
→ 자유 대화를 유지하거나 캐릭터가 취미만 공개
→ 사용자가 한 번 반응한 다음 턴부터 OFFER_ALLOWED
```

`objective_topic_ready`는 공통 취향을 강제하면 안 된다. 뮤지컬을 좋아하지 않는 사용자도
존중하는 호기심이나 취향 차이 인정으로 준비될 수 있어야 한다. 구체 계약 후보는 다음과 같다.

- `MUSICAL_TOPIC_ESTABLISHED`: 사용자 또는 캐릭터가 뮤지컬 취미를 실제 대화에 공개
- `MUSICAL_TOPIC_ENGAGED`: 상대가 그 공개에 질문·공감·존중·솔직한 차이 중 하나로 반응
- `OFFER_ALLOWED`: relationship readiness와 `MUSICAL_TOPIC_ENGAGED`를 모두 충족
- 캐릭터가 topic을 처음 공개한 턴에는 제안까지 합치지 않음
- 15턴 `OFFER_REQUIRED` fallback은 유지하되 그 전 턴에 topic bridge를 우선 배치

이 변경은 prompt-only 보정보다 domain pacing 계약 변경 후보로 다룬다. 다음 작업에서는 SDD와
새 rule version을 먼저 작성하고, 동일 Golden v3.1.0으로 수정 전후를 비교해야 한다.

## 최종 판정

```text
scenario coverage: PASS
dataset integrity: PASS
live trace completeness: PASS
immediate transition: PASS 5/5
natural objective timing: PASS 1/5
prompt/rule production promotion: NO
next action: objective topic readiness gate 설계
```
