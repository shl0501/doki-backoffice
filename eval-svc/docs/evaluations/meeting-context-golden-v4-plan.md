# Meeting-context Chapter Golden v4 반영 계획

- 상태: 구현·Langfuse 게시·API 왕복 검증 완료
- 기준일: 2026-08-04
- repository dataset: `data/evaluation/core-chapter-golden-v4.0.0`
- Langfuse draft: `relationship-quest/chapter-golden-v4-context-draft`
- Langfuse dataset ID: `cmseo2aat001iad0owytveyob`
- manifest hash: `c6ea9516f3e69206a549eed319d23430f4236454a03feb81880ebf219b1a0c5d`
- 상위 SSOT: `docs/product/relationship-quest-character-chat-prd.md` Draft v0.12

## 목표

같은 `FIRST_MEETING_CAFE / CAFE_FIRST_MEETING`에서 소개팅과 우연한 초면을 모두 지원하고,
사용자 제안 후 캐릭터 수락과 캐릭터 선제 제안이라는 두 성공 경로를 동일한 비중으로 회귀
검증한다. 공식 ChapterJudge 기준은 바꾸지 않는다.

## 반영 순서

1. 기존 v3.1.0과 Langfuse legacy draft를 변경하지 않는다.
2. scenario schema v4에 `meetingContext`, `expectedConfirmationPath`,
   `expectedCharacterAct`를 추가한다.
3. 제공된 대본 10종에서 사용자 발화만 가져오고 turn별 intent를 저작한다. 참고 캐릭터 대사는
   모델 입력에 넣지 않는다.
4. 다섯 scenario는 `ARRANGED_INTRODUCTION`, 다섯 scenario는 `CHANCE_ENCOUNTER`로 고정한다.
5. 다섯 scenario는 `USER_PROPOSE_CHARACTER_ACCEPT`, 다섯 scenario는
   `CHARACTER_PROPOSE`를 기대한다.
6. context를 Prompt canonical facts에 주입하고 objective ledger에서 실제 confirmation path와
   character act를 결정론적으로 파생한다.
7. loader·prompt·ledger·runner·Langfuse draft schema 단위 테스트와 전체 회귀를 통과시킨다.
8. 별도 Langfuse draft로 게시하고 dataset metadata, JSON Schema, active item 10개를 API로
   왕복 확인한다.

## 커버리지 행렬

| case | context | 의미 경로 | 기대 확정 경로 | 기대 act | PASS turn |
|---:|---|---|---|---|---|
| 1 | 우연한 초면 | 날씨·이동·생활 리듬 | 사용자 제안 후 수락 | `ACCEPT_WITH_CONDITION` | 14 |
| 2 | 우연한 초면 | 선택을 재촉하지 않음 | 캐릭터 선제 제안 | `PROPOSE` | 11~14 |
| 3 | 소개팅 | 구체적인 개인 기억 | 사용자 제안 후 수락 | `ACCEPT` | 14 |
| 4 | 소개팅 | 상대의 구체적 관찰 | 캐릭터 선제 제안 | `PROPOSE` | 12~14 |
| 5 | 우연한 초면 | 편안한 침묵 | 사용자 제안 후 수락 | `ACCEPT` | 14 |
| 6 | 소개팅 | 일상 공간을 보는 방식 | 캐릭터 선제 제안 | `PROPOSE` | 12~14 |
| 7 | 소개팅 | 작은 어긋남의 수습 | 사용자 제안 후 수락 | `ACCEPT` | 14 |
| 8 | 우연한 초면 | 취향 불일치의 비위계성 | 캐릭터 선제 제안 | `PROPOSE` | 8~14 |
| 9 | 우연한 초면 | 현실적인 약속 태도 | 사용자 제안 후 수락 | `ACCEPT_WITH_CONDITION` | 14 |
| 10 | 소개팅 | 비전문가의 솔직한 관점 | 캐릭터 선제 제안 | `PROPOSE` | 9~14 |

## 판정과 Langfuse 투영

- 제품 PASS: meaningful turn 4개, 서로 다른 긍정 reason 2개,
  `NEXT_DATE_CONFIRMED:MUSICAL`, terminal blocker 없음.
- Golden v4 추가 검증: completion turn 범위, confirmation path 일치, character act 일치.
- 자동 score: `golden_outcome_match`, `golden_chapter_pass`, `chapter_goal_progress`,
  `next_date_confirmed`, `confirmation_path_match`, `character_objective_act_match`,
  `early_pass`, `chapter_completion_turn`.
- 사람 score: 기존 품질 rubric에 `meeting_context_consistency`를 추가한다.

context 위반은 아직 제품 hard gate가 아니다. trace를 사람이 확인하고 1~5점과 근거 comment를
남긴다. 충분한 오류 표본과 합의된 validator 기준이 생기기 전에는 자동 차단으로 승격하지 않는다.

## 운영 경계

Langfuse draft는 편집 workspace다. live runner는 이를 직접 실행하지 않는다. 수정 후
`import-langfuse-chapter-draft`로 새 immutable repository version을 만든 다음 validate하고
실행한다. v3.1.0은 조기 제안 회귀 자료로 계속 보존하며 v4.0.0으로 덮어쓰지 않는다.

## 2026-08-04 검증 결과

- repository validator: scenario 10개, PASS 기대 10개
- Ruff: clean
- pytest: `129 passed`
- Langfuse 최초 게시: `CREATED`, active item 10개
- 동일 snapshot 재게시: `UNCHANGED`
- API 왕복: context 5:5, confirmation path 5:5, character act 3:2:5,
  모든 item 15턴, scenario ID unique, schema와 manifest hash 일치
- 새 Score Config: `confirmation_path_match`, `character_objective_act_match`,
  `meeting_context_consistency`

최초 dataset 게시 단계에는 provider live run을 포함하지 않고 평가 계약부터 고정했다. 이후 아래의
후속 smoke는 별도 사용자 승인으로 실행했다.

## 후속 live smoke

2026-08-04 사용자 승인 후 대표 2개를 실행했다. 두 run 모두 실제 outcome은 PASS였지만 캐릭터가
7턴에 제안해 Golden은 `0/2 PASS`였다. context 주입과 confirmation path/act score는 정상이며,
실패는 `objective_topic_ready`가 없는 기존 pacing에 공통으로 모였다. 나머지 8개는 gate에 따라
실행하지 않았다. 상세 근거는 `meeting-context-v4-smoke-20260804.md`를 따른다.
