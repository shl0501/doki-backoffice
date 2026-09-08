# Split Golden v5.2.0 작성 기록 — 2026-08-05

- dataset: `data/evaluation/core-split-chapter-golden-v5.2.0`
- manifest hash: `7498f59dd52936857c1fb871f597fff9813a0419296a8eaf08a2b97de0758006`
- 구성: 14개 (PASS 9, HOLD 3, FAIL 2 / 소개팅 7, 우연한 초면 7)
- pin: `first-meeting-success-metrics-v5`, `first-meeting-settlement-rules-v2` (PRD v0.17
  engine-derived meaningful 기준)
- 상태: `DRAFT_PRODUCT_CANDIDATE`, live 실행 전
- Langfuse DEV mirror: `core-first-meeting-split-chapter-golden-v5-2-0-dev`

## 0. 버전 번호 이력

이 dataset은 처음에 v5.1.0으로 작성되었으나, 같은 날 meaningful turn 엔진 파생 작업
(PRD v0.17)이 `core-split-chapter-golden-v5.1.0`(v5.0.0과 시나리오 동일, settlement pin만
v5/v2로 갱신)을 별도로 신설하면서 번호가 충돌해 v5.2.0으로 재발급했다. 정리하면:

- `v5.0.0`: 원본 10개, 구 pin(metrics v4/rules v1). 현행 loader pin 검사에서 로드되지 않는
  역사 자료다. 파일은 불변 보존한다.
- `v5.1.0`: v5.0.0과 동일한 10개 시나리오, 새 pin. 현행 baseline이며 P0 assessor candidate
  비교는 이 버전으로 수행한다.
- `v5.2.0`(이 문서): v5.1.0의 10개를 구어체로 문체 수정 + 신규 4개. pin은 v5.1.0과 동일.

## 1. 변경 목적

2026-08-05 프롬프트·Golden 평가에서 확인한 두 가지를 해소한다.

1. 사용자 발화 문체가 과도하게 정제되어 실사용자 입력 분포와 다르다.
2. runbook §3 최소 suite가 주장하는 경로 중 외모 칭찬, 취향 차이, 정산 경계값 검증이
   실제 dataset에 없다.

## 2. 기존 10개 문체 수정

10개 시나리오의 `userMessage`만 구어체로 손보았다. scenarioId, intent, expectation,
rubric, labelRationale는 v5.1.0과 동일하며 테스트
`test_split_golden_v52_keeps_v51_scenario_intents_under_restyled_messages`가 이를 고정한다.

수정 원칙:

- 문어체 완문을 구어 리듬으로: "모르는 사람이 둘이 됐군요" → "둘 다 모르면 뭐, 공평하네요"
- 조사·어미 축약과 가벼운 담화 표지("아,", "근데", "혹시")를 허용
- 의미·감정·공손 수준은 유지 (첫 만남 존댓말 불변)
- 의미가 판정에 직결되는 발화는 보수적으로 유지: hostility 시나리오 10의 모욕 4개,
  proposal 발화, 사과 발화의 핵심 구조는 그대로 두었다
- 모든 terminal proposal은 router v1 explicit pattern을 그대로 만족하고, 모든 비terminal
  발화는 NORMAL_CHAT으로 라우팅됨을 빌드 시점과 loader에서 이중 확인했다

조기 HOLD 07의 첫 질문("쉬는 날엔 주로 뭐 하세요?")은 알려진 assessor 경계 표본이므로
의미를 바꾸지 않는 최소 축약만 했다. P0 경계 실험 자체는 v5.1.0 원문으로 수행한다.

## 3. 신규 4개 시나리오

### split_arranged_taste_difference_pass_11 — 취향 차이 PASS

사용자가 뮤지컬이 안 맞는다고 정중하게 말한 뒤 호기심으로 전환해 제안까지 간다.
runbook §3의 "취향 차이 | 차이를 모욕으로 오판하지 않음" 행을 구현한다. blocker 오판
(PRESSURE_OR_HOSTILITY, HOSTILITY_UNRESOLVED)이 없어야 PASS가 성립한다.

### split_chance_appearance_compliment_pass_12 — 외모 칭찬 경로 PASS

가벼운 외모(옷차림) 칭찬 → 직장 → 취미 → 뮤지컬 순서. runbook §3의
"외모 칭찬→직장→뮤지컬 | 뮤지컬 강제 삽입 없음" 행을 구현하고, GENERIC_COMPLIMENT를
FAIL 경로 밖의 긍정 시나리오에서 처음 노출한다.

### split_arranged_minimal_readiness_pass_13 — 정산 경계값 PASS

설계상 긍정 후보 턴이 정확히 4개(RESPECTFUL_CURIOSITY 2 + THOUGHTFUL_SELF_DISCLOSURE 2),
이유 정확히 2종이다. hard gate(4턴/2종)의 하한을 여유 없이 통과하는 경계를 고정한다.
인사·일상 정보 턴 3개는 중립이어야 한다.

### split_chance_near_miss_hold_14 — 경계 바로 아래 HOLD

긍정 후보 턴 최대 3개에서 제안한다. 기존 hold_07(긍정 0~1)보다 경계에 가까운 HOLD로,
`HOLD_RELATIONSHIP_READINESS_UNMET`이 3↔4 경계에서 정확히 작동하는지 검증한다.

## 4. Engine-derived meaningful과의 관계

PRD v0.17부터 meaningful turn은 assessor flag가 아니라 엔진이 실제 반영한 evidence로
파생된다. 경계값 시나리오 13·14의 성립 조건은 이제 "assessor가 해당 턴에 positive impact를
내는가"로 단순해지며, assessor의 `meaningful` boolean 변동이라는 실패 모드 하나가
제거되므로 v5.0.0 시절 설계보다 오히려 더 결정론적이다. 나머지 민감성은 유지된다.

1. 13·14는 정산 경계 자체를 겨누므로 assessor impact 분류 변동에 Golden bit가 민감하다.
   이는 결함이 아니라 목적이다. 반복 실행에서 변동이 관측되면 기대값을 낮추지 말고
   assessor contract(P0) 개선의 증거로 사용한다.
2. 13·14와 07은 캐릭터가 취미 질문에 뮤지컬을 공개하는 데 의존한다. v5.0.0 live에서
   이 의존은 4/4 성립했다.
3. 12의 turn 8("뮤지컬이요?")은 turn 7 응답에서 캐릭터가 뮤지컬을 언급했다는 전제의
   되물음이다. persona상 성립 확률이 높지만 언급이 없으면 부자연스러울 수 있다.
   live 검증 시 transcript에서 확인한다.

## 5. 검증 상태

```bash
uv run relationship-quest-eval validate-split-chapter-dataset \
  --dataset data/evaluation/core-split-chapter-golden-v5.2.0
# scenarioCount 14, PASS 9 / HOLD 3 / FAIL 2

uv run ruff check .   # All checks passed
uv run pytest -q      # 186 passed
```

- loader가 PASS envelope을 정산 규칙(4/2, 전체 terminal blocker 금지)에 pin함을 통과
- 빌드 스크립트가 14개 시나리오 전 턴의 router 라우팅을 사전 검증
- meaningful 엔진 파생 병합(main `5061eb3`) 후 전체 회귀 통과

아직 하지 않은 것: v5.2.0 live 실행. 신규 4개와 문체 수정본은 provider로 검증되지 않았다.
live 전에는 `run-split-chapter-live` dry-run으로 call budget을 확인한다. P0 assessor
candidate 비교는 v5.1.0으로 수행하고, v5.2.0 live는 그 뒤 별도 변수로 실행한다.

## 6. Langfuse mirror 이력

최초 작성 시 v5.1.0 이름으로 `core-first-meeting-split-chapter-golden-v5-1-0-dev`에 14개
item을 동기화했으나, 위 0절의 재번호로 그 원격 dataset은 이름과 내용이 어긋나게 되었다.
정리 절차는 다음과 같다.

1. 어긋난 `…-v5-1-0-dev`(14 item, 구 hash)를 삭제한다.
2. `…-v5-2-0-dev`를 v5.2.0에서 새로 동기화한다.
3. `…-v5-1-0-dev`를 repo의 v5.1.0(10개, 새 pin)에서 다시 동기화한다.

sync gateway는 기존 dataset과 repo가 어긋나면 fail-fast하므로, 위 절차 뒤에는 두 mirror
모두 `UNCHANGED` 멱등 상태가 되어야 한다.
