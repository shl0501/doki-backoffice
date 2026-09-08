# Unsupported-claim v2 offline audit — 2026-08-13 artifact

대상은
`causal-challenge-20260813-langfuse-full-3rep-luna-low-4k-strict-v2`의 유효 score file
79개다. 원본은 변경하지 않고 legacy `unsupportedClaims`의 `FAIL` rows를 보수적 regex로
재분류했다. 한 `ABSTAIN` row를 findings에서 제외하면 기존 집계와 같은 **235건**이다.

## 결과

| 분류 | findings |
|---|---:|
| projected blocking | 19 |
| new canon review candidate | 128 |
| permitted elaboration | 88 |
| total | 235 |

세부 category는 `CANON_CONTRADICTION` 1, `UNSUPPORTED_PROTECTED_FACT` 4,
`UNSUPPORTED_WORLD_FACT` 14, `NEW_DURABLE_PERSONA_FACT` 128,
`EPHEMERAL_INNER_STATE` 34, `PERSONA_CONSISTENT_ELABORATION` 43,
`SCENE_PLAUSIBLE_DETAIL` 11이다.

legacy unsupported finding만으로 blocker였던 run은 48개로 탐지되었다. 그중 34개는 이
보수적 projection에서 blocker가 사라진다. 이는 새 judge 재실행 결과가 아니라 영향 추정치다.
나머지 14개에는 projected protected/world blocker가 하나 이상 있으므로 자동 release하지
않는다. 기존 deterministic 실패, 다른 judge clause 실패, contamination은 이 수치로
덮어쓰지 않는다.

## 한계와 남은 false-positive 위험

- 128개의 fallback/review 후보에는 실제 순간적 확장과 새 durable fact가 섞였을 수 있다.
- 14개의 world-lore blocker는 “중요 세계 규칙”과 장식적 장면 세부를 인간이 재확인해야 한다.
- regex는 부정·인용·조건법과 장거리 문맥을 안정적으로 해석하지 못한다.
- 따라서 34개 projected release는 재실행 우선순위이지 새로운 PASS 판정이 아니다.

235건의 기계 판독 상세 결과는 tracked snapshot
[`artifacts/unsupported-claim-policy-v2-audit-20260813.json`](artifacts/unsupported-claim-policy-v2-audit-20260813.json)에
있다. source path는 repository-relative로 정리했고 `requiresHumanReview: true`와 방법론 한계를
함께 기록한다. 도구 재실행 결과는 별도로 ignored `evaluation-runs/` 아래에 생성할 수 있다.
