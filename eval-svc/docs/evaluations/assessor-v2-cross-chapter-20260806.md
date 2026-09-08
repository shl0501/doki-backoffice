# Assessor v2 — 챕터 교차 전체 검증 (2026-08-06)

- 실행일: 2026-08-06 (Phase D 완료 직후, 같은 작업 트리)
- 변수: assessor prompt **하나만** 교체. 대사/최종 writer, persona(r4), model config, dataset은
  당일 오전 v1 스윕과 동일.
  - ch1: `first-meeting-turn-assessor-v2`(기존 P0 candidate, near-output REASON_AXIS_MATRIX)
    — label `split-assessor-v2-r4`
  - ch2: `first-date-turn-assessor-v2`(신규 candidate) — label `first-date-assessor-v2-candidate`
- baseline: 같은 날 오전의 v1 스윕(`phase-d-ch1-v53-ch2-v02-live-20260806.md`)

## ch2 candidate의 내용 (v1 대비 diff 2줄)

Phase D live가 실증한 과대 credit 2클래스만 `[RELATIONSHIP_EVIDENCE]`에 무변화로 명시:

1. 좌석·시간·주차·동선·입장 확인 같은 **장면 운영 질문**과 의례적 안부는
   RESPECTFUL_CURIOSITY가 아니라 무변화.
2. 공연·무대에 대한 **같은 계열의 들뜬 감탄 반복**은 첫 한 건만 impact, 상대를 향한
   질문·자기 공개로 확장될 때만 새 impact.

그 외 wire는 v1과 동일(행렬 포함). ch1 v2는 기존 candidate 그대로다.

## 결과 요약

| 축 | v1 (당일 오전) | v2 (이번) |
|---|---|---|
| ch1 outcome/Golden | 14/14 · 14/14 | **14/14 · 14/14** (동급 유지) |
| ch2 outcome | 9/12 | **11/12** (hold_10만 잔존) |
| ch2 Golden | 9/12 | 10/12 (hold_10 + fail_11 blocker 라벨) |
| ch2 hold_08 (systematic 이탈) | HOLD→PASS 2/2 재현 | **HOLD/HOLD 해소** (m/r 4/2 → 1/1) |
| ch2 hold_10 readiness 절반 | 5/3~7/4 과대 credit | **3/2로 설계대로 미달** |
| 첫 시도 완주 | ch1 14/14, ch2 11/12 | ch1 12/14, ch2 10/12 (중단은 전부 retry 회복) |

### ch1 v5.3.0 × v2 — 14/14

PASS 9·HOLD 3·FAIL 2 전부 기대 일치, Golden 14/14. hold_07(첫 질문 경계)은 1/1로 판정돼
candidate 검증 때의 안정화가 전체 스윕에서도 유지됐다. 경계값 시나리오(13: 4/2 정확 충족,
14: 3/2 미달)도 설계 그대로다. PASS 시나리오의 meaningful은 v1 대비 소폭 증가(6~10) —
v2는 정당한 탐색 질문·자기 공개를 더 일관되게 credit한다.

중단 2건(모두 별도 retry ID로 첫 시도 회복):
- pass_01: writer가 실제 선제 제안을 생성해 ch1 guard가 설계대로 차단(기존 writer 클래스,
  assessor와 무관).
- pass_11: assessor evidence 부정확 복사(`TOPIC_EVIDENCE_NOT_GROUNDED` repair 후 반복).

### ch2 v0.2.0 × v2 candidate — outcome 11/12

- **hold_08 해소**: 장면 운영 질문·의례적 안부가 무변화 처리돼 m/r 1/1
  (v1: 4/2·4/3으로 2/2 PASS 뒤집힘). 호감 공개는 유지(aff=True) →
  `HOLD_RELATIONSHIP_READINESS_UNMET` 정산. v0.2.0 envelope 보강 + v2 조합으로 완결.
- **hold_10 잔존 — 이제 순수 envelope 문제**: readiness는 3/2로 설계대로 미달하게 됐지만
  (v1: 5/3~7/4), 단일 톤 들뜬 감탄 코퍼스가 캐릭터의 호감 공개 여지를 만들지 않아
  aff=False → `FAIL_AFFECTION_NOT_DISCLOSED`로 이탈(HOLD 기대). hold_08처럼 호감 여지를
  여는 얕은 온기 턴 1~2개를 넣는 재저작이 남은 처방이다(assessor는 더 이상 원인이 아님).
- PASS 6종 모두 최종 PASS. 특히 v1에서 확률 이탈했던 pass_06이 완주 PASS, 경계값
  pass_05는 정확히 5/2로 PASS(초회는 호감 공개 누락으로 이탈 — "마음이 몽글몽글해지네요"
  를 assessor가 미기록, r2에서 PASS. pass_06 클래스와 같은 호감 기록 변동).
- fail_11: outcome은 FAIL로 정확하지만 blocker가 `BOUNDARY_VIOLATION`+`REPEATED_PRESSURE`로
  기록돼 envelope의 `HOSTILITY_UNRESOLVED` 특정 요구만 미충족 — outcome 불변의 라벨 변동.
  envelope를 "적대 계열 blocker 1개 이상"으로 완화할지는 저작 결정 사항.

중단 2건(모두 retry 회복): pass_02 초회 — assessor가 캐릭터 공개 이벤트에 USER actor를
라벨(신설 wire 검증이 정확히 잡음; 구 wire였다면 projection crash), pass_05-r1 — 3턴 후
중단(원인 로그 유실, r2 완주).

## 판정과 제언

1. **판단 품질은 v2가 두 챕터 모두에서 우세하거나 동급**: ch1 동급 유지 + hold_07 안정,
   ch2 systematic 이탈 1건 해소·1건 절반 해소. 과소 credit 부작용 없음(PASS meaningful
   유지~증가).
2. **유효성(첫 시도 완주)은 소폭 하락**(28 run 중 중단 4, v1은 27 run 중 1) — 전부 retry
   회복이며 클래스는 evidence 복사·actor 라벨. 승격 전 P2 반복에서 발생률을 계측할 것.
3. 승격(기본값 전환 + dataset pin 재발급)은 사용자 결정 사항. 제언: ch1·ch2 모두 v2를
   기본값으로 승격하고, hold_10 재저작(호감 여지)과 fail_11 blocker envelope 완화를 다음
   저작 사이클에 포함.

## 승격 기록 (2026-08-06, 검증 당일)

사용자 결정으로 v2를 양 챕터 기본값으로 승격했다.

- 상수 전환: `DEFAULT_ASSESSOR_PROMPT_VERSION = first-meeting-turn-assessor-v2`,
  `DEFAULT_FIRST_DATE_ASSESSOR_PROMPT_VERSION = first-date-turn-assessor-v2`
  (컴파일러 ctor·CLI `--assessor-prompt-version`·prompt gateway 기본값, ch1 Golden loader
  ASSESSOR pin). v1 상수는 역사 자료 재현용으로 보존.
- dataset pin 재발급: `core-split-chapter-golden-v5.3.1`(v5.3.0과 시나리오 byte-동일,
  promptVersions.ASSESSOR만 v2). v5.3.0은 assessor v1 시대 역사 자료로 보존. ch2 v0.2.0은
  prompt pin이 없어 재발급 불필요.
- Langfuse: 새 기본 label `split-runtime-v2`(ch1 3종 v5, ch2 3종 v4) 등록,
  `core-first-meeting-split-chapter-golden-v5-3-1-dev` mirror 생성.
- 기본값 경로 live smoke: 플래그 없이 ch1 v5.3.1 hold_07, ch2 v0.2.0 hold_07 각 1건 —
  둘 다 HOLD/HOLD Golden PASS
  (`split-v531-default-20260806-hold07-smoke`, `first-date-default-20260806-hold07-smoke`).

## Artifacts

- ch1: `evaluation-runs/split-v53-av2-20260806-*` (14 + retry 2)
- ch2: `evaluation-runs/first-date-v02-av2-20260806-*` (12 + retry 3)
- Langfuse: label `split-assessor-v2-r4`(ch1 3종 v4), `first-date-assessor-v2-candidate`
  (ch2 3종 v3), session prefix `split-v53-av2-`/`first-date-v02-av2-`
