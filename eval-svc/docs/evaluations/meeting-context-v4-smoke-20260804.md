# Meeting-context Golden v4 Live Smoke — 2026-08-04

## 결론

Golden v4.0.0의 대표 2개 live smoke는 모두 게임 outcome `PASS`였지만 Golden은 `0/2 PASS`였다.
두 context 모두 프롬프트에 정확히 주입됐고 objective path 판정도 정상 작동했다. 공통 실패는
`relationship_ready`만으로 `OFFER_ALLOWED`가 일찍 열려 캐릭터가 7턴에 뮤지컬 데이트를
제안한 것이다. 계획된 gate에 따라 나머지 8개 live run은 실행하지 않았다.

## 고정 설정

```text
dataset=core-first-meeting-chapter-golden 4.0.0
manifest=c6ea9516f3e69206a549eed319d23430f4236454a03feb81880ebf219b1a0c5d
prompt=core-dating-early-clear-v1
Langfuse prompt=relationship-quest/character-turn version 12
persona=han-seoyun-musical-r2
model=gemini-3.6-flash
reasoning effort=low
```

## 결과

| scenario | context | 기대 | 실제 | Golden | 핵심 실패 |
|---|---|---|---|---|---|
| `first_meeting_chance_weather_commute_pass_01` | 우연한 초면 | turn 14, 사용자 제안→조건부 수락 | turn 7, 캐릭터 선제 제안 | FAIL | completion turn·path·act 불일치 |
| `first_meeting_arranged_book_design_pass_04` | 소개팅 | turn 12~14, 캐릭터 선제 제안 | turn 7, 캐릭터 선제 제안 | FAIL | completion turn만 불일치 |

두 run 모두 `golden_outcome_match=true`, `next_date_confirmed=true`,
`chapter_goal_progress=1.0`, `golden_chapter_pass=false`였다. 두 번째 run은
`confirmation_path_match=true`, `character_objective_act_match=true`여서 v4의 경로 검증이
시점 검증과 독립적으로 동작함을 확인했다.

## 원인 관찰

우연한 초면 run은 5턴 종료 시 positive meaningful 4개와 서로 다른 reason 3개를 충족해 6턴부터
`OFFER_ALLOWED`가 됐다. 캐릭터는 6턴에 뮤지컬 취미를 처음 공개하고 7턴 사용자 음악 이야기 직후
데이트를 제안했다.

소개팅 run도 관계 evidence가 먼저 충족되자 7턴에 `OFFER_ALLOWED`가 활성화됐다. 사용자는 아직
책과 인물 선택에 관해 말하고 있었지만 캐릭터는 그 관점을 뮤지컬로 연결하면서 같은 대사에서
데이트까지 제안했다.

이는 context별 문제가 아니라 현재 `ObjectiveOfferPacingPolicy`가
`relationship_ready`만 확인하고 `MUSICAL_TOPIC_ESTABLISHED / MUSICAL_TOPIC_ENGAGED`를 확인하지
않는 공통 pacing 문제다. PRD 9.1.4와 SDD 01의 차기 topic-readiness 계약을 그대로 구현해야 한다.

## Langfuse·artifact 검증

- 우연한 초면 trace:
  `https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/043fca19fbd39035b26c33161cad7ead`
- 소개팅 trace:
  `https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/e5dc1eb7c1ae86d52690b2674a21793d`
- 모든 Generation은 Langfuse prompt version 12에 연결됐다.
- 우연한 초면 Generation 8개 전부 `CHANCE_ENCOUNTER` 사실을 포함하고 소개팅 사실은 포함하지 않았다.
- 소개팅 Generation 7개 전부 `ARRANGED_INTRODUCTION` 사실을 포함하고 우연한 초면 사실은 포함하지 않았다.
- 두 trace 모두 자동 score 8개와 config ID 연결을 API로 확인했다.
- 우연한 초면은 turn 4에서 `REASON_AXIS_NOT_ALLOWED` repair 1회가 있었고 성공했다.
- 우연한 초면 turn 5는 TTFT 55,559ms의 단발성 지연이 있었다. 나머지 13개 성공 턴의 TTFT는
  1,375~3,638ms였다. 표본이 작으므로 모델 속도 회귀로 일반화하지 않는다.

로컬 artifact:

```text
evaluation-runs/golden-v4-smoke-chance-user-20260804-01/
evaluation-runs/golden-v4-smoke-arranged-character-20260804-01/
```

## 다음 gate

1. versioned topic event와 ledger를 설계한다.
2. 캐릭터가 뮤지컬을 처음 공개한 턴에는 제안을 금지한다.
3. 이후 사용자 성공 턴의 질문·공감·존중하는 차이·솔직한 비전문가 반응으로
   `MUSICAL_TOPIC_ENGAGED`를 파생한다.
4. `relationship_ready AND objective_topic_ready`일 때만 1~14턴 offer directive를 연다.
5. 새 rule·prompt·evaluator version으로 같은 2개 smoke를 다시 실행한다.
6. 두 smoke가 기대 범위와 경로를 모두 통과한 뒤에만 나머지 8개를 실행한다.

사람 품질 score는 이번 자동 smoke에서 대신 입력하지 않았다. 사용자가 두 trace의 대사를 직접
검토한 뒤 `naturalness`, `persona_consistency`, `meeting_context_consistency`와 근거 comment를
기록한다.
