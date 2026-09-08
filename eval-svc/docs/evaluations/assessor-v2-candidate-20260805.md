# Assessor v2 Candidate 결과 — 2026-08-05

## 후보 정의 (P0)

effort와 schema는 유지하고 다음 묶음을 한 candidate로 검증했다.

1. `first-meeting-turn-assessor-v2`: `[CURRENT_COMMITTED_TURN]` 메시지에
   `[REASON_AXIS_MATRIX]`를 추가. matrix는 `RelationshipRuleSet.bootstrap()`에서 결정론적으로
   파생하며 reason별 허용 축과 금지 축을 명시한다. v1이 기본값이라 dataset pin은 유효하다.
2. `REASON_AXIS_NOT_ALLOWED` 검증 메시지에 reason과 허용 축을 명시.
3. repair 요청에 위반 코드 외에 위치·원인(`$.impacts[0].axis: …`)을 포함 (전 역할 공통).
4. CLI `--assessor-prompt-version`, Langfuse candidate label `split-assessor-v2-candidate`
   (원격 assessor version 2, digest 일치).

## 실행

- dataset v5.1.0, 대표 PASS(`weather_to_musical_pass_01`) ×3, 조기 HOLD(`early_proposal_hold_07`) ×3
- run prefix `split-assessor-v2-cand-20260805-{01..03}`, dialogue/final은 기존 v1 그대로

## 결과 vs baseline

| 지표 | baseline (v1, 8/4~8/5) | candidate (v2) |
|---|---|---|
| assessment 최초 시도 유효 | 91.7% (22/24) | **100% (30/30)** |
| assessment repair | 3회 중 1회 실패 반복 | **0회 필요** |
| invalid axis mapping 중단 | 2건 | **0건** |
| HOLD actual outcome | 3/3 | 3/3 |
| hold_07 첫 질문 positive 분류 | 2/6 | **3/3** |
| PASS Golden | 2/3 | 3/3 (완주 기준) |
| PASS 최초 시도 완주 | 2/3 | 2/3 |

candidate의 유일한 중단(rep-01 PASS)은 **dialogue writer의 repair 실패**로, assessor와 무관한
기존 클래스다(`-retry-01` 재실행은 repair 0회로 완주). 단, 강화된 repair 문구는 전 역할
공통이므로 dialogue repair 실패 1건이 후보 번들 아래에서 발생했다는 사실은 기록해 둔다
(표본 1, 원인 미귀속).

acceptance gate 판정: assessment logical success 100% ✓, repair-after-invalid N/A(invalid 자체가
0) ✓, HOLD actual 3/3 ✓, PASS completion은 assessor 외 원인으로 최초 시도 2/3.

부수 관찰: matrix를 출력 직전에 두자 지금까지 2/6이던 첫 질문 positive 분류가 3/3이 됐다.
reason 목록의 재노출이 경계 분류까지 안정화한 것으로 보이나 표본이 작으므로 P2 전체 반복에서
재확인한다.

## 다음

- 승격(기본값 v1→v2 전환)은 prompt version 상수 변경이라 dataset promptVersions pin 재발급
  (v5.1.x/v5.2.x)이 필요하다. P2 전체 3회 반복을 candidate로 먼저 수행한 뒤 승격을 결정한다.
- P1 사람 transcript review가 다음 순서다. 축 궤적 타당성 항목을 함께 채점한다.
- 축 매핑의 엔진 이관(assessor는 reason만, 축 배분은 엔진)은 P0 후속 설계 후보로 남긴다.
