# Assessor 사유 어휘 13종 승격 — 작업일지 (2026-08-16)

- 스펙: `docs/superpowers/specs/2026-08-16-assessor-vocab-13-promotion-design.md`
- 계획: `docs/superpowers/plans/2026-08-16-assessor-vocab-13-promotion.md`
- 시작 HEAD: `5a85320`(main; hex 정렬 완료 `525d6dc` + 이 승격의 스펙·계획 문서 커밋 포함,
  1748 passed / 158 skipped) / 종료 HEAD: `b9f7597`(이 작업일지 커밋 직전)

## 1. 결정과 근거

사용자 결정으로 서빙 기본값을 8코드(rules-v1)에서 13코드(rules-v2)로 올렸다.
08-10 설계 §5 승격 기준: ①회귀 게이트 충족(라운드 2 후보 35/38, 어휘 귀속 이탈 0),
②사람 리뷰 캘리브레이션 **미수행**, ③유효성 v2 동급 **미충족**(라운드 2 repair 61 = 2.7배,
유효성 중단 3판). ②③은 후속 live 반복에서 계측한다.

## 2. 바뀐 것

- 코드: `RelationshipRuleSet.for_version`, 번들 파서 짝 검증, `PipelineFactory.make`
  validator 주입, `ChapterModelPipeline.relationship_rules`, `submit_assessment(relationship_rules=)`,
  turn_intake·assessment_worker 전달.
- 콘텐츠: 번들 6 / 챕터 정의 6 / quest 2 신규 revision, pointer 이동. (이름 표는 스펙 §3.1)
- 불변: 정산 문턱, writer/final 프롬프트, 모델 설정, Golden pin, Langfuse mirror.

## 3. 검증 (Task 7 수치)

| 검사 | 결과 |
|---|---|
| `uv run pytest -q` | 1778 passed / 158 skipped (baseline 1748/158, skip은 `pg` 마커만) |
| `ruff check .` | clean |
| `relationship-quest-content publish` / `verify` | created 14 / pointersUpdated 2 (재실행 시 unchanged 69), driftCount 0 |
| `uv run pytest -q -m pg` → 재발행 | 160 passed, 재발행 후 drift 0 |
| `/ready`, 카탈로그 2 | 200 (`GET /v1/characters/han-seoyun`·`wang-dagyeong` 각 3장. `/ready`는 로컬 포트 충돌로 8011 사용, model config `apiKeyEnv` 존재만 확인하므로 더미 `GEMINI_API_KEY`로 통과, provider 호출 없음) |
| dry-run(`validate-split-chapter-dataset`, `run-split-chapter-live` no `--execute`) | 정상 — 단 dry-run이 보여 주는 assessor는 Golden v5.3.1 자체 pin(`first-meeting-turn-assessor-v2`)이라 참고만 |

## 4. 진행 중 run

pin이 rules-v1인 run은 8코드 validator·엔진으로 끝까지 간다. 새 run만 13코드.

## 5. 후속

1. **평가 하네스 부정합(전체 리뷰에서 확인, root fix는 이 승격 범위 밖)**:
   `_split_compiler_for`(`src/relationship_quest_chat/evaluation/cli.py` ~1119)는
   pointer-현행 한서윤 번들을 조회한 뒤, 요청된 `assessor_vocabulary`가 번들과 다르면
   번들을 `replace(bundle, ..., assessor_vocabulary=...)`로 **라벨만** 바꾼다 —
   `_compile_modular_assessment`는 여전히 그 번들의 assessor 본문(`assessment.contract`)과
   `promptVersion`을 그대로 쓴다. 그 결과 CLI 기본값 `--assessor-vocabulary v2`로
   `run-split-chapter-live` / `run-first-date-live` / `run-some-date-live`를 실행하면,
   컴파일된 assessor 프롬프트는 본문·`promptVersion`은 13코드(승격된 pointer-현행 번들의
   `*-turn-assessor-r5-v2`)인데 응답 스키마·`[REASON_AXIS_MATRIX]`·validator·엔진은
   8코드(rules-v1, CLI 플래그가 고른 값)로 서로 어긋난다. `run-r5-journey-experiment`
   (~1823)는 `--assessor-vocabulary` 플래그 자체가 없어 `_split_compiler_for`가 항상
   pointer-현행 번들의 어휘(현재 v3)로 본문·스키마·매트릭스를 코히런트하게 컴파일하지만,
   `ChapterModelPipeline`에 `assessment_validator`를 넘기지 않아 validator/엔진은
   `TurnAssessmentValidator()` 기본값(`RelationshipRuleSet.bootstrap()`, 8코드)으로
   남는다 — v3 프롬프트에 v1 엔진이 결합. `run-causal-challenge`(~2146)도 같은 이유로
   `assessor_vocabulary`를 pin하지 않아 pointer-현행 v3로 컴파일되므로, 동결 데이터셋
   `character-chat-causal-challenge-v1.0.0`(manifest `assessorVocabulary: v2`, 구
   프롬프트 해시 pin)의 preflight/해시 가드가 `--execute`에서 실패한다.
   - **임시 정합 경로**: split/first-date/some-date live 세 명령은 `--assessor-vocabulary v3`
     (validator·엔진이 rules-v2로 전환)와 그 wire를 미러링한 Langfuse 프롬프트 라벨을
     함께 지정해야 코히런트하다 — 2026-08-12 A/B가 쓴 `split-v3w2-candidate` 계열이 그
     v3 wire 미러다. 기본 라벨 `split-runtime-v2`는 r5-v1(8코드) wire를 미러링하므로,
     `--assessor-vocabulary v3`와 조합하면 managed-prompt verifier가 본문 불일치로
     예외를 던진다. split 러너에는 manifest rule-set 가드가 없다(`cli.py` 2602/3042/
     3560/3597의 가드는 legacy `LocalPromptRegistry` 명령 전용이라 이 경로를 보지 않는다).
   - **근본 수정(이 승격이 아니라 후속 re-pin 사이클 몫)**: (a) `_split_compiler_for` /
     `compiler_for_bundle`이 번들 저작 assessor 본문과 모순되는 vocabulary override를
     거부하도록(현재는 라벨만 바꾼다), (b) Golden manifest(ch1 v5.3.1 / ch2 v0.2.0 /
     ch3 v0.2.0)와 그 Langfuse 라벨을 rules-v2로 재발급, (c) causal-challenge 데이터셋
     re-pin, (d) journey experiment arm 배선이 컴파일러 vocabulary를 따르도록
     validator/rules를 명시 전달, (e) 그 다음에 CLI 기본 `--assessor-vocabulary`를
     번들을 따르도록 변경한다.
   - **re-pin 사이클 전까지 live Golden·journey·causal 실행 금지(기본 플래그는 부정합
     컴파일); 임시로 split/first-date/some-date live만 `--assessor-vocabulary v3` + v3
     mirror 라벨(`split-v3w2-candidate` 계열)로 가능.**
2. Golden loader pin(v5.3.1/v0.2.0)과 Langfuse `split-runtime-*` label의 13코드 재발급 여부 결정.
3. 위 1의 근본 수정 (e)에 해당 — 평가 CLI `--assessor-vocabulary` 기본값을 서빙(번들이 실제로
   authored한 어휘)과 맞출지는 (a)~(d) 재-pin이 끝난 뒤에만 결정한다. 순서를 바꿔 기본값만
   먼저 바꾸면 이번에 발견된 라벨-only override 문제가 반대 방향(구 번들을 쓰는 호출부가
   조용히 v3로 넘어가는 실패)으로 재발한다.
4. `distinctPositiveReasons` 공급 7→10 증가에 따른 문턱 재검토(로드맵 4단계 입력).
5. causal-challenge 데이터셋 re-pin 또는 CLI 명시 override(위 1 (c)와 동일 항목 — 상세 근거는
   1을 참조). `character-chat-causal-challenge-v1.0.0`의 manifest `assessorVocabulary: v2`와
   구 프롬프트 해시 pin이 남아 있는 한 `--execute` 경로는 막힌다.
6. `evaluation/observability/langfuse_modular_prompt.py`의
   `build_repository_modular_prompt_definitions` 기본 `vocabulary="v2"`(그리고 "Defaults
   match the authored split prompt bundles" docstring)는 승격 뒤 낡았다 — 이 사실 자체는
   위 1과 같은 클래스(라벨/기본값이 번들의 실제 authored 어휘를 안 따라감)이지만 대상이
   `sync-r5-langfuse-prompts` mirror sync CLI라 별도로 남긴다. `--vocabulary v3` 없이
   그 CLI를 돌리면 8코드 프롬프트가 13코드 서빙에 대해 미러링된다(mirror 갱신은 이번
   범위 밖).
7. pg 스위트의 워커 job-claim 순서 플레이크(`test_poc_identity_idempotency`·`test_chat_worker`
   pg 테스트, main에서도 재현)는 이 승격과 무관한 pre-existing 결함으로 기록.

## 6. 리뷰에서 확인된 것

1. **서빙 경로 검토 결과**: validator/엔진이 어긋나는 서빙 경로는 없다. 진행 중(pin이
   rules-v1인) run은 재기동을 넘겨도 안전하다 — rehydrate가 `chapter_runs.content_revisions`
   pin을 교차검증해 그 run의 모든 revision(번들 포함)을 고정하고, 파이프라인 캐시 키가
   번들 revision을 포함해 다른 revision의 컴파일 결과와 섞이지 않는다. §5의 부정합은 서빙이
   아니라 평가 하네스(`evaluation/cli.py`)가 pointer-현행 번들을 라벨만 바꿔 재사용하는
   경로에서만 발생한다.
2. **평가 하네스 부정합은 위 §5로 이관한다.** 이 작업일지는 최초 작성 시 항목 3·5를
   "정렬 여부 결정 대기"로 과소 기록했으나, 실제로는 기본 플래그 자체가 부정합 컴파일을
   낳는 구조적 문제이며 사용자 선택이 아니라 근본 수정(§5-1)이 선행돼야 한다.

## 7. 라이브 스모크 (2026-08-17, 머지 후 `main` e67c903 이미지)

로컬 compose 스택(API + assessment-worker + generation-worker, 이미지 `4c90024b`, 로컬
Postgres에 발행된 pointer-현행 콘텐츠)에 공개 HTTP 계약 그대로 1판을 돌렸다 —
세션 → `POST /messages`(202) → `GET /events`(SSE) ×5턴 → `POST /finalize`. 실제 Gemini 호출.

- run `run_a1b97a254070b3175b9fe503`, pin: `han-seoyun-quest-v3` / `first-meeting-cafe-han-musical-v2` /
  `first-meeting-generic-r5-v4`, assessor pin `first-meeting-turn-assessor-r5-v2` +
  `relationship-rules-v2`. 장부 `rule_set_version = core-relationship-rules-v2`.
- 5턴 전부 `output_ready`(1.8~4.7s), assessment 5/5 첫 시도 유효(repair 0), 커서 즉시 추종.
- **신규 사유 실발화·반영 확인**: 3턴 `SINCERE_COMPLIMENT`(attraction +5), 4턴
  `FLIRTATIOUS_TENSION`(attraction +5), 5턴 `BOUNDARY_RESPECT`(trust +5); 1·2턴
  `RESPECTFUL_CURIOSITY`(familiarity +5/+3).
- finalize: **FAIL / `FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`** — readiness는 충족(긍정 5, 사유
  4종)했으나 서윤이 연극·소극장 음악회만 말하고 뮤지컬 취향을 공개하지 않아 topic ledger가
  비었다. 정산이 설계대로 거른 것이며(08-15 POC pass_13과 같은 클래스), 어휘 배선 결함이 아니다.
- 스모크 스크립트·로그는 세션 scratchpad에만 두었고 저장소에는 남기지 않는다.
