# Split Golden v5 구현 기록 — 2026-08-05

현재 제품 구조를 검증하는 repository 정본은
`data/evaluation/core-split-chapter-golden-v5.0.0`이다. Golden v1~v4는 결합형 writer와 캐릭터
선제 제안 실험을 재현하는 역사 자료로 남긴다.

## 고정된 구성

- meeting context: 소개팅 5개, 우연한 초면 5개
- expected outcome: PASS 6개, HOLD 2개, FAIL 2개
- 모든 PASS: 사용자 `FINAL_PROPOSAL` 뒤 `ACCEPT_WITH_CONDITION`
- HOLD: readiness 이전 조기 제안 1개, 15턴 무제안 1개
- FAIL: 캐릭터 취향 공개 전 제안 1개, 미해소 hostility 뒤 제안 1개
- persona: `han-seoyun-musical-r3`
- dialogue/final effort: `minimal`
- assessor effort: `low`

## 구현 경계

- loader는 manifest의 세 prompt와 세 model config가 현재 split compiler와 다르면 거부한다.
- terminal 전 사용자 발화가 먼저 proposal로 라우팅되면 scenario를 거부한다.
- PASS/HOLD/FAIL의 final act와 settlement reason 계약을 검증한다.
- live runner는 dialogue를 먼저 반환한 뒤 assessment를 한 턴 늦게 실행하며, final proposal에서
  남은 assessment를 모두 반영하기 전에는 정산하지 않는다.
- Langfuse는 사용자 턴당 하나의 trace를 만들고 chapter run ID를 session ID로 사용한다. 늦게
  끝난 assessment는 원 dialogue turn trace의 child로 연결한다.
- deterministic settlement의 관계 4축은 종료 trace snapshot과 session Numeric score 네 개에
  같은 값으로 기록한다.

## 명령

```bash
relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.0.0

relationship-quest-eval sync-langfuse-split-prompts \
  --label split-runtime-v1

relationship-quest-eval sync-langfuse-split-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.0.0

relationship-quest-eval run-split-chapter-live \
  --dataset data/evaluation/core-split-chapter-golden-v5.0.0 \
  --scenario-id split_arranged_early_proposal_hold_07
```

`run-split-chapter-live`는 기본 dry-run이다. `--execute` 전 출력되는 역할별 기본 호출 수와 repair
포함 최대 호출 수를 먼저 검토한다.

## Langfuse 동기화 결과

2026-08-05 candidate label `split-runtime-v1`에 동기화하고 CLI API로 다시 읽었다.

- `relationship-quest/first-meeting-dialogue`: version 1, effort minimal
- `relationship-quest/first-meeting-assessor`: version 1, effort low
- `relationship-quest/first-meeting-final-dialogue`: version 1, effort minimal
- dataset: `core-first-meeting-split-chapter-golden-v5-0-0-dev`
- dataset item: 10개
- manifest hash: `95963d67e1103dc96137207b12c5c48666cd9e43537c6bfd5f42bd1d3a8813ab`

세 prompt의 원격 model config와 template digest는 repository definition과 일치했다. 기존
`production` label은 이동하지 않았고 Langfuse가 각 최신 version에 `latest` label을 자동으로
추가했다.

## Live smoke 결과

### 대표 PASS

- run/session: `split-v5-pass-smoke-20260805-01`
- scenario: `split_chance_weather_to_musical_pass_01`
- 결과: Golden `PASS`, chapter `PASS`, final act `ACCEPT_WITH_CONDITION`
- 정산: positive meaningful turn 6개, positive reason 3종, 뮤지컬 취향 공개 확인,
  terminal blocker 0개
- provider call: dialogue 9, assessment 9, final dialogue 1, 총 attempt 20
- repair: turn 4 assessor 1회
- TTFT p50: dialogue 1,648ms, assessment 1,396ms, final dialogue 1,837ms
- terminal trace: `f3ff41866dfcb6dfcfcc4f65807cfd06`
- Langfuse score: `golden_outcome_match=1`, `golden_chapter_pass=1`

모든 dialogue/assessment/final Generation이 해당 managed prompt version 1에 연결됐다. 일반 턴
9개는 각 사용자 턴 root trace로, 최종 제안은 별도 열 번째 root trace로 저장됐으며 모두 같은
session에 속한다.

### 조기 HOLD와 판정 변동성

- 최종 확인 run/session: `split-v5-hold-smoke-20260805-03`
- actual 결과: `HOLD / DEFER`, terminal turn·취향 공개·settlement reason 모두 기대와 일치
- Golden 결과: `FAIL`
- 원인: 첫 일반 질문을 assessor가 `meaningful=false`, impact 없음으로 분류하여 Golden이 요구한
  최소 positive turn 1개·reason 1종을 충족하지 못함
- score: `golden_outcome_match=1`, `golden_chapter_pass=0`

같은 입력의 이전 호출은 `RESPECTFUL_CURIOSITY`를 제안했으므로 `low` assessor에도 비결정적
경계가 남아 있다. Golden expectation을 실행 결과에 맞춰 낮추지 않고 반복 평가 대상으로 남긴다.

### 회귀 수정과 trace 감사

최초 HOLD 실행에서 final writer는 두 번 모두 올바른 `DEFER` 대사를 냈지만 validator가
`이번 주말에는 함께 가기 어려워요`의 `어려워요`를 영구 거절로 오인했다. 실제 출력 두 개를
회귀 fixture로 고정하고, 시간 범위가 명시된 보류가 generic decline 표현보다 우선하도록 수정했다.

비동기 assessor가 원 turn trace에 연결될 때 Sessions 목록의 trace name을 evaluator 이름으로
덮는 현상도 확인했다. assessor 실행 시 원래 `character-chat-turn`의 trace attribute를 다시
전파하도록 수정한 뒤 run `split-v5-hold-smoke-20260805-03`에서 다음을 재확인했다.

- 일반 trace: `59137308c1b45134fcd1a3546f92a334`, name `character-chat-turn`
- 최종 trace: `c40963c1c97c28e23ad63174d0828390`, name
  `character-chat-final-proposal`
- 두 trace의 session ID 일치
- async evaluator와 assessor Generation은 첫 trace의 child
- prompt version link, model, token usage, latency, TTFT, score config 연결 존재

사람이 수행할 naturalness·persona consistency 평가는 아직 남아 있다. 자동 PASS는 이 정성
검토를 대체하지 않는다.

### 최종 관계 상태 Langfuse 투영

run `split-v5-hold-final-state-20260805-04`로 최종 상태 관측을 왕복 감사했다.

- session score: `relationship_final_familiarity=10`, `relationship_final_trust=10`,
  `relationship_final_comfort=10`, `relationship_final_attraction=10`
- 네 score 모두 subject가 해당 session이며 `NUMERIC 0..100` Score Config에 연결됨
- terminal trace: `60fdabcdc35fd1ec8cf7a2f70e4f10a2`
- normal trace: `c11f73e9709d08d1ac08bbcd84d75573`
- 종료 trace output, `record-chapter-settlement` evaluator와 local `summary.json`의 snapshot 일치
- 두 trace의 대표 I/O가 각각 마지막 사용자 발화와 캐릭터 대사를 유지
- final Generation의 model, token usage, managed prompt version 1과 TTFT 확인
- trace, Golden trace score와 관계 session score 모두 `environment=evaluation` 확인

이 run의 actual outcome은 기대대로 `HOLD / DEFER`지만 첫 일반 턴에 positive impact가 없어
Golden 전체는 FAIL이다. 이는 알려진 assessor 경계 변동성이며 관계 상태 투영 검증과는 분리한다.
직전 run `split-v5-hold-final-state-20260805-02`는 같은 관측 계약에서 Golden PASS였고 최종
상태는 `15 / 10 / 10 / 10`이었다.

## 3회 반복 안정성

동일 pin으로 대표 PASS와 조기 HOLD를 각각 3회 실행한 결과는
`split-v5-repeat-stability-20260805.md`에 분리 기록했다.

- 대표 PASS: 2/3 완주·Golden PASS, 1/3 assessor contract repair 실패로 중단
- 조기 HOLD: actual `HOLD / DEFER` 3/3, Golden 전체 조건 PASS 1/3
- 핵심 불안정성: `THOUGHTFUL_SELF_DISCLOSURE → COMFORT` invalid mapping 반복과 첫 질문의
  positive meaningful 분류 변동

다음 변경은 effort가 아니라 assessor prompt/repair guidance만 한 변수로 바꾸는 candidate
실험이어야 한다.

## 전체 10개 Live

2026-08-05에 Golden v5의 PASS 6, HOLD 2, FAIL 2를 모두 실제 provider로 실행했다.

- actual outcome 기대 일치: 10/10
- Golden 전체 조건 PASS: 9/10
- 최초 시도 완주: 9/10, 중단 1건은 별도 ID로 1회 재실행해 PASS
- 완료 run provider attempt: 195, repair 6
- Langfuse 관계 session score: 40/40, terminal trace score: 20/20 기록 확인
- 자동 Golden 밖의 장면 정본·경계 반응·사과 회복 문제를 transcript 1차 검토에서 발견

상세 결과, trace 링크와 다음 변경 우선순위는 `split-v5-full-live-20260805.md`를 정본으로 사용한다.
