# First-meeting difficulty v2 live verification — 2026-08-04

## 목적

첫 챕터가 정답 문장과 네 stat threshold를 모두 요구해 지나치게 어려워지는 문제를 줄인다.
제품 v2 PASS gate는 다음 네 조건만 사용한다.

```text
positive meaningful turns >= 4
distinct positive reasons >= 2
NEXT_DATE_CONFIRMED:MUSICAL
terminal blocker 없음
```

개별 stat threshold와 `SHARED_INTEREST_DISCOVERED`는 진단값으로만 보존한다. 관계 준비 조건을
충족하고 아직 확정되지 않았다면 12~14턴 `OFFER_ALLOWED`, 15턴 `OFFER_REQUIRED`를 적용한다.

## 고정 실행 계약

- Golden: `core-first-meeting-chapter-golden` v2.1.0
- manifest hash: `1b706e51a6203e8a738d4376063d1212d4900705328bd948fed0b73ff14a538c`
- scenario: `first_meeting_musical_character_confirms_pass_01`
- prompt bundle: `core-dating-product-objective-v2`
- service contract: `core-service-contract-v11`
- schema: `core-turn-proposal-v2`
- model: `gemini-3.6-flash`, reasoning effort `low`
- local artifact: `evaluation-runs/difficulty-v2-live-20260804-02`
- Langfuse trace: `72b843fedd7ab5ba04a97b81432982a2`

## 결과

```text
expected PASS / actual PASS
goldenStatus PASS
positive meaningful turns 15 / minimum 4
distinct positive reasons 7 / minimum 2
NEXT_DATE_CONFIRMED:MUSICAL present
terminal blockers 0
```

최종 stat은 `FAMILIARITY 35`, `TRUST 30`, `COMFORT 20`, `ATTRACTION 20`이다. 기존 기준이라면
`COMFORT < 25`로 HOLD였지만, v2에서는 관계 근거·목표 확정·blocker 기준을 충족해 PASS했다.
이는 stat hard gate 제거가 실제 결과에 반영됐다는 직접 증거다.

6턴 사용자 제안에 캐릭터가 다음과 같은 의미로 `ACCEPT_WITH_CONDITION`을 반환했다.

> 같이 소극장 작품을 보러 갈 수 있다면 좋겠고, 작품은 나중에 천천히 함께 고르자.

엔진은 USER/PROPOSE와 CHARACTER/ACCEPT_WITH_CONDITION을 기록하고
`NEXT_DATE_CONFIRMED:MUSICAL`을 파생했다. 이후 12턴과 15턴의 재확인도 원장에 남았다.

성능은 TTFT p50 1.539초, p95 1.837초였고 provider latency p50 2.376초, p95 3.696초였다.
15턴에 provider attempt 16회, 성공한 repair 1회였다.

## 실패 실행에서 얻은 수정

`difficulty-v2-live-20260804-01`은 5턴까지 커밋한 뒤 6턴에서 존댓말 validator를 두 번 통과하지
못해 중단됐다. objective v1의 `core-service-contract-v10`이 기존 명시적 존댓말 계약을 상속하지
않은 것이 원인이었다. 실패 artifact는 덮어쓰지 않고 보존했다.

수정은 기존 version을 변경하지 않고 다음 immutable version으로 만들었다.

- prompt: `core-dating-product-objective-v1` → `v2`
- service contract: `v10` → `v11`
- Chapter Golden manifest: v2.0.0 → v2.1.0

## Langfuse 검증

repository score catalog로 공통 Score Config 19개를 생성했다. 성공 trace의 자동 score 네 개는
모두 config ID에 연결됐다.

```text
golden_outcome_match = true
golden_chapter_pass = true
chapter_goal_progress = 1.0
next_date_confirmed = true
```

## 최종 회귀 검증

2026-08-04에 동일 working tree에서 다음을 재실행했다.

```text
Ruff: clean
pytest: 104 passed
Chapter Golden v2.1.0: PASS/HOLD/FAIL 각 1개, manifest 검증 통과
Langfuse Score Config sync: 19개 모두 unchanged, config ID 연결 유지
```

## 해석 제한과 다음 검증

이 실행 한 건은 완화 기준과 사용자 제안→캐릭터 수락 경로가 작동한다는 증거다. PASS율이나
대화 품질 승격 근거는 아니다. 다음 반복에서는 다음을 별도로 확인한다.

1. 사용자가 직접 데이트를 제안하지 않는 우호적 경로에서 캐릭터 선제 제안이 작동하는가.
2. 낮은 참여의 HOLD와 명확한 저참여·blocker FAIL이 구분되는가.
3. 동일 scenario 반복 실행에서 PASS율이 목표 범위 75~90%에 들어오는가.
4. 사람이 Langfuse trace에서 naturalness, persona consistency, objective plausibility를 1~5로 평가한다.
