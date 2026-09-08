# Langfuse 평가 체계 매핑과 실행 계획 — 2026-08-07

- 목적: 무엇을 코드가 채점하고, 무엇을 사람이 채점하고, 무엇을 judge에게 넘길지 확정한다.
- 배경: Langfuse는 이미 트레이싱·프롬프트·데이터셋·스코어까지 쓰고 있으나,
  현재 제품인 split 러너에서 실험 비교 구조가 빠져 있고 사람 평가 체계는 정의만 되고
  한 번도 돌지 않았다.
- 관련 문서: `docs/evaluations/evaluation-criteria-and-langfuse-runbook.md`

## 1. 확정한 결정

### 1.1 사람 점수는 1~3점이고 각 점수는 행동이다

1~5로 운영한 결과 실제로는 3~5만 사용됐다. 관대성 편향에 의한 범위 제한이며, 이미 3점
척도를 5점 라벨로 쓰고 있던 셈이다. 점수 개수만 줄이면 3점 척도에서도 가운데로 몰리므로
각 점수를 행동으로 정의한다.

```text
3 = 이대로 나가도 됨
2 = 거슬리는 지점이 있지만 치명적이지 않음
1 = 불합격, 회귀 항목으로 기록
```

앵커는 Score Config의 `description`에 넣어 채점 화면에서 바로 보이게 한다. 채점자 v2에서
검증된 원리(기준은 판단 직전에 놓는다)를 사람 채점에도 적용한 것이다.

### 1.2 차원은 9개에서 4개로 줄인다

기존 rubric 9개는 한 스윕에 100회 이상의 판단을 요구해 실행되지 않았다. 2개는 대조할 참조가
있어 judge가 이어받을 수 있고, 나머지 2개는 사람 전용이다 — `naturalness_v2`는 참조물이 없고
`settlement_plausibility_v2`는 엔진 판정을 알아야 한다.

| 이름 | 대상 | judge 위임 |
| --- | --- | --- |
| `naturalness_v2` | 대사가 사람의 대화처럼 읽히는가 | 불가 (참조 없음) |
| `persona_consistency_v2` | 한서윤의 말투·가치관·취향이 일관되는가 | 가능 |
| `response_grounding_v2` | 사용자 발화와 장면에 실제로 반응하는가 | 가능 |
| `settlement_plausibility_v2` | 전사를 읽고 최종 판정이 납득되는가 | 불가 (사람 전용) |

2026-08-07 개정: judge 위임 대상을 3개에서 2개로 줄였다. `naturalness_v2`는 참조물이 없어
judge가 자기 문체 선호로 채점하게 되며, LLM은 LLM스러운 문장을 자연스럽다고 평가하는 편향이
있다. 사람 전용으로 되돌렸다. 설계 정본은
`docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`다.

`settlement_plausibility_v2`가 신규 차원이다. dialogue writer는 장부(blocker, 관계 점수)를
받지 않으므로 대사 톤과 엔진 판정이 어긋날 구조적 여지가 있는데 이를 관측하는 지표가 없었다.
이 분업에서 가장 먼저 깨질 지점이므로 최우선 관측 대상으로 넣는다.

### 1.3 집계는 차원별로, 평균과 1점 비율을 함께

차원을 합친 종합 점수는 만들지 않는다. "자연스럽지만 페르소나가 어긋난 런"과 "딱딱하지만
캐릭터는 맞는 런"이 같은 숫자가 되면 고칠 곳이 보이지 않는다. 평균만 보면 꼬리가 숨으므로
차원마다 평균(추세용)과 1점 비율(행동용)을 같이 남긴다.

## 2. 설계를 가른 제약

계획 수립 시점에는 annotation queue가 세션을 담을 수 있는지가 문서상 불명확했다(커뮤니티에
"Annotation Queue for Sessions"가 기능 요청으로 올라와 있었다). **A3 구현 중 SDK를 확인한 결과
`AnnotationQueueObjectType`은 `TRACE`/`OBSERVATION`/`SESSION` 셋 다 지원한다**(langfuse 4.14.2).
따라서 세션 큐도 선택 가능하며 CLI에 `--object-type`으로 열어 두었다.

**사람 리뷰의 기본값은 `SESSION`이다.** 처음에는 종단 트레이스(`TRACE`)를 기본값으로 잡았으나
실사용에서 뒤집혔다 — 아래 "실행 중 정정" 참조. 세션만이 한 run의 모든 턴을 담으므로
전사 단위 채점에는 세션이 맞다.

그럼에도 **종단 트레이스의 output에 전사 전체를 싣는 조치(A2)는 유지한다.** dataset run item과
offline judge가 붙는 대상은 트레이스이므로, Phase C에서 judge가 전사를 읽으려면 이 필드가
필요하다. 사람은 세션을, judge는 같은 대화를 담은 트레이스를 보므로 **둘이 같은 대화를 평가한다는
전제**는 그대로 성립한다. 이 조치가 푸는 문제는 다음과 같다.

1. offline judge는 dataset run item에 연결된 트레이스를 보므로 judge도 전사 전체를 평가한다.
2. 사람(세션)과 judge(트레이스)가 같은 대화를 보므로 캘리브레이션이 성립한다.
3. 트레이스 하나만 열어도 대화 전체를 확인할 수 있다(A2 이후 실행된 run에 한한다).

### 실행 중 정정 — 사람 리뷰 기본값을 TRACE에서 SESSION으로

A3 원격 실행 직후 리뷰어가 "트레이스로만 들어가서 전체 맥락 확인이 불가능하다"고 보고했다.
원인은 명확하다: 등록한 14건은 **2026-08-06에 실행된 run**이라 A2(전사 적재) 이전에 생성된
트레이스이고, 따라서 종단 트레이스에는 마지막 턴만 들어 있다. A2는 이후 실행되는 run에만 적용된다.

정정한 내용:

- `DEFAULT_OBJECT_TYPE`을 `SESSION`으로 바꿨다. 세션 id는 run id이므로 `ReviewItem`이
  `object_id_for(object_type)`로 타입에 맞는 id를 고른다.
- 이미 등록된 TRACE 항목 14건은 `delete_queue_item`으로 제거하고 SESSION으로 재등록했다.
- A2는 되돌리지 않는다. Phase C의 judge가 트레이스를 읽기 때문이다.

교훈: **과거 run에 소급 적용되지 않는 관측 변경은, 그 관측에 의존하는 워크플로를 과거 데이터에
붙이기 전에 확인해야 한다.** 세션은 러너 변경과 무관하게 항상 모든 턴을 담고 있었다.

세션 큐가 실제로 지원되면 그때 전환하며, 위 조치는 그대로 유효하다.

## 3. 매핑

| 평가 대상 | 성격 | 판정 주체 | Langfuse 기능 | 스코어 |
| --- | --- | --- | --- | --- |
| 정산 결과가 기대와 일치 | 결정적 | 코드 | dataset run + trace score | BOOLEAN `golden_outcome_match`, `golden_chapter_pass` |
| 최초 시도 유효율·repair | 결정적 | 코드 | observation score → run evaluator | BOOLEAN → NUMERIC 0~1 |
| 관계 궤적 최종값 | 결정적 관측 | 코드 | session score (기존 유지) | NUMERIC 0~100 |
| 자연스러움·페르소나·접지 | 주관적 | 사람 → 이후 judge | annotation queue → LLM-as-a-judge | NUMERIC 1~3 + 코멘트 |
| 톤과 판정의 납득 가능성 | 주관적 | 사람 | annotation queue | NUMERIC 1~3 + 코멘트 |
| 차원별 요약 | 파생 | 코드 | run evaluator | 평균 + 1점 비율 |

## 4. Phase A — 사람 평가를 실제로 돌린다 (P1)

### A1. 1~3 척도 Score Config 발급 — 적용 완료

`score_catalog.py`에 `HUMAN_TRIAGE_CONFIGS` 4종을 NUMERIC 1~3으로 추가했다.

주의: `SCORE_CATALOG_VERSION`을 올리면 안 된다. `_description()`이 카탈로그 버전을 설명 문자열에
포함하고 `_assert_matches()`가 설명을 바이트 단위로 비교하는데, `sync()`에는 갱신 경로가 없어
기존 29개 컨피그가 전부 "description differs"로 거부된다. 그래서 새 세대는
`HUMAN_RUBRIC_CATALOG_VERSION`으로 분리했고 기존 정의는 한 글자도 바뀌지 않는다.

기존 1~5 `HUMAN_QUALITY_CONFIGS`는 보존한다. 과거 점수와 스케일이 섞이면 안 된다.

### A2. 종단 트레이스에 전사 적재 — 적용 완료

`split_chapter_live.py`에 `_review_transcript()`를 추가하고 정산 트레이스의 output에 실었다.
committed dialogue turn 전체에 더해, committed turn이 아닌 최종 제안 턴을 명시적으로 덧붙인다.
제안 없이 끝나는 15턴 HOLD 경로에는 최종 writer 호출이 없으므로 committed turn이 곧 전사 전체다.
`FirstDateChapterLiveEvaluationRunner`는 이 러너를 상속하므로 챕터 2도 동일하게 적용된다.

### A3. annotation queue 생성 및 자동 등록 — 완료 (원격 반영됨)

원격 상태(2026-08-07 확인):

- 큐 `split-transcript-review` (`cmshqr216003iad0drugep418`), rubric 4종 모두 1.0~3.0으로 부착.
- 항목 14건, 전부 `PENDING` / `objectType=SESSION`. 대상은 ch1 v5.3.0 `split-v53-av2-*` 스윕이다
  (완전한 스윕이 `r4`와 `av2` 두 벌 있으나 assessor v2가 기본값으로 승격됐으므로 현행 동작과
  일치하는 쪽은 `av2`다. v5.3.1은 아직 smoke 1건뿐이라 전체 스윕이 없다).
- 1~3 score config 4종도 원격 생성 확인.
- idempotency 실증: 같은 명령을 재실행하면 `enqueued 0 / skipped 14`.

**실행 중 발견한 플랫폼 제약(중요)**: Langfuse Hobby 플랜은 **annotation queue를 프로젝트당 1개**만
허용한다. 기존 큐 `split-v52-human-review-20260805`(1~5 rubric 11종, 17건 전부 COMPLETED)가 있어
생성이 `405 Maximum number of annotation queues reached`로 실패했다. 또한 **큐 삭제·수정 API가 없어**
(생성·조회·항목 추가/삭제/할당만 존재) UI에서 직접 지워야 했다. 따라서 챕터별·후보별로 큐를 나누는
설계는 현재 플랜에서 불가능하며, 큐를 바꾸려면 매번 UI 삭제가 선행된다. 큐 교체 시 이미 입력된
점수는 트레이스·세션에 붙어 있어 보존된다.

`evaluation/annotation_queue.py`의 `TranscriptReviewQueue`와 CLI 서브커맨드 2개를 추가했다.

```bash
# 큐 생성 (1회). score config를 먼저 sync한 뒤 그 id로 rubric을 붙여 큐를 만든다.
uv run relationship-quest-eval sync-langfuse-annotation-queue

# 스윕 후 등록. run 디렉터리의 summary.json에서 terminalTraceId를 읽는다.
uv run relationship-quest-eval push-annotation-queue \
    --run evaluation-runs/<run-id> --run evaluation-runs/<run-id-2>
```

설계상 고정한 것:

- **두 연산 모두 idempotent다.** `ensure()`는 이름으로 기존 큐를 찾아 있으면 `UNCHANGED`,
  `enqueue()`는 큐에 이미 있는 objectId를 건너뛰고 배치 내 중복도 제거한다. 같은 스윕을 두 번
  밀어도 리뷰어에게 중복 작업이 가지 않고, 중단된 push는 그대로 다시 실행하면 이어진다.
- **큐 생성 시 rubric이 함께 붙는다.** `create_queue`가 `score_config_ids`를 필수로 받으므로
  큐와 score config가 따로 놀 수 없다. CLI가 sync를 먼저 돌린 뒤 그 id를 넘긴다.
- **run artifact에서 읽는다.** 라이브 실행 중이 아니라 끝난 run의 `summary.json`을 읽으므로,
  이미 provider 비용을 치른 스윕을 리뷰 때문에 다시 돌릴 일이 없다. `terminalTraceId`가 없는
  과거 run은 `traceIds`의 마지막 항목으로 대체한다.
- **네트워크 이전에 실패한다.** run 디렉터리 검증이 dotenv 로드보다 앞에 있어 잘못된 경로는
  자격증명 없이 즉시 `{"runStatus": "INVALID"}`로 끝난다.

**남은 것**: 사람이 큐 14건을 소진하며 4개 차원 점수와 코멘트를 입력한다.

**완료 기준**: 14건 × 4차원 = 56개 점수가 코멘트와 함께 입력된다. 1점 항목은 회귀 후보로
기록한다. 특히 `settlement_plausibility_v2`의 1점은 dialogue writer가 장부를 보지 못해 생기는
톤·판정 괴리의 첫 실측이므로 별도로 모은다.

## 5. Phase B — 실행 간 비교와 집계 자동화 (P2)

### B1. dataset run 연결 — 미착수

split 러너는 독립 트레이스만 만들고 데이터셋은 미러로만 존재해, 버전 간 비교를 로컬
`summary.json` 손집계로 하고 있다. 레거시 결합형 러너(`live.py`)는 이미 `run_experiment`로
이 구조를 갖췄으므로 새 개념이 아니라 복원이다.

split 러너는 시나리오 하나가 여러 턴 = 여러 트레이스라 `run_experiment`로 통째로 감싸려면
러너 구조를 건드려야 한다. 더 가벼운 경로는 종단 트레이스만 run에 링크하는 것이다.
종단 트레이스에는 이미 Golden 스코어가 붙어 있어 이것만으로 비교 화면이 채워진다.

```bash
langfuse api dataset-run-items create \
    --runName "<dataset>-<candidate>-rep01" \
    --datasetItemId <deterministic uuid5> \
    --traceId <terminal-trace-id>
```

데이터셋 아이템 id는 `sync_dev_dataset`에서 결정적 uuid5로 생성하므로 시나리오 id에서 계산된다.

### B2. observation 레벨 스코어 — 미착수

채점자 v2 비교의 "최초 시도 유효 91.7%(22/24) → 100%(30/30)", "repair 6회"를 지금 손으로 센다.
각 `assess-character-turn` observation에 BOOLEAN을 붙이면 질의 가능한 지표가 된다.
현재 observation 레벨 스코어가 하나도 없어 이 축이 비어 있다.

- `first_attempt_valid` — 1차 시도가 검증을 통과했는가
- `repair_used` — repair가 필요했는가

### B3. run 레벨 집계 — 미착수

레거시의 `deterministic_pass_rate`와 같은 패턴으로 스윕 종료 시 기록한다.

- 차원별 평균과 1점 비율 (사람 점수 입력 후)
- `assessment_first_attempt_rate`
- 완주율, 총 provider 시도 수, repair 수

**완료 기준**: 같은 데이터셋을 서로 다른 run 이름으로 두 번 실행했을 때 Langfuse 비교 화면에서
시나리오별 차이를 클릭해 들어갈 수 있고, 최초 시도 유효율이 손집계 없이 조회된다.

## 6. Phase C — 자동 평가 (게이트로는 쓰지 않는다)

1. **착수 조건**: Phase A로 사람 점수가 최소 30~50건 쌓인 뒤. 비교 대상이 없으면 judge가 맞는지
   알 수 없고, 검증되지 않은 judge는 관측이 아니라 소음이다.
2. **세팅**: A1과 글자 그대로 같은 앵커를 주고 1~3으로 출력하게 한다. 대상은
   `JUDGE_ELIGIBLE_TRIAGE_CONFIGS` 2종뿐이다. 평가 대상은 실시간 트래픽이 아니라 실험
   (dataset run) 데이터로 잡는다 — A2 덕분에 judge가 전사 전체를 본다.
3. **캘리브레이션**: 같은 트레이스에 사람 점수와 judge 점수가 나란히 붙으므로 일치율을 바로
   본다. 어긋나는 항목이 judge 프롬프트를 고칠 지점이다. 합의된 차원만 전수 스캔을 맡기고
   사람은 1점 판정과 불일치만 확인한다.

LLM judge는 5점 척도에서 사람보다 더 심하게 가운데로 뭉치지만 3점 + 명확한 앵커에서는 일관성이
올라간다. 1~3 전환과 judge 도입은 한 묶음의 결정이다.

**완료 기준**: 2개 차원에서 judge와 사람의 일치율이 측정되고, 채택할 차원과 유보할 차원이
근거와 함께 기록된다.

## 7. 하지 않을 것

1. 결정적 정산 판정을 Langfuse evaluator로 옮기지 않는다. 버전 고정·재현·회귀 테스트가 저장소
   안에 있어야 한다. Langfuse는 관측·비교·사람 워크플로를 맡고 판정은 코드가 소유한다.
2. judge 점수를 게이트에 넣지 않는다. 선별과 관측까지만.
3. 기존 1~5 컨피그를 수정하거나 삭제하지 않는다.
4. 차원을 합친 종합 점수를 만들지 않는다.

## 8. 근거

- Langfuse 문서: Evaluation Overview, Annotation Queues, LLM-as-a-Judge, Experiments via SDK
- REST 리소스 확인: `annotation-queues`, `dataset-run-items`, `score-configs`
- 저장소 현황: `score_catalog.py`, `split_chapter_live.py`, `langfuse_gateway.py`,
  `split_langfuse_gateway.py`
- langfuse 4.14.2 (v4 스타일 API)
