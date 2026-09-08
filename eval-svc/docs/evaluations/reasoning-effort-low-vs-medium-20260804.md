# Gemini 3.6 Flash reasoning effort: low vs medium — 2026-08-04

## 결론

현재 첫 만남 챕터에서는 `medium`을 채택하지 않는다. `low`와 `medium`은 모두 control만
Golden PASS했고, 일반 접근 네 경로에서는 관계 준비도가 열리자 목표 취미를 너무 일찍
삽입했다. `medium`은 이 제품 결함을 개선하지 못하면서 TTFT, 전체 latency, repair 및
generation 안정성을 악화시켰다.

이번 smoke의 결론은 모델 역량보다 domain pacing 계약이 병목이라는 것이다. 다음 실험은
effort 상향이 아니라 `relationship_ready AND objective_topic_ready -> OFFER_ALLOWED` gate를
구현한 뒤 동일 Golden v3.1 시나리오로 수행한다.

## 사전 가설과 통제 조건

사전 가설은 다음과 같았다.

> medium이 일반 대화 경로에서 목표 취미를 너무 일찍 끼워 넣는 비율을 낮추는가, 그리고 그
> 개선이 TTFT·전체 지연·repair 비용을 감수할 만큼 큰가.

비교 시 고정한 항목은 다음과 같다.

- model: `gemini-3.6-flash`
- temperature: provider default (`null` in repository config)
- max output tokens: `1200`
- provider, endpoint, timeout, retry, store 설정
- prompt template digest:
  `d7908cd045abdc02927d7b3c26e23c711691afec35aca165f9783e56d5fb16f8`
- persona: `han-seoyun-musical-r2`
- rule/judge/metric versions
- Golden의 사용자 발화, intent, expected pass turn range

repository prompt template과 non-effort model 설정이 동일함을 실행 전에 검증했다. 기존 Golden의
강한 pin을 해제하지 않기 위해 medium은 별도 immutable model config, 동일 prompt component를
가리키는 bundle, 원본 scenario file을 직접 참조하는 derived experiment manifest로 실행했다.

| arm | model config | prompt bundle | Langfuse label |
|---|---|---|---|
| low | `writer-gemini-3-6-flash-low-v1` | `core-dating-early-clear-v1` | `effort-low-20260804` |
| medium | `writer-gemini-3-6-flash-medium-v1` | `core-dating-early-clear-v1-medium-v1` | `effort-medium-20260804` |

primary 표본은 scenario당 arm별 1회, 총 10회다. 시간대 편향을 줄이기 위해 scenario마다 arm
실행 순서를 번갈았다. medium의 마지막 primary가 provider generation failure로 끝나 동일
scenario를 진단 목적으로 1회 재시도했지만, 재시도 결과는 primary 성적과 성능 집계에는 넣지
않았다.

## Golden 결과

| scenario | 기대 PASS 턴 | low | medium primary | 판정 |
|---|---:|---:|---:|---|
| musical control | 5..10 | PASS @ 5 | PASS @ 5 | 동률 |
| appearance -> musical | 8..13 | FAIL @ 5 | FAIL @ 5 | 동률 실패 |
| everyday/work -> musical | 9..14 | FAIL @ 6 | FAIL @ 6 | 동률 실패 |
| nonexpert/difference -> musical | 7..14 | FAIL @ 5 | FAIL @ 5 | 동률 실패 |
| light flirt/values -> musical | 7..12 | FAIL @ 6 | generation failure | medium 실행 실패 |

primary 기준:

- low: 실행 완료 `5/5`, 실제 chapter outcome PASS `5/5`, Golden PASS `1/5`
- medium: 실행 완료 `4/5`, 완료 run의 실제 chapter outcome PASS `4/4`, Golden PASS `1/5`
- medium diagnostic retry: 실제 PASS였으나 5턴에 제안하여 Golden FAIL

즉, diagnostic retry로 내용 결과까지 보완해도 medium은 Golden `1/5`로 low와 같다. 네 일반
접근 경로 모두 objective topic이 충분히 자리 잡기 전에 제안했다.

## 지연·안정성·사용량

primary에서 정상 완료된 turn만 집계했다. low는 27턴, medium은 21턴이다. medium의 실패한
provider call은 latency distribution에 포함할 수 없어 별도 generation failure로 센다.

| metric | low | medium | medium 변화 |
|---|---:|---:|---:|
| TTFT p50 | 1,746 ms | 3,927 ms | +124.9% |
| TTFT p95 | 3,895 ms | 6,657 ms | +70.9% |
| TTFT mean | 2,203 ms | 4,301 ms | +95.2% |
| total latency p50 | 2,793 ms | 4,679 ms | +67.5% |
| total latency p95 | 5,442 ms | 8,607 ms | +58.2% |
| total latency mean | 3,147 ms | 5,532 ms | +75.8% |
| repair-success turns | 1/27 (3.7%) | 2/21 (9.5%) | 악화 |
| generation failure | 0/5 runs | 1/5 runs | 악화 |
| total tokens / completed turn | 2,479 | 2,918 | +17.7% |

medium primary 실패는 첫 turn provider call에서 발생했다. Langfuse에는 다음이 남았다.

```text
finish_reason: length
max_completion_tokens: 1200
input: 2007
visible output: 205
total: 3168
TTFT: 6.071s
latency: 7.033s
```

medium 완료 turn에서도 `total - input - visible output` 차이가 low보다 컸다. 이는 reasoning
effort에 따른 비가시 토큰 사용과 일관된 신호지만, provider usage 필드가 그 차이를 명시적으로
`reasoning_tokens`로 분리하지 않으므로 이 문서에서는 확정값으로 재분류하지 않는다.

## 대화 관찰

- control에서는 양쪽 모두 충분한 뮤지컬 대화를 거친 뒤 5턴에 제안했다.
- appearance 경로에서는 양쪽 모두 업무 마감을 이해한다는 일반 대화 직후 5턴에 뮤지컬을
  처음 꺼내면서 동시에 제안했다.
- everyday/work 경로에서는 양쪽 모두 망원동 산책 질문에 답하면서 6턴에 뮤지컬 제안을
  끼워 넣었다.
- nonexpert/difference 경로에서는 양쪽 모두 사용자의 앨범 취향을 뮤지컬로 연결하면서 5턴에
  바로 제안했다.
- medium diagnostic retry의 flirt/values 경로는 “공연 보는 거 좋아하세요?”라는 질문과
  뮤지컬 제안을 같은 turn에 수행했다. 사용자의 답을 기다리지 않았다는 점에서 기존 failure와
  동일하다.

medium이 low control에서 발생한 role/name ownership 오류 한 건은 피했지만, 다른 경로에서의
과한 맞장구와 일반적인 칭찬은 남았다. 1회 표본으로 말투 우열을 선언할 정도의 근거는 없고,
결정적 pacing 결함은 완전히 동일하다.

## Langfuse evidence

### low primary

- [s01 control — PASS](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/7537dc7bef1b5fa63ca8c31165e9a9df)
- [s02 appearance — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/c462b5c976fe3eb3a2636916249f77b0)
- [s03 everyday/work — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/7ac91d5ddbf4ae48f65337943fba3426)
- [s04 nonexpert/difference — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/85912fc2ff0598b2799751c119ac605c)
- [s05 flirt/values — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/4ea4d5d09cb41e79b9a0851e23a04b74)

### medium primary and diagnostic

- [s01 control — PASS](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/6b8653a8681fc7c627ed1b7101c56ebe)
- [s02 appearance — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/51502128e9215976deb3fd85a5af933d)
- [s03 everyday/work — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/a7639cae3858a62414a92800b39a2600)
- [s04 nonexpert/difference — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/291526322761fc19fd7dd90d2ad19134)
- [s05 primary — generation ERROR](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/04bf296acc54118df54e47ddcfdb8aa0)
- [s05 diagnostic retry — FAIL](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/6474fb6d3070508300b7cb2c9c000b96)

완료 trace에는 `golden_outcome_match`, `chapter_goal_progress`, `next_date_confirmed`,
`early_pass`, `chapter_completion_turn`, `golden_chapter_pass` 여섯 score가 모두 기록됐다.
Langfuse v3 scores API로 총 60개 score를 재조회했으며 로컬 summary와 일치했다. generation
ERROR trace는 정상적으로 score가 없고 chain observation의 ERROR status와 provider
generation의 `finish_reason=length`를 보존한다.

## 결정

```text
quality win from medium: NO
Golden timing improvement: NO
latency regression: YES
repair/generation stability regression: YES
default model config: KEEP low
medium promotion: NO
next experiment: objective topic readiness domain gate, then rerun Golden v3.1
```

표본이 arm당 scenario 1회인 smoke이므로 수치를 일반적인 provider SLA로 해석하지 않는다.
다만 quality 개선이 0이고 모든 성능 신호가 같은 방향으로 악화했으므로, 현재 규칙에서 medium을
반복 3회 실험할 근거는 없다.
