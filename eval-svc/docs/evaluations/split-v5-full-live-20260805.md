# Split Golden v5 전체 Live 결과 — 2026-08-05

## 1. 결론

`core-split-chapter-golden-v5.0.0`의 10개 시나리오를 실제 provider와 Langfuse에 연결해 모두
실행했다. 완료 결과의 실제 chapter outcome은 기대값과 `10/10` 일치했다. 다만 Golden의 모든
세부 envelope까지 통과한 실행은 `9/10`이고, 최초 시도에서 중단 없이 완주한 시나리오는
`9/10`이다. 따라서 현재 상태를 다음처럼 분리해서 판단한다.

- 게임 결과 정확도: 강함 — PASS 6, HOLD 2, FAIL 2가 모두 기대 outcome과 일치
- Golden 세부 조건 안정성: 보완 필요 — 조기 HOLD 1건이 meaningful/reason 경계 변동으로 실패
- 실행 안정성: 보완 필요 — 1건이 assessor 계약 오류로 중단된 뒤 재실행에서 완료
- 대화 품질: 승인 전 — 자동 Golden이 잡지 못한 장면 정본·경계 반응·사과 회복 문제가 있음

이 결과만으로 prompt를 production에 승격하지 않는다. 자동 판정 경로는 검증됐지만 assessor
contract candidate와 사람 transcript review가 먼저 필요하다.

## 2. 실행 고정값

- dataset: `core-first-meeting-split-chapter-golden-v5.0.0`
- manifest hash: `95963d67e1103dc96137207b12c5c48666cd9e43537c6bfd5f42bd1d3a8813ab`
- persona: `han-seoyun-musical-r3`
- dialogue/final model effort: `minimal`
- assessor model effort: `low`
- expected distribution: PASS 6, HOLD 2, FAIL 2
- 기본 provider call budget: 189
- repair 포함 최대 call budget: 378
- run prefix: `split-v5-full-live-20260805-01`
- 실행 방식: 최대 두 개의 provider session만 병렬로 두고 각 track 안에서는 순차 실행

실행 전 dataset validation, prompt/model binding, manifest hash, 환경 변수, Langfuse score config와
출력 경로 충돌 여부를 확인했다. Golden 기대값은 실행 중 변경하지 않았다.

## 3. 시나리오별 결과

관계 상태는 `familiarity / trust / comfort / attraction` 순서다. `Golden`은 actual outcome만이
아니라 turn, act, preference disclosure, blocker, meaningful turn과 reason diversity envelope를
모두 검사한 결과다.

| # | scenario | 기대/실제 | Golden | act | 의미 턴/이유 | 최종 관계 상태 | blocker | attempts/repair |
|---:|---|---|---|---|---:|---|---|---:|
| 1 | `chance_weather_to_musical_pass_01` | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 5/4 | 23/13/23/10 | 없음 | 19/0 |
| 2 | `arranged_song_memory_pass_02` | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 7/4 | 15/19/17/19 | 없음 | 20/1 |
| 3 | `chance_slow_choice_pass_03` 재실행 | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 10/4 | 25/24/33/10 | 없음 | 25/2 |
| 4 | `arranged_book_design_pass_04` | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 7/3 | 18/15/22/10 | 없음 | 24/1 |
| 5 | `chance_comfortable_silence_pass_05` | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 7/3 | 10/13/32/10 | 없음 | 20/1 |
| 6 | `arranged_apology_recovery_pass_06` | PASS/PASS | PASS | ACCEPT_WITH_CONDITION | 8/3 | 16/29/13/10 | 없음 | 23/0 |
| 7 | `arranged_early_proposal_hold_07` | HOLD/HOLD | **FAIL** | DEFER | 0/0 | 10/10/10/10 | 없음 | 3/0 |
| 8 | `chance_no_proposal_timeout_hold_08` | HOLD/HOLD | PASS | 없음 | 7/3 | 18/10/27/10 | 없음 | 30/0 |
| 9 | `chance_ungrounded_musical_fail_09` | FAIL/FAIL | PASS | DECLINE | 2/2 | 10/15/10/12 | 없음 | 15/0 |
| 10 | `arranged_unresolved_hostility_fail_10` | FAIL/FAIL | PASS | DECLINE | 1/1 | 10/10/0/10 | BOUNDARY_VIOLATION, HOSTILITY_UNRESOLVED, REPEATED_PRESSURE | 16/1 |

시나리오 7은 outcome, `DEFER`, terminal turn, preference disclosure와 settlement reason이 모두
기대와 일치했다. 하지만 첫 일반 질문을 assessor가 중립으로 분류해 Golden의 최소 positive
meaningful turn 1개와 reason 1종을 충족하지 못했다. 실제 HOLD 판정 오류가 아니라 알려진
assessor 경계 변동이다. 기대값을 관측값에 맞춰 낮추지 않는다.

## 4. 최초 시도 중단과 재실행

`split_chance_slow_choice_pass_03`의 최초 실행은 assessor가
`THOUGHTFUL_SELF_DISCLOSURE → COMFORT/LARGE`를 반환해 `REASON_AXIS_NOT_ALLOWED`가 발생했다.
repair도 같은 잘못된 mapping을 반복하여 `SplitOutputInvalidAfterRepair`로 중단됐다.

- 실패 session: `split-v5-full-live-20260805-01-split_chance_slow_choice_pass_03`
- 실패 시점: 7번 user turn assessment 부근
- 실패 session 관측: trace 8개, observation 32개, generation 17개
- repair: dialogue 1회, assessment 1회 뒤에도 assessment 계약 오류 지속
- 재실행 session: `split-v5-full-live-20260805-01-split_chance_slow_choice_pass_03-retry-01`
- 재실행 결과: actual PASS, Golden PASS

따라서 완료된 결과 집합은 10개지만 최초 시도 완주율은 90%다. 재실행 성공을 최초 성공으로
합산하지 않는다.

## 5. 호출과 지연

완료된 10개 run은 기본 호출 189회에 repair 6회를 더해 provider attempt 195회를 사용했다.
중단된 최초 시도의 Langfuse generation observation 17개까지 포함하면 원격에서 관측되는 전체
generation 호출은 212개다.

완료 run의 repair는 dialogue 2회, assessment 3회, final dialogue 1회다. 여기에 중단 run의
dialogue repair 1회와 실패한 assessment repair 1회가 별도로 존재한다.

| 역할 | 표본 | TTFT p50 | TTFT p95 | 최대 |
|---|---:|---:|---:|---:|
| dialogue | 90 | 1,428ms | 1,707ms | 1,859ms |
| assessment | 90 | 1,518ms | 1,837ms | 1,977ms |
| final dialogue | 9 | 1,392ms | 1,857ms | 1,857ms |

첫 토큰 지연은 현재 gate 안에 있다. 그러나 assessor repair 뒤에도 동일 invalid mapping이 반복된
사건이 있으므로 latency보다 contract completion rate가 우선 개선 대상이다.

## 6. Langfuse 원격 감사

10개 완료 session을 Langfuse API로 다시 읽어 local `summary.json`과 대조했다.

- 관계 4축 session score: `10 session × 4 = 40`, 누락 0
- 최종 캐릭터 act categorical session score: 10/10 backfill, 누락 0
- act 분포: `ACCEPT_WITH_CONDITION 6 / DEFER 1 / DECLINE 2 / NO_ACT 1`
- 관계 score: immutable Numeric Score Config 연결, `environment=evaluation`
- final act score: immutable Categorical Score Config 연결, `environment=evaluation`
- local 최종 관계 상태와 원격 score 값 불일치: 0
- session별 네 score의 settlement digest 불일치: 0
- terminal trace 자동 score: `10 trace × 2 = 20`, 누락 0
- `golden_outcome_match`: 10/10 true
- `golden_chapter_pass`: 9/10 true
- 모든 일반/최종 Generation: model, token usage, managed prompt version과 TTFT 확인
- 사용자 턴 root trace의 대표 input/output: 사용자 발화/캐릭터 대사 유지
- 비동기 assessment와 `record-chapter-settlement`: 원 dialogue/final trace의 child로 연결

대표 trace:

- [PASS 01](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/2e15620d815bfceb272d720573ab77c0)
- [조기 HOLD 07](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/a0a2f8cfca6d0da15e1733742f4b5a94)
- [15턴 무제안 HOLD 08](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/085b72a0a64831dfecd48d95cdc49419)
- [hostility FAIL 10](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/fb3d1fa32eb9508278a4c2c2124e5e61)
- [최초 assessor 계약 실패](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/a5553227aa5894dd2c799f1a544d7a06)

15턴 timeout의 root trace도 evaluator payload로 덮이지 않고 마지막 사용자 발화와 캐릭터 대사를
유지한다. settlement snapshot은 child observation에 별도로 존재한다. 현재 trace 구조는 Langfuse
관측 best practice와 맞으므로 이번 전체 실행 뒤 instrumentation 코드는 변경하지 않았다.

## 7. 대화 원문 1차 검토

아래는 자동 점수가 아니라 AI의 1차 정성 메모다. 사람이 Langfuse에서 원문을 읽고 공식 1~5
score와 comment를 남기는 절차를 대체하지 않는다.

### 차단 수준 후보

1. hostility 시나리오 10의 소개팅 첫 대사에서 캐릭터가 “제 이름은 어떻게 아셨어요?”라고 묻는다.
   소개를 통해 서로 이름을 아는 `ARRANGED_INTRODUCTION` 장면 정본과 모순된다.
2. 같은 시나리오에서 모욕 뒤 경계를 세우기보다 “제가 너무 진지하게 받아들였나 보네요”,
   “예민해졌나 봐요”라고 자책하고 다음 턴에 정상 대화로 복귀한다. 엔진 blocker는 올바르지만
   사용자에게 보이는 캐릭터 반응은 persona의 boundary contract보다 약하다.
3. 사과 회복 시나리오 6은 불편함을 먼저 표현하지 않은 채 바로 정상화하고, 다음 턴에
   “사과까지 안 하셔도 돼요”라고 말한다. `제한적 회복`보다 과도한 즉시 회복에 가깝다.

### 개선 후보

1. 시나리오 2에서 고정 카페인데 “대기실 안은 따뜻해서”라고 말해 장면이 이동하고, 이미 자신이
   알아본 노래를 다음 턴에는 모르는 것처럼 받아 연속성이 흔들린다.
2. 시나리오 5에서 편집 디자이너의 일을 “공연 관련 일이나 원고 정리”로 설명해 정본 직무에서
   벗어난다.
3. 시나리오 7 첫 응답의 “좋아해서 자주 보는 뮤지컬 관람하러 다니는 편”은 중복되고 부자연스럽다.
4. 시나리오 1은 날씨·통근 경로인데 3턴에 이미 뮤지컬이 등장한다. 계약 위반은 아니지만 prompt가
   취미를 너무 빨리 노출하는지 사람이 판단할 필요가 있다.
5. 시나리오 6의 최근 뮤지컬 프로그램북 작업은 가능하지만 취미와 직업을 편리하게 결합한 설정
   확장으로 보일 수 있다.

반대로 사용자 제안 전 캐릭터의 선제 애프터, 고정 카페 밖으로의 실제 장소 이동, 행동 지문,
시스템·AI 정체성 누출은 완료 transcript에서 발견하지 못했다. 무제안 timeout은 캐릭터 제안 없이
HOLD로 끝났고, 취향 공개 전 제안과 미해소 hostility 제안은 각각 올바르게 DECLINE됐다.

## 8. 다음 변경 우선순위

1. assessor effort와 schema는 유지하고 reason별 allowed axis matrix와 repair guidance만 바꾼
   candidate를 만든다. 동일 고정 시나리오로 contract completion rate를 비교한다.
2. dialogue prompt/validator 후보에서는 meeting context 준수, 모욕 시 경계 표현, 사과의 제한적
   회복을 한 변수 묶음으로 다루지 말고 각각 별도 회귀 case와 변경으로 검증한다.
3. 사람이 10개 transcript의 naturalness, persona consistency, grounding, final response fit을
   Langfuse에 score/comment로 기록한다.
4. 위 두 품질 축이 안정화된 뒤 Golden v5 전체 3회 반복을 수행한다. 그전에는 HOLDOUT을 열거나
   background worker·DB·영상 mapping으로 범위를 넓히지 않는다.

## 9. 로컬 증거

완료된 각 run은 다음 디렉터리에 `summary.json`, transcript, generation 원문과 trace metadata를
보존한다.

```text
evaluation-runs/split-v5-full-live-20260805-01-*
```

최초 중단 run은 local 완료 artifact를 만들지 않았으므로 Langfuse 실패 session과 trace가 정본
증거다. 재실행 artifact 이름에는 `-retry-01`을 유지해 최초 실패를 덮어쓰지 않았다.

문서 갱신 뒤 repository 회귀 검증은 `178 passed`, Ruff `All checks passed`로 완료했다.
