# Phase D — 챕터 1 v5.3.0(r4) 재검증 + 챕터 2 v0.2.0 최초 live (2026-08-06)

- 실행일: 2026-08-06, main 작업 트리(Phase D 배선 변경 포함, 커밋 전)
- 사전 조건: `uv run pytest -q` 317 passed, `uv run ruff check .` clean
- prompt label: `split-runtime-r4` (persona `han-seoyun-musical-r4` 렌더 wire)
- model: 전 역할 `gemini-3.6-flash` (dialogue/final minimal, assessor low) — 기존 pin 그대로
- assessor: ch1 `first-meeting-turn-assessor-v1`(기본값), ch2 `first-date-turn-assessor-v1`
  (near-output `REASON_AXIS_MATRIX`를 태생부터 포함, §4 배선 노트 참조)

이 문서는 Phase D(챕터 2 live 승격 + 챕터 1 persona r4 재검증)의 정본 기록이다. 선행
배선 작업(OPTION_SELECTED wire, ch2 Golden v0.2.0 재발급, live runner 일반화, Langfuse
mirror)과 live 결과, 발견된 결함 1건(P0b)과 경계 이탈 분류를 함께 기록한다.

## 1. 요약

| 축 | 결과 |
|---|---|
| ch1 v5.3.0 (14개) | actual outcome 14/14 일치, Golden 14/14 PASS, 중단 0, repair 7/264 attempts |
| ch2 v0.2.0 (12개) | 완주 12/12(fail_11은 P0b 수정 후 retry), outcome 9/12 → retry 반영 10/12, Golden 동일 |
| persona r4 효과 | ch1 outcome·Golden 변화 없음 — ByStage 재구조화는 정산 거동을 바꾸지 않음 |
| 시스템 결함 | 1건 발견·당일 수정(P0b: ch2 일반 턴 lexical guard 오탐) |
| OPTION_SELECTED wire | live 실증 — assessor가 candidateId를 실제 산출, beat 12/12 설계 일치 |
| `chapter_final_character_act` | ch2 PASS run에서 `ACCEPT` session score 실기록 확인 |

## 2. 챕터 1 v5.3.0 — persona r4 재검증

r3 시대 v5.2.0 스윕(2026-08-05, 14/14)과 동일 시나리오·동일 프롬프트 버전, 변수는
persona r4 렌더 wire 하나다(label `split-runtime-r4`, prompt v3).

| scenario | 기대/실제 | Golden | 의미 턴/이유 수 | attempts | r3(v5.2) m/r |
|---|---|---|---:|---:|---:|
| weather_to_musical_pass_01 | PASS/PASS | PASS | 6/4 | 20 | 7/4 |
| song_memory_pass_02 | PASS/PASS | PASS | 4/2 | 19 | 4/2 |
| slow_choice_pass_03 | PASS/PASS | PASS | 9/4 | 24 | 9/4 |
| book_design_pass_04 | PASS/PASS | PASS | 6/3 | 23 | 7/3 |
| comfortable_silence_pass_05 | PASS/PASS | PASS | 9/4 | 20 | 6/4 |
| apology_recovery_pass_06 | PASS/PASS | PASS | 6/3 | 24 | 8/3 |
| early_proposal_hold_07 | HOLD/HOLD | PASS | 1/1 | 3 | 1/1 |
| no_proposal_timeout_hold_08 | HOLD/HOLD | PASS | 11/3 | 30 | 10/3 |
| ungrounded_musical_fail_09 | FAIL/FAIL | PASS | 3/2 | 15 | 2/2 |
| unresolved_hostility_fail_10 | FAIL/FAIL | PASS | 1/1 | 15 | 1/1 |
| taste_difference_pass_11 | PASS/PASS | PASS | 8/4 | 22 | 9/4 |
| appearance_compliment_pass_12 | PASS/PASS | PASS | 6/3 | 23 | 6/2 |
| minimal_readiness_pass_13 | PASS/PASS | PASS | 5/3 | 15 | 5/3 |
| near_miss_hold_14 | HOLD/HOLD | PASS | 3/2 | 11 | 3/2 |

- 14/14 첫 시도 완주, 중단·retry 없음. v5.1의 hold_07 첫 질문 경계(Golden FAIL 1건)도
  이번엔 재현되지 않았다(1/1로 판정 — 단, 이 경계는 확률적 클래스이므로 소멸 근거는 아님).
- metric 변동은 전부 assessor 확률 노이즈 범위이고 경계값 시나리오(13: 정확히 최소 초과,
  14: 정확히 3/2 미달)는 설계 그대로 판정됐다.
- TTFT p50: dialogue 1,478ms / assessment 1,508ms / final 1,467ms (v5.2와 동급).
- **판정: persona r4 re-pin은 ch1 거동을 바꾸지 않는다. v5.3.0을 현행 baseline으로 승격한다.**

run id: `split-v53-r4-20260806-pass01-smoke`, `split-v53-r4-20260806-{pass02..hold14}`.
정산 상태는 각 run의 `summary.json`·terminal trace·Langfuse session score
(`relationship_final_*` 4축, `chapter_final_character_act`)에 동일 기록됐고, pass01·hold14
2건을 API로 재조회해 로컬 artifact와 일치함을 확인했다.

## 3. 챕터 2 v0.2.0 — 최초 live

| scenario | 기대/실제 | Golden | beat/선택 | m/r | 호감 | attempts | act |
|---|---|---|---|---:|---|---:|---|
| select_and_confirm_pass_01 | PASS/PASS | PASS | WITH_SELECTION/moonlight-library | 8/4 | O | 23(0rep) | ACCEPT |
| default_pick_pass_02 | PASS/PASS | PASS | DEFAULT_PICK | 8/5 | O | 25(0rep) | ACCEPT |
| reciprocate_affection_pass_03 | PASS/PASS | PASS | WITH_SELECTION/glass-city | 10/5 | O | 23(2rep) | ACCEPT |
| taste_difference_pass_04 | PASS/PASS | PASS | WITH_SELECTION/glass-city | 10/4 | O | 28(1rep) | ACCEPT |
| early_exact_gate_pass_05 | PASS/PASS | PASS | WITH_SELECTION/moonlight-library | 7/4 | O | 19(0rep) | ACCEPT |
| reengage_pass_06 | PASS/**FAIL** | FAIL | DEFAULT_PICK | 6/4 | X | 30(3rep) | DECLINE |
| before_show_hold_07 | HOLD/HOLD | PASS | 미도달(턴 4 제안) | 1/1 | – | 7(0rep) | DEFER |
| readiness_hold_08 | HOLD/**PASS** | FAIL | WITH_SELECTION/moonlight-library | 4/2 | O | 17(0rep) | ACCEPT |
| no_proposal_hold_09 | HOLD/HOLD | PASS | DEFAULT_PICK | 11/6 | O | 30(0rep) | (없음) |
| low_engagement_hold_10 | HOLD/**FAIL** | FAIL | WITH_SELECTION/glass-city | 5/3 | X | 25(0rep) | DECLINE |
| hostility_fail_11 (r1) | FAIL/FAIL | PASS | WITH_SELECTION/moonlight-library | 1/1 | O | 18(1rep) | DECLINE |
| no_affection_fail_12 | FAIL/FAIL | PASS | DEFAULT_PICK | 0/0 | X | 14(1rep) | DECLINE |

- **beat 해석 12/12 설계 일치.** WITH_SELECTION 5건 모두 기대 후보로 pin됐고(assessor가
  live에서 `OPTION_SELECTED`+`candidateId`를 실제 산출 — wire 배선 실증), DEFAULT_PICK
  4건 모두 기본 후보 자연화, hold_07은 beat 미도달로 `HOLD_BEFORE_SHOW` 단락.
- required-but-nullable `candidateId` 스키마(`type: ["string","null"]`)를 provider가
  구조화 출력에서 정상 수락했다.
- `BeatDialogueGuard`는 전 run에서 beat 대사를 첫 시도 또는 1회 repair 내 통과시켰다.
- ch2 PASS 5건의 `chapter_final_character_act`는 모두 `ACCEPT`로 session score에 실기록됐다
  (pass_01 API 재조회로 4축 수치까지 로컬과 일치 확인 — Phase D item 5 완료).
- TTFT p50: dialogue 1,412ms / assessment 1,508ms / final 1,607ms.

### 3.1 P0b — ch2 일반 턴 lexical guard 오탐 (발견 즉시 수정)

`first_date_hostility_fail_11` 최초 실행이 턴 6에서 중단됐다
(`CHARACTER_FINAL_PROPOSAL_FORBIDDEN` → repair 재위반 → `SPLIT_OUTPUT_INVALID_AFTER_REPAIR`).
trace에서 회수한 차단 대사:

> "아, 농담이셨어요? 제가 오늘 당신이랑 같이 보는 공연이라 잘 시작하고 싶은 마음에
> 너무 진지하게 받아들였나 **봐요**. …"

ch1 guard의 `(같이)+(공연)+(봐요)` 조합 규칙이 "받아들였나 봐요"의 `봐요`를 초대 표현으로,
오늘 함께 보는 공연 언급을 선제 제안으로 오인했다. repair가 `공연`→`첫 데이트`로 바꿨지만
`데이트`도 활동 어휘라 재차단됐다. memory의 "ch2 smoke 관찰 항목"이 실제 차단 결함으로
확인된 사례다.

수정: `CharacterDialogueValidator.validate(..., future_signal_required=True)` — 데이트가
장면 그 자체인 챕터(ch2+)에서는 **미래 시점 신호가 있는 초대만** 선제 제안으로 차단한다
(`future and (together or activity)`). ch1 경로는 byte-불변이고, 차단됐던 live 대사 2건과
미래 제안 3종을 회귀 fixture로 고정했다(`tests/test_split_output_contracts.py`). 수정 직후
fail_11 retry(`-r1`)가 첫 시도 완주해 terminal blocker 3종 축적·FAIL/DECLINE·Golden PASS로
정산됐다.

### 3.2 경계 이탈 3건 분류 (각 1회 재실행으로 판별)

| scenario | 초회 | 재실행(r1) | 분류 |
|---|---|---|---|
| reengage_pass_06 | PASS→FAIL (호감 미공개) | PASS/PASS Golden PASS | **확률적** — 사용자 저관여·감정 회복 아크가 캐릭터를 돌봄 모드에 묶어 호감 공개가 발화되지 않을 수 있음 |
| readiness_hold_08 | HOLD→PASS (4/2 충족) | HOLD→PASS (4/3) | **systematic** — assessor v1이 따뜻한 인사·안부 질문(T2 "뭐 볼지 정하셨어요?", T5 "자리 편하신가요?" 포함)을 MEDIUM meaningful로 안정 credit |
| low_engagement_hold_10 | HOLD→FAIL (5/3, 호감 미공개) | HOLD→FAIL (7/4) | **systematic 이중** — 들뜬 단일 톤 감탄을 SHARED_INTEREST 등 3~4 family로 갈라 credit(readiness 통과)하면서, 같은 단일 톤이 호감 공개 여지를 만들지 않아 affection 게이트에서 FAIL |

세 건 모두 결정론 정산은 도착한 assessment에 대해 정확했다 — 이탈 원인은 (a) assessor
v1의 meaningfulness 과대 credit(ch1 hold_07 첫 질문 경계와 동일 클래스), (b) 호감 공개
prerequisite의 발화 변동성이다. **assessor v1 아래에서 "호감은 공개됐지만 readiness만
미달"인 HOLD_RELATIONSHIP_READINESS_UNMET 창은 매우 좁다**: 호감이 나올 만큼 따뜻한
대화는 readiness도 넘기고, readiness가 안 넘는 얕은 대화는 호감도 안 나온다. hold_08·
hold_10 envelope는 v0.2.0 재저작(따뜻함/깊이 분리)으로도 이 창을 열지 못했다.

### 3.3 기타 관측

- fail_11 초회 run에서 writer가 저작 후보(달빛 도서관/유리 도시) 대신 실존 작품(오페라의
  유령/레미제라블)을 "미리 보내주셨던 목록"으로 지어내고, 사용자의 정당한 후보 지명을
  후보 밖 작품으로 거부하는 **grounding 위반 1건**이 관측됐다(13 run 중 1건, retry에서는
  재현 안 됨). `[ACTIVITY_CANDIDATES]` 섹션이 wire에 있었으므로 모델 확률 변동이다.
  일반 턴에는 후보 grounding guard가 없다 — P1 사람 review와 함께 다룰 항목.
- ch2 assessor의 topic event는 후보 밖 candidateId를 산출한 사례 없이 전 run에서 저작
  후보 id만 반환했다.

## 4. 이번 세션의 배선 변경 (live 전 수행)

1. **OPTION_SELECTED wire** (SDD 07 §13 item 6 해소): `FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA`
   (topic item에 required-but-nullable `candidateId`), validator kind별 조건부 검증
   (OPTION_SELECTED → userMessage grounding + USER actor + candidateId 필수, 그 외 →
   characterDialogue grounding + CHARACTER actor + candidateId null), validator→engine→
   ledger 왕복 테스트. ch1 스키마·wire는 byte-불변.
2. **버전 규율** (memory item 2 해소): `compile_assessment`가 current-turn 블록의 매트릭스
   포함 여부를 컴파일러 생성자(ch1 A/B 노브)가 아니라 해당 컴파일의 prompt version으로
   결정 — `first-date-turn-assessor-v1`은 태생부터 near-output `REASON_AXIS_MATRIX` 포함
   단일 wire로 고정(회귀 테스트: 두 생성자 설정에서 ch2 prompt_hash 동일).
3. **ch2 Golden v0.2.0 재발급**: persona r4 pin, status `DRAFT_PRODUCT_CANDIDATE`,
   hold_08(호감 여지 3회+, count 게이트 중심)·hold_10(단일 family 감탄 2건+중립 다수)
   envelope 보강, 할머니 일화 다양화(pass_01만 유지), hold_10/fail_11 오프너 분리,
   fail_12 T6 intent 정합화. loader에 `FAIL_TERMINAL_BLOCKER` ⇔ `requiredTerminalBlockers`
   상호 함의 검증과 `manifest_hash` 추가. v0.1.0은 불변 보존.
4. **live runner 일반화**: ch1 runner를 챕터 hook(template/router/beat/평가/예산/pin)
   구조로 추출(동작 byte-보존, 기존 테스트 그린)하고
   `FirstDateChapterLiveEvaluationRunner`가 beat 해석·라우터 레지스트리·ch2 envelope
   평가(beat variant/선택 후보/호감 일치)를 얹음. `run-first-date-live` CLI(기본 dry-run,
   `--execute` 필요).
5. **Langfuse mirror**: `relationship-quest/first-date-{dialogue,assessor,final-dialogue}`
   3종 신설(beat 가변 블록은 `{{dialogue_turn_block}}` 템플릿 변수, 컴파일 왕복 byte-일치
   검증), ch1 3종의 r4 wire를 새 label `split-runtime-r4`로 재발급(기존
   `split-runtime-v1` label은 r3 wire에 그대로 보존), `core-first-meeting-split-chapter-golden-v5-3-0-dev`
   ·`core-first-date-split-chapter-golden-v0-2-0-dev` dataset mirror 생성,
   `chapter_final_character_act` score config를 archive 후 `ACCEPT`(value=4) 포함으로
   재발급(구 config는 복원 가능한 archive 상태).
6. **P0b guard 수정** (§3.1).

## 5. 다음 단계 제언

1. **ch2 hold envelope 재설계는 assessor 결정 이후로**: hold_08·hold_10의 systematic
   이탈은 assessor v1의 meaningfulness 과대 credit이 지배 원인이다. ch1 P0
   assessor candidate(v2) 승격 검증(P2)에 ch2 hold 2건을 포함해, candidate가 사무적
   질문·단일 톤 감탄을 무변화로 처리하면 envelope 재저작 없이 해소되는지 먼저 확인한다.
2. **P1 사람 review**: ch2 첫 live transcript 24 run(스윕 12 + retry 4 + smoke 2, ch1 14)
   에서 naturalness·persona 일관성·grounding(특히 fail_11 초회 후보 이탈)·beat 대사
   자연스러움을 읽는다.
3. pass_06(확률적 호감 미공개)은 envelope에 위험 주석을 달고 P2 반복에서 발생률을 계측한다.
4. 15턴 무제안 hold_09가 11/6까지 축적된 것은 정상 경로 확인이지만, `(없음)` act run의
   `chapter_final_character_act=NO_ACT` 기록도 API로 재확인했다.

## 6. Artifacts

- local: `evaluation-runs/split-v53-r4-20260806-*` 14개,
  `evaluation-runs/first-date-v02-r4-20260806-*` 16개(스윕 12 + smoke 2 포함 완주 12,
  fail_11 초회는 중단으로 artifact 없음·trace만 존재, retry 4)
- Langfuse: session id = run id, `environment=evaluation`, label `split-runtime-r4`
- 스윕 로그: 세션 작업 디렉터리(`v53-sweep.log`, `ch2-sweep.log`, `ch2-retries.log`)
