# Assessor v3 A/B — 3챕터 전체 회귀 게이트 (2026-08-11)

- 구성: **후보** = r5 + v3 어휘(`--arm candidate --assessor-vocabulary v3`, label
  `split-assessor-v3-candidate`) 38판(ch1 14 + ch2 12 + ch3 12, fd01은 스모크
  `v3smoke-fd01-20260811` 재활용). **baseline** = r5 + v2 어휘 24판(ch2·ch3 PASS 12는
  2026-08-10 스윕 재활용, non-PASS 12는 당일 실행 `r5base-*`). ch1 baseline은 r4 기록
  (v5.3.0 14/14) 간접 비교 — 후보가 이탈했다면 lazy 실행 예정이었으나 불필요했다.
- 예산: dry-run 합산 49판 base 978/상한 1,956. 실사용 **1,006 attempts**(repair 28).
  완주 49/49 — 중단은 baseline yj11의 전송 오류 1건뿐(수동 재실행 `r5base-yj11-manual`
  완주, 판정 데이터 무손실).
- 드라이버 규율: **완주된 Golden 이탈은 재시도하지 않는다**(첫 시도 = 표본). 재시도는
  미완주(중단)에만.

## 1. 결과 총괄

| 세트 | outcome 일치 | Golden | repairs |
| --- | --- | --- | --- |
| 후보 v3 ch1 (14) | **14/14** | 13/14 | 4 |
| 후보 v3 ch2 (12) | 10/12 | 10/12 | 16 |
| 후보 v3 ch3 (12) | 11/12 | 11/12 | 3 |
| baseline v2 ch2·ch3 non-PASS (12) | 10/12 | 10/12 | 7 |
| baseline v2 ch2·ch3 PASS (스윕 12, 첫 시도) | 12/12 | 10/12 | 15 |

## 2. 이탈 분석 — 어휘 귀속은 1건뿐

**개시 변동 클래스(`FAIL_*_NOT_DISCLOSED`) — 양 arm 공통, 어휘 무관 (5건)**:
후보 fd04·fd05(호감 공개 미발화)·yj08(취약 공개 미발화) 3건, baseline yj07 1건,
스윕 첫 시도 fd04·yj06 2건. 사용자측 readiness와 무관하게 캐릭터측 공개가 그 판에서
안 나오는 확률 클래스로, 후보 3/38(8%) vs baseline 계열 3/24(13%) — **v3가 이 클래스를
늘리지 않는다**. 통제는 계획대로 4단계(HOLD 결말·개시 조건 설계)에서.

**envelope 문제 재확인 (baseline, 1건)**: fd10(low_engagement HOLD 대본)이 v2에서
PASS로 넘침(5/4·5종 충족) — Phase D에서 문서화된 hold_10 systematic 클래스의 r5 재현.
흥미롭게도 **v3에서는 같은 대본이 HOLD로 복원**됐다(엄격화가 경계 대본을 설계 의도로
되돌림).

**어휘 귀속 이탈 (후보, 1건 — 이번 A/B의 핵심 관찰)**: ch1 hold_07(조기 제안 HOLD).
outcome은 HOLD로 정확하나 meaningful **0/사유 0종**으로 envelope 하한(최소 1/1)을
하회해 Golden FAIL. v2 계열에서는 이 대본의 소소한 긍정 턴이 1+ 잡혀 왔다(스윕·역사
기록 안정). 재분류 실험의 ch3 t8("안주도 먹어" credit 소실)과 같은 방향 —
**v3의 무변화 규칙 강화가 얕은 협조·배려 발화를 무변화로 깎는 경향**의 두 번째 실측.
난이도 설계상 의도된 엄격화(실수 비용·과대 credit 억제)와 과소 credit 사이의 경계
판정은 사람 리뷰 캘리브레이션의 1순위 안건이다.

## 3. 신규 어휘 발화 (후보 38판 정산 사유 합산)

`FLIRTATIOUS_TENSION` **12회**, `BOUNDARY_RESPECT` **6회**, `SINCERE_COMPLIMENT` **5회**
— 3개 신규 긍정 코드 전부 자연 발화. `GENERIC_COMPLIMENT`는 6회(v2 스윕)→**1회**로
SINCERE로 대체됨. 부정 2종(AWKWARD_OVERSTEP·DISENGAGED_RESPONSE)은 summary 레벨
(긍정 사유 목록)에서 관측 불가 — 발화 여부는 transcript/trace 레벨 확인이 필요하며
사람 리뷰 표본에 포함할 것.

## 4. 유효성

- repairs: 후보 23/38판(판당 0.6) vs baseline 22/24판(판당 0.9) — ch2 집중(16회)은
  v2 스윕(6판 13회, 판당 2.2)보다 오히려 낮음. **v3 유효성은 v2 동급 이상**.
- 중단 0(전송 오류 1건 제외), invalid-after-repair 0.

## 5. 판정 (스펙 §5 회귀 게이트 기준)

1. outcome·Golden 일치율 baseline 동등 이상 — **충족** (어휘 귀속 이탈 1건은 outcome
   정확·envelope 하한 문제이고, baseline도 자체 이탈 1건 보유).
2. 기존 PASS 대본이 신규 부정 어휘로 깨지지 않음 — **충족** (PASS 이탈은 전부 개시
   변동 클래스).
3. 유효성 v2 동급 — **충족**.

**회귀 게이트 통과.** 승격 전 잔여 게이트: ① 사람 리뷰 캘리브레이션(신규 사유 걸린 턴
전수 + hold_07/ch3-t8 credit 소실 클래스 + 부정 어휘 transcript 확인), ② 자유 플레이
표적 검증 확대(재분류 6턴은 완료 — `docs/evaluations/assessor-v3-smoke-reclass-20260811.md`).

## 6. 재현 정보

- 후보: `evaluation-runs/v3ab-*-20260811` 37 + `v3smoke-fd01-20260811`
- baseline 보충: `evaluation-runs/r5base-*-20260811` (yj11은 `-manual`)
- 스윕 baseline: main 체크아웃 `evaluation-runs/r5sweep-*-20260810`
- Langfuse: 동명 session·terminal trace, label `split-assessor-v3-candidate`
- branch `feat/assessor-v3-reason-rebalance`, 드라이버는 세션 스크래치(비보존)
