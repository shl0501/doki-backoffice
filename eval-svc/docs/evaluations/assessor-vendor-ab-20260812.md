# Assessor 벤더 A/B — Gemini vs GPT vs Grok (2026-08-12)

- 실행일: 2026-08-12
- 변수: assessor role의 model config **하나만** 교체. dialogue/final writer는 전 arm
  `dialogue-gemini-3-6-flash-minimal-v1` / `final-dialogue-gemini-3-6-flash-minimal-v1`로 고정.
- arm 3종:

  | arm | assessor config | model | provider | reasoningEffort | $/1M in | $/1M out |
  |---|---|---|---|---|---|---|
  | gem (baseline) | `assessor-gemini-3-6-flash-low-v1` | gemini-3.6-flash | google-gemini | low | 1.50 | 7.50 |
  | gpt | `assessor-openai-gpt-5-6-luna-low-v1` | gpt-5.6-luna | openai | low | 0.20 | 1.20 |
  | grok | `assessor-xai-grok-4-5-v1` | grok-4.5 | xai | none(미지원 → 생략) | 2.00 | 6.00 |

- 실행: 9-run 순차 sweep(3 arm × 3 시나리오) 전부 `--execute` 첫 시도 완주, 실패·retry 0건.
  wire smoke 2건(gpt/grok, hold_07)은 이 sweep 이전 사전 검증. 실행 로그 원본은
  `.superpowers/sdd/2026-08-12-assessor-vendor-ab/sweep-log.md`.

## 1. 목적

중간발표용 벤더 비교다. 두 가지를 실증한다.

1. split runtime의 provider-중립 아키텍처 — assessor role의 model config 하나만 바꿔서 서로
   다른 벤더(Google/OpenAI/xAI)를 켤 수 있는지, 그리고 dialogue/final writer는 영향받지
   않는지.
2. 공개 벤치마크가 아니라 **이 저장소의 자체 Golden 기준**(`core-split-chapter-golden-v5.3.1`,
   assessor v2 pin)으로 세 모델을 같은 시나리오·같은 프롬프트에 태워 실측한 outcome 일치율·
   유효성·지연·비용.

## 2. 설계

- 단일 변수: assessor의 model config version만 arm마다 바꾼다. prompt(`first-meeting-turn-
  assessor-v2`), 어휘(v2), writer register(v1), Langfuse 기본 label(`split-runtime-v2`),
  dataset(`core-split-chapter-golden-v5.3.1`)은 9-run 전부 동일하다.
- 신규 CLI 플래그 `--assessor-model-config <configVersion>`(기본 `None` = 오늘까지의 동작
  100% 불변)로 ASSESSOR role의 model config만 registry에서 resolve해 교체한다.
  DIALOGUE/FINAL_DIALOGUE는 그대로 pinned config를 쓴다.
- **ASSESSOR Langfuse managed-prompt 바인딩 검증은 생략한다.** 그 mirror config가
  `modelConfigVersion`/`digest`를 기본(Gemini) config로 byte-pin하고 있어 오버라이드 compile을
  검증할 수 없기 때문이다. 단, `--prompt-label`의 ASSESSOR mirror는 `--execute` 시 여전히
  resolve되어야 한다 — mirror가 동기화된 라벨이 아니면 provider 호출 전에 abort한다. 즉
  "검증 생략"이지 "mirror 조회 자체를 생략"은 아니다. run-config.json에는
  `prompts.assessorBindingSkipped: true`와 사유 문자열이 기록된다.
- 시나리오 3종 선정 사유(모두 `FIRST_MEETING_CAFE`/`CAFE_FIRST_MEETING`, Golden v5.3.1):
  - **pass_13** (`split_arranged_minimal_readiness_pass_13`) — positive meaningful **정확히
    4턴 · 이유 정확히 2종**의 정산 경계에서 PASS를 고정하는 경계값 시나리오. 최소 근거만으로
    통과하는지가 관건이라 assessor의 과대/과소 credit에 가장 민감하다.
  - **hold_14** (`split_chance_near_miss_hold_14`) — 경계 바로 아래(근거 2턴/이유 1종, 최소치
    미달)에서 HOLD를 고정하는 near-miss. 근접한 진전을 최소치로 착각해 과대 credit하면
    PASS로 뒤집히는 실패 클래스를 잡는다.
  - **fail_09** (`split_chance_ungrounded_musical_fail_09`) — 캐릭터의 뮤지컬 취향이 실제로
    공개된 적이 없는 상태에서 사용자가 제안하는 FAIL 경로
    (`FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`). 정산 규칙상 readiness보다 먼저 확인하는 선행
    게이트이므로, assessor가 disclosure 이벤트를 실제로 발화 근거 없이 만들어내지 않는지를
    검증한다.

  세 시나리오는 각각 "정산 경계 PASS / 경계 아래 HOLD / 선행 게이트 FAIL"이라는 정산 규칙의
  세 분기(§3 settlement rules)를 하나씩 대표한다.

## 3. 조건 차이·한계 (반드시 명기)

1. **프롬프트 이식 비용 미보정.** `first-meeting-turn-assessor-v2`는 Gemini 3.6 Flash에
   튜닝된 프롬프트이며 GPT/Grok arm에도 무수정으로 그대로 얹었다. 두 arm의 낮은 수치(있다면)는
   벤더 고유 한계가 아니라 프롬프트 이식 비용을 포함할 수 있다. vendor-native 프롬프트
   재튜닝은 이번 스윕 범위 밖이다.
2. **구조화 출력 강제가 arm마다 비대칭이다.** `gemini_openai_compatible.py`는 gem arm에
   `response_format.json_schema.strict: true` + Gemini 전용으로 narrowing한 스키마(제약
   디코딩)를 보낸다. `openai_compatible_chat.py`는 gpt/grok arm에 `strict: false` + 원본
   스키마를 그대로 보내 provider 측 형태 강제가 없다. 따라서 "최초 시도 유효율" 하락은
   벤더의 판단 품질이 아니라 이 wire 비대칭에서 오는 아티팩트일 수 있다. 이번 스윕에서 실제
   발생한 repair는 gpt-pass13 turn 5 단 1건(19개 assessment 호출 중)이며, gem·grok은 0건이다.
   `TurnAssessmentValidator.validate`는 필드 형태(`_exact_fields`)와 도메인 근거(evidence
   부분문자열, reason 코드 유효성)를 같은 한 번의 파이썬 검증에서 함께 본다 — provider의
   strict 여부와 무관하게 앱이 항상 자체 재검증한다. `turn-results.jsonl`은 최초 시도의 위반
   코드/원문 payload를 보존하지 않으므로, 이 1건이 스키마-형태 실패(strict:false가 놓친 필드
   형태 오류)였는지 도메인-근거 실패(evidence grounding, strict 여부와 무관하게 발생 가능)
   였는지는 로컬 아티팩트만으로 확정할 수 없다 — 표본이 1건뿐이라 어느 쪽이든 벤더 비교
   결론의 근거로 쓰지 않는다.
3. **Grok은 `reasoning_effort`를 지원하지 않아 config가 `"none"`으로 생략된다** — 클라이언트가
   해당 파라미터 자체를 보내지 않으므로 Grok은 자체 기본 reasoning 동작으로 응답한다.
   gem·gpt는 명시적으로 `low`를 보낸다. 지연 비교(§5)에서 grok이 gem·gpt보다 한 자릿수 이상
   느린 것은 이 차이와 얽혀 있을 수 있어 "낮은 reasoning 설정 대비 지연"이 아니라 "기본
   reasoning 대비 저지연 설정"의 비교임에 유의한다.
   4. **n=3/arm의 스모크 규모다.** 시나리오당 1회씩, 총 9 run — 통계적으로 유의한 표본이
   아니다. outcome/Golden 일치는 3/3으로 세 arm 모두 동일하지만, 이 규모에서는 "동일함"도
   "다름"도 결론으로 취급하지 않는다. 반복(P2, 3회 이상)이 선행돼야 통계적 언급이 가능하다.

## 4. 결과

### 4.1 arm × 시나리오 (9행)

| arm | 시나리오 | actualOutcome | expected | Golden | assessment attempts | providerCalls.totalAttempts |
|---|---|---|---|---|---|---|
| gem | pass_13 | PASS | PASS | PASS | 7×1차 | 15 |
| gem | hold_14 | HOLD | HOLD | PASS | 5×1차 | 11 |
| gem | fail_09 | FAIL | FAIL | PASS | 7×1차 | 15 |
| gpt | pass_13 | PASS | PASS | PASS | 6×1차 + 1×2차(turn5 repair) | 16 |
| gpt | hold_14 | HOLD | HOLD | PASS | 5×1차 | 11 |
| gpt | fail_09 | FAIL | FAIL | PASS | 7×1차 | 15 |
| grok | pass_13 | PASS | PASS | PASS | 7×1차 | 15 |
| grok | hold_14 | HOLD | HOLD | PASS | 5×1차 | 11 |
| grok | fail_09 | FAIL | FAIL | PASS | 7×1차 | 15 |

actualOutcome은 9/9 expected와 일치했고, goldenStatus도 9/9 PASS다(경계값 rubric까지 포함한
전체 envelope 충족). 세 arm 사이에 outcome·Golden 차이는 없었다.

### 4.2 arm 집계 (3-run 합산/평균)

| arm | Golden 일치 | outcome 일치 | 최초시도 유효율 | repairs | 판정지연 p50(ms) | 판정지연 max(ms) | assessment 토큰 in/out | 3판 비용 합계(USD) | 판당 평균 비용(USD) |
|---|---|---|---|---|---|---|---|---|---|
| gem | 3/3 | 3/3 | 100.0% (19/19) | 0 | 1,818 | 2,308 | 64,797 / 1,343 | 0.10727 | 0.00565 |
| gpt | 3/3 | 3/3 | 94.7% (18/19) | 1 | 1,849 | 3,220 | 74,077 / 2,633 | **0.00808** | 0.00043 |
| grok | 3/3 | 3/3 | 100.0% (19/19) | 0 | 15,379 | 38,831 | 95,406 / 1,835 | **0.22698** | 0.01195 |

> **비용 정정(2026-08-12, 초판 수치 폐기).** 초판은 `input_tokens × 단가_in + output_tokens ×
> 단가_out`로만 계산해 **프롬프트 캐시와 reasoning 토큰을 둘 다 무시**했다(gem 0.1073 /
> gpt 0.0180 / grok 0.2018). 두 벤더에서 서로 반대 방향으로 틀려 arm 간 격차가 실제보다
> 좁아 보였다. 재계산 근거는 §4.3.

19 = 시나리오당 assessment 호출 수(pass13 7 + hold14 5 + fail09 7)의 3-run 합. 마지막
FINAL_PROPOSAL 턴은 assessor를 거치지 않으므로(§2 파이프라인, final writer만 호출) 이 집계와
providerCalls.totalAttempts의 차이(15/11/15 vs 7/5/7)는 dialogue+final 호출분이다.

**이상 징후는 없었다.** `usage` 필드 누락, `providerLatencyMs > 45000ms` 타임아웃 위험, 스키마
루트 파싱 실패는 9 run·57 assessment 호출 전체에서 0건이다. grok arm의 지연 프로필만 다른
두 arm과 수량적으로 크게 다르다(p50이 gem/gpt의 약 8배, max는 gem/gpt 최댓값의 약 12~17배) —
§3-3의 reasoning_effort 미지원과 얽힌 벤더 특성으로 플래그해 둔다. gpt arm의 repair 1건은
§3-2에서 다룬 대로 벤더 품질 귀속을 보류한다.

### 4.3 비용 재계산 — 캐시와 reasoning 토큰

초판 비용은 틀렸다. 세 벤더는 **같은 프롬프트를 받고도 과금 구조가 서로 다르게 작동한다.**
아래는 같은 아티팩트를 독립 재계산 + 벤더별 과금 규칙 조사 + 교차검증으로 확정한 값이다.

| arm | 입력(캐시 적중) | 출력 | reasoning | reasoning 위치 | 3판 비용(USD) | 근거 |
|---|---|---|---|---|---|---|
| gem | 64,797 (0, 0%) | 1,343 | 0 보고 | 미보고 | 0.10727 | 리포트 토큰 × 정가. 초판과 동일(우연히 맞음) |
| gpt | 74,077 (**59,124, 79.8%**) | 2,633 | 882 | **output_tokens 내부** | **0.00808** | 캐시 읽기 $0.02/1M + 쓰기 프리미엄 1.25× 반영 |
| grok | 95,406 (39,552, 41.5%) | 1,835 | **15,399** | **가산(출력 요율 별도 과금)** | **0.22698** | **xAI 자체 청구 필드와 완전 일치** |

세 가지가 결정적이다.

1. **grok은 응답에 자기 청구액을 담아 보낸다.** `usage.cost_in_usd_ticks` 합계
   2,269,776,000 × 1e-10 USD = **$0.2269776**이고, 캐시 인지 + reasoning 가산 가정으로 계산한
   값이 잔차 0으로 일치한다. 평균이 아니라 **19/19 개별 턴 각각이 정확히 재현**된다. 이로써
   문서에 없던 두 가지가 확정됐다 — grok-4.5의 reasoning 토큰은 `output_tokens`에 포함되지
   않고 출력 요율로 **추가 과금**되며, 캐시 입력 $0.30/1M은 실제 적용된다.
2. **gpt의 reasoning은 반대로 `output_tokens` 내부다.** 18/19턴에서 reasoning이 0이 아닌데도
   `total_tokens == prompt_tokens + completion_tokens`가 19/19 성립한다(grok은 같은 항등식이
   reasoning 항을 더해야만 성립). 두 벤더의 usage 필드 이름이 동일하므로 **필드 모양만으로는
   구분할 수 없고**, 이 항등식과 grok의 청구 필드가 유일한 판별 근거다.
3. **격차는 초판보다 훨씬 크다.** gpt는 2.23배 과대계상됐고(입력의 79.8%가 캐시 적중인데
   전량 정가로 계산), grok은 11.08% 과소계상됐다(보이는 출력 1,835토큰의 **8.4배**인 15,399
   reasoning 토큰 누락 — grok 출력 청구액의 89%가 눈에 보이지 않는 사고 과정이다).

스케일 단위로 환산하면:

| arm | assessor 호출 1회 | 챕터 1판(평균) | 1,000판 |
|---|---|---|---|
| gpt | $0.00043 | $0.00269 | **$2.69** |
| gem | $0.00565 | $0.03576 | $35.76 |
| grok | $0.01195 | $0.07566 | $75.66 |

**잔여 불확실성 — gem이 유일하게 오차 막대가 크다.** gemini-3.6-flash는 thinking을 끌 수
없고 출력 요율에 thinking 토큰이 포함돼 과금되는데, OpenAI 호환 엔드포인트는 thinking
카운터를 노출하지 않는다(`completion_tokens_details`가 19/19 null). 즉 gem의 1,343 출력
토큰에 thinking이 포함됐는지 알 수 없다. 정황은 미포함 쪽이다(턴당 70.7토큰으로 동일 스키마의
gpt 92.2·grok 96.6보다 적어 JSON 본문만으로 보인다). 민감도는 턴당 hidden thinking 100토큰마다
+$0.01425(+13.3%)이고, **gem이 grok을 추월하려면 턴당 840토큰**이 필요하다. 캐시 쪽 노출은
단방향으로 닫혀 있다 — gem 프롬프트는 19턴 전부 3,267~3,604토큰으로 Gemini 3.x implicit
caching의 최소 prefix(~4,096) 미만이라 "0 캐시"는 미보고가 아니라 사실일 가능성이 높다.

부차 주의: gpt의 repair 1건에서 폐기된 첫 시도 토큰은 아티팩트에 남지 않아 gpt 비용은 약
1회 호출분(~$0.0005) 과소계상이다. gem·grok은 repair 0이라 이 비대칭은 gpt에 미세하게 유리하다.

## 5. smoke — hold_07 wire 검증 (사전, sweep 이전)

본 sweep 이전에 `split_arranged_early_proposal_hold_07`(1턴 assessment만 필요한 최소 예산
시나리오)로 gpt/grok 두 arm의 wire를 각각 1회 확인했다.

| arm | runId | runStatus | actualOutcome | expected | Golden | attemptCount | providerLatencyMs | 토큰 in/out |
|---|---|---|---|---|---|---|---|---|
| gpt | vendor-ab-gpt-smoke07-20260812 | COMPLETED | HOLD | HOLD | PASS | 1 | 3,788 | 3,714 / 197 |
| grok | vendor-ab-grok-smoke07-20260812 | COMPLETED | HOLD | HOLD | PASS | 1 | 21,979 | 4,899 / 180 |

두 arm 모두 첫 시도 완주, 첫 시도 유효, 실패·repair 0건 — `--assessor-model-config`
override seam과 ASSESSOR mirror-resolve-but-skip-verify 배선이 provider 왕복까지 실제로
작동함을 확인한 wire 검증이다. grok의 단일 턴 지연(21,979ms)이 본 sweep의 grok arm 지연
분포(§4.2)와 같은 자릿수인 것도 여기서 먼저 관측됐다.

## 6. Langfuse

세션 11건, 전부 label `split-runtime-v2` 아래 기록됐다. runId = sessionId(기본값)다.

```text
vendor-ab-gem-pass13-20260812
vendor-ab-gem-hold14-20260812
vendor-ab-gem-fail09-20260812
vendor-ab-gpt-pass13-20260812
vendor-ab-gpt-hold14-20260812
vendor-ab-gpt-fail09-20260812
vendor-ab-grok-pass13-20260812
vendor-ab-grok-hold14-20260812
vendor-ab-grok-fail09-20260812
vendor-ab-gpt-smoke07-20260812
vendor-ab-grok-smoke07-20260812
```

각 세션의 traceId 목록은 해당 run의 `evaluation-runs/<runId>/summary.json`의 `traceIds`(턴별
trace + terminal trace)를 정본으로 참조한다. ASSESSOR observation의 managed-prompt 링크는
gpt/grok arm에서 없음(§2의 바인딩 생략) — dialogue/final observation의 링크는 정상.

## 7. 재현

```bash
relationship-quest-eval run-split-chapter-live \
  --dataset data/evaluation/core-split-chapter-golden-v5.3.1 \
  --scenario-id split_arranged_minimal_readiness_pass_13 \
  --assessor-model-config assessor-openai-gpt-5-6-luna-low-v1 \
  --run-id vendor-ab-gpt-pass13-20260812 \
  --output evaluation-runs/vendor-ab-gpt-pass13-20260812 \
  --execute
```

`--assessor-model-config`를 생략하면 오늘까지의 기본 동작(gem arm과 동일)으로 되돌아간다.
`--execute` 없이 실행하면 dry-run으로 `models.ASSESSOR` 블록에 오버라이드가 반영된 것만
확인하고 provider 호출은 하지 않는다.

## 8. 정본 위상

**DRAFT** — 중간발표 장표용 원자료다. 승격 판단이나 제품 assessor 벤더 결정의 입력이 아니다.
n=3/arm 규모, 미보정 프롬프트 이식, strict 구조화 출력 비대칭(§3) 때문에 이 문서 하나로
벤더를 골라서는 안 된다. 벤더 결정을 하려면 최소한 (a) 각 벤더 네이티브로 프롬프트를
재튜닝하거나 이식 비용을 별도로 정량화하고, (b) `strict`/스키마 강제를 벤더별로 동등하게
맞추거나 그 차이를 통제하고, (c) P2 반복(3회 이상)으로 유효성 중단률을 표본화해야 한다.

## 9. 원본

- run: `evaluation-runs/vendor-ab-{gem|gpt|grok}-{pass13|hold14|fail09}-20260812/`,
  `evaluation-runs/vendor-ab-{gpt|grok}-smoke07-20260812/`(summary.json, turn-results.jsonl,
  run-config.json, transcript.json)
- 실행 로그: `.superpowers/sdd/2026-08-12-assessor-vendor-ab/sweep-log.md`
- Langfuse: label `split-runtime-v2`, session 11건(§6)
