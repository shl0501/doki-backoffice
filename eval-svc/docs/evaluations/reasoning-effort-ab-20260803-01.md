# Reasoning Effort A/B — 2026-08-03

## 결론

`minimal`은 첫 token 속도를 크게 개선했지만 관계 assessment 안정성을 훼손했다. 현재 결합형
writer 계약에서는 `low`를 유지한다.

- 자동 recommendation: `KEEP_BASELINE`
- baseline: `gemini-3.6-flash`, reasoning effort `low`
- candidate: `gemini-3.6-flash`, reasoning effort `minimal`
- candidate TTFT p50 개선: 49.0%
- candidate deterministic pass: 18/20
- candidate repair: 7/20
- candidate generation failure: 1/20

`minimal`은 대사 전용 모델로는 다시 검토할 수 있다. 다만 LLM이 대사와 relationship assessment를
함께 생성하는 현재 계약에서는 승격하지 않는다.

## 실험 통제

- experiment: `reasoning-effort-ab-20260803-01`
- dataset: `core-seed-product-candidate` v1.1.0
- manifest hash:
  `0222dccbb413152732127136e45a8052ccd6e0dd130b3d5c64569d1737051956`
- case: `first_meeting_musical_tease_01`
- repetitions: arm당 20회
- 실행 순서: candidate → baseline
- model: 양쪽 모두 `gemini-3.6-flash`
- persona: 양쪽 모두 `han-seoyun-musical-r2`
- 실제 첫 attempt provider-wire prompt hash:
  `80a0fb3c3f7110f6f2db87ea0fb6058286159fc20b58b42c40f0a15806beb8c6`

로컬 번들은 model config를 immutable하게 pin하기 위해 서로 다른 version을 사용하지만, 실제
provider message 배열의 hash가 전 repetition에서 같음을 실행 후 다시 검증했다. 변경 변수는
`reasoningEffort` 하나다.

## 결과

| 지표 | low | minimal | 판정 |
|---|---:|---:|---|
| deterministic pass | 20/20 | 18/20 | 회귀 |
| generation failure | 0 | 1 | 회귀 |
| repair | 0/20 | 7/20 | 회귀 |
| provider attempts | 20 | 27 | 회귀 |
| TTFT p50 | 2,979ms | 1,519ms | 49.0% 개선 |
| TTFT p95 | 3,539ms | 1,830ms | 48.3% 개선 |
| turn generation p50 | 3,411ms | 2,272ms | 33.4% 개선 |
| turn generation p95 | 4,030ms | 4,072ms | 개선 없음 |
| input tokens | 30,940 | 43,611 | repair 영향 |
| output tokens | 2,113 | 2,900 | repair 영향 |
| total tokens | 37,290 | 46,511 | repair 영향 |

`total - input - output`으로 추정한 내부 token은 low가 총 4,237개, minimal이 0개였다. 이는
OpenAI compatibility usage가 내부 token을 별도 이름으로 제공하지 않아 계산한 추정치다.
minimal의 TTFT 개선과 일관되지만 provider가 명시한 `reasoning_tokens` 필드는 아니다.

## 실패 분석

minimal의 첫 attempt에서 다음 validator code가 발생했다.

- `REASON_AXIS_NOT_ALLOWED`: 7회
- `SPEECH_LEVEL_MISMATCH`: 1회

repair 7회 중 6회는 최종 유효 출력으로 회복했고, repetition 9는 repair 뒤에도
`REASON_AXIS_NOT_ALLOWED`가 남아 `INVALID_AFTER_REPAIR`가 됐다. repetition 19는 구조 검증은
통과했지만 `TRUST + RESPECTFUL_CURIOSITY`가 Golden 허용 범위를 벗어나 deterministic FAIL이었다.

최종 assessment 분포에서도 차이가 컸다.

| assessment | low | minimal |
|---|---:|---:|
| meaningful=true | 13/20 | 20/20 |
| no impact | 7/20 | 0/20 |
| RESPECTFUL_CURIOSITY | 13 | 10 |
| PLAYFUL_BANTER | 0 | 10 |

동일한 “뮤지컬은 좀 지루하지 않아?” 입력을 minimal은 절반에서 `PLAYFUL_BANTER`로 해석했고,
20회 모두 호감도 상승으로 제안했다. 이는 캐릭터 대사가 무너지기보다 관계 평가를 과대 지급하는
형태의 품질 회귀다.

## 대사 검토

양쪽 모두 장면 이동, 정체성 붕괴, 즉시 관계 확정은 없었다. minimal 대사도 대체로 자연스럽게
취향 차이를 인정하고 후속 질문으로 이어졌다. 다만 한 출력에 `사람들도꽤`라는 띄어쓰기 누락이
있었고, low 쪽에서 자신의 구체적 취향이나 짧은 장난이 조금 더 관찰됐다. 이 한 case만으로
대사 전용 품질 우열을 확정하지 않는다.

현재 reject의 핵심은 문장 스타일보다 assessment 일관성, repair율, 호감도 과대 지급이다.

## Langfuse 대조

Langfuse Observations API로 같은 experiment metadata를 재조회했다.

- generation observations: 47
- distinct traces: 40
- baseline: generation 20, trace 20, prompt v6
- candidate: generation 27, trace 20, prompt v7
- TTFT missing: 0
- 양쪽 model: `gemini-3.6-flash`
- arm별 usage 합계: 로컬 artifact와 일치

대표 trace:

- baseline 정상:
  `https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/137e5d972b6e89f3e134b69027b2a8cb`
- minimal 정상:
  `https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/f9600365e8ace3e965f95bb886676b8d`
- minimal repair 후 실패:
  `https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/be1673355f9f4020b30b37c3c2fc7877`

trace는 한 turn당 하나이며 generation 이름, model, token usage, prompt 연결, experiment arm,
TTFT와 latency를 모두 포함한다. 이번 단일 case는 session 연속성이 없으므로 session ID는
사용하지 않았다.

## 결정과 다음 조건

1. 현재 production 후보의 기본 effort는 `low`를 유지한다.
2. `minimal` config와 결과는 실패 근거와 재현을 위해 보존한다.
3. LLM 책임을 대사와 semantic reason/evidence 제안으로 줄이고 axis 배분을 엔진으로 이동한 뒤
   `minimal`을 다시 시험한다.
4. 재시험은 다양한 TURN/ADVERSARIAL case와 15턴 history 증가 조건을 포함해야 한다.

이번 실행은 arm을 교차하지 않고 candidate 20회 뒤 baseline 20회를 순차 실행했다. 따라서
시간대별 provider 부하가 latency 차이에 일부 섞일 수 있다. 다만 49%의 TTFT 차이와 내부 token
추정치 차이가 함께 나타났고, 채택 실패는 latency가 아니라 명확한 품질 gate 회귀에 근거한다.
