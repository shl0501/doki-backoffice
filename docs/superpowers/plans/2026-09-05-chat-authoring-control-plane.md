# Chat Authoring Control Plane Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 로컬 저작 에이전트가 만든 Quest v4 Character Pack을 백오피스에 저장·검증·승인하고 chat-svc RDS에 전체 또는 부분 발행할 수 있게 하며, 기존 chat-svc admin mutation을 제거한다.

**Architecture:** chat-svc 저장소가 `admin`/`content` PostgreSQL 스키마와 canonical 저작 계약을 계속 소유하고, 새 `backoffice/chat-svc` FastAPI 서비스가 그 모델을 복제해 admin·content writer 역할로 직접 발행한다. 저작 workspace는 변경 가능하지만 revision과 content release는 불변이며, 부분 변경도 현재 release membership을 복사한 완전한 새 스냅샷으로 발행한다. `backoffice/api-svc`는 플랫폼 character/chapter UID 원장과 발행 후 챕터 동기화를 제공하고 캐릭터 활성화는 별도 운영 단계로 유지한다.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL/JSONB/advisory lock, httpx, pytest, uv

**Spec:** `docs/superpowers/specs/2026-09-05-chat-authoring-control-plane-design.md`

## Global Constraints

- canonical authoring contract는 `relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`이며 Quest v4, 진행형 챕터 3개, `FREE_CHAT` 1개 이상을 요구한다.
- 생성은 로컬 Codex·Claude가 수행한다. 백오피스는 생성 잡이나 OAuth 토큰을 저장하지 않는다.
- chat-svc 저장소만 chat RDS Alembic migration을 소유한다.
- `backoffice/chat-svc`만 `rqc_admin`과 `rqc_content` writer 자격 증명을 가진다.
- 최초 팩은 전체 발행만 가능하고, 후속 revision은 캐릭터·챕터·퀘스트 단위 변경을 허용한다.
- 부분 발행도 항상 완전한 불변 catalog release를 만들며 현재 head를 수동으로 되감지 않는다.
- content 발행 성공과 platform sync 성공은 별도 상태다. 발행만으로 플랫폼 캐릭터를 활성화하지 않는다.
- 기존 chat 공개 catalog/session/message 계약과 `backoffice/api-svc`의 기존 admin 31개 route를 회귀시키지 않는다.
- 각 구현 태스크는 테스트를 먼저 실패시키고 최소 구현으로 통과시킨 뒤 별도 커밋한다.

## File Map

### `relationship-quest-chat`

- `migrations/versions/0004_authoring_workspace.py`: authoring/revision/evidence와 promotion 확장 DDL
- `src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py`: migration과 같은 SQLAlchemy table 계약
- `scripts/local-admin-roles.sql`: admin/content/runtime 역할 및 grant 계약
- `tests/test_admin_schema_migration.py`: fresh/upgrade/downgrade migration 검증
- `tests/test_admin_grant_integration.py`: 역할별 실제 PostgreSQL 권한 검증
- `tests/test_chat_svc_compose_contract.py`: 전환 후 runtime writer/admin process 부재 검증

### `backoffice/chat-svc`

- `pyproject.toml`, `uv.lock`, `Dockerfile`, `.env.example`, `README.md`: 독립 서비스 패키지와 운영 계약
- `app/config.py`, `app/main.py`, `app/api/deps.py`: 설정, app assembly, 인증·DB dependency
- `app/api/routes/authoring.py`: project/document/bundle/revision/diff API
- `app/api/routes/reviews.py`: evidence, validation, submit, review API
- `app/api/routes/promotions.py`: head, promotion, reconcile, platform-sync API
- `app/api/schemas/*.py`: wire request/response 타입
- `app/domain/authoring.py`, `app/domain/admin.py`: 상태, scope, revision, evidence, promotion 타입
- `app/services/authoring.py`: workspace CRUD와 optimistic concurrency
- `app/services/revisions.py`: canonical digest, diff, change-scope 계산
- `app/services/validation.py`: Quest v4 pack과 impact-based evidence gate
- `app/services/reviews.py`: 기존 RBAC·review 상태 머신
- `app/services/promotions.py`: 멱등 promotion과 복구 orchestration
- `app/services/platform_sync.py`: api-svc 원장 조회 및 post-publish sync orchestration
- `app/clients/api_svc.py`: authenticated api-svc client
- `app/db/schema.py`: chat-svc의 승인된 table 정의 복제본과 contract version
- `app/db/repository.py`: admin workspace/review/audit persistence
- `app/db/publisher.py`: overlay release content transaction과 post-commit verify
- `tests/*`: unit/API/PostgreSQL integration/crash recovery 계약
- `scripts/import_git_authoring.py`: digest 일치 시 기존 git 팩을 admin revision으로만 import

### `backoffice/api-svc`

- `app/api/schemas/admin.py`: authoring용 authoritative ledger 응답
- `app/api/routes/admin.py`: `GET /api/v1/admin/characters/{character_id}/authoring-ledger`
- `app/services/character/ledger.py`: character/chapter UID snapshot 조회
- `tests/routes/test_admin.py`: 인증, 404, ledger payload API
- `tests/test_character_ledger.py`: 서비스 단위 원장 정렬·FREE_CHAT 제외 규칙

### 문서와 배포

- `backoffice/docs/runbooks/character-onboarding.md`: API 기반 저작 흐름
- `backoffice/docs/contracts/character-apis.md`: Quest v4와 새 admin API 계약
- `relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`: 저장·검수·발행 명령 갱신
- `relationship-quest-chat/docs/deployment/chat-svc-admin-content-api.md`: retired/cutover 문서
- `relationship-quest-chat/pyproject.toml`, `compose.yaml`, `compose.local.yaml`: admin entrypoint와 writer 설정 제거

---

### Task 1: chat-svc가 소유하는 authoring 스키마 추가

**Files:**
- Create: `relationship-quest-chat/migrations/versions/0004_authoring_workspace.py`
- Modify: `relationship-quest-chat/src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py`
- Modify: `relationship-quest-chat/tests/test_admin_schema_migration.py`
- Modify: `relationship-quest-chat/tests/test_fresh_migration_path.py`

**Interfaces:**
- Produces: Alembic revision `0004_authoring_workspace`
- Produces: tables `authoring_projects`, `authoring_documents`, `authoring_revisions`, `authoring_revision_documents`, `draft_evidence`
- Produces: `content_drafts.authoring_revision_id`, `content_drafts.evidence_digest`, `draft_reviews.evidence_digest`
- Produces: `environment_promotions.platform_sync_state`, `platform_sync_error_code`, `platform_synced_at`

- [ ] **Step 1: migration table 계약을 실패 테스트로 고정**

```python
def test_authoring_workspace_tables_exist(migrated_connection):
    names = _table_names(migrated_connection, "admin")
    assert {
        "authoring_projects", "authoring_documents", "authoring_revisions",
        "authoring_revision_documents", "draft_evidence",
    } <= names

def test_revision_documents_are_immutable_by_contract(migrated_connection):
    constraints = _constraints(migrated_connection, "admin", "authoring_revision_documents")
    assert "uq_admin_revision_documents_key" in constraints
    assert "ck_admin_revision_documents_sha256" in constraints

def test_evidence_deletion_is_auditable(migrated_connection):
    columns = _columns(migrated_connection, "admin", "draft_evidence")
    assert {"deleted_at", "deleted_by", "content_sha256"} <= columns
```

- [ ] **Step 2: 새 테스트가 migration 부재로 실패하는지 확인**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_schema_migration.py tests/test_fresh_migration_path.py -q`

Expected: `authoring_projects`가 없거나 Alembic head가 `0003_ordered_terminal_delivery`여서 FAIL.

- [ ] **Step 3: `0004_authoring_workspace` migration 작성**

```python
revision = "0004_authoring_workspace"
down_revision = "0003_ordered_terminal_delivery"

def upgrade() -> None:
    op.create_table(
        "authoring_projects",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("platform_character_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("character_uid", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("workspace_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("latest_revision_id", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("state IN ('ACTIVE','ARCHIVED')", name="ck_admin_authoring_projects_state"),
        sa.CheckConstraint("workspace_version > 0", name="ck_admin_authoring_projects_version"),
        schema="admin",
    )
```

같은 migration에서 문서 키 `(project_id, document_type, document_key)`, revision 순번 `(project_id, revision_number)`, revision 문서 키 `(revision_id, document_type, document_key)`, evidence digest의 unique/check/FK를 만든다. evidence DELETE는 행을 지우지 않고 `deleted_at`, `deleted_by`를 채운다. `content_drafts.authoring_revision_id`는 `admin.authoring_revisions.id`를 `RESTRICT`로 참조하고 production revision 기반 draft를 식별한다. `content_drafts.evidence_digest`와 `draft_reviews.evidence_digest`는 승인에 사용된 활성 evidence ID·content SHA-256 정렬 집합의 canonical digest를 고정한다.

- [ ] **Step 4: SQLAlchemy table 복제 계약 갱신**

```python
AUTHORING_CHANGE_TYPES = (
    "INITIAL_CHARACTER", "CHARACTER_REVISION", "CHAPTER_REVISION", "QUEST_REVISION"
)
authoring_documents = sa.Table(
    "authoring_documents", admin_metadata,
    sa.Column("project_id", sa.Text, nullable=False),
    sa.Column("document_type", sa.Text, nullable=False),
    sa.Column("document_key", sa.Text, nullable=False),
    sa.Column("body", JSONB, nullable=False),
    sa.Column("body_sha256", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("project_id", "document_type", "document_key"),
)
```

`admin_schema.__all__`에 다섯 table을 추가하고 migration과 column 이름·nullability·check constraint가 일치하게 한다.

- [ ] **Step 5: migration 테스트와 schema diff를 통과**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_schema_migration.py tests/test_fresh_migration_path.py -q`

Expected: PASS.

- [ ] **Step 6: 커밋**

```bash
git add migrations/versions/0004_authoring_workspace.py src/relationship_quest_chat/adapters/storage/postgres/admin_schema.py tests/test_admin_schema_migration.py tests/test_fresh_migration_path.py
git commit -m "feat: add chat authoring workspace schema"
```

### Task 2: 독립 `backoffice/chat-svc` 서비스와 schema fence 구성

**Files:**
- Create: `backoffice/chat-svc/pyproject.toml`
- Create: `backoffice/chat-svc/Dockerfile`
- Create: `backoffice/chat-svc/.env.example`
- Create: `backoffice/chat-svc/app/__init__.py`
- Create: `backoffice/chat-svc/app/config.py`
- Create: `backoffice/chat-svc/app/main.py`
- Create: `backoffice/chat-svc/app/api/errors.py`
- Create: `backoffice/chat-svc/app/api/auth.py`
- Create: `backoffice/chat-svc/app/db/schema.py`
- Create: `backoffice/chat-svc/app/db/session.py`
- Create: `backoffice/chat-svc/tests/test_health.py`
- Create: `backoffice/chat-svc/tests/test_schema_contract.py`

**Interfaces:**
- Produces: `create_app() -> FastAPI`
- Produces: `Settings.admin_database_url`, `Settings.content_database_url`, `Settings.expected_alembic_revision`
- Produces: `assert_schema_contract(connection, expected_revision="0004_authoring_workspace") -> None`
- Produces: `AdminApiError(code, message, retryable, details, status_code)` 공통 wire envelope

- [ ] **Step 1: health와 stale schema 거부 테스트 작성**

```python
def test_health_reports_service_name(client):
    assert client.get("/health").json() == {"status": "ok", "service": "backoffice-chat-svc"}

def test_schema_fence_rejects_wrong_head(fake_connection):
    fake_connection.scalar.return_value = "0003_ordered_terminal_delivery"
    with pytest.raises(ContentContractVersionMismatch):
        assert_schema_contract(fake_connection, expected_revision="0004_authoring_workspace")

def test_admin_error_envelope():
    error = AdminApiError("AUTHORING_PROJECT_NOT_FOUND", "프로젝트 없음", False, {}, 404)
    assert set(error_payload(error)["error"]) == {"code", "message", "retryable", "details"}
```

- [ ] **Step 2: scaffold 부재로 테스트 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_health.py tests/test_schema_contract.py -q`

Expected: `app.main` import 실패.

- [ ] **Step 3: 최소 FastAPI app과 두 DB URL 설정 구현**

```python
class Settings(BaseSettings):
    app_name: str = "backoffice-chat-svc"
    admin_database_url: str
    content_database_url: str
    expected_alembic_revision: str = "0004_authoring_workspace"
    api_svc_base_url: str
    api_svc_admin_token: str
```

admin/content pool은 별도로 만들고 application 시작 시 admin connection으로 `alembic_version.version_num`을 읽어 정확히 기대 revision인지 확인한다. production에서는 비어 있는 DB URL, 기본 JWT secret, 비어 있는 allowed hosts를 거부한다.

`pyproject.toml`의 dev dependency에는 `pytest`, `pytest-asyncio`, `ruff`를 명시해 아래 검증 명령이 새 환경에서도 재현되게 한다.

`app/api/auth.py`는 기존 chat admin의 principal/role 조회와 bearer 검증 계약을 옮기고, `app/api/errors.py`는 모든 알려진 오류를 안정적인 `code`, 안전한 한국어 `message`, boolean `retryable`, 필드·문서·chapter 단위 `details`로 직렬화한다. SQL 문장, DSN, token, stack trace는 응답에 넣지 않는다.

- [ ] **Step 4: chat-svc table 정의를 `app/db/schema.py`에 복제**

`admin_schema.py`의 admin 10개 table과 `content_schema.py`의 content table을 이름 변경 없이 복제하고 파일 상단에 다음 fence를 둔다.

```python
CHAT_SCHEMA_CONTRACT_REVISION = "0004_authoring_workspace"

class ContentContractVersionMismatch(RuntimeError):
    code = "CONTENT_CONTRACT_VERSION_MISMATCH"
```

`test_schema_contract.py`는 단순 Alembic head 외에도 양쪽 metadata의 `(schema, table, column, type, nullable, primary-key)` signature fixture를 비교해 복제 누락을 잡는다.

- [ ] **Step 5: 테스트 및 lint 통과**

Run: `cd backoffice/chat-svc && uv lock && uv run pytest -q && uv run ruff check .`

Expected: PASS.

- [ ] **Step 6: 커밋**

```bash
git add chat-svc
git commit -m "feat: scaffold backoffice chat service"
```

### Task 3: api-svc authoritative authoring ledger 조회 추가

**Files:**
- Modify: `backoffice/api-svc/app/api/schemas/admin.py`
- Modify: `backoffice/api-svc/app/services/character/ledger.py`
- Modify: `backoffice/api-svc/app/api/routes/admin.py`
- Modify: `backoffice/api-svc/tests/test_character_ledger.py`
- Modify: `backoffice/api-svc/tests/routes/test_admin.py`

**Interfaces:**
- Produces: `get_authoring_ledger(db, character_id) -> CharacterAuthoringLedger | None`
- Produces: `GET /api/v1/admin/characters/{character_id}/authoring-ledger`
- Response: `{platformCharacterId, characterUid, isActive, chatReady, chapterSlots[]}`; 모든 슬롯은 `number`, `chapterUid`, `mode`, `entryStage`, `turnLimit`을 포함

- [ ] **Step 1: 원장 서비스와 인증 API 실패 테스트 작성**

```python
async def test_authoring_ledger_orders_progression_slots(db):
    ledger = await get_authoring_ledger(db, character_id=character.id)
    assert [slot.number for slot in ledger.chapter_slots] == [1, 2, 3, 4]
    assert [slot.mode for slot in ledger.chapter_slots] == [
        "CHAPTER", "CHAPTER", "CHAPTER", "FREE_CHAT"
    ]
    assert ledger.character_uid == character.character_uid

def test_authoring_ledger_requires_admin(client):
    response = client.get("/api/v1/admin/characters/1/authoring-ledger")
    assert response.status_code == 401
```

- [ ] **Step 2: 새 route가 404여서 실패하는지 확인**

Run: `cd backoffice/api-svc && uv run pytest tests/test_character_ledger.py tests/routes/test_admin.py -q`

Expected: route 404 또는 `get_authoring_ledger` import 실패.

- [ ] **Step 3: wire schema와 ledger projection 구현**

```python
class AuthoringLedgerResponse(BaseModel):
    platform_character_id: int = Field(serialization_alias="platformCharacterId")
    character_uid: uuid.UUID = Field(serialization_alias="characterUid")
    is_active: bool = Field(serialization_alias="isActive")
    chat_ready: bool = Field(serialization_alias="chatReady")
    chapter_slots: list[AdminChapterSlotResponse] = Field(serialization_alias="chapterSlots")
    model_config = ConfigDict(populate_by_name=True)
```

원장은 플랫폼이 보유하는 1~3번 `CHAPTER`와 4번 이상의 연속된 `FREE_CHAT` 슬롯을 모두 반환한다. 기존 `AdminChapterSlotResponse`의 `mode`, `entryStage`, `turnLimit`을 재사용하며, 호출자가 이 UID들을 덮어쓸 수 있는 입력 필드는 만들지 않는다. 없는 캐릭터는 404, 인증 실패는 기존 `require_admin` 계약을 그대로 사용한다.

- [ ] **Step 4: 기존 31개 route와 새 route 테스트 통과**

Run: `cd backoffice/api-svc && uv run pytest -q`

Expected: 기존 80개와 신규 테스트 모두 PASS.

- [ ] **Step 5: 커밋**

```bash
git add api-svc/app/api/schemas/admin.py api-svc/app/services/character/ledger.py api-svc/app/api/routes/admin.py api-svc/tests/test_character_ledger.py api-svc/tests/routes/test_admin.py
git commit -m "feat: expose character authoring ledger"
```

### Task 4: authoring project, document, bundle API 구현

**Files:**
- Create: `backoffice/chat-svc/app/domain/authoring.py`
- Create: `backoffice/chat-svc/app/clients/api_svc.py`
- Create: `backoffice/chat-svc/app/db/repository.py`
- Create: `backoffice/chat-svc/app/services/authoring.py`
- Create: `backoffice/chat-svc/app/api/schemas/authoring.py`
- Create: `backoffice/chat-svc/app/api/routes/authoring.py`
- Modify: `backoffice/chat-svc/app/main.py`
- Create: `backoffice/chat-svc/tests/test_authoring_service.py`
- Create: `backoffice/chat-svc/tests/test_authoring_api.py`

**Interfaces:**
- Produces: `AuthoringService.create_project(platform_character_id, actor) -> AuthoringProject`
- Produces: `put_document(project_id, key, body, expected_workspace_version) -> WorkspaceMutation`
- Produces: `put_bundle(project_id, documents, expected_workspace_version) -> WorkspaceMutation`
- Consumes: `ApiSvcClient.get_authoring_ledger(platform_character_id) -> AuthoringLedger`

- [ ] **Step 1: 원장 강제와 optimistic concurrency 실패 테스트 작성**

```python
def test_create_project_uses_ledger_uid(service, api_svc):
    project = service.create_project(platform_character_id=42, actor=AUTHOR)
    assert project.character_uid == api_svc.ledger.character_uid

def test_put_document_rejects_stale_workspace_version(service, project):
    service.put_document(project.id, DOC_KEY, BODY, expected_workspace_version=1)
    with pytest.raises(AuthoringVersionConflict):
        service.put_document(project.id, DOC_KEY, BODY_2, expected_workspace_version=1)
```

- [ ] **Step 2: API와 service import 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_authoring_service.py tests/test_authoring_api.py -q`

Expected: FAIL.

- [ ] **Step 3: 도메인 타입과 api-svc client 구현**

```python
@dataclass(frozen=True, slots=True)
class DocumentKey:
    document_type: str
    document_key: str

@dataclass(frozen=True, slots=True)
class WorkspaceMutation:
    project_id: str
    workspace_version: int
    body_sha256: str | None
```

`ApiSvcClient`는 timeout 3초, bearer admin token, JSON object 검증을 적용한다. 404는 `PLATFORM_LEDGER_MISMATCH`, timeout/5xx/invalid JSON은 `ADMIN_DEPENDENCY_UNAVAILABLE`로 매핑한다.

- [ ] **Step 4: repository compare-and-swap와 bundle transaction 구현**

```sql
UPDATE admin.authoring_projects
SET workspace_version = workspace_version + 1, updated_at = now()
WHERE id = :project_id AND workspace_version = :expected
RETURNING workspace_version
```

반환 행이 없으면 현재 version을 읽어 `AUTHORING_VERSION_CONFLICT`로 응답한다. bundle은 요청 전체를 검증한 후 같은 transaction에서 upsert/delete하고 project version을 정확히 한 번 증가시킨다. JSON canonicalization은 UTF-8, sorted keys, compact separators로 SHA-256을 계산한다.

- [ ] **Step 5: 모든 project/document/bundle route 연결**

```python
@router.put("/projects/{project_id}/bundle", response_model=WorkspaceMutationResponse)
async def put_bundle(project_id: str, body: PutBundleBody, actor=Depends(require_author)):
    return await service.put_bundle(
        project_id, body.documents, body.expected_workspace_version, actor
    )
```

설계서 8.1의 8개 route를 모두 등록하고 404/409/422 error code를 검증한다.

- [ ] **Step 6: 테스트와 lint 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_authoring_service.py tests/test_authoring_api.py -q && uv run ruff check .`

```bash
git add chat-svc/app chat-svc/tests
git commit -m "feat: add character authoring workspace api"
```

### Task 5: 불변 revision, diff, 변경 scope 계산

**Files:**
- Create: `backoffice/chat-svc/app/services/revisions.py`
- Modify: `backoffice/chat-svc/app/db/repository.py`
- Modify: `backoffice/chat-svc/app/api/schemas/authoring.py`
- Modify: `backoffice/chat-svc/app/api/routes/authoring.py`
- Create: `backoffice/chat-svc/tests/test_revisions.py`
- Modify: `backoffice/chat-svc/tests/test_authoring_api.py`

**Interfaces:**
- Produces: `create_revision(project_id, intent, target_key, actor) -> AuthoringRevision`
- Produces: `diff_revision(revision_id) -> RevisionDiff`
- Produces: `ChangeScope(kind, character_changed, chapter_uids, quest_changed)`

- [ ] **Step 1: 최초/부분/no-change scope 실패 테스트 작성**

```python
def test_initial_revision_requires_full_pack(service, incomplete_project):
    with pytest.raises(CharacterPackInvalid):
        service.create_revision(incomplete_project.id, ChangeType.INITIAL_CHARACTER, None, AUTHOR)

def test_chapter_revision_rejects_unscoped_change(service, approved_project):
    _change_persona_and_chapter(approved_project)
    with pytest.raises(AuthoringDocumentInvalid):
        service.create_revision(approved_project.id, ChangeType.CHAPTER_REVISION, CHAPTER_UID, AUTHOR)

def test_unchanged_workspace_has_no_revision(service, approved_project):
    with pytest.raises(AuthoringNoChanges):
        service.create_revision(approved_project.id, ChangeType.CHARACTER_REVISION, None, AUTHOR)
```

- [ ] **Step 2: 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_revisions.py -q`

Expected: `RevisionService` import 실패.

- [ ] **Step 3: canonical snapshot/diff 구현**

```python
@dataclass(frozen=True, slots=True)
class RevisionDiff:
    previous_revision_id: str | None
    added: tuple[DocumentKey, ...]
    changed: tuple[DocumentKey, ...]
    removed: tuple[DocumentKey, ...]
    scope: ChangeScope
```

revision 생성 transaction은 project row를 잠그고 현재 모든 document를 snapshot한 뒤 revision과 revision_documents를 삽입하고 `latest_revision_id`를 갱신한다. 승인 revision이 없으면 intent는 반드시 `INITIAL_CHARACTER`, 있으면 실제 diff가 요청 intent/target과 정확히 일치해야 한다. revision document PUT/DELETE 경로는 만들지 않는다.

- [ ] **Step 4: revision GET/diff API 구현과 불변성 검증**

설계서 8.2의 3개 route를 등록한다. `GET revision`은 snapshot digest와 계산된 scope를 반환하고 `GET diff`는 document key와 before/after SHA-256만 반환해 큰 본문을 중복 전송하지 않는다.

- [ ] **Step 5: 테스트 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_revisions.py tests/test_authoring_api.py -q`

```bash
git add chat-svc/app chat-svc/tests
git commit -m "feat: add immutable authoring revisions"
```

### Task 6: Quest v4 검증, 증거, review gate 이전

**Files:**
- Create: `backoffice/chat-svc/app/domain/admin.py`
- Create: `backoffice/chat-svc/app/services/validation.py`
- Create: `backoffice/chat-svc/app/services/reviews.py`
- Create: `backoffice/chat-svc/app/api/schemas/reviews.py`
- Create: `backoffice/chat-svc/app/api/routes/reviews.py`
- Modify: `backoffice/chat-svc/app/db/repository.py`
- Modify: `backoffice/chat-svc/app/main.py`
- Create: `backoffice/chat-svc/tests/test_pack_validation.py`
- Create: `backoffice/chat-svc/tests/test_evidence_gate.py`
- Create: `backoffice/chat-svc/tests/test_review_api.py`

**Interfaces:**
- Produces: `validate_revision(revision_id) -> ValidationReport`
- Produces: `required_evidence(scope) -> frozenset[EvidenceRequirement]`
- Produces: evidence POST/GET/DELETE and existing draft validate/submit/approve/reject lifecycle

- [ ] **Step 1: full pack와 impact evidence 실패 테스트 작성**

```python
def test_initial_requires_two_journeys_and_all_free_chat_backgrounds(validator, revision):
    requirements = validator.required_evidence(revision.scope)
    assert requirements.count("FULL_JOURNEY") == 2
    assert requirements.targets("FREE_CHAT_BACKGROUND") == set(revision.free_chat_uids)

def test_reviewer_cannot_approve_incomplete_evidence(review_service, draft):
    with pytest.raises(EvidenceIncomplete):
        review_service.approve(draft.id, draft.version, REVIEWER, "품질 확인")

def test_approval_pins_active_evidence_digest(review_service, complete_draft):
    review = review_service.approve(complete_draft.id, complete_draft.version, REVIEWER, "승인")
    assert review.evidence_digest == digest_active_evidence(complete_draft.id)
```

- [ ] **Step 2: 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_pack_validation.py tests/test_evidence_gate.py tests/test_review_api.py -q`

Expected: FAIL.

- [ ] **Step 3: canonical pack validator를 backoffice 경계로 이전**

chat-svc의 `application/admin/artifacts.py`, `content_cli/loader.py`, `content_cli/compiler.py`에서 Quest v4 validation/canonical hash 규칙을 작은 독립 모듈로 옮긴다. 다음 결과 타입으로 경계를 고정한다.

```python
@dataclass(frozen=True, slots=True)
class ValidationReport:
    closure_digest: str
    character_uid: UUID
    progression_chapter_uids: tuple[UUID, UUID, UUID]
    free_chat_chapter_uids: tuple[UUID, ...]
    findings: tuple[ValidationFinding, ...]
```

진행형 1~3의 entry stage, FREE_CHAT의 nullable turn limit, platform ledger UID, generation profile 참조를 확인한다.

- [ ] **Step 4: evidence 저장과 scope별 gate 구현**

Evidence 입력은 `scenario`, `targetChapterUid`, `model`, `runId`, `result`, `content`, `contentSha256`를 받는다. 서버가 canonical SHA-256을 다시 계산하고 불일치하면 422로 거부한다. DELETE는 soft delete와 감사 event를 한 transaction으로 기록한다. 최초 revision은 전체 journey 2회와 모든 FREE_CHAT background가 필요하고, 부분 revision은 `ChangeScope`로 요구 집합을 계산한다. 승인 시 활성 evidence의 정렬된 ID·content digest 집합을 다시 계산해 draft와 review에 동시에 고정하며, 이후 evidence 변경은 새 draft version과 재검수를 요구한다.

- [ ] **Step 5: 기존 RBAC/review/idempotency/audit 성질을 이전**

chat-svc의 `application/admin/{authorization,rbac,idempotency,reviews}.py`와 PostgreSQL repository 테스트를 기준으로 AUTHOR/REVIEWER 역할 분리, self-approval 금지, audit correlation, 동일 멱등 키 replay를 유지한다. production draft는 `authoring_revision_id IS NOT NULL`이어야 validate 가능하다.

- [ ] **Step 6: route 테스트와 전체 서비스 테스트 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest -q && uv run ruff check .`

```bash
git add chat-svc/app chat-svc/tests
git commit -m "feat: validate and review authored character packs"
```

### Task 7: 완전한 overlay release publisher 구현

**Files:**
- Create: `backoffice/chat-svc/app/db/publisher.py`
- Create: `backoffice/chat-svc/app/services/promotions.py`
- Create: `backoffice/chat-svc/app/api/schemas/promotions.py`
- Create: `backoffice/chat-svc/app/api/routes/promotions.py`
- Modify: `backoffice/chat-svc/app/main.py`
- Create: `backoffice/chat-svc/tests/test_overlay_publisher_pg.py`
- Create: `backoffice/chat-svc/tests/test_promotion_service.py`
- Create: `backoffice/chat-svc/tests/test_promotion_api.py`

**Interfaces:**
- Produces: `OverlayPublisher.publish(revision, expected_release_id, actor_id) -> PublicationResult`
- Produces: `OverlayPublisher.verify(release_id, expected_manifest_hash) -> VerificationResult`
- Produces: `PromotionService.promote(command, actor, idempotency_key) -> PromotionRecord`

- [ ] **Step 1: 네 가지 overlay 및 보존 성질의 PostgreSQL 실패 테스트 작성**

```python
@pytest.mark.pg
@pytest.mark.parametrize("change_type", [
    "INITIAL_CHARACTER", "CHARACTER_REVISION", "CHAPTER_REVISION", "QUEST_REVISION",
])
def test_overlay_release_is_complete(pg_engine, seeded_head, revision_for):
    result = publisher.publish(revision_for(change_type), seeded_head.id, "publisher")
    assert snapshot_character_uids(result.release_id) >= snapshot_character_uids(seeded_head.id)
    assert untouched_memberships(result.release_id) == untouched_memberships(seeded_head.id)

@pytest.mark.pg
def test_immutable_id_with_different_digest_rolls_back(pg_engine):
    with pytest.raises(ContentImmutableVersionConflict):
        publisher.publish(conflicting_revision, HEAD, "publisher")
    assert current_head() == HEAD
```

- [ ] **Step 2: 테스트가 publisher 부재로 실패하는지 확인**

Run: `cd backoffice/chat-svc && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest tests/test_overlay_publisher_pg.py -q`

Expected: FAIL.

- [ ] **Step 3: 단일 content transaction 구현**

```python
def publish(self, revision, expected_release_id: str, actor_id: str) -> PublicationResult:
    with self.engine.begin() as connection:
        connection.execute(sa.text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
        actual = self._head(connection)
        if actual != expected_release_id:
            raise ContentReleaseHeadConflict(expected_release_id, actual)
        versions = self._insert_or_reuse_versions(connection, revision)
        release_id = self._new_release_id()
        manifest_hash = self._planned_manifest_hash(connection, actual, revision.scope, versions)
        self._insert_release(connection, release_id, actual, actor_id, manifest_hash)
        self._copy_memberships(connection, actual, release_id)
        self._replace_scope(connection, release_id, revision.scope, versions)
        self._assert_complete_and_hash(connection, release_id, manifest_hash)
        self._advance_head(connection, actual, release_id)
        return PublicationResult(release_id, manifest_hash)
```

`INSERT ... ON CONFLICT`는 동일 immutable key의 기존 payload hash를 읽어 같은 경우만 재사용한다. CHAPTER_REVISION은 대상 `release_chapters` 행과 generation profile만 바꾸고, CHARACTER_REVISION은 `release_characters`만 바꾸며, QUEST_REVISION은 계산된 chapter 집합만 교체한다.

- [ ] **Step 4: expected head, 동시성, manifest verify 테스트 추가**

두 connection을 사용해 stale writer가 `CONTENT_RELEASE_HEAD_CONFLICT`를 받고 head가 한 번만 증가하는지 확인한다. post-commit verify는 release의 character/chapter/generation membership을 다시 읽어 manifest hash와 complete FK projection을 확인한다.

- [ ] **Step 5: promotion API와 기존 멱등 fence 연결**

`POST /admin/v1/environments/{environment}/promotions`, 조회, `POST .../reconcile`, `GET /admin/v1/content/head`를 등록한다. admin PENDING transaction과 content transaction을 분리하고 `expectedReleaseId`를 필수화한다.

- [ ] **Step 6: 테스트 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_promotion_service.py tests/test_promotion_api.py -q`

Run: `cd backoffice/chat-svc && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -m pg tests/test_overlay_publisher_pg.py -q`

```bash
git add chat-svc/app chat-svc/tests
git commit -m "feat: publish immutable overlay content releases"
```

### Task 8: crash reconcile과 platform sync 분리

**Files:**
- Create: `backoffice/chat-svc/app/services/platform_sync.py`
- Modify: `backoffice/chat-svc/app/clients/api_svc.py`
- Modify: `backoffice/chat-svc/app/services/promotions.py`
- Modify: `backoffice/chat-svc/app/api/routes/promotions.py`
- Modify: `backoffice/chat-svc/app/db/repository.py`
- Create: `backoffice/chat-svc/tests/test_promotion_reconcile.py`
- Create: `backoffice/chat-svc/tests/test_platform_sync.py`

**Interfaces:**
- Produces: `reconcile(promotion_id, actor) -> PromotionRecord`
- Produces: `sync_platform(promotion_id, actor, idempotency_key) -> PlatformSyncResult`
- Consumes: `POST /api/v1/admin/characters/{id}/chapters/sync`

- [ ] **Step 1: 세 transaction 경계 crash와 sync 실패 테스트 작성**

```python
@pytest.mark.parametrize("crash_point", ["AFTER_PENDING", "AFTER_CONTENT_COMMIT", "BEFORE_TERMINALIZE"])
def test_reconcile_recovers_known_outcome(harness, crash_point):
    promotion_id = harness.promote_and_crash(crash_point)
    recovered = harness.service.reconcile(promotion_id, PROMOTER)
    assert recovered.state in {PromotionState.PUBLISHED, PromotionState.FAILED}

def test_platform_sync_failure_does_not_revert_content(service, published_promotion, api_svc):
    api_svc.fail_with_503()
    with pytest.raises(PlatformSyncFailed):
        service.sync_platform(published_promotion.id, PROMOTER, "sync-1")
    assert current_head() == published_promotion.target_release_id
```

- [ ] **Step 2: 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_promotion_reconcile.py tests/test_platform_sync.py -q`

Expected: FAIL.

- [ ] **Step 3: digest 기반 reconcile 구현**

PENDING promotion의 expected head successor를 최대 2개 조회한다. successor가 정확히 하나이고 manifest hash가 승인 revision digest와 일치하면 `PUBLISHED`; successor가 없고 head가 expected 값이면 안전한 재시도 가능 상태; 둘 이상이거나 digest가 다르면 `FAILED`/`CONTENT_IMMUTABLE_VERSION_CONFLICT`로 종결한다. 같은 요청의 terminal replay는 저장된 status/body를 반환한다.

- [ ] **Step 4: platform sync 상태 머신과 route 구현**

```python
class PlatformSyncState(StrEnum):
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    SYNCED = "SYNCED"
    FAILED = "FAILED"
```

`POST /admin/v1/promotions/{promotionId}/platform-sync`는 PUBLISHED promotion만 받으며, api-svc sync 응답의 `characterUid`와 `synced`를 revision 원장과 검증한다. 동일 멱등 키는 결과를 replay하고 다른 payload 재사용은 409다. 캐릭터 activation API는 호출하지 않는다.

- [ ] **Step 5: 테스트 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_promotion_reconcile.py tests/test_platform_sync.py -q`

```bash
git add chat-svc/app chat-svc/tests
git commit -m "feat: reconcile releases and retry platform sync"
```

### Task 9: 기존 git 저작물 안전 import와 PostgreSQL 리허설

**Files:**
- Create: `backoffice/chat-svc/scripts/import_git_authoring.py`
- Create: `backoffice/chat-svc/tests/test_import_git_authoring.py`
- Create: `backoffice/chat-svc/tests/test_release_rehearsal_pg.py`
- Modify: `backoffice/chat-svc/README.md`

**Interfaces:**
- Produces CLI: `uv run python scripts/import_git_authoring.py --data-dir PATH --platform-character-id ID --actor ACTOR --dry-run`
- Produces: digest-match import that writes only `admin.authoring_*`

- [ ] **Step 1: digest mismatch와 no-content-write 테스트 작성**

```python
def test_import_refuses_digest_mismatch(importer, current_release):
    with pytest.raises(ImportDigestMismatch):
        importer.import_pack(CHANGED_DATA_DIR, current_release)

def test_import_never_changes_content_head(importer, matching_data_dir):
    before = current_head()
    importer.import_pack(matching_data_dir, current_release())
    assert current_head() == before
```

- [ ] **Step 2: 실패 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_import_git_authoring.py -q`

Expected: FAIL.

- [ ] **Step 3: read-only compile/compare 뒤 admin-only import 구현**

CLI는 canonical compiler로 git source manifest를 계산하고 현재 RDS head의 manifest와 일치할 때만 project, documents, initial revision을 한 transaction으로 만든다. 기본은 `--dry-run`이며 실제 쓰기는 명시적 `--apply`일 때만 허용한다. content engine은 read-only transaction으로 열어 write 가능성이 없게 한다.

- [ ] **Step 4: 네 가지 disposable PostgreSQL 리허설 작성**

```python
@pytest.mark.pg
@pytest.mark.parametrize("fixture_name", [
    "initial_character", "persona_only", "chapter_only", "free_chat_addition"
])
def test_release_rehearsal(fixture_name, rehearsal):
    result = rehearsal.run(fixture_name)
    assert result.verify_status == "PASSED"
    assert result.release_id == rehearsal.current_head()
```

- [ ] **Step 5: import/rehearsal 테스트와 문서 통과 후 커밋**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_import_git_authoring.py -q`

Run: `cd backoffice/chat-svc && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -m pg tests/test_release_rehearsal_pg.py -q`

```bash
git add chat-svc/scripts chat-svc/tests chat-svc/README.md
git commit -m "feat: import and rehearse authored releases"
```

### Task 10: DB 역할과 배포 계약 전환

**Files:**
- Modify: `relationship-quest-chat/scripts/local-admin-roles.sql`
- Modify: `relationship-quest-chat/tests/test_admin_grant.py`
- Modify: `relationship-quest-chat/tests/test_admin_grant_integration.py`
- Modify: `relationship-quest-chat/tests/test_canary_privileges.py`
- Modify: `relationship-quest-chat/compose.yaml`
- Modify: `relationship-quest-chat/compose.local.yaml`
- Modify: `relationship-quest-chat/tests/test_chat_svc_compose_contract.py`
- Create: `backoffice/chat-svc/docker-compose.yml`
- Create: `backoffice/chat-svc/tests/test_deployment_contract.py`

**Interfaces:**
- Produces DB roles: `rqc_admin`, `rqc_content`, `rqc_runtime`, migration role
- Guarantees: runtime role cannot mutate `admin` or `content`; backoffice roles cannot mutate `runtime`

- [ ] **Step 1: least-privilege 실패 테스트 작성**

```python
@pytest.mark.pg
def test_runtime_cannot_publish(runtime_connection):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        runtime_connection.execute("UPDATE content.content_release_head SET release_id = release_id")

@pytest.mark.pg
def test_content_writer_cannot_mutate_runtime(content_connection):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        content_connection.execute("DELETE FROM runtime.chat_runs")
```

compose 계약에는 chat runtime 서비스가 `RQC_CONTENT_DATABASE_URL` 또는 admin entrypoint를 갖지 않는 assertion을 추가한다.

- [ ] **Step 2: 현재 grant/compose가 테스트를 실패시키는지 확인**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_grant.py tests/test_chat_svc_compose_contract.py -q`

Expected: 새 역할 이름 또는 writer 제거 assertion FAIL.

- [ ] **Step 3: 역할 SQL과 backoffice deployment 설정 구현**

`rqc_admin`에는 admin DML/sequence, `rqc_content`에는 content DML/sequence, `rqc_runtime`에는 runtime DML과 content SELECT만 grant한다. `PUBLIC` 기본 권한을 revoke하고 future table default privileges도 같은 정책으로 설정한다. backoffice compose는 admin/content URL을 서로 다른 secret으로 받는다.

- [ ] **Step 4: unit 및 실제 PostgreSQL 권한 테스트 통과**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_grant.py tests/test_canary_privileges.py tests/test_chat_svc_compose_contract.py -q`

Run: `cd relationship-quest-chat && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -m pg tests/test_admin_grant_integration.py -q`

- [ ] **Step 5: 각 저장소에서 커밋**

```bash
git add scripts/local-admin-roles.sql compose.yaml compose.local.yaml tests/test_admin_grant.py tests/test_admin_grant_integration.py tests/test_canary_privileges.py tests/test_chat_svc_compose_contract.py
git commit -m "chore: restrict chat runtime database privileges"
```

```bash
git add chat-svc/docker-compose.yml chat-svc/tests/test_deployment_contract.py
git commit -m "chore: deploy chat authoring writer roles"
```

### Task 11: chat-svc admin mutation 제거와 runtime 회귀 보호

**Files:**
- Delete: `relationship-quest-chat/src/relationship_quest_chat/adapters/http/admin_main.py`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/adapters/http/admin_app.py`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/adapters/http/admin_auth.py`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/adapters/http/content_control_app.py`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/application/admin/`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/application/content_control/`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/adapters/content/admin_publication.py`
- Delete: `relationship-quest-chat/src/relationship_quest_chat/admin/`
- Delete: chat-svc의 `tests/test_admin_*`, `tests/test_content_control_*`, `tests/test_postgres_database_admin.py`
- Modify: `relationship-quest-chat/pyproject.toml`
- Modify: `relationship-quest-chat/tests/test_application_boundaries_exports.py`
- Create: `relationship-quest-chat/tests/test_admin_surface_retired.py`

**Interfaces:**
- Guarantees: chat-svc wheel/compose에는 admin executable과 private mutation route가 없음
- Preserves: content schema/compiler/read repository and public catalog/session/message APIs

- [ ] **Step 1: retired surface 테스트 작성**

```python
def test_admin_modules_are_not_shipped():
    assert importlib.util.find_spec("relationship_quest_chat.adapters.http.admin_app") is None
    assert importlib.util.find_spec("relationship_quest_chat.application.admin") is None

def test_pyproject_has_no_admin_entrypoint(pyproject):
    scripts = pyproject["project"]["scripts"]
    assert "relationship-quest-admin-api" not in scripts
    assert "relationship-quest-admin-grant" not in scripts
```

- [ ] **Step 2: 기존 surface 때문에 실패 확인**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_surface_retired.py -q`

Expected: 두 모듈과 entrypoint가 존재해 FAIL.

- [ ] **Step 3: admin 전용 코드와 entrypoint 제거**

content runtime이 사용하는 `content_schema.py`, aggregate compiler, public catalog repository는 유지한다. 삭제 전 기존 admin 테스트에서 새 backoffice 테스트로 옮기지 않은 RBAC/idempotency/audit/crash 성질이 없는지 목록으로 대조한다. admin 전용 의존성이 없어졌으면 pyproject에서만 제거한다.

- [ ] **Step 4: 공개 runtime 회귀 suite 통과**

Run: `cd relationship-quest-chat && uv run pytest tests/test_admin_surface_retired.py tests/test_content_schema.py tests/test_aggregate_content_repository.py tests/test_poc_character_catalog.py tests/test_poc_journey.py tests/test_run_content_snapshot.py tests/test_chat_svc_compose_contract.py -q`

Expected: PASS.

- [ ] **Step 5: 커밋**

```bash
git add -A src/relationship_quest_chat pyproject.toml tests
git commit -m "refactor: retire chat service admin control plane"
```

### Task 12: 온보딩·운영 문서와 최종 검증

**Files:**
- Modify: `backoffice/docs/runbooks/character-onboarding.md`
- Modify: `backoffice/docs/contracts/character-apis.md`
- Modify: `relationship-quest-chat/docs/runbooks/agent-character-onboarding.md`
- Modify: `relationship-quest-chat/docs/deployment/chat-svc-admin-content-api.md`
- Create: `backoffice/chat-svc/docs/release-runbook.md`
- Modify: `relationship-quest-chat/tests/test_chat_svc_contract_docs.py`
- Create: `backoffice/chat-svc/tests/test_docs_contract.py`

**Interfaces:**
- Produces: 로컬 에이전트용 저장→revision→evidence→review→promotion→platform-sync 절차
- Produces: cutover, reconcile, rollback, credential rotation 운영 절차

- [ ] **Step 1: 오래된 v3/3챕터 및 chat admin URL을 잡는 문서 테스트 작성**

```python
def test_onboarding_uses_quest_v4_and_backoffice_api():
    text = ONBOARDING.read_text()
    assert "Quest v4" in text
    assert "FREE_CHAT" in text
    assert "/admin/v1/authoring/projects" in text
    assert "relationship-quest-admin-api" not in text
```

- [ ] **Step 2: 현재 문서가 실패하는지 확인**

Run: `cd backoffice/chat-svc && uv run pytest tests/test_docs_contract.py -q`

Run: `cd relationship-quest-chat && uv run pytest tests/test_chat_svc_contract_docs.py -q`

Expected: 오래된 route 또는 Quest v3 문구로 FAIL.

- [ ] **Step 3: 저작 온보딩과 API 계약 갱신**

문서에 실제 curl payload를 넣는다. 프로젝트 생성은 `platformCharacterId`, bundle PUT은 `expectedWorkspaceVersion`, revision은 `changeType`과 `targetKey`, promotion은 `Idempotency-Key`와 `expectedReleaseId`를 사용한다. 최초 2회 journey와 FREE_CHAT background evidence 예시도 포함한다.

- [ ] **Step 4: release/cutover/rollback runbook 작성**

순서는 migration → schema fence 확인 → git import dry-run/apply → disposable PG 네 시나리오 → old mutation block → writer secret 연결 → smoke → old surface 제거다. rollback은 이전 승인 revision을 새 release로 재발행하며 head UPDATE SQL을 금지한다. platform sync 실패는 content rollback 없이 재시도한다.

- [ ] **Step 5: 세 저장소 전체 검증**

Run: `cd backoffice/api-svc && uv run pytest -q`

Run: `cd backoffice/chat-svc && uv run pytest -q && uv run ruff check .`

Run: `cd relationship-quest-chat && uv run pytest -q && uv run ruff check .`

Run with disposable PostgreSQL: `cd backoffice/chat-svc && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -m pg -q`

Run with disposable PostgreSQL: `cd relationship-quest-chat && RQC_TEST_DATABASE_URL="$RQC_TEST_DATABASE_URL" uv run pytest -m pg -q`

Expected: 모든 명령 PASS. 경고는 기록하되 실패를 무시하지 않는다.

- [ ] **Step 6: 문서 커밋**

```bash
git add docs chat-svc/docs chat-svc/tests/test_docs_contract.py
git commit -m "docs: document chat authoring release workflow"
```

```bash
git add docs/runbooks/agent-character-onboarding.md docs/deployment/chat-svc-admin-content-api.md tests/test_chat_svc_contract_docs.py
git commit -m "docs: point character publishing to backoffice"
```

### Task 13: api-svc 저장소 정책 검증과 통합 인수

**Files:**
- Modify only if generated checks require it: `api-svc/llmwiki/index.md`, `api-svc/llmwiki/log.md`
- Modify only if skill mirror check requires it: `api-svc/agent-skills/**`

**Interfaces:**
- Guarantees: api-svc의 구조화 지식과 agent skill mirror가 실제 코드 변경과 일치
- Guarantees: 최종 인수 증거에 세 저장소 commit과 테스트 결과가 남음

- [ ] **Step 1: api-svc 필수 정책 검사 실행**

Run: `cd api-svc && uv run python scripts/llmwiki validate`

Run: `cd api-svc && uv run python scripts/llmwiki sync-agent-skills --check`

Expected: PASS. 코드 변경이 새로운 구조적 사실로 분류되면 `llmwiki`의 해당 domain/flow 문서와 index/log를 정책에 맞게 갱신하고 두 명령을 다시 통과시킨다.

- [ ] **Step 2: route inventory로 이관 누락 재검증**

```python
def route_keys(app):
    return {(method, route.path) for route in app.routes for method in route.methods or ()}

assert not {key for key in route_keys(api_svc_app) if key[1].startswith("/api/v1/admin/")}
assert legacy_admin_route_keys <= route_keys(backoffice_api_app)
```

`api-svc`에는 admin route가 0개이고, 제거 직전 31개가 backoffice에 모두 있으며, 이번 authoring-ledger route가 추가로 존재하는 보고서를 테스트 출력 또는 인수 기록에 남긴다.

- [ ] **Step 3: clean tree와 커밋 경계 확인**

Run in each worktree: `git status --short && git log --oneline --decorate -15`

Expected: 의도하지 않은 변경이 없고 각 태스크가 별도 커밋으로 추적된다.

- [ ] **Step 4: 최종 기능 인수 시나리오 실행**

```text
1. 비활성 플랫폼 캐릭터 생성 및 authoritative UID 조회
2. 완전한 Character Pack bundle 저장
3. INITIAL_CHARACTER revision과 필수 evidence 제출
4. 별도 REVIEWER 승인
5. expected head로 promotion하고 새 완전 release 검증
6. platform-sync 후에도 캐릭터가 비활성인지 확인
7. 단일 챕터 수정 revision 발행
8. 다른 캐릭터·챕터 membership과 진행 중 세션의 release pin 보존 확인
9. 운영자가 준비 완료 후 기존 api-svc 활성화 API 호출
```

Expected: 9단계 모두 성공하고 audit event, idempotency replay, release lineage가 조회된다.

- [ ] **Step 5: 검증 전용 변경이 생긴 경우 커밋**

```bash
git add llmwiki agent-skills
git commit -m "docs: record authoring ledger integration"
```

변경이 없으면 빈 커밋을 만들지 않는다.
