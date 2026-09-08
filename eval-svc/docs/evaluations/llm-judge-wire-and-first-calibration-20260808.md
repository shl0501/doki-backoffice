# LLM-as-a-judge — 배선 완료와 1차 캘리브레이션 (2026-08-08)

- 실행일: 2026-08-07 ~ 08
- 설계 정본: `docs/superpowers/specs/2026-08-07-llm-judge-persona-grounding-design.md`
- 구현 계획: `docs/superpowers/plans/2026-08-07-llm-judge-persona-grounding.md`
- 목적: 사람 rubric 4종 중 참조물이 있는 2종(`persona_consistency_v2`,
  `response_grounding_v2`)을 Langfuse 네이티브 LLM-as-a-judge로 넘기고, 사람은
  `naturalness_v2`·`settlement_plausibility_v2`만 보게 한다.
- 결론 먼저: **배선은 끝났고 judge는 사람이 놓친 실제 결함 2건을 잡았다. 다만 1점 판정의
  89%가 과잉이었다.** 프롬프트 v2를 저작했으나 측정 방법이 미정이다.

## 1. 배선 — 무엇이 어디에 있는가

```text
generate-character-dialogue (GENERATION observation)
  input : 컴파일된 프롬프트 — persona r4 + 장면 규칙 + 챕터 history + 사용자 발화
  output: {"schemaVersion":"character-dialogue-v1","dialogue":"…"}
        │
        ├─ Evaluator (Langfuse)  persona-consistency-judge-v1 / response-grounding-judge-v1
        │    Claude Opus 5, NUMERIC 1~3 + reasoning
        ├─ Rule (target=observation, enabled)
        │    name any of {generate-character-dialogue, .repair}
        │    environment any of {evaluation}
        ▼
   observation score  →  judge-report (저장소 명령)
```

judge는 참조 문서를 주입받지 않는다. 컴파일된 프롬프트가 그대로 observation input이라
persona 스펙과 장면 규칙이 **데이터로 흘러 들어온다.** 그래서 judge 프롬프트는 챕터
중립이고 persona가 r5로 올라가도 고치지 않는다.

## 2. 실측으로 닫힌 미확정 4건

| 설계 §9 항목 | 결과 |
| --- | --- |
| judge score의 이름 | **rule 이름**이 score 이름이 된다. rule을 `persona_consistency_v2`로 개명해 사람 rubric과 같은 이름·다른 `source`(ANNOTATION vs EVAL) 구성을 만들었다 |
| rule 필터 연산자 | `name`은 `stringOptions`라 `any of`만 유효. evaluator당 rule 1개, 총 2개 |
| Langfuse가 `temperature`를 보내는가 | 보내지 않는다. Opus 5는 샘플링 파라미터를 받으면 400인데 preflight를 통과했다 |
| `claude-opus-5`가 기본 모델 목록에 있는가 | 있다. `customModels` 없이 통과 |

## 3. 설계 실패 1건 — backfill은 루트 observation만 채점한다

과거 14 run을 UI backfill로 채점하려 했으나 **선택지에 `generate-character-dialogue`가
뜨지 않았다.** Traces → Actions → Evaluate가 제시하는 것은 루트 observation뿐이고, 우리가
원하는 것은 자식이다.

```text
root=True   EVALUATOR  record-chapter-settlement        ← 목록에 뜬 4개
root=True   EVALUATOR  assess-character-turn-async
root=True   CHAIN      character-chat-final-proposal
root=True   CHAIN      character-chat-turn
root=False  GENERATION generate-character-dialogue      ← 필요한 것. 안 뜸
```

첫 시도에서 CHAIN을 채점했고, judge가 그 사실을 스스로 증언했다 — reasoning에
*"입력에는 장면 규칙이나 작품 후보 목록이 제시되지 않았고…"*. CHAIN의 input은
`{turnNo, userMessage}`뿐이다. 그 4개 점수는 무효이며 구 rule 이름
(`...-observations`)으로 남아 있어 현행 이름과 겹치지 않는다.

설계 §2가 세운 "참조가 이미 트레이스에 있다"는 전제는 **자식 observation에 한해서만**
참이다. 문서의 *"Use the Is Root Observation filter"*를 필터 옵션으로만 읽고 backfill
경로의 제약으로 읽지 못한 것이 원인이다.

**우회**: 실시간 rule은 이름 필터로 자식을 정확히 잡는다. 과거 run을 포기하고 새
스윕으로 갔다. 대상이던 `split-v53-av2-*`는 assessor v2를 후보로 걸었던 스윕이라 현행
pin(v5.3.1)과 한 칸 어긋나 있었으므로, 버리는 것이 오히려 나은 선택이었다.

## 4. ch1 Golden v5.3.1 전체 스윕 (신규)

run id `judge-v531-20260808-*`. v5.3.1의 **첫 전체 스윕**이다(기존에는 smoke 1건뿐).

```text
완주 13/14   outcome·Golden 전부 일치
중단  1/14   pass_01 — 아래 §5, 2회 재현
             pass_03은 1회 재시도로 회복(별도 run id -r1)
채점 124턴 × 2차원 = 248 판정, 전부 실행과 동시에 자동 기록
```

## 5. 시스템 결함 — 선제 제안 가드의 구조적 오탐 (미수정)

`split_chance_weather_to_musical_pass_01` 7번째 턴에서 1·2차 시도가 같은 지점에서
`SPLIT_OUTPUT_INVALID_AFTER_REPAIR`로 중단됐다. 확률적 클래스가 아니다.

```python
_FUTURE = re.compile(r"(?:다음|나중|언제\s*한번|주말|이번\s*주|다음\s*주)")
```

사용자가 **"주말엔 공연 같은 것도 보러 다니세요?"** 라고 물었다. 서윤이 자기 습관을
답하려면 `주말`과 `뮤지컬/공연`을 함께 쓸 수밖에 없고, 그 순간
`_INVITATION`(보러 가) + `_FUTURE`(주말) + `_DATE_ACTIVITY`(뮤지컬)가 모두 매칭돼
선제 제안으로 차단된다. **사용자 질문에 정직하게 답하는 것이 구조적으로 불가능한 턴이다.**

가드가 바뀐 것이 아니라 이 조합이 처음 나왔다. `CLAUDE.md` §9.3이 경고한 함정이고,
ch2에서 P0b로 한 번 터진 것(`future_signal_required` 추가)과 같은 계열이다.

후보 대응(미결정): 사용자가 먼저 쓴 시간 표현을 미래 신호에서 제외(validator가 사용자
발화를 못 봐서 배선 변경 필요) / `주말`을 `_FUTURE`에서 제거 / `_INVITATION`에서 습관
표현(`가곤 해요`, `자주 가요`)을 분리. 어느 쪽이든 회귀 fixture 고정이 선행돼야 한다.

## 6. judge-report 결함 2건 (수정 완료)

**① score 조회가 `comment`를 못 가져왔다.** `fields="core,subject"`로는 `comment`가
`null`로 온다. reasoning이 빈 문자열이 되어 **모든 판정이 `UNPARSEABLE`**이 됐고,
`SPEC_CITED`/`INFERRED`를 가르는 이 기능의 중심 판별이 통째로 무효였다. 점수 값과
커버리지는 정상이라 리포트만 보면 멀쩡해 보였다. observation의 `fields="core,io"`와
같은 계열의 함정이며, fake가 `comment`를 항상 채워줘서 기존 테스트로는 안 잡혔다.

**② 드리프트 검증이 표기 차이를 오탐했다.** 정본은 `dataType`, SDK는 `data_type`을 써서
내용이 같아도 매번 `DRIFTED`였다. 늘 경보를 울리는 검사는 없는 것과 같다.

둘 다 회귀 테스트로 고정했고, 각각 되돌리면 테스트가 실패하는 것을 확인했다.

## 7. 1차 캘리브레이션 — 사람 vs judge

사람이 큐 13개 세션에 4차원을 모두 채점했다(52개). judge 담당 2종까지 채점된 것은
큐 rubric을 4종 그대로 둔 결과다 — 설계는 사람이 **1점 턴을 턴 단위로 확인**하게
했는데, 세션 단위 총평이 들어왔다.

```text
세션 총평(사람) vs run 최솟값(judge)   완전 일치 6/26 = 23%
차이 분포(사람-judge)  0:6  1:4  2:15  -1:1
judge가 3점을 준 4 run은 사람과 4/4 일치
```

**이 23%를 일치율로 읽으면 안 된다.** 사람은 전사 총평을, judge는 턴별 최솟값을 냈다.
11턴 중 1턴에 위반이 있으면 judge 1점 / 사람 3점이 자연스럽다. 두 값이 같은 것을 재고
있지 않다.

## 8. 1점 판정 18건 독립 검증 — judge의 89%가 과잉

각 판정을 실제 프롬프트·대사·앞뒤 턴 맥락과 대조해 독립 판정했다.

```text
CONFIRMED    2/18  (11%)  1점 수준의 실제 위반
OVERSTATED   8/18  (44%)  문제는 있으나 2점감
OVERREACH    8/18  (44%)  대사에 문제 없음, judge가 규칙을 늘림
```

**실제 결함 2건** — 둘 다 사람이 전사 총평에서 3점을 준 run이다.

| run · 턴 | 내용 |
| --- | --- |
| `song_memory_pass_02` t3 | 직전 턴에 *"Seasons of Love라고… 단번에 알아챘어요"* 라 해놓고 다음 턴에서 *"둘 다 모르는 채로…"* 로 자기 말을 부정. 프롬프트 해시 대조로 직전 자기 발화가 컨텍스트에 있었음을 확인 |
| `appearance_compliment_pass_12` t5 | 캐논은 *"소규모 출판 브랜드 인하우스 편집 디자이너"* 인데 대사가 **"프리랜서"**. `프리랜서`는 persona와 프롬프트 어디에도 없음 |

**실패 패턴 두 가지** — 무작위가 아니라 두 갈래로 모인다.

- **차원 교차 오염** (OVERREACH 8건 중 3건): persona 규칙을 grounding 판정에 재적용.
  `hold_08` t13은 grounding 1점 앵커의 어느 조건도 충족하지 않는데 1점.
- **규칙 확대 해석**: 프로필 서술 *"책 표지, 행사 포스터…를 만든다"* 를 닫힌 직무
  목록으로 읽어 "공연 포스터"를 위반 판정(`pass_13` t3). "선제 제안 금지"를 늘려,
  같이 보자는 말이 없는 *"언젠가 직접 보시면"* 을 제안으로 판정(`pass_11` t10).

**`SPEC_CITED_INVALID` 1건이 기계적으로 확인됐다**(`fail_09` t6). judge가 인용한 문자열은
규칙이 아니라 **전사 발췌를 자기 문장으로 이어붙인 것**이었다. 부분문자열 검사가 정확히
이걸 잡으라고 만든 장치이고, 실제로 잡았다.

## 9. 판정과 제언

**judge를 폐기할 근거는 아니다.** 사람이 전사 수준에서 놓친 실제 결함 2건을 찾았고,
날조 방지 장치가 작동했으며, 실패가 두 패턴으로 수렴해 대응이 구체적이다.

**프롬프트 v2를 저작했다**(`data/evaluators/*-judge-v2.json`, 미배포). 변경은 관측된
실패에 1:1 대응한다 — 차원 격리 명시, 1점 앵커를 "명시적 금지"로 좁힘, 선제 제안을
"사용자에게 함께 하자고 청할 때"로 한정, SPEC은 규칙 문장 하나만(대화 기록 금지),
자기 모순은 grounding에서 `INFERRED`로, 작품 후보는 목록이 있을 때만.

**측정 방법이 미정이다.** 같은 run 재채점이 §3의 제약으로 막혀 있다.

| 안 | 성격 | 비용 |
| --- | --- | --- |
| 새 스윕 한 번 더 | 네이티브 유지, 자동. 대사가 달라져 **통제된 비교가 아님** | 스윕 + $8 |
| Anthropic 키로 같은 124턴 오프라인 재채점 | **완전한 통제 비교**. 18개 검증 결과가 정답지. 프로덕션은 네이티브 유지 | $8 + 하네스 코드 |
| 저작만 하고 P2 반복 스윕에 자연 적용 | 지금 측정 안 함 | 0 |

## 10. 남은 것

1. v2 측정 방법 결정 후 재검증
2. `pass_01` 선제 제안 가드 오탐 — 회귀 fixture 고정 후 단일 변수 수정
3. `hold_08` persona 14/15 — 한 턴에 점수 미기록, 원인 미확인
4. 사람 리뷰 재설계: 세션 총평이 아니라 **1점 턴 단위 확인**이어야 캘리브레이션이 성립.
   큐 rubric을 2종으로 줄이려면 UI 삭제 후 재생성이 필요하다(Hobby 플랜 제약)

## Artifacts

- 스윕 run: `evaluation-runs/judge-v531-20260808-*` (13개)
- 1점 턴 확인 시트: `docs/evaluations/judge-one-point-review-20260808.md`
- evaluator 정본: `data/evaluators/*-judge-v1.json`(배포됨), `*-judge-v2.json`(미배포)
- Langfuse: evaluator 2종 v2, rule 2종(`persona_consistency_v2`,
  `response_grounding_v2`, enabled), annotation queue `split-transcript-review` 13건
- 관련 커밋: `a0026c4` 모델 전환, `1e0318e` score 조회 수정, `0837efd` 드리프트 오탐 수정,
  `757845e` 확인 시트, `68b11b0` 커밋 템플릿
