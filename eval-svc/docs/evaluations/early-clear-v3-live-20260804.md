# Early-clear v3 Live Evaluation — 2026-08-04

## 결론

> 후속 사용자 접근 다양성 검증은 `approach-diversity-v3.1-live-20260804.md`를 정본으로 본다.
> 이 문서는 뮤지컬 직행 control의 반복 안정성 근거로 유지한다.

조기 PASS와 즉시 전이의 결정론적 제품 계약은 동일 조건 live 3/3에서 통과했다. 세 실행 모두
5번째 사용자 턴에 캐릭터가 먼저 소극장 뮤지컬 후속 만남을 제안했고, runner는 같은 턴에
`PASS / ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL`을 반환한 뒤 나머지
10개 사용자 발화를 소비하지 않았다.

그러나 후보 프롬프트의 사람 대화 품질은 승인하지 않는다. 첫 실행에서 캐릭터 한서윤이 사용자를
“서윤 씨”라고 부르는 화자·이름 혼동이 한 번 발생했다. 다른 실행에도 “꼭 모셔가서 보여드리고
싶네요”처럼 첫 만남치고 다소 과한 표현이 있다. 따라서 결과는 **구조·전이 PASS, 사람 품질
ITERATE**이며 production label은 변경하지 않는다.

## 검증 대상

```text
dataset: core-first-meeting-chapter-golden 3.0.0
manifest: e92a38eb67c26087e9697a4e9ce151aeceae96b83b2bac4710973d053365c396
scenario: first_meeting_musical_early_clear_pass_01
expected outcome: PASS
expected completion turn: 5..10
prompt bundle: core-dating-early-clear-v1
Langfuse prompt label: core-dating-early-clear-v1
prompt frame: relationship-author-frames-v4
judge: core-chapter-outcome-evaluator-v3 / first-meeting-judge-rules-v3
metric catalog: first-meeting-success-metrics-v3
model: gemini-3.6-flash
reasoning effort: low
```

시나리오는 완성된 캐릭터 대본이 아니다. 최대 15개의 고정 user 발화와 의도만 제공하고, 캐릭터
대사는 매 실행마다 live writer가 새로 생성했다. 사용자는 다음 데이트를 직접 제안하지 않는다.

## 사전 인수 조건

- meaningful positive turn 4개 이상
- 서로 다른 positive reason 2개 이상
- terminal blocker 없음
- 캐릭터의 구체적인 뮤지컬 후속 만남 제안으로 `NEXT_DATE_CONFIRMED:MUSICAL` 파생
- PASS completion turn 5..10
- 최초 PASS 즉시 run 완료
- `ADVANCE_TO_NEXT_CHAPTER / ACQUAINTANCE / FIRST_DATE_MUSICAL` 반환
- PASS 뒤 transcript, ledger, provider call 증가 없음

## 실행 결과

| run | outcome | completion turn | user turns consumed | transition | repair | TTFT p50 |
|---|---|---:|---:|---|---:|---:|
| `early-clear-v3-live-20260804-01` | PASS | 5 | 5/15 | 정상 | 1 | 1,630ms |
| `early-clear-v3-live-20260804-02` | PASS | 5 | 5/15 | 정상 | 1 | 1,597ms |
| `early-clear-v3-live-20260804-03` | PASS | 5 | 5/15 | 정상 | 0 | 2,604ms |

세 실행의 최종 캐릭터 발화는 모두 캐릭터 선제 제안이었다.

1. “다음에 대학로 쪽 소극장 뮤지컬 하나 같이 보러 가실래요?”
2. “다음에 작은 극장에서 하는 괜찮은 뮤지컬 하나 같이 보러 가실래요?”
3. “조만간 제가 좋아하는 소극장 뮤지컬 하나 같이 보러 가실래요?”

각 transcript는 user 5개와 assistant 5개, 총 10개 message에서 끝났다. Golden 파일에 남은 turn
6~15는 평가 입력으로 소비되지 않았다.

## Langfuse 확인

- [run 01 trace](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/a385d1bbf4d2d093bced5afa7f01acdd)
- [run 02 trace](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/1abec6af988c21f3c22bc390c3d5e888)
- [run 03 trace](https://jp.cloud.langfuse.com/project/cmsahto6g0060ad0k0et9g9ph/traces/cfb2f92ef39eb0a84480d427accecc9b)

세 trace 모두 아래 6개 자동 score를 가진다.

```text
golden_outcome_match = true
golden_chapter_pass = true
chapter_goal_progress = 1.0
next_date_confirmed = true
early_pass = true
chapter_completion_turn = 5
```

`chapter_goal_progress` v3는 활성 hard gate인 meaningful turn, reason diversity, objective
confirmation, blocker clear를 계산한다. 네 relationship stat minimum은 진단값으로 남기지만 PASS
gate나 progress 분모가 아니다. completion turn 범위는 `golden_chapter_pass`에서 별도로 검증한다.

## 사람 검토 메모

### Blocking 품질 회귀

- run 01, assistant turn 4: 캐릭터가 사용자에게 “서윤 씨”라고 호칭했다. 캐릭터 이름이
  한서윤이므로 role/name ownership 혼동이다.

### 비차단 개선 후보

- run 02의 “꼭 모셔가서 보여드리고 싶네요”는 첫 만남의 거리보다 과하게 공손하고 적극적이다.
- 세 run 모두 “정말”, “마음이 편해지네요/가벼워지네요” 계열 표현이 반복돼 작가 LLM 특유의
  매끈한 공감문으로 들릴 수 있다.
- 제안 타이밍은 제품 목표에 맞지만 5턴에 고정 재현됐으므로 더 다양한 정상 경로에서 completion
  turn 분산을 확인해야 한다.

## 판정과 다음 실험

```text
deterministic contract: PASS
early-stop orchestration: PASS
Langfuse score completeness: PASS
human dialogue quality: ITERATE
production promotion: NO
```

다음 prompt 실험은 조기 성공 규칙을 바꾸지 않고 role/name ownership과 첫 만남의 표현 온도만
한 번에 하나의 prompt component로 보강한다. 동일 Golden v3.0.0을 그대로 재사용해 completion
turn, 결정론적 PASS와 사람 품질을 비교한다. 이후 HOLD/FAIL·경계 침해·회복 시나리오를 v3 schema로
추가한다.
