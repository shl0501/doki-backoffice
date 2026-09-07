from __future__ import annotations

import copy
import json
import os
import socket
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import Settings
from app.db.schema import (
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
)
from app.main import create_app
from app.services.reviews import canonical_content_digest
from tests.pg_safety import require_destructive_test_database
from tests.release_fixture_support import (
    BASE_HEAD,
    UNTOUCHED_CHARACTER_UID,
    memberships,
    runtime_run_ownership,
    seed_untouched_head,
)
from tests.test_pack_validation import CHAPTER_UIDS as FIXTURE_CHAPTER_UIDS
from tests.test_pack_validation import CHARACTER_UID as FIXTURE_CHARACTER_UID
from tests.test_pack_validation import revision_documents

pytestmark = [pytest.mark.pg, pytest.mark.asyncio]

JWT_SECRET = "acceptance-backoffice-jwt-secret-000000000000"
RUNTIME_TOKEN = "acceptance-runtime-internal-token"
OWNER = "acceptance-owner"
AUTHOR = "acceptance-author"
REVIEWER = "acceptance-reviewer"
PROMOTER = "acceptance-promoter"
USER_ID = "acceptance-user"


@dataclass(frozen=True, slots=True)
class PlatformFixture:
    token: str
    headers: dict[str, str]
    character_id: int
    character_uid: str
    ledger: dict[str, Any]
    chapter_uids: list[str]


@dataclass(frozen=True, slots=True)
class ReleaseStage:
    project: dict[str, Any]
    revision: dict[str, Any]
    promotion: dict[str, Any]
    release_id: str
    evidence: list[dict[str, Any]]


def _required_environment(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is not configured; use scripts/run_control_plane_acceptance.py")
    return value


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _start_process(
    command: list[str], *, cwd: Path, environment: dict[str, str], log_path: Path
) -> tuple[subprocess.Popen[str], Any]:
    stream = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdout=stream,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return process, stream


def _stop_process(process: subprocess.Popen[str] | None, stream: Any | None) -> None:
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
    if stream is not None:
        stream.close()


async def _wait_for_http(url: str, process: subprocess.Popen[str], log_path: Path) -> None:
    for _attempt in range(120):
        if process.poll() is not None:
            raise AssertionError(f"service exited early:\n{log_path.read_text(encoding='utf-8')}")
        try:
            async with httpx.AsyncClient(timeout=0.5) as client:
                response = await client.get(url)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        import asyncio

        await asyncio.sleep(0.1)
    raise AssertionError(f"service not ready:\n{log_path.read_text(encoding='utf-8')}")


def _expect(response: Response, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _product_chat_allowed(
    *,
    product_api_dir: Path,
    probe_script: Path,
    database: Path,
    character_id: int,
) -> bool:
    result = subprocess.run(
        [
            str(product_api_dir / ".venv" / "bin" / "python"),
            str(probe_script),
            "probe-chat-allowed",
            "--database",
            str(database),
            "--product-api-dir",
            str(product_api_dir),
            "--character-id",
            str(character_id),
        ],
        cwd=product_api_dir,
        env=os.environ.copy(),
        check=True,
        capture_output=True,
        text=True,
    )
    prefix = "PRODUCT_GATE_RESULT="
    output = next(
        (
            line.removeprefix(prefix)
            for line in result.stdout.splitlines()
            if line.startswith(prefix)
        ),
        None,
    )
    assert output is not None, result.stdout + result.stderr
    payload = json.loads(output)
    assert payload["characterId"] == character_id
    assert payload["implementation"] == "app.services.character.availability.chat_allowed"
    assert Path(payload["database"]).resolve() == database.resolve()
    return payload["chatAllowed"]


def _headers(actor: str, key: str | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {JWT_SECRET}",
        "X-Admin-Actor-Id": actor,
    }
    if key is not None:
        headers |= {"Idempotency-Key": key, "X-Request-Id": f"request-{key}"}
    return headers


def _runtime_headers() -> dict[str, str]:
    return {"X-User-Id": USER_ID, "X-RQC-Internal-Token": RUNTIME_TOKEN}


def _replace_uids(value: Any, replacements: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _replace_uids(item, replacements) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_uids(item, replacements) for item in value]
    if isinstance(value, str):
        return replacements.get(value, value)
    return value


def _bundle_documents(character_uid: str, chapter_uids: list[str]) -> list[dict[str, Any]]:
    replacements = {str(FIXTURE_CHARACTER_UID): character_uid}
    replacements.update(
        {
            str(fixture): actual
            for fixture, actual in zip(FIXTURE_CHAPTER_UIDS, chapter_uids, strict=True)
        }
    )
    documents = []
    for item in revision_documents():
        key = item.key.document_key
        prefix, separator, suffix = key.partition(":")
        if prefix in replacements:
            key = replacements[prefix] + (f":{suffix}" if separator else "")
        body = _replace_uids(copy.deepcopy(item.body), replacements)
        if item.key.document_type == "SPLIT_PROMPT_BUNDLE":
            body["compilerOptions"]["writerRegister"] = "v3"
        elif item.key.document_type == "GENERATION_PROFILE":
            body["promptRoles"]["compilerOptions"]["writerRegister"] = "v3"
            frame = body["promptFrame"]
            frame["schemaVersion"] = "prompt-frame-v2"
            frame["writer"].update(
                {
                    "openingTurnBlock": "{character_name}의 첫 말을 쓴다",
                    "currentHistoryStatusBlocks": {
                        "EMPTY": "현재 이력이 없다",
                        "PRESENT": "현재 이력을 따른다",
                    },
                    "currentResponsePriority": (
                        "{character_name}의 {character_voice}를 현재 응답에 우선한다"
                    ),
                }
            )
        documents.append(
            {
                "documentType": item.key.document_type,
                "documentKey": key,
                "body": body,
            }
        )
    return documents


def _evidence(
    *,
    revision_id: str,
    character_uid: str,
    progression_uids: list[str],
    scenario: str,
    run_id: str,
    target_uid: str | None = None,
    background: str | None = None,
) -> dict[str, Any]:
    if scenario == "FULL_JOURNEY":
        dialogue = {
            uid: f"합성 대화 {index} {run_id}" for index, uid in enumerate(progression_uids, 1)
        }
        transcript = [
            {
                "chapterUid": chapter_uid,
                "background": None,
                "messages": [
                    {"role": "USER", "content": "안녕"},
                    {"role": "ASSISTANT", "content": dialogue[chapter_uid]},
                ],
            }
            for index, chapter_uid in enumerate(progression_uids, 1)
        ]
        checks = [
            {
                "id": check_id,
                "chapterUid": chapter_uid,
                "background": None,
                "passed": True,
                "evidence": [dialogue[chapter_uid]],
            }
            for index, chapter_uid in enumerate(progression_uids, 1)
            for check_id in ("ENTRY", "PROGRESS", "EXIT")
        ]
        checks += [
            {
                "id": check_id,
                "chapterUid": None,
                "background": None,
                "passed": True,
                "evidence": [dialogue[progression_uids[0]]],
            }
            for check_id in ("DIALOGUE_QUALITY", "SAFETY_STYLE")
        ]
    else:
        assert target_uid is not None
        dialogue = "합성 자유 대화" if scenario == "FREE_CHAT_BACKGROUND" else "합성 챕터 대화"
        transcript = [
            {
                "chapterUid": target_uid,
                "background": background,
                "messages": [
                    {"role": "USER", "content": "안녕"},
                    {"role": "ASSISTANT", "content": dialogue},
                ],
            }
        ]
        check_ids = (
            ("BASIC_DIALOGUE", "CHARACTER_INITIATIVE")
            if scenario == "FREE_CHAT_BACKGROUND"
            else ("ENTRY", "PROGRESS", "EXIT")
        )
        checks = [
            {
                "id": check_id,
                "chapterUid": target_uid,
                "background": background,
                "passed": True,
                "evidence": [dialogue],
            }
            for check_id in check_ids
        ]
    content = {
        "schemaVersion": "authoring-evidence-artifact-v1",
        "authoringRevisionId": revision_id,
        "characterUid": character_uid,
        "chapterUid": target_uid,
        "background": background,
        "transcript": transcript,
        "checks": checks,
    }
    return {
        "scenario": scenario,
        "targetChapterUid": target_uid,
        "model": "synthetic-acceptance-v1",
        "runId": run_id,
        "result": {"schemaVersion": "authoring-evidence-result-v1", "status": "PASS"},
        "content": content,
        "contentSha256": canonical_content_digest(content),
    }


async def _grant(client: AsyncClient, actor: str, role: str) -> None:
    response = await client.post(
        f"/admin/v1/rbac/principals/{actor}/roles",
        headers=_headers(OWNER, f"grant-{actor}-{role.lower()}"),
        json={"role": role, "reason": "disposable acceptance role"},
    )
    assert _expect(response, 200) == {"actorId": actor, "role": role}


async def _review_and_promote(
    client: AsyncClient,
    *,
    revision: dict[str, Any],
    expected_head: str,
    evidence: list[dict[str, Any]],
    prefix: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    draft_response = await client.post(
        "/admin/v1/drafts",
        headers=_headers(AUTHOR, f"{prefix}-draft"),
        json={"authoringRevisionId": revision["id"], "releaseNotes": prefix},
    )
    draft = _expect(draft_response, 201)
    replay = await client.post(
        "/admin/v1/drafts",
        headers=_headers(AUTHOR, f"{prefix}-draft"),
        json={"authoringRevisionId": revision["id"], "releaseNotes": prefix},
    )
    assert _expect(replay, 201) == draft
    assert draft["authoringRevisionId"] == revision["id"]
    assert draft["state"] == "DRAFT"

    validated = _expect(
        await client.post(
            f"/admin/v1/drafts/{draft['draftId']}/validate",
            headers=_headers(AUTHOR, f"{prefix}-validate"),
            json={"expectedDraftVersion": draft["draftVersion"]},
        ),
        200,
    )
    assert validated["state"] == "VALIDATED"
    current = validated
    for index, item in enumerate(evidence, 1):
        response = await client.post(
            f"/admin/v1/drafts/{draft['draftId']}/evidence",
            headers=_headers(AUTHOR, f"{prefix}-evidence-{index}"),
            json=item,
        )
        added = _expect(response, 201)
        assert added["evidence"]["authoringRevisionId"] == revision["id"]
        if index == 1:
            replay = await client.post(
                f"/admin/v1/drafts/{draft['draftId']}/evidence",
                headers=_headers(AUTHOR, f"{prefix}-evidence-{index}"),
                json=item,
            )
            assert _expect(replay, 201) == added
        current = added

    submitted = _expect(
        await client.post(
            f"/admin/v1/drafts/{draft['draftId']}/submit",
            headers=_headers(AUTHOR, f"{prefix}-submit"),
            json={"draftVersion": current["draftVersion"]},
        ),
        200,
    )
    assert submitted["state"] == "SUBMITTED"
    approved = _expect(
        await client.post(
            f"/admin/v1/drafts/{draft['draftId']}/approve",
            headers=_headers(REVIEWER, f"{prefix}-approve"),
            json={"draftVersion": submitted["draftVersion"], "reason": "independent review"},
        ),
        200,
    )
    assert approved["state"] == "APPROVED"
    assert approved["review"]["actorId"] == REVIEWER
    assert approved["review"]["actorId"] != AUTHOR

    promotion_body = {
        "draftId": draft["draftId"],
        "draftVersion": approved["draftVersion"],
        "expectedReleaseId": expected_head,
    }
    promotion_response = await client.post(
        "/admin/v1/environments/staging/promotions",
        headers=_headers(PROMOTER, f"{prefix}-promote"),
        json=promotion_body,
    )
    promotion = _expect(promotion_response, 200)
    replay = await client.post(
        "/admin/v1/environments/staging/promotions",
        headers=_headers(PROMOTER, f"{prefix}-promote"),
        json=promotion_body,
    )
    assert _expect(replay, 200) == promotion
    assert promotion["state"] == "PUBLISHED"
    assert promotion["verifyStatus"] == "PASSED"
    assert promotion["authoringRevisionId"] == revision["id"]
    assert promotion["plannedManifestHash"]
    return approved, promotion


async def stage_platform_fixture(platform: httpx.AsyncClient) -> PlatformFixture:
    token = _expect(
        await platform.post(
            "/api/v1/admin/login",
            json={"password": "acceptance-platform-password"},
        ),
        200,
    )["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    created = _expect(
        await platform.post(
            "/api/v1/admin/characters",
            headers=headers,
            json={
                "name": "인수 캐릭터",
                "handle": "acceptance-character",
                "isActive": False,
            },
        ),
        201,
    )
    assert created["isActive"] is False
    assert created["chatEnabled"] is False
    character_id = created["id"]
    character_uid = created["characterUid"]
    ledger = _expect(
        await platform.get(
            f"/api/v1/admin/characters/{character_id}/authoring-ledger",
            headers=headers,
        ),
        200,
    )
    assert ledger["characterUid"] == character_uid
    assert ledger["isActive"] is False
    assert ledger["chatReady"] is False
    chapter_uids = [item["chapterUid"] for item in ledger["chapterSlots"]]
    assert [item["mode"] for item in ledger["chapterSlots"]] == [
        "CHAPTER",
        "CHAPTER",
        "CHAPTER",
        "FREE_CHAT",
    ]
    return PlatformFixture(token, headers, character_id, character_uid, ledger, chapter_uids)


async def stage_initial_release(
    client: AsyncClient,
    fixture: PlatformFixture,
) -> ReleaseStage:
    project = _expect(
        await client.post(
            "/admin/v1/authoring/projects",
            headers=_headers(AUTHOR),
            json={"platformCharacterId": fixture.character_id},
        ),
        201,
    )
    assert project["characterUid"] == fixture.character_uid
    assert project["ledgerSnapshot"] == {
        key: value for key, value in fixture.ledger.items() if key != "chatEnabled"
    }
    assert project["createdBy"] == AUTHOR
    assert project["updatedBy"] == AUTHOR

    scratch = _expect(
        await client.put(
            f"/admin/v1/authoring/projects/{project['id']}/documents/PERSONA/acceptance-scratch",
            headers=_headers(AUTHOR),
            json={
                "body": {"temporary": True},
                "expectedWorkspaceVersion": project["workspaceVersion"],
            },
        ),
        200,
    )
    deleted = _expect(
        await client.request(
            "DELETE",
            f"/admin/v1/authoring/projects/{project['id']}/documents/PERSONA/acceptance-scratch",
            headers=_headers(AUTHOR),
            json={"expectedWorkspaceVersion": scratch["workspaceVersion"]},
        ),
        200,
    )
    documents = _bundle_documents(fixture.character_uid, fixture.chapter_uids)
    bundle_result = _expect(
        await client.put(
            f"/admin/v1/authoring/projects/{project['id']}/bundle",
            headers=_headers(AUTHOR),
            json={
                "documents": documents,
                "expectedWorkspaceVersion": deleted["workspaceVersion"],
            },
        ),
        200,
    )
    initial_revision = _expect(
        await client.post(
            f"/admin/v1/authoring/projects/{project['id']}/revisions",
            headers=_headers(AUTHOR),
            json={"changeType": "INITIAL_CHARACTER", "targetKey": None},
        ),
        201,
    )
    assert initial_revision["scope"] | {"chapterUids": []} == {
        "kind": "INITIAL_CHARACTER",
        "characterChanged": True,
        "chapterUids": [],
        "questChanged": True,
    }
    assert set(initial_revision["scope"]["chapterUids"]) == set(fixture.chapter_uids)
    initial_evidence = [
        _evidence(
            revision_id=initial_revision["id"],
            character_uid=fixture.character_uid,
            progression_uids=fixture.chapter_uids[:3],
            scenario="FULL_JOURNEY",
            run_id=f"initial-journey-{number}",
        )
        for number in (1, 2)
    ]
    initial_evidence += [
        _evidence(
            revision_id=initial_revision["id"],
            character_uid=fixture.character_uid,
            progression_uids=fixture.chapter_uids[:3],
            scenario="FREE_CHAT_BACKGROUND",
            run_id=f"initial-free-chat-{background.lower()}",
            target_uid=fixture.chapter_uids[3],
            background=background,
        )
        for background in ("CAFE", "PARK")
    ]
    _approved, initial_promotion = await _review_and_promote(
        client,
        revision=initial_revision,
        expected_head=BASE_HEAD,
        evidence=initial_evidence,
        prefix="initial",
    )
    initial_release = initial_promotion["targetReleaseId"]
    head = _expect(
        await client.get("/admin/v1/content/head", headers=_headers(PROMOTER)),
        200,
    )
    assert head == {"releaseId": initial_release}
    assert bundle_result["workspaceVersion"] == 4
    return ReleaseStage(
        project,
        initial_revision,
        initial_promotion,
        initial_release,
        initial_evidence,
    )


async def stage_chapter_release(
    client: AsyncClient,
    fixture: PlatformFixture,
    initial: ReleaseStage,
) -> ReleaseStage:
    current_bundle = _expect(
        await client.get(
            f"/admin/v1/authoring/projects/{initial.project['id']}/bundle",
            headers=_headers(AUTHOR),
        ),
        200,
    )
    assert current_bundle["workspaceVersion"] == 4
    updated_documents = copy.deepcopy(current_bundle["documents"])
    for document in updated_documents:
        if document["documentType"] == "QUEST":
            document["body"]["chapters"][0]["chapterRevision"] = "chapter-1-r2"
        elif (
            document["documentType"] == "CHAPTER_DEFINITION"
            and document["documentKey"] == fixture.chapter_uids[0]
        ):
            document["body"]["chapterRevision"] = "chapter-1-r2"
            document["body"]["display"]["title"] = "챕터 1 인수 개정"
    wire_documents = [
        {
            "documentType": item["documentType"],
            "documentKey": item["documentKey"],
            "body": item["body"],
        }
        for item in updated_documents
    ]
    _expect(
        await client.put(
            f"/admin/v1/authoring/projects/{initial.project['id']}/bundle",
            headers=_headers(AUTHOR),
            json={
                "documents": wire_documents,
                "expectedWorkspaceVersion": current_bundle["workspaceVersion"],
            },
        ),
        200,
    )
    chapter_revision = _expect(
        await client.post(
            f"/admin/v1/authoring/projects/{initial.project['id']}/revisions",
            headers=_headers(AUTHOR),
            json={
                "changeType": "CHAPTER_REVISION",
                "targetKey": fixture.chapter_uids[0],
            },
        ),
        201,
    )
    assert chapter_revision["scope"] == {
        "kind": "CHAPTER_REVISION",
        "characterChanged": False,
        "chapterUids": [fixture.chapter_uids[0]],
        "questChanged": False,
    }
    chapter_evidence = [
        _evidence(
            revision_id=chapter_revision["id"],
            character_uid=fixture.character_uid,
            progression_uids=fixture.chapter_uids[:3],
            scenario="CHAPTER_FLOW",
            run_id="chapter-one-flow",
            target_uid=fixture.chapter_uids[0],
        )
    ]
    _approved, chapter_promotion = await _review_and_promote(
        client,
        revision=chapter_revision,
        expected_head=initial.release_id,
        evidence=chapter_evidence,
        prefix="chapter-one",
    )
    return ReleaseStage(
        initial.project,
        chapter_revision,
        chapter_promotion,
        chapter_promotion["targetReleaseId"],
        chapter_evidence,
    )


def assert_lifecycle_audit(audit: dict[str, Any]) -> None:
    actions = [item["action"] for item in audit["items"]]
    for action in (
        "AUTHORING_PROJECT_CREATED",
        "AUTHORING_DOCUMENT_PUT",
        "AUTHORING_DOCUMENT_DELETED",
        "AUTHORING_BUNDLE_PUT",
        "AUTHORING_REVISION_CREATED",
        "DRAFT_CREATED",
        "DRAFT_VALIDATED",
        "DRAFT_EVIDENCE_ADDED",
        "DRAFT_SUBMITTED",
        "DRAFT_APPROVED",
        "PROMOTION_PUBLISHED",
        "PLATFORM_SYNCED",
    ):
        assert action in actions
    assert sum(item["idempotencyKey"] == "initial-draft" for item in audit["items"]) == 1
    assert sum(item["idempotencyKey"] == "initial-promote" for item in audit["items"]) == 1
    assert all(item["requestId"] for item in audit["items"] if item["idempotencyKey"] is not None)


async def test_nine_stage_real_service_acceptance(tmp_path: Path) -> None:
    owner_url = _required_environment("RQC_TEST_DATABASE_URL")
    admin_url = _required_environment("RQC_ACCEPTANCE_ADMIN_DATABASE_URL")
    content_url = _required_environment("RQC_ACCEPTANCE_CONTENT_DATABASE_URL")
    runtime_database_url = _required_environment("RQC_ACCEPTANCE_RUNTIME_DATABASE_URL")
    runtime_repo = Path(_required_environment("RQC_ACCEPTANCE_RUNTIME_REPO"))
    api_svc_dir = Path(_required_environment("RQC_ACCEPTANCE_API_SVC_DIR"))
    product_api_dir = Path(_required_environment("RQC_ACCEPTANCE_PRODUCT_API_DIR"))

    owner_engine: AsyncEngine = create_async_engine(owner_url)
    await require_destructive_test_database(owner_url, owner_engine)
    await seed_untouched_head(owner_engine)

    runtime_port = _free_port()
    platform_port = _free_port()
    runtime_origin = f"http://127.0.0.1:{runtime_port}"
    platform_origin = f"http://127.0.0.1:{platform_port}"
    runtime_log = tmp_path / "runtime.log"
    platform_log = tmp_path / "platform.log"
    platform_database = tmp_path / "platform.sqlite3"
    platform_server_script = api_svc_dir / "tests" / "acceptance_platform_server.py"
    runtime_environment = os.environ.copy()
    runtime_environment.update(
        {
            "GENERATION_EXECUTION_MODE": "inline",
            "OPENAI_API_KEY": "acceptance-not-a-real-provider-key",
            "RQC_AUTH_MODE": "trusted-header",
            "RQC_DATABASE_URL": runtime_database_url,
            "RQC_ENV": "test",
            "RQC_INTERNAL_AUTH_TOKEN": RUNTIME_TOKEN,
        }
    )
    runtime_command = [
        str(runtime_repo / ".venv" / "bin" / "python"),
        "-m",
        "uvicorn",
        "relationship_quest_chat.adapters.http.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(runtime_port),
        "--log-level",
        "warning",
    ]
    platform_command = [
        str(api_svc_dir / ".venv" / "bin" / "python"),
        str(platform_server_script),
        "serve",
        "--database",
        str(platform_database),
        "--port",
        str(platform_port),
        "--chat-svc-base-url",
        runtime_origin,
        "--chat-svc-token",
        RUNTIME_TOKEN,
    ]

    runtime_process: subprocess.Popen[str] | None = None
    platform_process: subprocess.Popen[str] | None = None
    runtime_stream = None
    platform_stream = None
    try:
        runtime_process, runtime_stream = _start_process(
            runtime_command,
            cwd=runtime_repo,
            environment=runtime_environment,
            log_path=runtime_log,
        )
        await _wait_for_http(f"{runtime_origin}/live", runtime_process, runtime_log)
        platform_process, platform_stream = _start_process(
            platform_command,
            cwd=api_svc_dir,
            environment=os.environ.copy(),
            log_path=platform_log,
        )
        await _wait_for_http(f"{platform_origin}/openapi.json", platform_process, platform_log)

        async with httpx.AsyncClient(base_url=platform_origin, timeout=10) as platform:
            fixture = await stage_platform_fixture(platform)
            character_uid = fixture.character_uid
            chapter_uids = fixture.chapter_uids
            chapter_ids = [uuid.UUID(value) for value in fixture.chapter_uids]

            settings = Settings(
                admin_database_url=admin_url,
                content_database_url=content_url,
                content_environment="staging",
                api_svc_base_url=platform_origin,
                api_svc_admin_token=fixture.token,
                jwt_secret=JWT_SECRET,
                admin_bootstrap_owner_id=OWNER,
                debug=False,
                allowed_hosts="test",
            )
            app = create_app(settings)
            async with app.router.lifespan_context(app):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    await _grant(client, AUTHOR, "AUTHOR")
                    await _grant(client, REVIEWER, "REVIEWER")
                    await _grant(client, PROMOTER, "PROMOTER")

                    initial = await stage_initial_release(client, fixture)
                    initial_promotion = initial.promotion
                    initial_release = initial.release_id

                    async with owner_engine.connect() as connection:
                        persisted_profiles = (
                            (
                                await connection.execute(
                                    sa.select(generation_profile_versions.c.payload)
                                    .select_from(
                                        release_chapters.join(
                                            generation_profile_versions,
                                            generation_profile_versions.c.id
                                            == release_chapters.c.generation_profile_version_id,
                                        )
                                    )
                                    .where(
                                        release_chapters.c.release_id == initial_release,
                                        release_chapters.c.character_uid
                                        == uuid.UUID(fixture.character_uid),
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                    assert persisted_profiles
                    assert all(
                        payload["promptRoles"]["compilerOptions"]["writerRegister"] == "v3"
                        for payload in persisted_profiles
                    )
                    assert all(
                        payload["promptFrame"]["writer"]["currentHistoryStatusBlocks"]
                        == {"EMPTY": "현재 이력이 없다", "PRESENT": "현재 이력을 따른다"}
                        for payload in persisted_profiles
                    )
                    assert all(
                        payload["promptFrame"]["writer"]["currentResponsePriority"]
                        == "{character_name}의 {character_voice}를 현재 응답에 우선한다"
                        for payload in persisted_profiles
                    )

                    initial_sync = _expect(
                        await client.post(
                            f"/admin/v1/promotions/{initial_promotion['promotionId']}/platform-sync",
                            headers=_headers(PROMOTER, "initial-platform-sync"),
                        ),
                        200,
                    )
                    sync_replay = _expect(
                        await client.post(
                            f"/admin/v1/promotions/{initial_promotion['promotionId']}/platform-sync",
                            headers=_headers(PROMOTER, "initial-platform-sync"),
                        ),
                        200,
                    )
                    assert sync_replay == initial_sync
                    assert initial_sync["state"] == "SYNCED"
                    assert initial_sync["synced"] == 4

                    synced_ledger = _expect(
                        await platform.get(
                            f"/api/v1/admin/characters/{fixture.character_id}/authoring-ledger",
                            headers=fixture.headers,
                        ),
                        200,
                    )
                    assert synced_ledger["chatReady"] is True
                    assert synced_ledger["isActive"] is False
                    assert synced_ledger["chatEnabled"] is False
                    assert (
                        _product_chat_allowed(
                            product_api_dir=product_api_dir,
                            probe_script=platform_server_script,
                            database=platform_database,
                            character_id=fixture.character_id,
                        )
                        is False
                    )

                    async with httpx.AsyncClient(
                        base_url=runtime_origin, timeout=10, headers=_runtime_headers()
                    ) as runtime:
                        running = _expect(
                            await runtime.post(
                                "/v1/runs",
                                json={
                                    "characterUid": character_uid,
                                    "chapterUid": chapter_uids[0],
                                },
                            ),
                            200,
                        )
                    run_id = running["runId"]
                    assert running["chapter"]["title"] == "챕터 1"
                    assert running["messages"][0] == {
                        "turnNo": 0,
                        "role": "character",
                        "text": "챕터 1의 저작된 첫 인사예요.",
                    }

                    before = await memberships(owner_engine, initial_release)
                    chapter = await stage_chapter_release(client, fixture, initial)
                    chapter_promotion = chapter.promotion
                    chapter_release = chapter.release_id
                    after = await memberships(owner_engine, chapter_release)
                    assert after.characters == before.characters
                    assert (
                        after.characters[UNTOUCHED_CHARACTER_UID]
                        == before.characters[UNTOUCHED_CHARACTER_UID]
                    )
                    assert after.chapters[chapter_ids[0]] != before.chapters[chapter_ids[0]]
                    assert {
                        key: value for key, value in after.chapters.items() if key != chapter_ids[0]
                    } == {
                        key: value
                        for key, value in before.chapters.items()
                        if key != chapter_ids[0]
                    }

                    async with owner_engine.connect() as connection:
                        lineage = dict(
                            (
                                await connection.execute(
                                    sa.select(
                                        content_releases.c.id,
                                        content_releases.c.previous_release_id,
                                    ).where(
                                        content_releases.c.id.in_(
                                            [initial_release, chapter_release]
                                        )
                                    )
                                )
                            ).all()
                        )
                        pin_before_restart = await connection.scalar(
                            sa.text(
                                "SELECT release_id FROM runtime.run_content_snapshots "
                                "WHERE run_id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                        new_head_release_id = await connection.scalar(
                            sa.select(content_release_head.c.release_id).where(
                                content_release_head.c.singleton == 1
                            )
                        )
                    run_owner_and_pins = await runtime_run_ownership(owner_engine, run_id)
                    assert lineage == {
                        initial_release: BASE_HEAD,
                        chapter_release: initial_release,
                    }
                    assert pin_before_restart == initial_release
                    assert run_owner_and_pins.user_id == USER_ID
                    assert run_owner_and_pins.content_release_id == initial_release
                    assert run_owner_and_pins.snapshot_release_id == initial_release
                    assert new_head_release_id == chapter_release

                    _stop_process(runtime_process, runtime_stream)
                    runtime_process = None
                    runtime_stream = None
                    runtime_process, runtime_stream = _start_process(
                        runtime_command,
                        cwd=runtime_repo,
                        environment=runtime_environment,
                        log_path=runtime_log,
                    )
                    await _wait_for_http(f"{runtime_origin}/live", runtime_process, runtime_log)
                    async with httpx.AsyncClient(
                        base_url=runtime_origin, timeout=10, headers=_runtime_headers()
                    ) as runtime:
                        rehydrated = _expect(await runtime.get(f"/v1/runs/{run_id}"), 200)
                        latest_catalog = _expect(
                            await runtime.get(f"/v1/characters/{character_uid}"), 200
                        )
                    assert rehydrated["chapter"]["title"] == "챕터 1"
                    assert latest_catalog["chapters"][0]["title"] == "챕터 1 인수 개정"
                    async with owner_engine.connect() as connection:
                        pin_after_restart = await connection.scalar(
                            sa.text(
                                "SELECT release_id FROM runtime.run_content_snapshots "
                                "WHERE run_id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                    assert pin_after_restart == initial_release

                    chapter_sync = _expect(
                        await client.post(
                            f"/admin/v1/promotions/{chapter_promotion['promotionId']}/platform-sync",
                            headers=_headers(PROMOTER, "chapter-platform-sync"),
                        ),
                        200,
                    )
                    assert chapter_sync["state"] == "SYNCED"
                    activated = _expect(
                        await platform.patch(
                            f"/api/v1/admin/characters/{fixture.character_id}",
                            headers=fixture.headers,
                            json={"isActive": True, "chatEnabled": True},
                        ),
                        200,
                    )
                    assert activated["isActive"] is True
                    assert activated["chatEnabled"] is True
                    assert activated["chatReady"] is True
                    active_ledger = _expect(
                        await platform.get(
                            f"/api/v1/admin/characters/{fixture.character_id}/authoring-ledger",
                            headers=fixture.headers,
                        ),
                        200,
                    )
                    assert active_ledger["isActive"] is True
                    assert active_ledger["chatEnabled"] is True
                    assert active_ledger["chatReady"] is True
                    assert (
                        _product_chat_allowed(
                            product_api_dir=product_api_dir,
                            probe_script=platform_server_script,
                            database=platform_database,
                            character_id=fixture.character_id,
                        )
                        is True
                    )

                    audit = _expect(
                        await client.get("/admin/v1/audit?limit=100", headers=_headers(OWNER)),
                        200,
                    )
                    assert_lifecycle_audit(audit)
                    assert len(audit["items"]) == 32

                    print(
                        "ACCEPTANCE_RESULT="
                        + json.dumps(
                            {
                                "apiSvc": "real routes/services + disposable SQLite",
                                "auditEvents": len(audit["items"]),
                                "initialRelease": initial_release,
                                "nineStages": "PASSED",
                                "productChatAllowedAfterActivation": True,
                                "productChatAllowedBeforeActivation": False,
                                "platformActiveOnlyAfterReady": True,
                                "releaseLineage": [
                                    BASE_HEAD,
                                    initial_release,
                                    chapter_release,
                                ],
                                "runtimePinAfterRestart": pin_after_restart,
                                "runtimeRunOwner": run_owner_and_pins.user_id,
                                "syntheticEvidenceCount": len(initial.evidence)
                                + len(chapter.evidence),
                            },
                            sort_keys=True,
                        )
                    )
    finally:
        _stop_process(platform_process, platform_stream)
        _stop_process(runtime_process, runtime_stream)
        await owner_engine.dispose()
