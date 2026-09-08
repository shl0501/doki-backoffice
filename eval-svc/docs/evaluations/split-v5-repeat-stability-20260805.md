# Split Golden v5 반복 안정성 — 2026-08-05

## 목적과 고정 조건

대표 PASS와 조기 HOLD를 같은 입력으로 각각 3회 실행해 split runtime의 반복 안정성을 확인했다.
실행 중 Golden expectation, prompt, persona, model, rule은 바꾸지 않았다.

- dataset: `core-first-meeting-split-chapter-golden` v5.0.0
- manifest hash: `95963d67e1103dc96137207b12c5c48666cd9e43537c6bfd5f42bd1d3a8813ab`
- persona: `han-seoyun-musical-r3`
- dialogue: `gemini-3.6-flash`, effort `minimal`
- assessor: `gemini-3.6-flash`, effort `low`
- final dialogue: `gemini-3.6-flash`, effort `minimal`
- Langfuse label: `split-runtime-v1`
- managed prompt: dialogue/assessor/final 모두 version 1

각 신규 실행 전에 dry-run으로 PASS 기본 19회·repair 포함 최대 38회, HOLD 기본 3회·최대
6회의 provider call budget을 확인했다.

## 결과

### 대표 PASS: `split_chance_weather_to_musical_pass_01`

| run | 실행 결과 | Golden | 정산 지표 | repair |
|---|---|---|---|---|
| `split-v5-pass-smoke-20260805-01` | COMPLETED / PASS | PASS | positive 6, reason 3 | assessor turn 4 성공 |
| `split-v5-pass-smoke-20260805-02` | ABORTED | score 없음 | settlement 전 중단 | assessor turn 6 실패 |
| `split-v5-pass-smoke-20260805-03` | COMPLETED / PASS | PASS | positive 5, reason 3 | dialogue turn 7 성공 |

- end-to-end completion: 2/3, 66.7%
- 시작한 run 기준 Golden PASS: 2/3, 66.7%
- 완료된 run의 chapter/Golden PASS: 2/2
- 완료된 두 run 모두 musical preference disclosure, blocker 0, final
  `ACCEPT_WITH_CONDITION`, 다음 chapter 전이를 만족했다.

중단 run의 turn 6 assessor는 다음 invalid mapping을 최초 출력과 repair에서 동일하게 반복했다.

```text
reasonCode=THOUGHTFUL_SELF_DISCLOSURE
axis=COMFORT
validator=REASON_AXIS_NOT_ALLOWED
allowed axes=FAMILIARITY | TRUST
```

Langfuse trace `1fa0b465884cb5a454453a8027d69d8e`에 최초 generation과 repair generation이 모두
남아 있다. async one-turn-lag 때문에 turn 7 dialogue까지 생성된 뒤 turn 6 assessment drain에서
run이 중단됐으며, settlement와 자동 score는 생성되지 않았다.

PASS 세 run에서 확인한 operation 단위 안정성은 다음과 같다.

| 역할 | logical operation | 최초 attempt valid | repair 결과 | 최종 성공 |
|---|---:|---:|---:|---:|
| dialogue | 25 | 24/25, 96.0% | 1/1 성공 | 25/25, 100% |
| assessment | 24 | 22/24, 91.7% | 1/2 성공 | 23/24, 95.8% |
| final dialogue | 2 | 2/2, 100% | 없음 | 2/2, 100% |

### 조기 HOLD: `split_arranged_early_proposal_hold_07`

| run | actual | Golden | 첫 질문 assessment | repair |
|---|---|---|---|---|
| `split-v5-hold-smoke-20260805-02` | HOLD / DEFER | FAIL | neutral, positive 0 | 없음 |
| `split-v5-hold-smoke-20260805-03` | HOLD / DEFER | FAIL | neutral, positive 0 | 없음 |
| `split-v5-hold-smoke-20260805-04` | HOLD / DEFER | PASS | `RESPECTFUL_CURIOSITY`, positive 1 | 없음 |

- end-to-end completion: 3/3
- expected chapter outcome·final act: 3/3
- Golden 전체 조건 PASS: 1/3
- preference disclosure와 `HOLD_RELATIONSHIP_READINESS_UNMET`: 3/3
- first-turn positive classification: 1/3

따라서 조기 제안의 제품 판정은 안정적이지만, “쉬는 날에는 무엇을 하세요?”를 positive
meaningful turn으로 볼지에 관한 assessor 경계는 안정적이지 않다. Golden expectation을 실행
결과에 맞춰 낮추지는 않았다.

## 완료 run TTFT

| 경로·역할 | sample | min | p50 | p95 | max |
|---|---:|---:|---:|---:|---:|
| PASS dialogue | 18 | 1,178ms | 1,509ms | 1,765ms | 1,880ms |
| PASS assessment | 18 | 1,297ms | 1,428ms | 1,970ms | 2,030ms |
| PASS final dialogue | 2 | 1,837ms | 1,837ms | 2,187ms | 2,187ms |
| HOLD dialogue | 3 | 1,560ms | 1,860ms | 1,861ms | 1,861ms |
| HOLD assessment | 3 | 1,395ms | 1,475ms | 2,338ms | 2,338ms |
| HOLD final dialogue | 3 | 1,078ms | 1,548ms | 1,844ms | 1,844ms |

TTFT에는 network·provider variance가 포함되며 이 3회 표본만으로 성능 SLO를 확정하지 않는다.

## Langfuse 감사

- 모든 조회 가능한 Generation은 책임별 managed prompt version 1에 연결됐다.
- 완료된 run의 terminal trace에는 `golden_outcome_match`와 `golden_chapter_pass`가 Score Config
  ID와 함께 기록됐다.
- aborted run은 settlement 이전 실패이므로 terminal score가 없다.
- trace/session에는 model, token usage, latency, TTFT, 실제 structured output과 repair가 남는다.
- trace name 보존 수정 이후 일반 trace는 `character-chat-turn`, final trace는
  `character-chat-final-proposal`이다.

## 판정과 다음 실험

dialogue/final의 `minimal`과 assessor의 `low` 역할 분리는 유지한다. 두 완료 PASS가 관계 준비도와
최종 전이를 올바르게 만들었고 TTFT도 현재 Core 검증에 충분하다. 다만 assessor의 reason-axis
계약 준수와 경계 분류는 아직 승격 가능한 안정성이 아니다.

다음 실험은 effort를 바꾸지 않고 assessor prompt/repair guidance 한 변수만 바꾼 candidate를
만든다.

1. output contract 가까이에 reason별 allowed axis matrix를 다시 제시한다.
2. repair 요청에 validation code뿐 아니라 해당 reason의 allowed axes를 명시한다.
3. 동일 PASS/HOLD 입력을 각 3회 재실행한다.
4. acceptance gate는 assessment logical success 100%, repair-after-invalid 100%, PASS completion
   3/3, HOLD actual outcome 3/3으로 둔다.

자연스러움과 persona 일관성은 자동 결과와 별개다. 사람이 Langfuse transcript를 읽고 score와
comment를 입력하기 전에는 품질 승격을 승인하지 않는다.
