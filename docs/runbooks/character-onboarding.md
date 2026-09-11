# AI 에이전트 캐릭터 온보딩

이 문서는 신규 캐릭터의 정본 절차다. 신뢰된 운영자/서비스 호출자가 platform에서 UUID를
발급받고 backoffice chat-authoring API에 Quest v4 문서를 저장한다. 프론트엔드, 클라우드
생성 job, chat runtime의 git publisher는 전제하지 않는다.

## 완료 조건

- platform 비활성 행과 `characterUid`가 먼저 존재한다.
- platform 원장의 nonempty contiguous 실제 편성이 같은 UUID/순서로 존재한다. 3+1 기본 template은
  고정 개수 계약이 아니다.
- workspace CAS → immutable revision → evidence → review → promotion → platform sync가 성공한다.
- progression이 있으면 실제 전체 여정을 서로 다른 run으로 두 번 연속 통과한다. 모든 실제 FREE_CHAT
  background transcript를 읽어 기본 대화와 캐릭터 initiative를 확인한다.
- 별도 platform 활성화 뒤 공개 profile/catalog/session smoke가 통과한다.

## 1. platform 정체성을 먼저 발급한다

platform Admin `POST /api/v1/admin/characters`에 `isActive=true`나 `chatEnabled=true`를 넣지 않는다. 응답의 숫자
`id`는 프로젝트 생성에 쓰고 `characterUid`와 ordered `chapterSlots[].chapterUid`는 Quest v4
binding에 그대로 쓴다. 숫자 ID는 콘텐츠 JSON에 넣지 않는다. 기본 생성 응답은 3+1이지만 실제
저작은 nonempty contiguous 원장의 전체 편성을 따른다. `mode=FREE_CHAT`과 `turnLimit=null`은 서로
일치해야 하며 고정 개수, 위치, 번호별 entry stage 표를 강제하지 않는다. 재시도 때 POST를 반복하지
말고 기존 비활성 행을 조회한다.

## 2. 신뢰된 내부 호출자 준비

공통 bearer는 shared secret이고 `X-Admin-Actor-Id`는 asserted actor다. 서버가 매 요청에서
ACTIVE principal과 DB role을 읽지만 bearer가 actor를 암호학적으로 결합하지 않는다. direct curl은
private network의 신뢰된 운영자/서비스 호출자만 사용한다. 사용자별 login/OAuth는 아니다.

```bash
export AUTHORING_ORIGIN='https://chat-authoring.internal'
export AUTHORING_TOKEN='<trusted-internal-bearer>'
export AUTHOR_ACTOR='character-author'
export REVIEW_ACTOR='character-reviewer'
export PROMOTE_ACTOR='character-promoter'

author_headers=(-H "Authorization: Bearer $AUTHORING_TOKEN" -H "X-Admin-Actor-Id: $AUTHOR_ACTOR")
review_headers=(-H "Authorization: Bearer $AUTHORING_TOKEN" -H "X-Admin-Actor-Id: $REVIEW_ACTOR")
promote_headers=(-H "Authorization: Bearer $AUTHORING_TOKEN" -H "X-Admin-Actor-Id: $PROMOTE_ACTOR")
```

역할은 계층적이지 않다. `OWNER`도 `AUTHOR`, `REVIEWER`, `PROMOTER`,
`PRODUCTION_PUBLISHER`를 자동 포함하지 않는다.

## 3. 프로젝트와 workspace 저장

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/authoring/projects" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  --data '{"platformCharacterId":42}'
```

응답의 `id`를 `PROJECT_ID`, `workspaceVersion`을 `WORKSPACE_VERSION`으로 보관한다. 문서는
`PERSONA/character`, `QUEST/main`, 각 UID의 `CHAPTER_DEFINITION`, `RELATIONSHIP_PROFILE`,
`CHAPTER_ASSET`과 필요한 `SPLIT_PROMPT_BUNDLE`, `GENERATION_PROFILE`이다.

```bash
curl -fsS -X PUT "$AUTHORING_ORIGIN/admin/v1/authoring/projects/$PROJECT_ID/bundle" \
  "${author_headers[@]}" -H 'Content-Type: application/json' --data @- <<JSON
{
  "expectedWorkspaceVersion": $WORKSPACE_VERSION,
  "documents": [
    {"documentType":"PERSONA","documentKey":"character","body":{"schemaVersion":"persona-v5","revision":"persona-example-v1"}},
    {"documentType":"QUEST","documentKey":"main","body":{"schemaVersion":"character-quest-v4","questRevision":"quest-example-v1","characterUid":"11111111-1111-4111-8111-111111111111","personaRevision":"persona-example-v1","chapters":[]}}
  ]
}
JSON
```

이 payload는 wire 모양만 보여 주는 축약본이다. 실제 요청에는 원장의 모든 progression CHAPTER와
모든 FREE_CHAT, profile/definition/assets/prompt/generation closure를 넣는다. bundle 응답의 새
`workspaceVersion`을 다음 `expectedWorkspaceVersion`으로 쓴다.

## 4. immutable revision과 Draft

최초 revision은 `INITIAL_CHARACTER`/`targetKey:null`이다.

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/authoring/projects/$PROJECT_ID/revisions" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  --data '{"changeType":"INITIAL_CHARACTER","targetKey":null}'

curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: create-draft-example-1' \
  --data '{"authoringRevisionId":"revision_...","releaseNotes":"initial character"}'
```

Draft bridge는 stored immutable revision에서 URI, digest, Quest identity를 파생한다. caller가
artifact URI/hash/body를 공급할 수 없고 revision의 실제 author만 Draft를 만들 수 있다. 응답의
`draftId`, `draftVersion`, `artifactSha256`, `authoringRevisionId`, `auditId`를 보관한다.

후속 scope는 실제 before/after가 결정한다.

- Persona와 matching `QUEST.personaRevision`만 전진: `CHARACTER_REVISION`, null target.
- 한 chapter-owned 문서와 matching binding reference만 전진: `CHAPTER_REVISION`, 그 UID target.
- 의미 있는 Quest 변경: `QUEST_REVISION`, `targetKey:"main"`, 모든 현행 chapter scope.
- Quest body가 같고 두 chapter 이상이 변하면 `QUEST_REVISION`/`questChanged=false`; 기존 head
  membership만 교체한다.

## 5. validate와 evidence

모든 mutation에 새 `Idempotency-Key`, 선택적 `X-Request-Id`를 쓰고 현재 version을 pin한다.

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts/$DRAFT_ID/validate" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: validate-example-1' --data '{"expectedDraftVersion":1}'
```

progression이 있는 최초 revision은 실제 progression UID 전체를 순서대로 포함하는
`FULL_JOURNEY` 두 건(서로 다른 `runId`)과 모든 실제 FREE_CHAT background별
`FREE_CHAT_BACKGROUND`가 필요하다. FREE_CHAT-only 최초 revision은 허구의 journey를 만들지 않고
모든 실제 FREE_CHAT background evidence만 제출한다. 추가 공통 시나리오는 승인되지 않았으며,
두 편성 모두 독립 review를 통과해야 한다. 서버는 PASS label만 보지 않고 excerpt가 실제 assistant
transcript에 있는지, progression의 ENTRY/PROGRESS/EXIT 및 DIALOGUE_QUALITY/SAFETY_STYLE,
FREE_CHAT의 BASIC_DIALOGUE/CHARACTER_INITIATIVE를 검사한다.

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts/$DRAFT_ID/evidence" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: evidence-journey-1' --data @journey-1.json
```

Evidence top-level wire는 다음과 같다. `contentSha256`은 `content` canonical JSON SHA-256다.

```json
{"scenario":"FULL_JOURNEY","targetChapterUid":null,"model":"gemini-evaluation-model","runId":"journey-run-1","result":{"schemaVersion":"authoring-evidence-result-v1","status":"PASS"},"content":{"schemaVersion":"authoring-evidence-artifact-v1","authoringRevisionId":"revision_...","characterUid":"11111111-1111-4111-8111-111111111111","chapterUid":null,"background":null,"transcript":[],"checks":[]},"contentSha256":"<64 lowercase hex>"}
```

## 6. submit, review, promotion, platform sync

```bash
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts/$DRAFT_ID/submit" \
  "${author_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: submit-example-1' --data '{"draftVersion":1}'

curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/drafts/$DRAFT_ID/approve" \
  "${review_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: approve-example-1' \
  --data '{"draftVersion":1,"reason":"transcript와 closure 확인"}'

curl -fsS "$AUTHORING_ORIGIN/admin/v1/content/head" "${promote_headers[@]}"
curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/environments/staging/promotions" \
  "${promote_headers[@]}" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: promote-example-1' \
  --data '{"draftId":"draft_...","draftVersion":1,"expectedReleaseId":"release-0123456789abcdef0123456789abcdef"}'

curl -fsS -X POST "$AUTHORING_ORIGIN/admin/v1/promotions/$PROMOTION_ID/platform-sync" \
  "${promote_headers[@]}" -H 'Idempotency-Key: platform-sync-example-1'
```

production은 `PRODUCTION_PUBLISHER`와 reviewer/publisher 분리를 요구한다. platform sync 실패는
Content rollback이 아니며 같은 promotion을 새 key로 재시도한다. activation은 별도 action이다.

## 저작 품질 불변식

- Persona: 정본, 핵심 긴장, 욕구·두려움, 감정 loop, 개인어.
- relationship profile: 진입 상태, 청자 대우법, 공개 순서/상한, initiative.
- chapter asset: 현재 장소와 관찰 가능한 사실/경계.
- split prompt bundle: 응답 예산, 장면별 금지/중단, reason-code.
- shared frame: 실행 순서와 wire 형식. 지시를 여러 문서에 복제하지 않는다.
- 출력은 1–4문장, 120–250자 목표, 400자 절대 상한이다. 실제 대사를 읽어 말높임, 원형
  이름/직업/설정 누출, 금지된 선제 고백과 다음 데이트 확정을 확인한다.
- 정산은 blocker 0, positive meaningful event 4개 이상, reason code 2종 이상,
  `requiredReasonCode:null`이다. 사용자의 활동 제안은 통과 조건이 아니다.

## 최종 확인

platform sync는 `isActive`나 `chatEnabled`를 바꾸지 않는다. 현재 catalog를 read-only 진단하여
`chatReady=true`를 확인한 뒤, 별도 승인으로 다음 요청을 보낸다.

```json
{"isActive": true, "chatEnabled": true}
```

`chatReady=false`는 unavailable, incompatible, stale 또는 bounded wait 안에 미검증인 상태도 포함하며
기존 `chatEnabled`나 `isActive`를 자동으로 끄지 않는다. 긴급 차단은 sole-field
`{"chatEnabled":false}`로 catalog 호출 없이 수행하며, 응답 readiness는 보수적인 미검증 false다.
platform sync 뒤 backoffice api-svc 어드민 `PATCH /api/v1/admin/characters/{character_id}`로
`voiceId`(제품 API에 발행된 Voice UUID, 없으면 null=자막만)를 저장하고 media를 연결한 뒤 별도 platform
Admin 정책으로 활성화한다.
공개 profile, 모든 chapter, chat catalog, 실제 session을 확인한다. Content HEAD를 SQL UPDATE하거나
기존 release/version을 수정하지 않는다.

FREE_CHAT-only 팩은 저작·발행 가능하지만 content readiness가 신규 사용자의 per-user runtime
eligibility를 보장하지 않는다. 현재 runtime은 owner history 또는 predecessor/prior-call archive가
없으면 첫 FREE_CHAT call을 `CHAPTER_LOCKED`로 거부한다. rollout 전에 이 제한을 제품 요구와 대조하며,
변경이 필요하면 별도 product/runtime 승인을 받는다.
