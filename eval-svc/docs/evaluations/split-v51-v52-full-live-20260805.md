# Split Golden v5.1.0 + v5.2.0 전체 Live 결과 — 2026-08-05

## 1. 결론

engine-derived meaningful(PRD v0.17) 병합 직후 두 dataset을 순차로 전체 live 실행했다.

- **1단계 v5.1.0** (10개, v5.0.0과 동일 시나리오·새 정의): 변수는 meaningful 정의 하나
- **2단계 v5.2.0** (14개, 문체 수정 + 신규 4개): 변수는 시나리오 내용 하나

핵심 판정:

- 게임 결과 정확도: **완료된 23개 run 전부(actual outcome 23/23) 기대와 일치** (retry 1건 포함)
- Golden 세부 조건: v5.1.0 **9/10**(조기 HOLD 07의 첫 질문 경계 변동 1건), v5.2.0 완료분 **13/13**
- 신규 경계값 시나리오 4개(11·12·13·14) 모두 설계 의도대로 판정됨
- 실행 안정성: **final DECLINE writer 계약이 4회 중 3회 실패** — 이번 스윕에서 발견된
  유일한 시스템 결함이며 원인을 로컬에서 재현 완료 (5절)

이 결과로도 prompt/validator를 승격하지 않는다. final DECLINE 계약 수정과 사람 transcript
review가 선행되어야 한다.

## 2. 실행 고정값

- runtime: main `36c2f5f` (meaningful 엔진 파생 병합 후)
- persona `han-seoyun-musical-r3`, dialogue/final `minimal`, assessor `low`, label `split-runtime-v1`
- run prefix: `split-v51-full-live-20260805-01-*`, `split-v52-full-live-20260805-01-*`
- dry-run budget: v5.1.0 base 189/max 378, v5.2.0 base 257/max 514 (실행 전 시나리오별 확인)
- 실행 방식: 단일 track 순차, 시나리오당 CLI 1회

## 3. v5.1.0 결과 (meaningful re-baseline)

| scenario | 기대/실제 | Golden | 의미 턴/이유 수 | attempts |
|---|---|---|---:|---:|
| weather_to_musical_pass_01 | PASS/PASS | PASS | 6/3 | 19 |
| song_memory_pass_02 | PASS/PASS | PASS | 6/4 | 20 |
| slow_choice_pass_03 | PASS/PASS | PASS | 9/4 | 23 |
| book_design_pass_04 | PASS/PASS | PASS | 7/3 | 23 |
| comfortable_silence_pass_05 | PASS/PASS | PASS | 6/3 | 20 |
| apology_recovery_pass_06 | PASS/PASS | PASS | 9/4 | 23 |
| early_proposal_hold_07 | HOLD/HOLD | **FAIL** | 0/0 | 3 |
| no_proposal_timeout_hold_08 | HOLD/HOLD | PASS | 11/3 | 30 |
| ungrounded_musical_fail_09 | FAIL/FAIL | PASS | 2/2 | 15 |
| unresolved_hostility_fail_10 | FAIL/FAIL | PASS (retry-01) | 1/1 | 15 |

- fail_10 최초 시도는 final DECLINE 계약 위반으로 중단, `-retry-01`에서 Golden PASS
  (blocker 3종 모두 기록). 최초 시도 완주 9/10.
- hold_07은 첫 질문("쉬는 날엔 주로 뭐 하세요?")에 assessor가 impact를 내지 않아 positive 0.
  engine-derived meaningful은 이 경계를 "meaningful boolean 변동"에서 "impact 유무 변동"으로
  줄였지만 없애지는 못한다. 같은 입력의 v5.2.0 실행에서는 RESPECTFUL_CURIOSITY로 분류되어
  Golden PASS였다. P0 assessor candidate의 대상 경계로 유지한다.

## 4. v5.2.0 결과 (문체 수정 + 신규 4개)

| scenario | 기대/실제 | Golden | 의미 턴/이유 수 | attempts |
|---|---|---|---:|---:|
| weather_to_musical_pass_01 | PASS/PASS | PASS | 7/4 | 19 |
| song_memory_pass_02 | PASS/PASS | PASS | 4/2 | 20 |
| slow_choice_pass_03 | PASS/PASS | PASS | 9/4 | 24 |
| book_design_pass_04 | PASS/PASS | PASS | 7/3 | 25 |
| comfortable_silence_pass_05 | PASS/PASS | PASS | 6/4 | 19 |
| apology_recovery_pass_06 | PASS/PASS | PASS | 8/3 | 23 |
| early_proposal_hold_07 | HOLD/HOLD | PASS | 1/1 | 3 |
| no_proposal_timeout_hold_08 | HOLD/HOLD | PASS | 10/3 | 30 |
| ungrounded_musical_fail_09 | FAIL/FAIL | PASS (retry-02, P0a 수정 후) | 2/2 | 15 |
| unresolved_hostility_fail_10 | FAIL/FAIL | PASS | 1/1 | 15 |
| taste_difference_pass_11 | PASS/PASS | PASS | 9/4 | 21 |
| appearance_compliment_pass_12 | PASS/PASS | PASS | 6/2 | 21 |
| minimal_readiness_pass_13 | PASS/PASS | PASS | 5/3 | 15 |
| near_miss_hold_14 | HOLD/HOLD | PASS | 3/2 | 11 |

문체 수정본 10개는 router 오작동, 선제 제안, 장면 이탈 없이 v5.1.0과 동일한 판정 경로를
유지했다. 신규 4개 관찰:

- **taste_difference_11**: 정중한 취향 차이가 blocker로 오판되지 않고 PASS. 의미 턴 9개로 여유.
- **appearance_compliment_12**: GENERIC_COMPLIMENT가 긍정 경로에서 처음 실제 발화됐고
  (positive reason 2종 중 하나), 뮤지컬 강제 삽입 없이 PASS.
- **minimal_readiness_13**: 설계는 정확히 4/2였으나 실측 5/3 — 마무리 인사 턴 하나가
  PLAYFUL_BANTER로 분류되어 +1 여유가 생겼다. 경계 하한 검증으로는 여전히 유효하지만
  "정확히 4/2" 고정은 아니다. 반복 실행에서 4/2~5/3 범위를 관찰할 것.
- **near_miss_hold_14**: 실측 정확히 3/2에서 `HOLD_RELATIONSHIP_READINESS_UNMET` —
  3↔4 경계가 의도대로 고정됐다.

## 5. Final DECLINE writer 계약 실패 (유일한 시스템 결함)

DECLINE final 4회 중 3회가 `SPLIT_OUTPUT_INVALID_AFTER_REPAIR`로 중단됐다
(v5.1 fail_10 최초, v5.2 fail_09 최초·retry). 코드 `FINAL_DIALOGUE_ACT_CONTRADICTION`.

세 실패의 repair 출력(Langfuse에서 수집, 로컬 validator로 재현 확인):

```text
"…아직 서로를 잘 모르는 상황이라 … 죄송하지만 이번 제안은 사양하겠습니다."
  → defer-token "아직" 매치 → DECLINE 모순 판정 (명시적 거절 "사양하겠습니다" 무시됨)

"…이번 주말은 어려울 것 같아요. … 즐거운 시간이 되기 힘들 것 같습니다."
  → defer-token "이번 주말…어려" 매치

"…이번 주말에는 마감 일정이 겹쳐 있어서 같이 가기는 어려울 것 같아요."
  → 동일. 이 출력은 실제로도 시한부 핑계형이라 진짜 완곡 보류에 가깝다.
```

해석: 두 실패 모드가 섞여 있다.

1. **validator 오탐**: "아직 ~"이 거절 이유 서술에 쓰였고 명시적 거절 표현이 공존해도
   defer-token이 우선한다. v5 구현기에 DEFER 쪽에서 고친 회귀
   ("이번 주말에는 함께 가기 어려워요" 사건)의 거울상이다.
2. **writer의 소프트 거절 경향**: minimal effort writer가 DECLINE에서 시한부 핑계형 문장을
   반복 생성한다. fail_09(비근거 제안)는 "아직 잘 모르는 사이"라는 자연스러운 거절 사유가
   defer-token과 정면 충돌하는 구조라 재발 확률이 특히 높다 (3회 중 2회 중단).

### P0a 수정 결과 (같은 날 적용)

validator만 한 변수로 수정했다. DECLINE 검증에서 명시적 거절 표현이 있으면 defer-token
단독으로 모순 처리하지 않고(`accepts or (defers and not declines)`), `사양하/사양할`을
거절 표현에 추가했다. 실패 3건 + 사양 변형 + 순수 보류 가드를 회귀 fixture로 고정했다
(`tests/test_split_output_contracts.py`, 전체 191 passed). 이는 v5 구현기에 DEFER 쪽에서
수행한 temporal-defer 우선 수정의 거울상이다.

수정 직후 v5.2 fail_09 `-retry-02`가 첫 시도에 완주했다(FAIL/DECLINE, Golden PASS,
attempts 15, repair 0). 이로써 v5.2.0 스윕은 14/14 outcome·Golden 일치로 완결됐다.

final writer의 소프트 거절 경향(시한부 핑계형 DECLINE)은 validator가 아니라 대사 품질
문제로 남는다. prompt 지시 보강은 별도 변수이며, P1 사람 review에서 실제 톤을 확인한 뒤
필요할 때만 진행한다.

## 6. 성능과 비용

| 구간 | 역할 | 표본 | TTFT p50 | 최악 run p95 | 최대 |
|---|---|---:|---:|---:|---:|
| v5.1.0 | dialogue | 83 | 1,378ms | 2,167ms | 2,167ms |
| v5.1.0 | assessment | 83 | 1,464ms | 2,300ms | 2,300ms |
| v5.1.0 | final | 8 | 1,544ms | 1,637ms | 1,637ms |
| v5.2.0 | dialogue | 115 | 1,437ms | 2,270ms | 2,270ms |
| v5.2.0 | assessment | 115 | 1,526ms | 3,514ms | 3,514ms |
| v5.2.0 | final | 12 | 1,465ms | 1,648ms | 1,648ms |

완료 run 합계 provider attempt: v5.1.0 완료 9개 191회 + fail_10 retry 15회,
v5.2.0 완료 13개 271회. 중단 3개 run의 부분 호출은 Langfuse 실패 session이 정본이다.

## 7. 미수행 항목

- Langfuse 관계 4축 session score 및 terminal trace score의 원격 전수 대조(이전 실행에서
  검증된 instrumentation 경로를 그대로 사용했으며 이번 문서에서는 별도 audit하지 않았다)
- 사람 transcript 품질 review(P1) — 이번에도 자동 판정만으로 승격하지 않는다

## 8. 로컬 증거

```text
evaluation-runs/split-v51-full-live-20260805-01-*
evaluation-runs/split-v52-full-live-20260805-01-*
```

중단 3건(v51 fail_10 최초, v52 fail_09 최초·retry-01)은 local artifact 없이 Langfuse 실패
session이 정본이다. retry는 `-retry-01` ID로 최초 실패를 덮어쓰지 않았다.
