# AI 에이전트 캐릭터 온보딩

이 문서는 신규 캐릭터 온보딩 순서의 정본이다. AI 에이전트는 platform admin과 chat
admin 두 제어 평면만 사용하며, 프론트엔드를 전제하지 않는다. endpoint 주소, 인증
헤더, 역할, 멱등성 키와 상세 요청 계약은 [캐릭터 API 계약](../contracts/character-apis.md)을
따른다. api-server와 chat-svc의 런북은 각 서비스의 세부 구현을 설명하는 보조 문서다.

신규 캐릭터에는 relationship-quest-chat의 git `data/` 저작과 CLI 발행 경로를 사용하지
않는다. 이 경로는 기존 다섯 캐릭터의 이력 보존용으로 동결됐다.

## 완료 조건

다음 조건을 모두 만족해야 온보딩이 끝난다.

- platform 원장에 읽기 전용 `characterUid` 1개와 `chapterUid` 4개가 발급돼 있다.
- 발행된 `character-quest-v4`가 같은 UID와 mode/stage를 담고 있다.
- 챕터 동기화 응답의 `synced`가 4이고 `uid_mismatch`가 발생하지 않는다.
- 정확히 세 `CHAPTER`와 하나 이상의 연속된 `FREE_CHAT`이 모두 동기화되어 `chatReady=true`다.
- 원장 행이 활성이고 공개 프로필·챕터 조회와 대화 스모크가 통과한다.

## 1. 정체성을 먼저 발급한다

platform admin의 `POST /api/v1/admin/characters`로 비활성 초안 행을 만든다.
`isActive`는 `false`로 둔다. `handle`은 platform의 공개 별칭이고 catalog 검증 주소에는
원장이 발급한 canonical `characterUid`를 사용한다.

응답에서 다음 값을 그대로 기록한다.

- `id`는 이후 platform 요청의 경로에 사용한다.
- `characterUid`는 캐릭터 정체성 사본에 사용한다.
- `chapterSlots`의 number 1~4와 각 `chapterUid`, `mode`, `entryStage`는 챕터 정체성 사본에 사용한다.

UID는 원장이 발급하는 읽기 전용 값이다. 생성이나 수정 요청 본문에 UID를 넣지 않으며,
이미 발급된 값을 새로 만들거나 치환하지 않는다.

## 2. 받은 UID로 팩을 저작한다

페르소나, 진행 챕터 정의 3개, FREE_CHAT 정의 1개, 분할 프롬프트, 관계 프로필과 퀘스트를
하나의 팩 아티팩트로 저작한다. 퀘스트는 `character-quest-v4`이며, 1단계에서 받은 UID를
다음 위치에 기입한다.

```json
{
  "schemaVersion": "character-quest-v4",
  "questRevision": "new-character-quest-v1",
  "characterId": "new-character",
  "characterUid": "11111111-1111-4111-8111-111111111111",
  "personaRevision": "new-character-persona-r1",
  "chapters": [
    {
      "chapterId": "NEW_CHARACTER_FIRST_MEETING",
      "chapterUid": "21111111-1111-4111-8111-111111111111",
      "number": 1,
      "mode": "CHAPTER",
      "entryStage": "STRANGER",
      "turnLimit": 15,
      "chapterRevision": "new-character-first-meeting-v1",
      "profileRevision": "new-character-first-meeting-r1"
    },
    {
      "chapterId": "NEW_CHARACTER_GETTING_CLOSER",
      "chapterUid": "31111111-1111-4111-8111-111111111111",
      "number": 2,
      "mode": "CHAPTER",
      "entryStage": "ACQUAINTANCE",
      "turnLimit": 15,
      "chapterRevision": "new-character-getting-closer-v1",
      "profileRevision": "new-character-getting-closer-r1"
    },
    {
      "chapterId": "NEW_CHARACTER_FLIRTING",
      "chapterUid": "41111111-1111-4111-8111-111111111111",
      "number": 3,
      "mode": "CHAPTER",
      "entryStage": "FLIRTING",
      "turnLimit": 15,
      "chapterRevision": "new-character-flirting-v1",
      "profileRevision": "new-character-flirting-r1"
    },
    {
      "chapterId": "NEW_CHARACTER_VIDEO_CALL",
      "chapterUid": "51111111-1111-4111-8111-111111111111",
      "number": 4,
      "mode": "FREE_CHAT",
      "entryStage": "DATING",
      "turnLimit": null,
      "chapterRevision": "new-character-video-call-v1",
      "profileRevision": "new-character-video-call-r1"
    }
  ]
}
```

예시 UUID를 복사하지 않고 1단계 응답 값을 사용한다. 챕터 배열의 number 순서와
`chapterSlots`의 number를 일치시키며, UID를 퀘스트 안에서 중복 사용하지 않는다.

팩을 tar 아티팩트로 만들고 SHA-256을 계산한다. 아티팩트 경로와 tar 구성 규칙은
[아티팩트 반입 계약](../contracts/character-apis.md#아티팩트-반입-b-1)을 따른다.

## 3. chat admin에서 검증하고 발행한다

[Draft 라이프사이클](../contracts/character-apis.md#draft-라이프사이클)의 순서대로 Draft
생성, validate, submit, approve, promotion을 실행한다. mutation마다 새
`Idempotency-Key`를 사용하고, 응답이 불확실한 동일 요청을 재시도할 때만 같은 키를
재사용한다.

- Draft 생성 실패는 아티팩트 URI·해시·revision 또는 AUTHOR 권한을 확인하라는 뜻이다.
- validate 실패는 v4 스키마, UID 형식·중복, revision closure 또는 tar 구성을 고쳐야
  한다는 뜻이다.
- submit 실패는 검증된 현재 draft version과 요청 version이 다르다는 뜻이다.
- approve 실패는 REVIEWER 권한, 현재 상태 또는 이미 끝난 review를 확인하라는 뜻이다.
- promotion 실패는 PROMOTER 권한, release head, 환경 정책 또는 content DB 의존성을
  확인하라는 뜻이다. `PENDING`이면 같은 멱등성 키로 상태를 확인한다.

promotion의 `state=PUBLISHED`와 `verifyStatus=PASSED`를 확인한 뒤에만 다음 단계로 간다.

## 4. canonical UID를 동기화한 뒤 활성화한다

platform admin에서 다음 순서를 지킨다.

1. `POST /api/v1/admin/characters/{id}/chapters/sync`를 호출한다. backoffice는 원장의
   `characterUid`로 `GET /v1/characters/{characterUid}`를 요청하며 별칭 fallback을 하지 않는다.
   응답의 `synced`가
   4이고 각 `chapterUid`, `mode`, `entryStage`가 1단계 기록과 일치하는지 확인한다. 4번
   `FREE_CHAT`의 `turnLimit`은 `null`이어야 한다.
2. 필요한 voice·미디어가 모두 연결됐는지 확인한다.
3. `PATCH /api/v1/admin/characters/{id}`에 `isActive: true`를 보내 활성화한다.

동기화나 활성화가 422 `uid_mismatch`로 실패하면 원장 UID를
수정하지 않는다. 퀘스트 v4의 `characterUid`, 각 `chapterUid`, mode/stage와 챕터 순서를 1단계 기록과
대조하고, 고친 팩을 새 revision의 Draft로 다시 검증·승인·발행한 뒤 동기화부터 재시도한다.
UID 누락·형식 오류·챕터 수 불일치도 같은 콘텐츠 오류 계열이며 부분 반영되지 않는다.

503은 UID 불일치가 아니라 chat-svc 카탈로그를 검증할 수 없는 상태다. 설정과 서비스
가용성을 복구한 뒤 같은 원장 행에서 재시도한다. 실패했다고 1단계의 `POST`를 반복하지
않는다.

활성 행을 `PATCH`할 때 `isActive`를 생략해도 최종 상태는 활성이다. 이름·프로필 수정도
catalog 재동기화와 readiness gate를 통과해야 함께 커밋된다. catalog가 422 또는 503이면
프로필 변경과 동기화 변경 모두 롤백된다. 먼저 필요하면 `isActive: false`로 비활성화한 뒤
수정한다.

## 5. 공개 상태를 확인한다

활성화 뒤 공개 프로필, 공개 챕터 4개(진행형 3개와 FREE_CHAT 1개), chat-svc 카탈로그와
각 mode의 실제 대화 세션을
확인한다. 실패하면 먼저 원장 행을 비활성화하고, 같은 `id`와 UID를 유지한 채 원인을
수정한다.

## 기존 활성 캐릭터 FREE_CHAT UID

기존 UID를 재발급하지 않는다. 다음 값을 각 캐릭터의 4번 `FREE_CHAT` 원장 행으로 유지한다.

| 캐릭터 | character id | FREE_CHAT chapter UID |
|---|---:|---|
| 이서연 | 2 | `0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa` |
| 박세라 | 4 | `a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10` |
| 이하은 | 5 | `ca9ccf9d-bdf1-428c-b010-9bf2728c06ba` |
| 한소민 | 6 | `754c4f04-d557-4b10-a025-9550766b57e7` |
| 서지안 | 8 | `9780c8c6-9beb-4ed8-af13-1bc067105012` |
