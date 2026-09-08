# 활성 캐릭터 FREE_CHAT 라이브 검증 — 2026-09-04

## 결론

새 FREE_CHAT 네 개의 모든 배경에서 `default`와 `no-proposal` 사용자 스크립트를 실제 provider로
실행했다. 12개 배경 × 2개 스크립트, 총 24/24 실행이 `COMPLETED`로 끝났다.

| 캐릭터 | bundle | 배경 | 결과 |
|---|---|---|---:|
| 이서연 | `lee-seoyeon-video-call-r1` | CAFE, EXHIBITION, YAJANG | 6/6 |
| 이하은 | `lee-haeun-video-call-r1` | CAFE, BOOKSTORE, HOME | 6/6 |
| 한소민 | `han-somin-video-call-r1` | CAFE, PARK, REHEARSAL_ROOM | 6/6 |
| 서지안 | `seo-jian-video-call-r1` | LIBRARY, CAMPUS_STREET, WALK_HOME | 6/6 |

각 실행은 opening 1회와 사용자 턴 4회로 dialogue provider를 5회 호출했다. FREE_CHAT bundle에는
assessment와 final writer가 없으므로 assessor 호출은 모든 실행에서 0회였다. 상대가 통화를 끝낸 마지막
턴에는 붙잡지 않고 다음 연락을 기약하는 응답이 생성됐다.

## 실행 근거

- 하네스: `scripts/free_chat_dry_run.py`
- 결과 디렉터리: `_workspace/active-character-free-chat-live-20260904/`
- 파일 수: 24개 JSON
- 검증 필드: `mode=live`, `dialogueCalls=5`, `assessorCalls=0`, `chapterStatus=COMPLETED`

## 관찰과 한계

한소민 PARK/default의 첫 opening 생성은 문장 수 validator에 한 번 걸렸고, 하네스의 제한된 1회
재시도에서 정상 응답을 받아 최종 실행은 통과했다. 이는 콘텐츠 수정이 필요한 반복 실패로 분류하지
않았지만, provider 출력의 확률적 변동 사례로 남긴다.

`no-proposal` 스크립트에서는 캐릭터가 다음 연락을 먼저 제안하는 자연스러운 initiative가 관찰됐으나,
다음 대면 약속을 매번 먼저 제안하도록 강제하지는 않았다. 현재 계약의 의미는 “필요할 때 제안할 수 있음”이지
매 통화의 필수 beat가 아니다. 운영 DB, Langfuse와 운영 API에는 쓰지 않았다.
