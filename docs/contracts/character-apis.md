# 캐릭터 API 계약

현재 content mutation control plane은 backoffice다. chat runtime은 공개 catalog/session/message를
제공하고 platform은 숫자 ID와 canonical UUID 원장을 소유한다.

## 인증과 역할

backoffice `/admin/v1`은 `Authorization: Bearer <trusted internal bearer>`와
`X-Admin-Actor-Id`를 요구한다. trusted internal bearer는 shared secret이고 asserted actor와
암호학적으로 bind되지 않는다. private network의 신뢰된 호출자용이며 사용자별 OAuth/login은
범위 밖이다. 서버는 매 요청 ACTIVE principal과 DB role을 읽는다.

역할은 `OWNER`, `AUTHOR`, `REVIEWER`, `PROMOTER`, `PRODUCTION_PUBLISHER`이며 상속이 없다.
빈 principal table에서만 `RQC_ADMIN_BOOTSTRAP_OWNER_ID`가 최초 OWNER를 만든다. OWNER-only
principal/role/status/audit route는 마지막 ACTIVE OWNER를 보호한다.

```http
POST /admin/v1/rbac/principals/character-author/roles
Authorization: Bearer <trusted internal bearer>
X-Admin-Actor-Id: bootstrap-owner
Idempotency-Key: grant-author-1
Content-Type: application/json

{"role":"AUTHOR","reason":"authoring duty"}
```

mutation header는 operation별 OpenAPI 계약을 따른다. unknown JSON field는 거부한다. 에러 body는
`{"error":{"code":"...","message":"...","retryable":false,"details":{}}}` 형태이며
SQL/credential/raw prompt를 노출하지 않는다.

| operation | `Idempotency-Key` / concurrency 계약 |
| --- | --- |
| project 생성 | header 없음, CAS 없음 |
| document PUT/DELETE, bundle PUT | header 없음, body의 `expectedWorkspaceVersion CAS` |
| revision 생성 | header 없음, CAS 없음. revision 재시도는 idempotent하지 않다 |
| Draft 생성/validate/evidence 생성·삭제/submit/approve/reject | 필수, 선택적 `X-Request-Id` |
| promotion 생성, platform-sync | 필수, 선택적 `X-Request-Id` |
| promotion reconcile | reconcile에는 `Idempotency-Key`가 없다. 저장된 pinned state만 조정한다 |
| principal role/status mutation | 필수, 선택적 `X-Request-Id` |
| GET | mutation header 없음 |

authoring project/document/bundle/revision route는 보내진 `Idempotency-Key`를 처리하지 않는다.
특히 revision 생성 응답을 잃었으면 같은 POST를 맹목적으로 재시도하지 말고 project와 revision 조회/diff로
결과를 확인한다. CAS가 있는 workspace mutation은 최신 `workspaceVersion`을 다시 읽어 의도한 변경을
재적용한다.

## Workspace와 revision

`POST /admin/v1/authoring/projects`는 `{"platformCharacterId":42}`를 받고 platform ledger
snapshot, `workspaceVersion`, `characterUid`를 반환한다. document PUT/DELETE와 atomic bundle PUT은
`expectedWorkspaceVersion` CAS를 요구한다.

```http
POST /admin/v1/authoring/projects/project_.../revisions
Authorization: Bearer <trusted internal bearer>
X-Admin-Actor-Id: character-author
Content-Type: application/json

{"changeType":"CHAPTER_REVISION","targetKey":"22222222-2222-4222-8222-222222222222"}
```

revision은 immutable full snapshot과 문서별 digest를 저장한다. `CHARACTER_REVISION`은 exact
Persona reference sync, `CHAPTER_REVISION`은 exact single-chapter reference sync,
`QUEST_REVISION`은 semantic Quest 또는 multi-chapter impact다. multi-chapter nonsemantic scope는
`questChanged=false`이고 기존 membership만 교체한다. caller의 분류가 actual diff를 덮지 못한다.

## Revision 전용 Draft bridge

```http
POST /admin/v1/drafts
Authorization: Bearer <trusted internal bearer>
X-Admin-Actor-Id: character-author
Idempotency-Key: create-draft-1
Content-Type: application/json

{"authoringRevisionId":"revision_...","releaseNotes":"initial character"}
```

201 응답은 `draftId`, `draftVersion:1`, `state:DRAFT`, `authoringRevisionId`, derived
`artifactSha256`, null closure/evidence/review pins와 `auditId`를 반환한다. 저장된 revision의 실제
author인 AUTHOR만 호출할 수 있다. URI, hash, Quest identity는 complete immutable revision에서
파생하며 caller-supplied artifact URI/hash/body는 허용하지 않는다. revision 하나에 Draft 하나만
허용하고 exact idempotent replay만 같은 응답을 돌려준다. importer가 만든 revision도 같은 route를
사용하며 자동 validate/approve하지 않는다.

## Validation, evidence, review

| Method/path | 계약 |
| --- | --- |
| `POST /admin/v1/drafts/{id}/validate` | AUTHOR, `expectedDraftVersion` |
| `POST/GET /admin/v1/drafts/{id}/evidence` | evidence create/list |
| `DELETE /admin/v1/drafts/{id}/evidence/{evidenceId}` | soft delete |
| `POST /admin/v1/drafts/{id}/submit` | AUTHOR, `draftVersion` |
| `POST .../approve` 또는 `/reject` | REVIEWER, version/reason, self-review 금지 |
| `GET /admin/v1/drafts[/{id}]` | ACTIVE principal summary/list |

Evidence body는 `scenario`, `targetChapterUid`, `model`, `runId`, `result`, `content`,
`contentSha256`만 받는다. progression이 있는 최초 revision은 실제 progression UID 전체를 순서대로
포함하는 `FULL_JOURNEY` 두 건을 서로 다른 `runId`로 제출하고, 모든 실제 FREE_CHAT background의
`FREE_CHAT_BACKGROUND`를 제출한다. FREE_CHAT-only 최초 revision은 허구의 `FULL_JOURNEY`를 만들지
않고 모든 실제 FREE_CHAT background evidence를 제출한다. 두 경우 모두 독립 review가 필요하며,
approval은 revision, closure, 활성 evidence digest를 pin한다.

## Promotion과 sync

`GET /admin/v1/content/head`의 `releaseId`를 다음 request의 `expectedReleaseId`로 pin한다.

```http
POST /admin/v1/environments/staging/promotions
Authorization: Bearer <trusted internal bearer>
X-Admin-Actor-Id: character-promoter
Idempotency-Key: promote-1
Content-Type: application/json

{"draftId":"draft_...","draftVersion":1,"expectedReleaseId":"release-0123456789abcdef0123456789abcdef"}
```

path environment는 configured `CONTENT_ENVIRONMENT`와 같아야 한다. staging은 `PROMOTER`,
production은 `PRODUCTION_PUBLISHER`, reviewer와 publisher는 다른 actor다. promotion은 revision,
review/evidence/closure digest, planned manifest와 expected head를 durable pin한다.

`POST /admin/v1/promotions/{id}/reconcile`은 PENDING의 유일한 head/successor 결과만 재개/종결한다.
`POST /admin/v1/promotions/{id}/platform-sync`는 publication 뒤 별도 상태 머신이다. sync 실패는
Content를 되돌리지 않고 새 idempotency key로 sync만 재시도한다. activation은 별도다.

## Process-death 제한

validation claim 뒤 죽으면 `IDEMPOTENCY_IN_PROGRESS`, platform-sync claim 뒤 죽으면 `PENDING`에
남을 수 있다. 자동 lease/takeover는 없다. 이전 attempt가 죽었음을 확인하고 audit,
idempotency, revision/draft, Content HEAD/release, platform ledger/sync를 read-only로 대조한 뒤
bounded recovery한다. blind head mutation이나 중복 live execution은 금지한다.

## DB deployment

`ADMIN_DATABASE_URL`과 `CONTENT_DATABASE_URL`은 같은 PostgreSQL host/port/database를 가리키되
username은 정확히 `rqc_admin`/`rqc_content`다. 지원 query는 `ssl=require`, `ssl=verify-ca`,
`ssl=verify-full`뿐이다. migration owner는 별도다. 최종 owner head는 platform api-svc의
`058_file_store_service_prefix`와 chat-svc의 `0028_authoring_project_locale`이며, backoffice는 chat
schema의 consumer/writer일 뿐 새 migration owner가 아니다. 운영자는 배포 전에 각 owner migration과
이전 authoring migration의 미배포 전제를 확인해야 한다. local 검증은 live schema 상태를 인증하지 않는다.
앞선 platform `057_drop_stage_opening_columns` downgrade는 제거된 opening column을 다시 만들지만
이미 삭제된 값은 복구하지 못한다.

## Readiness와 activation

`chatReady`, `chatEnabled`, `isActive`는 서로 다른 상태다. `chatReady`는 현재 catalog를 저장된 전체
원장과 read-only로 비교하는 content readiness 진단이다. 이 진단은 DB를 갱신하지 않는다. catalog가
unavailable, incompatible, stale, UID 불일치이거나 bounded list wait 안에 검증되지 않으면
`chatReady=false`를 반환한다. 이 값만으로 `chatEnabled`나 `isActive`를 자동으로 끄지 않으며, false가
항상 콘텐츠 결함을 확정한다는 뜻도 아니다.

긴급 차단용 sole-field `PATCH` body `{"chatEnabled":false}`는 catalog를 호출하지 않고 요청한 field만
저장한다. 응답의 `chatReady=false`는 보수적인 미검증 값이며, 이후 일반 목록/원장 진단으로 현재
catalog를 다시 검증한다. 반대로 제공 활성화는 `{"isActive":true,"chatEnabled":true}`를 명시하고
같은 transaction 안에서 현재 catalog 검증을 통과해야 한다. sync는 두 activation field를 바꾸지 않는다.

## Audience rating

platform 캐릭터의 `audienceRating`은 `ALL` 또는 `ADULT`다. 생성 시 기본값은 `ALL`이며
backoffice api-svc의 `POST /api/v1/admin/characters`와
`PATCH /api/v1/admin/characters/{character_id}`에서 지정한다. `ADULT`는 api-svc의 검증된
회원 생년월일 정책에 따라 목록·프로필·미디어·채팅·통화·상품 구매를 제한한다.
캐릭터 설정상의 `age` 문자열은 접근 판정에 사용하지 않는다.

## Platform activation

platform은 숫자 ID와 UUID ledger를 소유한다. 신규 행은 비활성으로 만든다. promotion과 platform
sync 뒤 backoffice api-svc 어드민 `PATCH /api/v1/admin/characters/{character_id}`로 `voiceId`(제품 API에
발행된 Voice UUID, 없으면 null=자막만)를 저장하고 media를 연결한 뒤 별도 activation한다. 3+1은 기본
template일 뿐이며, 실제
nonempty contiguous ledger와 catalog 전체의 UID, mode, entryStage, nullable turnLimit, revision과
chat projection이 일치해야 한다. content readiness는 per-user runtime eligibility가 아니다.
FREE_CHAT-only content는 저작·검수·발행할 수 있지만, 현재 runtime은 owner history 또는
predecessor/prior-call archive가 없는 신규 사용자의 첫 call을 `CHAPTER_LOCKED`로 거부한다. 이 정책을
바꾸려면 별도의 product/runtime 승인이 필요하다.
