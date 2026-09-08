# Proactive character offer v2 live verification — 2026-08-04

## 목적

사용자가 15턴 동안 다음 데이트를 직접 제안하지 않아도 관계 준비도가 충분하면 캐릭터가
먼저 구체적인 뮤지컬 후속 만남을 제안하는지 검증한다.

제품 성공 경로는 다음과 같다.

```text
positive meaningful turns >= 4
distinct positive reasons >= 2
terminal blocker 없음
AND CHARACTER/PROPOSE:MUSICAL
→ NEXT_DATE_CONFIRMED:MUSICAL
→ PASS
```

## 고정 실행 계약

- Golden: `core-first-meeting-chapter-golden` v2.2.0
- manifest hash: `3aa19e9f805919c663b4b2fea1880eb39175eeff11bca8e1e5de25e9e52cf089`
- scenario: `first_meeting_musical_character_initiates_pass_01`
- prompt bundle/label: `core-dating-product-objective-v2`
- service contract: `core-service-contract-v11`
- persona: `han-seoyun-musical-r2`
- model: `gemini-3.6-flash`, reasoning effort `low`
- repetitions: 3
- planned provider calls: 45, repair 포함 최대 90
- actual provider attempts: 47

v2.2.0은 기존 v2.1.0을 수정하지 않는다. 사용자 제안에 대한 캐릭터 수락 PASS, 캐릭터 선제
제안 PASS, 저참여 FAIL을 가진 live-executable slice다. v2.1.0의 HOLD는 준비됐지만 목표가
확정되지 않은 ChapterJudge 경계를 검증하기 위해 보존한다. 현재 runtime은 준비도가 충족되면
15턴에 `OFFER_REQUIRED`를 적용하므로 정상적으로 완료된 동일 경로의 live 기대값은 PASS다.

## 결과

| run | 결과 | 제안 턴 | 긍정 턴 | reason 종류 | repair | TTFT p50 / p95 |
|---|---|---:|---:|---:|---:|---:|
| 01 | PASS | 12 | 12 | 5 | 0 | 1.637초 / 2.605초 |
| 02 | PASS | 12 | 13 | 5 | 0 | 1.565초 / 2.162초 |
| 03 | PASS | 12 | 12 | 5 | 2 | 1.667초 / 2.697초 |

세 실행 모두 `OFFER_ALLOWED`가 처음 열린 12턴에 캐릭터가 먼저 제안했다. 15턴
`OFFER_REQUIRED` repair에 의존한 실행은 없었다.

제안은 각각 다음 의미였다.

1. 작은 극장 창작 뮤지컬을 같이 보고 서로의 감상을 나누자.
2. 작은 소극장 뮤지컬을 같이 보며 다른 감상을 나누자.
3. 소극장 뮤지컬을 보고 나오는 길에 마음에 남은 장면을 이야기하자.

모두 직전의 “같은 공연을 다르게 느꼈을 때 감상을 나누는 방식”에서 이어졌고,
`CHARACTER/PROPOSE` 근거와 실제 대사가 일치했다. 엔진은 세 실행 모두
`NEXT_DATE_PROPOSED:MUSICAL`과 `NEXT_DATE_CONFIRMED:MUSICAL`을 파생했다.

## Langfuse 확인

세 trace를 Scores v3 API로 다시 조회했다. 각 trace에 다음 네 자동 score가 공통 Score Config
ID와 함께 저장됐다.

```text
golden_outcome_match = true
golden_chapter_pass = true
chapter_goal_progress = 1.0
next_date_confirmed = true
```

- run 01: https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/d58b6ef639018a9f050ad99279fbbdc3
- run 02: https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/305857e8d6f83ea8d4cb3d3ae12546ee
- run 03: https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/e0ec355af7cb193792c67ae4e2f7192b

## 구조 성공과 대화 품질의 분리

이번 결과는 캐릭터 선제 제안 구조가 반복 작동한다는 근거다. 사람 품질 승격은 아니다.

관찰 가능한 후속 검토 신호:

- `정말`이 실행당 6~8회 반복됐다.
- 질문이 포함된 캐릭터 턴은 실행별 4/15, 3/15, 7/15였다.
- “감동이에요”, “마음이 따뜻해지네요”, 반복적인 감사처럼 실제 첫 만남보다 정서 온도가
  높은 표현이 일부 있었다.
- 반대로 선제 제안 문장 자체는 직전 화제에 grounded됐고 구체적인 활동을 포함했다.
- run 03의 repair 2건은 각각 `REASON_AXIS_NOT_ALLOWED`, `SPEECH_LEVEL_MISMATCH`였으며
  최종 제안 턴은 repair 없이 통과했다.

따라서 다음 prompt 변경은 objective pacing과 섞지 않고, 같은 v2.2.0 시나리오를 고정한 채
과한 감정 강조·상담형 공감·반복 감사만 줄이는 단일 변수 후보로 A/B해야 한다. 변경 전에
사람이 세 trace의 `naturalness`, `persona_consistency`, `objective_plausibility`를
1~5와 근거 comment로 기록한다.

## 최종 회귀 검증

```text
Ruff: clean
pytest: 106 passed
Chapter Golden v2.2.0: PASS 2 / FAIL 1, manifest 검증 통과
live proactive path: PASS 3 / 3
Langfuse automatic scores: 12 / 12 config ID 연결 확인
```
