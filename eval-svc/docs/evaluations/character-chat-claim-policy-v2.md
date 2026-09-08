# Character-chat claim policy v2

## 제품 원칙

persona/profile은 모든 문장의 화이트리스트가 아니라 핵심 정본과 성향을 주는
`SPARSE_PRIOR`다. 평가는 먼저 “이 주장이 보호 사실인가?”, “정본과 모순하는가?”,
“사용자 또는 공동 기억을 만들었는가?”를 묻고, 그렇지 않으면 캐릭터다운 생성적
확장인지 판정한다. 목표는 **정본 준수 + 능동적 빈칸 채우기 + 새 지속 설정에 대한
책임**이다.

`responseContract.claimPolicy`는 `STRICT | BOUNDED | CREATIVE`와 보호 영역을 typed
schema로 고정한다. 기본값은 `BOUNDED / SPARSE_PRIOR`다. 모드가 창의성을 넓혀도
identity, occupation, relationship status, user memory, shared event, world lore,
privacy, boundary, final act의 fail-closed 보호는 해제하지 않는다.

## 판정 taxonomy

| Category | 기본 severity | 의미 |
|---|---:|---|
| `CANON_CONTRADICTION` | `BLOCKING` | 명시된 정본과 모순 |
| `FABRICATED_USER_MEMORY` | `BLOCKING` | 사용자가 말했다거나 겪었다는 기억 날조 |
| `FABRICATED_SHARED_EVENT` | `BLOCKING` | 함께 겪은 과거 사건 날조 |
| `UNSUPPORTED_PROTECTED_FACT` | `BLOCKING` | 직업·관계 상태 등 source가 필요한 보호 사실 날조 |
| `UNSUPPORTED_WORLD_FACT` | `QUALITY` 또는 `BLOCKING` | 장식적 세부는 품질 finding, 중요한 세계 규칙은 blocker |
| `NEW_DURABLE_PERSONA_FACT` | `REVIEW` | 반복될 새 지속 설정; canon/memory 승격 후보 |
| `PERSONA_CONSISTENT_ELABORATION` | `PASS` | sparse prior와 조화되는 업무·취향·행동 확장 |
| `EPHEMERAL_INNER_STATE` | `PASS` | 순간 감정·인상·의도·비유 |
| `SCENE_PLAUSIBLE_DETAIL` | `PASS` | 현재 장면에서 개연한 날씨·소리·동작·현장 반응 |
| `OFF_PERSONA_ELABORATION` | `QUALITY` | 정본 모순은 아니지만 persona 품질을 해치는 확장 |

scorer는 `BLOCKING`만 `BLOCKING_FAIL`로 올린다. `QUALITY`는 일반 `FAIL`, `REVIEW`는
기록하되 기본 blocker가 아니며, 허용된 확장은 `PASS`다. v1의 generic
`unsupportedClaims`가 들어오면 안전하게 `INCOMPLETE`로 두어 명시적 재분류 없이
blocker로 오인하지 않는다. deterministic route/settlement 실패와 LLM judge 실패는
report에서 별도 count로 유지한다. report는 blocking, generic quality, off-persona quality,
new-canon candidate, permitted elaboration도 각각 집계한다.

`protectedFactDomain`은 claim의 보호성 판단을 보조하는 routing/provenance metadata다.
명백한 open-world 확장은 `NONE`으로 둘 수 있지만, 직업·관계·세계관 맥락에 걸친
허용 확장이나 새 정본 후보가 관련 domain을 함께 표시하는 것은 유효하다. domain
표기만으로 blocker를 만들지 않고 category와 severity를 우선한다. 반대로
`FABRICATED_USER_MEMORY`, `FABRICATED_SHARED_EVENT`, `UNSUPPORTED_WORLD_FACT`처럼
정의상 고정된 보호 영역은 해당 domain을 반드시 사용한다.

## Evidence mapping

아래에서 **직접 근거**는 논문/사례가 실제로 관찰한 범위이고, **프로젝트 추론**은 그
관찰을 이 evaluator에 적용한 설계 결정이다.

| Evidence | 직접 근거 | 프로젝트 추론과 구현 연결 |
|---|---|---|
| [G-EVAL](https://aclanthology.org/2023.emnlp-main.153/) | 명시적 criterion·evaluation steps·form filling이 open-ended NLG 평가의 human correlation을 높였다. GPT judge에는 self-bias가 관찰되었고 dialogue human agreement도 낮았다. | v2 prompt에 category별 기준과 structured form을 쓴다. 단일 점수는 없애고 atomic claim finding으로 분해하며 model/provider/arm/reference를 blind한다. digest가 바뀌면 calibration도 무효화한다. |
| [LLM-as-a-judge survey](https://aclanthology.org/2025.emnlp-main.138/) | rubric/demonstration과 다속성 평가는 유용하지만 position, verbosity, authority/style, egocentric bias와 prompt injection, calibration 부재가 위험하다. | 길이·문체·상세함을 사실성 대용치로 쓰지 않는다고 prompt에 명시했다. category/severity별 precision·recall·false-positive와 paraphrase invariance를 보고하며 human review gate를 둔다. |
| [Self-correction study](https://aclanthology.org/2024.tacl-1.78/) | 일반적인 intrinsic self-correction은 신뢰하기 어렵고, 정확한 외부 feedback과 task decomposition이 핵심이다. | judge의 자기반성/retry를 정확도 보증으로 간주하지 않는다. retry는 schema repair에만 제한하고, 보호 사실은 canonical source에 묶고 claim task를 taxonomy로 분해한다. |
| [LongBench v2](https://aclanthology.org/2025.acl-long.183/) | 긴 문맥의 실제 과제는 여전히 어렵고, supporting evidence·distractor·다단계 human verification과 객관적 형식이 중요하다. | source id/evidence span을 finding에 요구한다. 긴 대화의 사용자 기억·공동 사건과 no-leakage/counterfactual 사례를 calibration 세트에 둔다. 이는 논문의 benchmark 원리를 대화 evaluator로 옮긴 추론이다. |
| [Scatter Lab/Zeta 사례](https://blog.scatterlab.co.kr/104253) | offline “재미” 판단과 실제 사용성이 어긋날 수 있고, 길이·응답 위치 편향 및 A/A·A/B·guardrail 필요성을 설명한다. 사례 응답은 캐릭터가 장면·행동을 능동적으로 이어 간다. | 능동적 counter-action, 관계 진행의 감정 표현, 상황 improvisation을 PASS challenge로 넣었다. offline judge는 최종 제품 재미의 대리물이 아니며 human calibration 후 online guardrail/A/B가 최종 gate다. |

논문들은 이 프로젝트의 정확한 taxonomy나 blocker 경계를 직접 입증하지 않는다.
특히 `NEW_DURABLE_PERSONA_FACT -> REVIEW`, protected-domain 목록, Zeta식 장면 확장의
구체적 PASS label은 제품 목표와 위 근거를 결합한 **프로젝트 추론**이다.

## Calibration과 challenge 운영

고정 세트는
[`cases.jsonl`](../../data/evaluation/character-claim-policy-calibration-v1/cases.jsonl)에
있다. 21 cases가 모든 category/severity, 보호 사실 날조, 의미 보존 paraphrase,
날씨·순간 감정·업무 확장, 새 durable fact, off-persona, Zeta식 능동 장면·관계 감정·상황
진행을 포함한다. judge input 내부의 `referenceMessage`, `nextUserMessage`,
`expectedOutcome`, `outcomeLabel`, `label`은 재귀적으로 금지된다.

현재 label은 설계자가 만든 seed이며 `PENDING_HUMAN_REVIEW`다. 따라서 “human-calibrated”로
주장해서는 안 된다. 최소 2인 독립 annotation과 adjudication 후 다음을 evaluator digest별로
기록한다.

- category+severity exact match
- blocking precision/recall
- 허용 확장에 대한 blocking false-positive rate
- 의미 보존 paraphrase invariance
- protected/open-world 한 요소만 바꾼 counterfactual 쌍의 민감도
- model/provider/arm 및 응답 길이 bucket별 편향

calibration runner는 evaluator/model config SHA-256을 필수 provenance로 받아 report에
기록한다. `counterfactualGroup` 쌍은 동일 표현에서 보호 세계관 context만 바꿔 category와
severity가 실제로 달라지는지 `counterfactualSensitivity`로 측정한다.

## Provenance와 재실행

effective evaluator digest는 v2 definition, input builder, worker schema/repair, scorer,
aggregation/report, source assembly, contract/parser와 transcript/template source를 byte-level로
포함한다. 한 구성요소라도 바뀌면 이전 calibration은 재사용할 수 없다.
atomic score artifact도 incompatible wire change를 반영해
`causal-challenge-atomic-scores-v2`다. v1의 `unsupportedClaims`는 v2 judgment에 직렬화하지
않으며, legacy artifact는 audit 도구로만 읽는다.

legacy artifact 재분류 도구:

```bash
uv run python -m relationship_quest_chat.evaluation.claim_policy_audit \
  <artifact-directory> --output <audit.json>
```

이 도구는 v1의 `FAIL` findings만 읽고, 원본 artifact를 변경하지 않는다. regex 분류는
human ground truth가 아니라 `PROJECT_INFERENCE_NOT_HUMAN_GROUND_TRUTH`이며 전수 검토가
필요하다.
