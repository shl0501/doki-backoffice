# Streaming TTFT Benchmark — 2026-08-03

## 결론

`gemini-3.6-flash`, reasoning effort `low`의 첫 턴 structured author 호출은 안정적으로 4초 안에
첫 content chunk를 반환했지만, 일반적인 응답의 절반을 2초 안에 시작한다는 목표에는 미달했다.
현재 결과는 `TTFT p50 개선 필요 / TTFT p95 허용`이다.

## 고정 조건

- run: `streaming-ttft-benchmark-20260803-01`
- dataset: `core-seed-product-candidate` v1.1.0
- manifest hash: `0222dccbb413152732127136e45a8052ccd6e0dd130b3d5c64569d1737051956`
- case: `first_meeting_musical_tease_01`
- prompt bundle: `core-dating-product-combined-v2`
- prompt digest: `87d19ac727b340970bb177b9a5d4010513e22f2b9d0348809ced6f733f989366`
- persona: `han-seoyun-musical-r2`
- model: `gemini-3.6-flash`, effort `low`
- 반복: 동일 1-turn case 20회, 순차 실행

## 결과

| 지표 | 평균 | 최소 | p50 | p95 | 최대 |
|---|---:|---:|---:|---:|---:|
| TTFT | 2,758ms | 1,527ms | 2,749ms | 3,118ms | 3,918ms |
| Provider completion | 3,385ms | 1,988ms | 3,298ms | 4,780ms | 5,949ms |
| Turn generation | 3,387ms | 1,989ms | 3,300ms | 4,781ms | 5,951ms |

- TTFT 2초 이하: 1/20, 5%
- TTFT 3초 이하: 17/20, 85%
- TTFT 4초 이하: 20/20, 100%
- Turn generation 3초 이하: 5/20, 25%
- Turn generation 4초 이하: 18/20, 90%
- generation failure: 0/20
- deterministic pass: 20/20
- repair: 1/20; 첫 attempt의 `SPEECH_LEVEL_MISMATCH`를 두 번째 attempt에서 수리
- provider attempt: 21

TTFT p50 목표 `≤2초`는 실패했고 p95 목표 `≤4초`는 통과했다. 평균 앱 내부 오버헤드는
1.45ms였으며, TTFT가 turn generation 전체 시간의 81.4%를 차지했다. 첫 token 뒤 마지막
provider chunk까지는 평균 627.4ms였다. repair case가 전체 최대 지연 5,951ms를 만들었다.

## Langfuse 교차 검증

- generation observation: 21개
- distinct trace: 20개
- TTFT 누락: 0개
- model: 전부 `gemini-3.6-flash`
- prompt: 전부 `relationship-quest/character-turn` v1
- usage 합계: input 32,722 / output 2,012 / total 38,612; 로컬 artifact와 일치

대표 trace:

- 일반 1-attempt: https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/5d0dee20af6bdd8b1f27e7e35f259149
- repair 2-attempt: https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/6fce4b7593cdc936269b08ecc9367ffc

## 판정과 다음 측정

단일 첫 턴에서도 p50 TTFT가 2.75초이므로 최종 제품 latency 기준으로는 개선이 필요하다.
동시에 20/20이 4초 이내이고 실패가 없어 Core Proof 진행을 막는 장애로 보지는 않는다.
다음 성능 실험은 품질 prompt를 바로 축약하기 전에 실제 15턴 chapter에서 history 증가에 따른
turn별 input token과 TTFT 기울기를 측정해야 한다. 그 결과로 prompt 길이, provider transport,
모델 설정 중 어느 변수를 비교할지 결정한다.
