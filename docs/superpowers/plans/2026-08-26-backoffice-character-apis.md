# 백오피스용 캐릭터 API 기반 구축 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 백오피스 프론트가 붙을 수 있도록 (A) backend2에 캐릭터 원장 CRUD API를 신설하고, (B) chat-svc의 admin control plane(draft→validate→submit→approve→promote)을 로컬에 배선해 기동하며, (C) 두 API의 계약 문서를 backoffice 저장소에 고정한다.

**Architecture:** 백오피스 프론트는 두 백엔드를 직접 부른다(제안서 D1). backend2 `/api/v1/admin/characters`가 원장(이름·프로필·voice·chat_character_id)을 소유하고, chat-svc admin-api(8081)가 페르소나·챕터 콘텐츠의 draft/review/promote를 소유한다. 연결 키는 슬러그(chat_character_id) 하나. 아티팩트 반입은 B-1 결정에 따라 이번 범위 밖(파일시스템 루트에 두는 기존 방식 유지, 업로드 API는 후속).

**Tech Stack:** FastAPI + SQLAlchemy(async) (backend2), chat-svc admin-api(기존 코드, compose 배선만), PostgreSQL, docker compose.

**Spec:** 대화 합의(2026-08-26). 요지: ① backend2 admin 캐릭터 CRUD(GET 목록/POST 생성/PATCH 수정, chat_character_id 기입 시 chat-svc 카탈로그 실존 검증) ② chat-svc admin-api 로컬 기동(0015 마이그레이션 + 4-role 분리 + grant + 스모크) ③ B-1: 아티팩트 업로드 API는 만들지 않음 ④ 계약 문서는 backoffice 저장소.

## Global Constraints

- 저장소: Task A = /Users/johnhuh619/projects/api-server (브랜치 codex/admin-character-crud, base dev). Task B = /Users/johnhuh619/projects/relationship-quest-chat (브랜치 codex/wire-admin-api, base main). Task C = /Users/johnhuh619/projects/backoffice (main 직접 커밋 가능 — 문서뿐).
- backend2 admin 패턴 준수: `/api/v1/admin` prefix, `dependencies=[Depends(require_admin)]`, 응답은 pydantic 스키마, 로그는 `dokilabs.admin` 로거.
- chat_character_id 의미 불변: NULL = 위임 안 함 = 로컬 LLM 폴백. 원장에는 페르소나 본문을 저장하지 않는다.
- chat-svc admin 제약(코드가 강제): RQC_ADMIN_AUTH_TOKEN ≠ RQC_INTERNAL_AUTH_TOKEN. runtime/migration/content/admin DSN은 같은 DB·서로 다른 PG role. RQC_CONTENT_ARTIFACT_ROOT는 존재하는 절대경로 디렉터리. 인증 헤더: X-RQC-Admin-Token + X-Actor-Id.
- 라이브 로컬 chat DB: 컨테이너 relationship-quest-chat-postgres-1, 호스트 포트 54329, role rqc, pw rqc-local-only, 마이그레이션 0014 상태(0015 적용 필요).
- 기존 라이브 서비스(chat-api 8010, 워커)는 깨지 않는다. compose.local.yaml 변경은 추가만.
- .env·토큰은 커밋하지 않는다. 커밋 메시지는 conventional commit.

---

### Task A: backend2 캐릭터 원장 CRUD API

**Files:**
- Modify: `backend2/app/api/schemas/admin.py` (요청/응답 스키마 추가)
- Modify: `backend2/app/api/routes/admin.py` (라우트 3개 추가)
- Create: `backend2/app/services/character/ledger.py` (원장 CRUD 서비스)
- Test: `backend2/tests/test_character_ledger.py`

**Interfaces:**
- Produces (백오피스가 소비할 API 계약 — Task C 문서가 그대로 옮겨 적는다):
  - `GET /api/v1/admin/characters` → `{"items": [{"id", "name", "handle", "gender", "age", "job", "description", "chatCharacterId", "voiceId"}]}`
  - `POST /api/v1/admin/characters` (201) — body `{"name", "handle", "gender"?, "age"?, "job"?, "description"?, "hobby"?, "likes"?, "tmi"?, "chatCharacterId"?, "voiceId"?}` → 단건 응답. voiceId 생략 시 `"{handle} default voice"` placeholder voice 행 자동 생성.
  - `PATCH /api/v1/admin/characters/{id}` — 모든 필드 optional, `chatCharacterId`는 null로 해제 가능 → 단건 응답
  - chatCharacterId를 채우는 요청(POST/PATCH)은 chat-svc `GET /v1/characters/{slug}`가 200일 때만 통과. 404면 422 반환(detail: "chat-svc에 발행되지 않은 슬러그"). chat_svc_base_url 미설정이면 검증 생략(경고 로그).
- Produces (서비스 함수): `ledger.list_characters(db)`, `ledger.create_character(db, data) -> Character`, `ledger.update_character(db, character_id, data) -> Character`, `ledger.verify_chat_slug(slug) -> bool` (httpx, chat_svc 설정 재사용).

- [ ] **Step 1: 실패하는 테스트 작성** — `backend2/tests/test_character_ledger.py`

슬러그 검증 로직은 순수하게 분리해 단위 테스트, CRUD는 인메모리 SQLite(aiosqlite)로.

```python
"""원장 CRUD — 백오피스가 캐릭터를 만들고 chat-svc 매핑을 관리하는 경로."""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.services.character import ledger


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def test_create_character_makes_placeholder_voice(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")
    assert row.id is not None
    assert row.voice_id is not None            # placeholder voice 자동 생성
    assert row.chat_character_id is None       # 기본은 위임 안 함


async def test_create_character_reuses_given_voice(db):
    first = await ledger.create_character(db, name="A", handle="a-char")
    row = await ledger.create_character(db, name="B", handle="b-char", voice_id=first.voice_id)
    assert row.voice_id == first.voice_id


async def test_update_character_sets_and_clears_mapping(db):
    row = await ledger.create_character(db, name="테스트", handle="test-char")
    updated = await ledger.update_character(db, row.id, chat_character_id="test-char")
    assert updated.chat_character_id == "test-char"
    cleared = await ledger.update_character(db, row.id, chat_character_id=None)
    assert cleared.chat_character_id is None


async def test_update_missing_character_returns_none(db):
    assert await ledger.update_character(db, 9999, name="x") is None


async def test_list_characters_includes_mapping(db):
    await ledger.create_character(db, name="테스트", handle="test-char",
                                  chat_character_id=None)
    rows = await ledger.list_characters(db)
    assert len(rows) == 1 and rows[0].handle == "test-char"
```

주의: `update_character`에서 "chat_character_id를 None으로 해제"와 "건드리지 않음"을 구분해야 한다. 서비스 함수는 sentinel(`UNSET = object()`)을 기본값으로 쓴다.

- [ ] **Step 2: 실패 확인**

Run: `cd /Users/johnhuh619/projects/api-server/backend2 && uv run pytest tests/test_character_ledger.py -v`
Expected: FAIL — `ModuleNotFoundError` 또는 `ImportError: ledger`. aiosqlite가 없으면 `uv add --dev aiosqlite` 후 재시도.

- [ ] **Step 3: 서비스 구현** — `backend2/app/services/character/ledger.py`

```python
"""캐릭터 원장 CRUD — 백오피스 전용. 페르소나 본문은 chat-svc 소유라 여기 없다."""
from __future__ import annotations

import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character import Character
from app.models.media.voice import Voice

logger = logging.getLogger("dokilabs.admin")

#: "값을 안 줬다"와 "None으로 지워라"를 구분하는 sentinel.
UNSET: object = object()

_MUTABLE_FIELDS = (
    "name", "handle", "gender", "age", "description", "job",
    "height", "hobby", "likes", "tmi", "chat_character_id", "voice_id",
)


async def list_characters(db: AsyncSession) -> list[Character]:
    rows = await db.scalars(select(Character).order_by(Character.id))
    return list(rows)


async def create_character(
    db: AsyncSession, *, name: str, handle: str, voice_id: int | None = None, **fields
) -> Character:
    """원장에 행을 만든다. voice가 없으면 placeholder를 같이 만든다(시드 SQL과 같은 패턴)."""
    if voice_id is None:
        voice = Voice(description=f"{handle} default voice")
        db.add(voice)
        await db.flush()
        voice_id = voice.id
    row = Character(name=name, handle=handle, voice_id=voice_id, **fields)
    db.add(row)
    await db.flush()
    logger.info("admin character created | id=%s handle=%s", row.id, handle)
    return row


async def update_character(db: AsyncSession, character_id: int, **fields) -> Character | None:
    row = await db.get(Character, character_id)
    if row is None:
        return None
    for key in _MUTABLE_FIELDS:
        value = fields.get(key, UNSET)
        if value is not UNSET:
            setattr(row, key, value)
    await db.flush()
    logger.info("admin character updated | id=%s", character_id)
    return row


async def verify_chat_slug(slug: str) -> bool | None:
    """chat-svc 카탈로그에 이 슬러그가 발행돼 있는가. 설정이 없으면 None(검증 불가)."""
    settings = get_settings()
    base = (settings.chat_svc_base_url or "").strip()
    if not base:
        return None
    headers = {
        "X-User-Id": "admin-slug-check",
        "X-RQC-Internal-Token": settings.chat_svc_internal_token,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_timeout_seconds) as client:
            res = await client.get(f"{base.rstrip('/')}/v1/characters/{slug}", headers=headers)
        return res.status_code == 200
    except Exception:  # noqa: BLE001 — 검증 실패는 저장 차단이 아니라 경고
        logger.warning("admin slug verify failed | slug=%s", slug, exc_info=True)
        return None
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `uv run pytest tests/test_character_ledger.py -v`
Expected: 5 PASS (기존 test_chat_svc.py 4개 포함 전체 9 PASS)

- [ ] **Step 5: 스키마 + 라우트** — admin.py 패턴 그대로

`backend2/app/api/schemas/admin.py`에 추가:

```python
class AdminCharacterBase(BaseModel):
    name: str | None = None
    handle: str | None = None
    gender: str | None = None
    age: str | None = None
    job: str | None = None
    description: str | None = None
    hobby: str | None = None
    likes: str | None = None
    tmi: str | None = None


class AdminCharacterCreate(AdminCharacterBase):
    name: str
    handle: str
    chat_character_id: str | None = Field(default=None, alias="chatCharacterId")
    voice_id: int | None = Field(default=None, alias="voiceId")
    model_config = ConfigDict(populate_by_name=True)


class AdminCharacterUpdate(AdminCharacterBase):
    # UNSET 구분: 요청에 없던 필드는 model_fields_set에 없다.
    chat_character_id: str | None = Field(default=None, alias="chatCharacterId")
    voice_id: int | None = Field(default=None, alias="voiceId")
    model_config = ConfigDict(populate_by_name=True)


class AdminCharacterResponse(BaseModel):
    id: int
    name: str | None
    handle: str | None
    gender: str | None
    age: str | None
    job: str | None
    description: str | None
    hobby: str | None
    likes: str | None
    tmi: str | None
    chat_character_id: str | None = Field(serialization_alias="chatCharacterId")
    voice_id: int = Field(serialization_alias="voiceId")
    model_config = ConfigDict(from_attributes=True)


class AdminCharacterListResponse(BaseModel):
    items: list[AdminCharacterResponse]
```

`backend2/app/api/routes/admin.py`에 추가 (스키마 임포트도 갱신):

```python
from app.services.character import ledger as ledger_service


@router.get(
    "/characters",
    response_model=AdminCharacterListResponse,
    dependencies=[Depends(require_admin)],
)
async def admin_list_characters(db: AsyncSession = Depends(get_db)):
    """원장 목록. 공개 API와 달리 chat_character_id(매핑 상태)를 노출한다."""
    rows = await ledger_service.list_characters(db)
    return AdminCharacterListResponse(
        items=[AdminCharacterResponse.model_validate(r) for r in rows]
    )


async def _require_published_slug(slug: str | None) -> None:
    """발행 안 된 슬러그를 원장에 넣으면 매 턴 404가 난다. API 레벨에서 막는다."""
    if slug is None:
        return
    verdict = await ledger_service.verify_chat_slug(slug)
    if verdict is False:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"chat-svc에 발행되지 않은 슬러그입니다: {slug}",
        )
    if verdict is None:
        logger.warning("admin slug verify skipped (chat-svc 미설정) | slug=%s", slug)


@router.post(
    "/characters",
    response_model=AdminCharacterResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def admin_create_character(
    body: AdminCharacterCreate, db: AsyncSession = Depends(get_db)
):
    await _require_published_slug(body.chat_character_id)
    data = body.model_dump(exclude={"name", "handle", "voice_id"}, exclude_none=True)
    row = await ledger_service.create_character(
        db, name=body.name, handle=body.handle, voice_id=body.voice_id, **data
    )
    await db.commit()
    return AdminCharacterResponse.model_validate(row)


@router.patch(
    "/characters/{character_id}",
    response_model=AdminCharacterResponse,
    dependencies=[Depends(require_admin)],
)
async def admin_update_character(
    character_id: int, body: AdminCharacterUpdate, db: AsyncSession = Depends(get_db)
):
    if "chat_character_id" in body.model_fields_set and body.chat_character_id is not None:
        await _require_published_slug(body.chat_character_id)
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    row = await ledger_service.update_character(db, character_id, **fields)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    await db.commit()
    return AdminCharacterResponse.model_validate(row)
```

주의: handle·chat_character_id 유니크 충돌은 IntegrityError로 온다. 라우트에서 try/except로 409를 돌려준다 — 구현 시 `sqlalchemy.exc.IntegrityError`를 잡아 `HTTPException(409, "handle 또는 슬러그가 이미 사용 중입니다.")`.

- [ ] **Step 6: 전체 테스트 + 앱 임포트 확인**

Run: `uv run pytest tests/ -v` → 9 PASS
Run: `uv run python -c "from app.main import app; print([r.path for r in app.routes if 'admin/characters' in r.path])"`
Expected: 새 경로 3개 출력

- [ ] **Step 7: 커밋**

```bash
cd /Users/johnhuh619/projects/api-server
git checkout -b codex/admin-character-crud
git add backend2/app backend2/tests
git commit -m "feat: admin character ledger CRUD with chat-svc slug verification"
```

---

### Task B: chat-svc admin-api 로컬 배선

compose.yaml(프로덕션)에는 chat-admin-grant·chat-admin-api가 이미 완전 정의돼 있다. 이 태스크는 **로컬(compose.local.yaml) 오버레이에 같은 서비스를 추가**하고, 로컬 DB에 admin이 요구하는 4-role 체계를 만들어 기동·스모크한다. 코드 수정은 없다(배선만).

**Files:**
- Modify: `compose.local.yaml` (chat-admin-grant·chat-admin-api 서비스 + artifacts 볼륨 추가)
- Create: `scripts/local-admin-roles.sql` (로컬 4-role 생성, 멱등)
- Create: `docs/runbooks/local-admin-api.md` (로컬 기동 절차 러닝북)

**Interfaces:**
- Consumes: 기존 compose.yaml의 서비스 정의(anchors), 라이브 chat-db(54329).
- Produces: 로컬 admin-api가 http://localhost:8081 에서 X-RQC-Admin-Token 인증으로 응답. Task C 계약 문서가 이 포트·헤더를 정본으로 적는다.

- [ ] **Step 1: 로컬 role 생성 SQL** — `scripts/local-admin-roles.sql`

admin grant는 runtime/migration/content/admin DSN이 같은 DB·서로 다른 role일 것을 강제한다(admin_grant.py). 로컬은 지금 rqc 하나다. 기존 rqc를 migration owner로 두고 셋을 추가한다:

```sql
-- 로컬 전용. 멱등. rqc(기존, 소유자=migration role) + 3개 role 추가.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_runtime') THEN
    CREATE ROLE rqc_runtime LOGIN PASSWORD 'rqc-local-only';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_content') THEN
    CREATE ROLE rqc_content LOGIN PASSWORD 'rqc-local-only';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rqc_admin') THEN
    CREATE ROLE rqc_admin LOGIN PASSWORD 'rqc-local-only';
  END IF;
END $$;
GRANT CONNECT ON DATABASE rqc TO rqc_runtime, rqc_content, rqc_admin;
-- 세부 테이블 권한은 relationship-quest-admin-grant 가 rqc(owner)로 부여한다.
-- runtime/content 는 기존 로컬 관행대로 넓게 준다(로컬 한정).
GRANT USAGE ON SCHEMA public TO rqc_runtime, rqc_content, rqc_admin;
GRANT ALL ON ALL TABLES IN SCHEMA public TO rqc_runtime, rqc_content;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO rqc_runtime, rqc_content;
ALTER DEFAULT PRIVILEGES FOR ROLE rqc IN SCHEMA public
  GRANT ALL ON TABLES TO rqc_runtime, rqc_content;
ALTER DEFAULT PRIVILEGES FOR ROLE rqc IN SCHEMA public
  GRANT ALL ON SEQUENCES TO rqc_runtime, rqc_content;
```

적용: `docker exec -i relationship-quest-chat-postgres-1 psql -U rqc -d rqc < scripts/local-admin-roles.sql`

- [ ] **Step 2: 0015 마이그레이션 적용** (라이브 chat DB는 0014)

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
RQC_ENV=development \
RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc \
RQC_MIGRATION_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc \
  uv run alembic upgrade head
```

Verify: `docker exec relationship-quest-chat-postgres-1 psql -U rqc -d rqc -c "SELECT version_num FROM alembic_version"` → `0015_admin_control_plane`
주의: 워커 이미지가 구버전(Aug 21)이라 0015 스키마와 공존하게 된다. 0015는 admin 전용 테이블 추가라 기존 런타임 경로를 건드리지 않지만, 워커 이상 동작이 보이면 이 시점을 의심할 것(렛저에 기록).

- [ ] **Step 3: compose.local.yaml에 admin 서비스 추가** (기존 서비스는 불변)

```yaml
  # ── 여기부터 추가 ──
  chat-admin-grant:
    environment:
      RQC_DATABASE_URL: postgresql+psycopg://rqc_runtime:rqc-local-only@postgres:5432/rqc
      RQC_MIGRATION_DATABASE_URL: postgresql+psycopg://rqc:rqc-local-only@postgres:5432/rqc
      RQC_CONTENT_DATABASE_URL: postgresql+psycopg://rqc_content:rqc-local-only@postgres:5432/rqc
      RQC_ADMIN_DATABASE_URL: postgresql+psycopg://rqc_admin:rqc-local-only@postgres:5432/rqc

  chat-admin-api:
    environment:
      RQC_ENV: development
      RQC_ADMIN_DATABASE_URL: postgresql+psycopg://rqc_admin:rqc-local-only@postgres:5432/rqc
      RQC_CONTENT_DATABASE_URL: postgresql+psycopg://rqc_content:rqc-local-only@postgres:5432/rqc
      RQC_ADMIN_AUTH_TOKEN: \${RQC_ADMIN_AUTH_TOKEN:-local-admin-token}
      RQC_INTERNAL_AUTH_TOKEN: \${RQC_INTERNAL_AUTH_TOKEN:-local-chat-token}
      RQC_ADMIN_BOOTSTRAP_OWNER_ID: \${RQC_ADMIN_BOOTSTRAP_OWNER_ID:-local-owner}
    ports:
      - "\${RQC_LOCAL_ADMIN_PORT:-8081}:8081"
```

주의 1: compose.yaml의 chat-admin-api는 `RQC_CONTENT_ARTIFACT_HOST_PATH` bind mount를 요구한다(`:?` 필수). 로컬 오버레이 실행 전 `mkdir -p _workspace/artifacts` 후 env로 `RQC_CONTENT_ARTIFACT_HOST_PATH=./_workspace/artifacts` 지정.
주의 2: 로컬 스택이 compose.yaml + compose.local.yaml 병합으로 뜨는지, compose.local.yaml 단독인지 실행 중 컨테이너 라벨로 먼저 확인하라(`docker inspect relationship-quest-chat-chat-api-1 --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}'`). 단독이면 admin 두 서비스의 image·command·networks를 compose.yaml에서 복사해 self-contained로 적는다.
주의 3: 현행 라이브 chat-api는 재빌드된 이미지(relationship-quest-chat:local)다. admin 서비스도 같은 이미지 태그를 쓴다.

- [ ] **Step 4: 기동**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
mkdir -p _workspace/artifacts
RQC_CONTENT_ARTIFACT_HOST_PATH=./_workspace/artifacts \
  docker compose -f compose.yaml -f compose.local.yaml up -d chat-admin-grant chat-admin-api
docker logs relationship-quest-chat-chat-admin-api-1 --tail 20
```

Expected: grant가 `admin_privileges_granted` 후 종료, admin-api가 8081 리슨. 실패 시 로그의 SettingsError 메시지가 원인을 정확히 말해준다(토큰 동일·role 중복·artifact root 부재).

- [ ] **Step 5: 스모크 — 인증 + draft 라이프사이클 앞부분**

```bash
# 인증 없이 → 401
curl -s -o /dev/null -w '%{http_code}' http://localhost:8081/drafts
# 인증 → 200 (빈 목록)
curl -s -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  http://localhost:8081/drafts
# draft 생성(아티팩트는 B-1 정책상 파일로 준비) — 검증까지 가면 성공
tar -C data -cf _workspace/artifacts/smoke-pack.tar .
SHA=\$(shasum -a 256 _workspace/artifacts/smoke-pack.tar | cut -d' ' -f1)
curl -s -X POST -H 'X-RQC-Admin-Token: local-admin-token' -H 'X-Actor-Id: local-owner' \
  -H 'Content-Type: application/json' \
  -d "{\"artifactUri\": \"smoke-pack.tar\", \"artifactSha256\": \"\$SHA\", \"questRevision\": \"han-seoyun-quest-v8\"}" \
  http://localhost:8081/drafts
```

Expected: 401 → 200 → 201(draftId 반환). validate까지 호출해 팩 검증이 실제로 도는지 확인(422가 나와도 검증기가 돌았다는 증거이므로 러닝북에 결과 그대로 기록).

- [ ] **Step 6: 러닝북 작성** — `docs/runbooks/local-admin-api.md`

내용: 위 Step 1~5를 처음 하는 사람이 따라할 수 있게 정리 — 전제(라이브 스택), role SQL, 마이그레이션, 기동 커맨드, 스모크, 자주 나는 SettingsError 3종(토큰 동일/role 중복/artifact root)과 해법. 아티팩트는 B-1 결정(업로드 API 없음, 파일 반입)임을 명시.

- [ ] **Step 7: 커밋**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git checkout -b codex/wire-admin-api
git add compose.local.yaml scripts/local-admin-roles.sql docs/runbooks/local-admin-api.md
git commit -m "feat: wire admin control plane API for local backoffice development"
```

---

### Task C: 백오피스 API 계약 문서

**Files:**
- Create: `docs/contracts/character-apis.md` (backoffice 저장소)

**Interfaces:**
- Consumes: Task A의 엔드포인트 계약, Task B의 포트·인증 헤더.
- Produces: 백오피스 프론트 작업(character-new.html·character-chat.html 실장)의 정본.

- [ ] **Step 1: 계약 문서 작성**

구성(각 절에 실제 요청/응답 JSON 예시 포함):

1. **개요** — 캐릭터는 platform(backend2)이 원장 소유, 페르소나·챕터 콘텐츠는 chat이 소유. 연결 키는 chatCharacterId 슬러그. 제안서 D1(프론트 직접 호출) 준수.
2. **platform: 캐릭터 원장** — base http://localhost:8000/api/v1/admin, 인증 Bearer(POST /login으로 획득). GET/POST/PATCH characters 각각의 요청·응답·에러(401/404/409/422). 422 = 발행 안 된 슬러그.
3. **chat: 콘텐츠 저작** — base http://localhost:8081, 인증 X-RQC-Admin-Token + X-Actor-Id. draft 라이프사이클 표(POST /drafts → PATCH → validate → submit → approve|reject → promotions → GET /promotions/{id}), RBAC 역할, 아티팩트 반입은 B-1(파일 + sha256, 업로드 API는 후속) 명시.
4. **온보딩 시나리오** — 백오피스 화면 흐름으로: 캐릭터 생성(platform) → 콘텐츠 draft·검증·승격(chat) → 원장에 chatCharacterId 기입(platform PATCH, 이때 발행 검증이 자동으로 걸림) → 스모크. api-server의 docs/character-onboarding.md를 상위 절차 정본으로 링크.
5. **후속 확인 항목** — 아티팩트 업로드 API(B-2), 운영자 JWT 통합(제안서 D2 — 지금은 서비스별 토큰 2종), admin-api 프로덕션 배포.

- [ ] **Step 2: 커밋**

```bash
cd /Users/johnhuh619/projects/backoffice
git add docs/contracts/character-apis.md docs/superpowers/plans/2026-08-26-backoffice-character-apis.md
git commit -m "docs: character API contracts for backoffice (platform ledger + chat authoring)"
```

---

## Self-Review 결과

- 스펙 커버리지: ① CRUD+검증=Task A ② admin-api 배선+스모크=Task B ③ B-1(업로드 없음)=Task B Step 5·Task C에 명시 ④ 계약 문서=Task C. 
- 타입 일관성: ledger 서비스 시그니처(Step 3) == 라우트 호출(Step 5) == 테스트(Step 1). UNSET sentinel과 model_fields_set 매핑 일치.
- 알려진 리스크(계획에 반영): compose 병합 방식 불확실(Task B Step 3 주의 2로 흡수), 워커 구이미지와 0015 공존(Step 2 주의), 로컬 PG 권한 부족 시 grant 실패(Step 1 default privileges로 예방).
- 범위 밖(의도): 백오피스 프론트 실장, 아티팩트 업로드 API, 운영자 JWT(제안서 D2), admin-api 프로덕션 배포.
