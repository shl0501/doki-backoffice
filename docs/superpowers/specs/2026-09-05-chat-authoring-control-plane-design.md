# Chat Authoring Control Plane 이전 설계

- 작성일: 2026-09-05
- 상태: 대화 설계 승인 완료, 구현 계획 수립 전
- 대상 저장소: `backoffice`, `relationship-quest-chat`, `api-svc`

## 1. 배경

현재 `relationship-quest-chat`(이하 chat-svc)는 캐릭터 팩 검증·발행을 위한 admin HTTP API와 내부 content control API를 함께 보유한다. 반면 플랫폼 캐릭터 관리용 admin API는 이미 `api-svc`에서 `backoffice/api-svc`로 이전되어, 백오피스가 해당 서비스의 RDS에 직접 접속하는 구조로 운영된다.

캐릭터 저작도 같은 원칙으로 정리한다. 로컬의 Codex·Claude 등 저작 에이전트가 chat-svc의 온보딩 문서를 따라 릴리스 가능한 캐릭터 팩을 만들고, 독립된 `backoffice/chat-svc` API가 이를 저장·검수·승인·발행한다. 백오피스는 chat-svc RDS에 직접 접속하며, chat-svc 런타임에서는 admin mutation 경로와 content writer 권한을 제거한다.

이 문서는 기존의 `relationship-quest-chat/docs/superpowers/specs/2026-08-30-admin-control-plane-extraction-design.md` 중 목적지와 발행 경계를 대체한다. 기존 문서의 “별도 저장소에서 chat-svc 내부 publish API 호출” 방식 대신, `backoffice` 안의 독립 서비스가 RDS에 직접 발행한다.

## 2. 목표

- 캐릭터·챕터·퀘스트 저작물의 저장, 검증, 검수, 승인, 발행 책임을 `backoffice/chat-svc`로 이전한다.
- 최초 캐릭터는 완전한 Character Pack으로만 발행하고, 이후에는 캐릭터·개별 챕터·퀘스트 단위 수정을 허용한다.
- 부분 수정 시에도 독자가 항상 완전하고 일관된 불변 릴리스 스냅샷을 읽게 한다.
- chat-svc RDS의 스키마 및 Alembic 이력은 계속 chat-svc 저장소가 소유한다.
- 로컬 저작 에이전트의 OAuth 토큰이나 실행 책임을 백오피스에 들이지 않는다.
- 기존 admin RBAC, 감사 로그, 멱등성, 검수 및 장애 복구 성질을 유지한다.
- `api-svc`에 추가되었으나 `backoffice/api-svc`로 빠지지 않은 admin API가 있는지 확인하고 결과를 기록한다.

## 3. 비목표

- 이번 범위에서는 저작용 웹 프론트엔드를 만들지 않는다. 향후 웹은 동일한 API를 사용한다.
- 백오피스가 LLM 생성 잡을 등록·실행하거나 OAuth 자격 증명을 저장하지 않는다.
- chat-svc 런타임 DB와 별도의 백오피스 업무 DB를 새로 만들지 않는다.
- 발행과 동시에 플랫폼 캐릭터를 자동 활성화하지 않는다. 음성·미디어 준비 상태는 별도 수명주기를 가진다.
- 기존 공개 채팅 런타임의 세션·메시지·카탈로그 읽기 계약을 변경하지 않는다.

## 4. 기준 저작 계약

캐릭터 저작의 canonical 문서는 chat-svc의 다음 문서다.

`docs/runbooks/agent-character-onboarding.md`

구현 시점의 계약은 Quest v4이며, 기본 팩은 진행형 챕터 3개와 `FREE_CHAT` 챕터 1개 이상을 포함한다. 캐릭터·챕터 UID는 플랫폼이 발급한 값을 사용한다. `backoffice/docs/runbooks/character-onboarding.md`와 `backoffice/docs/contracts/character-apis.md`의 오래된 v3/3챕터 설명은 canonical 문서에 맞춰 갱신한다.

저작 에이전트는 chat-svc의 템플릿과 작성 표준을 사용해 로컬에서 릴리스 수준 결과물을 생성한다. 백오피스 API는 결과물과 테스트 근거를 받아 구조적 검증, 사람 검수, 발행을 수행한다. 편의를 위한 CLI를 제공할 수 있지만 CLI는 생성기가 아니라 동일 API의 클라이언트다.

## 5. 서비스 토폴로지와 책임

`backoffice/chat-svc`를 `backoffice/api-svc`와 독립된 FastAPI 애플리케이션으로 추가한다.

- `backoffice/chat-svc`
  - 저작 프로젝트와 문서 저장
  - 불변 revision 생성 및 diff 계산
  - Character Pack 구조 검증과 증거 검증
  - review/promotion 워크플로
  - chat content 릴리스 직접 발행
  - 발행 후 검증과 장애 복구
  - 플랫폼 챕터 동기화 요청
- `backoffice/api-svc`
  - 플랫폼 캐릭터 원장의 authoritative UID 제공
  - 플랫폼 캐릭터 상세 조회
  - 발행 후 챕터 메타데이터 동기화
  - 준비 완료 후 기존 캐릭터 활성화 API 제공
- `relationship-quest-chat`
  - DB 스키마 및 Alembic migration 소유
  - 공개 catalog/session/runtime 제공
  - 발행된 content의 read-only 소비
  - 전환 완료 후 admin HTTP mutation과 content writer 책임 없음

서비스 간 연동 실패는 chat content 발행 자체를 되돌리지 않는다. content 발행과 플랫폼 동기화는 각각 상태가 기록되며, 후자는 멱등적으로 재시도할 수 있다.

## 6. 데이터 배치와 DB 역할

별도 업무 DB를 만들지 않고 chat-svc와 동일한 RDS 안에서 논리 스키마를 나눈다.

- `admin.authoring_*`: 변경 가능한 저작 workspace, 불변 revision, 테스트 증거
- 기존 `admin.*`: draft, review, promotion, idempotency, audit, RBAC 관련 상태
- `content.*`: 발행된 불변 버전과 릴리스 membership/head
- `runtime.*`: 채팅 세션 및 실행 상태

DB 역할은 최소 권한으로 분리한다.

- `rqc_admin`: `admin` 스키마 읽기·쓰기
- `rqc_content`: 발행에 필요한 `content` 스키마 읽기·쓰기
- `rqc_runtime`: `runtime` 읽기·쓰기와 `content` 읽기
- migration role: DDL 및 migration 실행

`backoffice/chat-svc`만 `rqc_admin`과 `rqc_content` 자격 증명을 가진다. chat-svc 런타임에는 전환 후 `rqc_content` writer 자격 증명을 배포하지 않는다. 스키마 변경과 Alembic head는 chat-svc 저장소에서 정의하며, 백오피스는 복사된 모델·계약 버전이 기대한 head와 일치하는지 시작 시점과 배포 검증에서 확인한다.

## 7. 저작 데이터 모델

### 7.1 저작 프로젝트

`admin.authoring_projects`는 한 캐릭터의 저작 공간을 나타낸다.

- 플랫폼 캐릭터 ID와 authoritative character UID를 참조한다.
- 상태, 현재 workspace version, 최신 revision, 생성자·수정자·시간을 기록한다.
- 생성 시 `backoffice/api-svc`의 플랫폼 캐릭터 상세 조회를 통해 UID를 획득한다.
- 호출자가 character UID나 chapter UID를 임의 주장할 수 없으며, 서버가 플랫폼 원장과 일치 여부를 검증한다.

### 7.2 변경 가능한 문서

`admin.authoring_documents`는 프로젝트별 저작 소스를 JSONB로 보관한다. 문서 종류와 논리 키의 조합은 프로젝트 내에서 유일하다. 문서 수정은 프로젝트의 workspace version을 조건으로 하는 낙관적 동시성 제어를 사용한다. 충돌 시 현재 버전과 함께 `AUTHORING_VERSION_CONFLICT`를 반환한다.

개별 문서 CRUD와 전체 bundle 저장을 모두 제공한다. bundle 저장도 하나의 workspace version 변경으로 원자적으로 처리해, 로컬 에이전트가 완성된 팩을 한 번에 넣을 수 있게 한다.

### 7.3 불변 revision

`admin.authoring_revisions`는 생성 시점의 완전한 저작 스냅샷과 변경 의도를 보관한다. `admin.authoring_revision_documents`는 revision에 포함된 모든 문서의 불변 사본과 정규화 digest를 보관한다.

변경 종류는 다음 네 가지다.

- `INITIAL_CHARACTER`: 최초 완전한 캐릭터 팩
- `CHARACTER_REVISION`: 캐릭터 aggregate만 변경
- `CHAPTER_REVISION`: 지정한 한 챕터와 연관 generation profile 변경
- `QUEST_REVISION`: 퀘스트 구조 변경으로 영향을 받는 챕터 집합 변경

workspace는 언제나 완전한 원본 스냅샷을 유지한다. revision 생성 시 서버가 직전 승인 revision과 정규화된 전체 문서를 비교해 실제 변경 범위를 계산한다. 요청의 변경 종류나 대상이 계산 결과와 다르면 거부한다. 변경이 없으면 `AUTHORING_NO_CHANGES`를 반환한다.

### 7.4 검증 증거

`admin.draft_evidence`는 revision/draft에 연결된 실제 모델 테스트 결과를 보관한다. 원문 또는 규정된 요약, 모델·실행 식별 정보, 시나리오, 대상 챕터, 결과, 생성 시각, 제출자와 digest를 기록한다. 증거는 검수 중 교체 이력을 남기며, 승인에 사용된 증거 집합은 revision과 함께 고정한다.

서버는 필요한 시나리오와 커버리지, JSON 구조, UID 및 digest를 자동 확인한다. 의미적 품질은 `REVIEWER` 역할을 가진 사람이 판단한다.

## 8. API 계약

모든 mutation은 기존 admin 인증·RBAC·감사 로그 규칙을 따르며, promotion과 외부 동기화는 멱등 키를 요구한다.

### 8.1 저작 프로젝트와 문서

- `POST /admin/v1/authoring/projects`
- `GET /admin/v1/authoring/projects`
- `GET /admin/v1/authoring/projects/{projectId}`
- `GET /admin/v1/authoring/projects/{projectId}/documents/{documentType}/{documentKey}`
- `PUT /admin/v1/authoring/projects/{projectId}/documents/{documentType}/{documentKey}`
- `DELETE /admin/v1/authoring/projects/{projectId}/documents/{documentType}/{documentKey}`
- `GET /admin/v1/authoring/projects/{projectId}/bundle`
- `PUT /admin/v1/authoring/projects/{projectId}/bundle`

프로젝트 생성 요청은 `platformCharacterId`를 받는다. API가 `backoffice/api-svc`에서 authoritative 캐릭터·챕터 UID를 읽어 프로젝트에 고정한다.

### 8.2 revision과 diff

- `POST /admin/v1/authoring/projects/{projectId}/revisions`
- `GET /admin/v1/authoring/revisions/{revisionId}`
- `GET /admin/v1/authoring/revisions/{revisionId}/diff`

revision 생성 요청에는 의도한 변경 종류와, 부분 변경이면 대상 chapter/quest 식별자를 넣는다. 응답은 서버가 계산한 영향 범위, 이전 revision, 문서 digest와 검증 상태를 반환한다.

### 8.3 검수와 증거

기존 draft 생성·조회·검증·review·승인·반려 엔드포인트와 상태 머신은 유지하되, production에서는 revision 기반 draft만 허용한다.

- `POST /admin/v1/drafts/{draftId}/evidence`
- `GET /admin/v1/drafts/{draftId}/evidence`
- `DELETE /admin/v1/drafts/{draftId}/evidence/{evidenceId}`

기존 artifact 본문을 직접 받는 draft 생성·수정 API는 전환 기간에만 호환 경로로 두거나 production에서 비활성화한다. 이 경로가 revision 불변성, UID 검증, 증거 gate를 우회할 수 없어야 한다.

### 8.4 발행과 동기화

- `GET /admin/v1/content/head`
- 기존 promotion 생성·상태·reconcile 엔드포인트
- `POST /admin/v1/promotions/{promotionId}/platform-sync`

promotion 요청은 승인 revision과 기대하는 현재 release ID를 포함한다. 발행 성공 후 플랫폼 동기화가 실패하면 content release는 성공으로 유지하고 `platform-sync`를 재시도 가능 상태로 둔다.

## 9. 검증과 승인 정책

최초 `INITIAL_CHARACTER` revision은 canonical 온보딩 문서가 요구하는 전체 Character Pack을 포함해야 한다. 서버는 필수 문서, Quest v4 구조, 진행형 챕터 3개, `FREE_CHAT` 1개 이상, UID 원장 일치, 참조 무결성, generation profile과 payload 규칙을 검증한다.

최초 승인을 위한 모델 테스트 증거는 다음을 요구한다.

- 전체 진행 여정 2회
- 모든 `FREE_CHAT` 챕터의 background 테스트
- 온보딩 문서가 정의한 필수 시나리오와 자동 검증 항목

부분 revision은 서버가 계산한 영향 범위에 따라 테스트 매트릭스를 축소한다.

- 캐릭터 aggregate 변경: persona가 영향을 주는 대표 대화와 공통 안전·스타일 시나리오
- 단일 챕터 변경: 해당 챕터의 진입·진행·종료 또는 `FREE_CHAT` background 시나리오
- 퀘스트 구조 변경: 변경된 경로와 그 영향을 받는 모든 챕터

자동 검증을 통과했다는 사실만으로 승인되지 않는다. REVIEWER가 실제 응답 품질과 캐릭터 일관성을 확인하고 승인해야 promotion 가능 상태가 된다.

## 10. 부분 발행과 완전한 릴리스

부분 발행은 일부 행만 현재 head 위에서 임의 수정한다는 뜻이 아니다. 모든 발행은 새로운 완전한 catalog release를 만든다.

publisher는 현재 release membership을 새 release로 복사한 뒤, 승인 revision의 계산된 영향 범위만 새 불변 버전으로 교체한다.

- `INITIAL_CHARACTER`: 새 캐릭터 aggregate와 모든 챕터 membership 추가
- `CHARACTER_REVISION`: 대상 캐릭터 aggregate membership만 교체
- `CHAPTER_REVISION`: 대상 챕터와 해당 generation profile membership만 교체
- `QUEST_REVISION`: 퀘스트 구조와 영향을 받은 챕터 membership 교체

영향받지 않은 캐릭터와 챕터는 기존 content version을 그대로 참조한다. 과거 content version과 release membership은 수정하거나 삭제하지 않는다. 따라서 소비자는 어느 release ID를 읽더라도 완전한 스냅샷을 얻고, 운영자는 과거 상태를 재현할 수 있다.

현재 chat-svc의 git publisher가 `data/` 전체를 컴파일하는 방식은 backoffice publisher의 overlay release 의미로 대체한다. 기존 aggregate fixture와 digest가 같은 입력에 대해 같은 불변 버전을 만들도록 호환 테스트를 둔다.

## 11. 발행 트랜잭션과 복구

발행은 서로 다른 권한과 실패 경계를 가진 세 단계로 수행한다.

1. admin transaction
   - 멱등 키 claim
   - 승인 상태와 revision digest 확인
   - promotion을 `PENDING`으로 생성
   - 시도와 감사 로그 기록
2. content transaction
   - DB advisory lock 획득
   - 요청의 `expectedReleaseId`가 현재 head와 같은지 확인
   - 불변 content version 삽입 또는 동일 digest 재사용
   - 현재 membership 전체 복사
   - 영향 범위 membership 교체
   - 완전성 검증 후 새 head로 원자적 전진
3. post-commit 및 admin transaction
   - 새 head와 aggregate digest를 read-only 재검증
   - promotion 성공/실패, release ID, 오류, 동기화 상태 기록

두 DB transaction 사이에 프로세스가 중단될 수 있으므로 reconcile은 content head와 promotion에 기록된 digest/release ID를 비교해 terminal state를 복원한다. 동일 멱등 키 재호출은 이미 완료된 결과를 반환한다. 같은 불변 식별자에 다른 digest가 있으면 전체 발행을 중단하고 `CONTENT_IMMUTABLE_VERSION_CONFLICT`를 반환한다.

동시 발행에서 advisory lock을 얻었더라도 head가 기대값과 달라졌으면 `CONTENT_RELEASE_HEAD_CONFLICT`로 실패한다. 자동 rebase하지 않으며, 사용자가 새 head 기준 diff와 검증을 다시 수행한다.

## 12. 플랫폼 원장과 발행 후 동기화

저작 프로젝트 생성에 필요한 플랫폼 캐릭터 상세 조회 API를 `backoffice/api-svc`에 추가한다. 이 API는 character UID, chapter UID, 현재 활성화·chat-ready 관련 상태를 반환하고, `backoffice/chat-svc`가 임의 UID를 발행하지 못하게 한다.

content 발행 후 `backoffice/chat-svc`는 `backoffice/api-svc`의 기존 챕터 동기화 계약을 멱등적으로 호출한다. 동기화 실패는 `PLATFORM_SYNC_FAILED`로 기록하고 별도 API로 재시도한다. 플랫폼 캐릭터 자동 활성화는 하지 않는다. 음성·미디어·카탈로그 준비를 확인한 운영자가 기존 api-svc admin 활성화 API를 호출한다.

의존 서비스가 응답하지 않으면 새 프로젝트 생성처럼 원장 확인이 필수인 작업은 `ADMIN_DEPENDENCY_UNAVAILABLE`로 실패한다. 이미 발행된 release를 불완전하게 되돌리지는 않는다.

## 13. 오류 코드

- `AUTHORING_PROJECT_NOT_FOUND`
- `AUTHORING_VERSION_CONFLICT`
- `AUTHORING_DOCUMENT_INVALID`
- `AUTHORING_NO_CHANGES`
- `AUTHORING_REVISION_IMMUTABLE`
- `PLATFORM_LEDGER_MISMATCH`
- `EVIDENCE_INCOMPLETE`
- `CHARACTER_PACK_INVALID`
- `CONTENT_RELEASE_HEAD_CONFLICT`
- `CONTENT_IMMUTABLE_VERSION_CONFLICT`
- `CONTENT_CONTRACT_VERSION_MISMATCH`
- `PLATFORM_SYNC_FAILED`
- `ADMIN_DEPENDENCY_UNAVAILABLE`

오류 응답은 안정적인 code, 사람이 읽을 수 있는 message, 재시도 가능 여부, 필드·문서·chapter 단위 details를 제공한다. 내부 SQL 또는 자격 증명 정보는 노출하지 않는다.

## 14. 기존 데이터 이관과 전환

전환은 다음 순서로 진행한다.

1. chat-svc migration으로 authoring, revision, evidence 및 필요한 상태 필드를 추가한다.
2. `backoffice/chat-svc` 애플리케이션과 read-only 검증 경로를 배포한다.
3. 현재 git 저작 소스를 초기 authoring revision으로 가져온다.
   - RDS의 현재 aggregate digest와 git 컴파일 결과가 정확히 일치할 때만 import한다.
   - import는 admin revision만 생성하며 content head나 기존 version을 변경하지 않는다.
4. 일회용 PostgreSQL에서 최초 발행, persona-only, chapter-only, `FREE_CHAT` 추가 시나리오를 리허설한다.
5. production writer role을 백오피스에 연결하고 기존 chat admin mutation을 차단한다.
6. production dry-run/검증 후 chat-svc의 admin HTTP 앱, entrypoint, workflow, writer grant, compose 설정을 제거한다.
7. canonical 온보딩 문서와 backoffice 운영 문서를 새 API 흐름에 맞춰 갱신한다.

전환 중에는 두 publisher가 동시에 활성화되지 않는다. old chat admin mutation 차단과 new backoffice writer 활성화는 명시적인 cutover 단계로 관리한다.

## 15. 롤백

불변 릴리스 head를 수동으로 과거 ID로 되감지 않는다. 문제 발생 시 직전 승인 revision을 입력으로 새로운 release를 발행한다. 이 방식은 감사 이력과 단조 증가 head를 보존한다.

백오피스 배포 자체를 롤백하더라도 이미 성공한 content transaction은 유지한다. reconcile로 admin 상태를 복원하고, 필요한 경우 직전 승인 revision을 새 릴리스로 재발행한다. 플랫폼 동기화 실패는 별도 재시도하며 content rollback 조건으로 삼지 않는다.

## 16. 테스트 전략

### `backoffice/chat-svc`

- project/document CRUD, bundle 원자성, workspace version 충돌
- revision 불변성, 정규화 digest, 실제 diff와 요청 scope 일치
- 최초 완전 팩 및 부분 revision 검증
- 플랫폼 character/chapter UID 원장 불일치 거부
- 최초·부분 변경별 증거 커버리지와 REVIEWER gate
- 기존 RBAC, idempotency, audit, review 상태 머신 회귀
- 불변 content ID/digest 충돌 시 전체 rollback
- overlay release가 비대상 캐릭터·챕터 membership을 보존하는지 검증
- stale/concurrent promotion head 충돌
- 각 transaction 경계의 crash injection과 reconcile
- platform sync 실패 기록과 멱등 재시도

### `relationship-quest-chat`

- 런타임에서 admin route와 content writer 설정이 존재하지 않음
- 기존 aggregate fixture와 새 publisher 결과의 digest 호환성
- 실행 중인 세션이 시작 release ID를 계속 고정함
- public catalog/session/message 회귀
- runtime role에 content write 권한이 없음을 DB integration test로 확인

### `backoffice/api-svc`

- 플랫폼 캐릭터 상세 조회의 인증·RBAC·UID 응답
- chapter sync 및 활성화 기존 회귀
- chat-ready가 아닌 캐릭터의 활성화 방지

PostgreSQL 고유 동작인 advisory lock, JSONB, 권한, transaction 격리는 일회용 PostgreSQL integration test에서 검증하며 SQLite 성공만으로 발행 안전성을 판단하지 않는다.

## 17. api-svc admin API 이관 감사 결과

`api-svc`의 admin 제거 직전 커밋과 현재 `backoffice/api-svc`를 method/path/function 기준으로 대조했다.

- `api-svc` admin 제거 커밋: `fffc001`
- 제거 직전 admin route: 31개
- 현재 `backoffice/api-svc`의 대응 route: 31개
- 현재 `api-svc`에는 admin router 파일이나 새 `/api/v1/admin/*` route가 없음
- `backoffice/api-svc`에는 이후 `FREE_CHAT`, `chatReady` 관련 변경도 반영됨

따라서 기존에 `api-svc`에 있던 admin API 중 백오피스로 이관되지 않은 route는 없다.

다만 기존 admin 이관 누락은 아니지만 운영 기능상 인접한 후속 후보가 있다.

- notice/app configuration 쓰기 API
- terms publish/retire API
- moderation review/resolve API

이 항목들은 현재 캐릭터 저작 이전의 범위에 포함하지 않고 별도 백로그로 관리한다. 이번 범위에서는 저작 프로젝트 연동에 필요한 플랫폼 캐릭터 상세 조회 admin API만 추가한다.

## 18. 완료 조건

- 로컬 저작 에이전트가 canonical 온보딩 문서로 만든 완전한 팩을 API에 저장하고 revision으로 고정할 수 있다.
- 최초 캐릭터와 캐릭터·개별 챕터·퀘스트 부분 revision이 각각 검증·검수·발행된다.
- 모든 발행이 완전한 불변 release를 만들고 비대상 membership을 보존한다.
- 장애 주입 후 reconcile과 멱등 재시도로 일관된 terminal state에 도달한다.
- content 발행 성공과 플랫폼 동기화·활성화 상태가 분리되어 운영 가능하다.
- chat-svc 런타임에서 admin mutation 경로와 content writer 권한이 제거된다.
- backoffice와 chat-svc 문서가 Quest v4 및 새 소유 경계와 일치한다.
- 기존 public chat 경로와 `backoffice/api-svc` admin 31개 route가 회귀 없이 동작한다.
