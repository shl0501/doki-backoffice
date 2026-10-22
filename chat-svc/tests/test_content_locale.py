"""콘텐츠 언어: 캐릭터 × 언어마다 저작 프로젝트 하나, 문서마다 적힌 언어는 그 프로젝트와 같다.

chat-svc 언어 팩 파일은 원문에 `"locale"`을 싣고 발행 payload에도 그 원문이 그대로 들어간다.
검증은 적힌 언어를 프로젝트 언어와 대조하고, 뗀 사본으로 도메인 규칙을 본다. 적지 않은 문서
(옛 자산, 언어 중립 자산)는 통과한다. 한국어가 아닌 묶음은 퀘스트가 언어를 적어야 한다.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.services.revisions import CharacterPackInvalid
from app.services.validation import ValidationService
from scripts.import_git_authoring import ImportSourceInvalid, _GitSource, build_parser
from tests.test_pack_validation import (
    FakeLedgerClient,
    FakeRepository,
    document,
    revision,
    revision_documents,
)


def localized_pack(locale: str, *, skip: frozenset[str] = frozenset()) -> tuple:
    """모든 문서(생성 설정 안의 frame 포함)가 언어를 적은 묶음. `skip` 종류는 적지 않는다."""

    documents = []
    for item in revision_documents():
        body = copy.deepcopy(item.body)
        kind = item.key.document_type
        if kind not in skip:
            if kind == "GENERATION_PROFILE":
                body["promptFrame"]["locale"] = locale
            else:
                body["locale"] = locale
        documents.append(document(kind, item.key.document_key, body))
    return tuple(documents)


def with_document(documents: tuple, kind: str, mutate) -> tuple:
    """`kind` 문서들의 원문을 바꾸고 digest를 다시 계산한 묶음."""

    result = []
    for item in documents:
        body = copy.deepcopy(item.body)
        if item.key.document_type == kind:
            mutate(body)
        result.append(document(item.key.document_type, item.key.document_key, body))
    return tuple(result)


async def validate(documents: tuple, locale: str) -> FakeRepository:
    repository = FakeRepository(revision(documents=documents))
    repository.project = replace(repository.project, locale=locale)
    await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")
    return repository


async def rejected(documents: tuple, locale: str) -> dict:
    repository = FakeRepository(revision(documents=documents))
    repository.project = replace(repository.project, locale=locale)
    with pytest.raises(CharacterPackInvalid):
        await ValidationService(repository, FakeLedgerClient()).validate_revision("revision-1")
    assert repository.saved is not None and repository.saved[1] == "INVALID"
    return repository.saved[2]["findings"][0]


@pytest.mark.asyncio
async def test_japanese_project_validates_a_pack_that_declares_japanese():
    repository = await validate(localized_pack("ja"), "ja")

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_spanish_project_validates_a_pack_that_declares_spanish():
    repository = await validate(localized_pack("es"), "es")

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_undeclared_documents_pass_when_the_quest_declares_the_locale():
    """옛 자산이나 언어 중립 자산은 언어를 적지 않는다(chat-svc 컴파일러와 같다)."""

    documents = localized_pack("ja", skip=frozenset({"CHAPTER_ASSET", "GENERATION_PROFILE"}))

    repository = await validate(documents, "ja")

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_korean_project_still_validates_an_undeclared_pack():
    repository = await validate(revision_documents(), "ko")

    assert repository.saved is not None and repository.saved[1] == "VALIDATED"


@pytest.mark.asyncio
async def test_korean_project_rejects_a_pack_declaring_another_locale():
    finding = await rejected(localized_pack("ja"), "ko")

    assert finding["code"] == "LOCALE_MISMATCH"


@pytest.mark.asyncio
async def test_non_korean_project_needs_the_quest_to_declare_its_locale():
    documents = localized_pack("ja", skip=frozenset({"QUEST"}))

    finding = await rejected(documents, "ja")

    assert finding == {"code": "LOCALE_MISMATCH", "document": "QUEST", "field": "locale"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "declared"),
    [
        ("RELATIONSHIP_PROFILE", "en"),
        ("PERSONA", "en"),
        ("CHAPTER_ASSET", "ko"),
        ("SPLIT_PROMPT_BUNDLE", "JA"),
    ],
)
async def test_one_document_declaring_another_locale_rejects_the_pack(kind: str, declared: str):
    documents = with_document(localized_pack("ja"), kind, lambda body: body.update(locale=declared))

    finding = await rejected(documents, "ja")

    assert finding == {"code": "LOCALE_MISMATCH", "document": kind, "field": "locale"}


@pytest.mark.asyncio
async def test_frame_inside_the_generation_profile_is_checked_too():
    documents = with_document(
        localized_pack("ja"),
        "GENERATION_PROFILE",
        lambda body: body["promptFrame"].update(locale="en"),
    )

    finding = await rejected(documents, "ja")

    assert finding == {
        "code": "LOCALE_MISMATCH",
        "document": "GENERATION_PROFILE",
        "field": "locale",
    }


@pytest.mark.asyncio
async def test_project_locale_outside_the_published_set_is_rejected():
    finding = await rejected(revision_documents(), "fr")

    assert finding["code"] == "LOCALE_UNSUPPORTED"


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_git_source_reads_locale_from_the_v2_pointer_manifest(tmp_path: Path):
    character_uid = "6db654b7-7f2f-4658-98a6-ff52af2dca57"
    for revision_name, locale in (("quest-r1", None), ("quest-ja-r1", "ja")):
        body = {
            "schemaVersion": "character-quest-v4",
            "questRevision": revision_name,
            "characterUid": character_uid,
        }
        if locale:
            body["locale"] = locale
        _write(tmp_path / "quests" / f"{revision_name}.json", body)
    _write(
        tmp_path / "pointers" / "content-pointers-v2.json",
        {
            "schemaVersion": "content-pointer-manifest-v2",
            "pointers": [
                {
                    "kind": "quest",
                    "key": character_uid,
                    "state": "ACTIVE",
                    "revision": "quest-r1",
                    "locale": "ko",
                },
                {
                    "kind": "quest",
                    "key": character_uid,
                    "state": "ACTIVE",
                    "revision": "quest-ja-r1",
                    "locale": "ja",
                },
            ],
        },
    )

    quests = _GitSource(tmp_path).active_quests()

    assert [(locale, quest["questRevision"]) for locale, quest in quests] == [
        ("ja", "quest-ja-r1"),
        ("ko", "quest-r1"),
    ]


@pytest.mark.parametrize(
    "pointer",
    [
        {"kind": "quest", "key": "k", "state": "ACTIVE", "revision": "quest-r1", "locale": "fr"},
        {"kind": "quest", "key": "k", "state": "ACTIVE", "revision": "quest-r1"},
    ],
    ids=("unsupported-locale", "missing-locale"),
)
def test_git_source_rejects_malformed_v2_pointers(tmp_path: Path, pointer: dict):
    _write(tmp_path / "quests" / "quest-r1.json", {"questRevision": "quest-r1"})
    _write(
        tmp_path / "pointers" / "content-pointers-v2.json",
        {"schemaVersion": "content-pointer-manifest-v2", "pointers": [pointer]},
    )

    with pytest.raises(ImportSourceInvalid):
        _GitSource(tmp_path).active_quests()


def test_git_source_rejects_coexisting_pointer_manifests(tmp_path: Path):
    for name, schema in (
        ("v1", "content-pointer-manifest-v1"),
        ("v2", "content-pointer-manifest-v2"),
    ):
        _write(
            tmp_path / "pointers" / f"content-pointers-{name}.json",
            {"schemaVersion": schema, "pointers": []},
        )

    with pytest.raises(ImportSourceInvalid, match="must not coexist"):
        _GitSource(tmp_path).active_quests()


def test_import_cli_takes_a_published_locale_and_defaults_to_korean():
    base = ["--data-dir", "/data", "--platform-character-id", "42", "--actor", "agent"]

    assert build_parser().parse_args(base).locale == "ko"
    assert build_parser().parse_args([*base, "--locale", "ja"]).locale == "ja"
    assert build_parser().parse_args([*base, "--locale", "es"]).locale == "es"
    with pytest.raises(SystemExit):
        build_parser().parse_args([*base, "--locale", "fr"])
