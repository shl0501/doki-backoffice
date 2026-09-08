from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_key,
    evaluation_chapter_uid,
)
from relationship_quest_eval.first_date_golden_loader import (
    FirstDateGoldenDatasetError,
    load_first_date_golden,
)
from relationship_quest_eval.modular_golden import (
    MODULAR_GOLDEN_TRANSCRIPT_FIXTURE_SCHEMA_VERSION,
)
from relationship_quest_eval.paths import repo_root
from relationship_quest_eval.some_date_golden_loader import (
    SomeDateGoldenDatasetError,
    load_some_date_golden,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetError,
    SplitGoldenDatasetLoader,
)

PROJECT_ROOT = repo_root()
PERSONA_PATH = PROJECT_ROOT / "data/personas/han-seoyun-musical-r5.json"
PROFILE_DIR = PROJECT_ROOT / "data/relationship_profiles"
EVALUATION_DIR = PROJECT_ROOT / "data/evaluation"

_CHAPTERS = {
    "ch1": {
        "source": EVALUATION_DIR / "core-split-chapter-golden-v5.3.1",
        "version": "5.7.0",
        "profile": "han-seoyun-first-meeting-r1",
        "chapter": "FIRST_MEETING_CAFE",
        "prompts": {
            "DIALOGUE": "first-meeting-dialogue-writer-r5-v1",
            "ASSESSOR": "first-meeting-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "first-meeting-final-dialogue-writer-r5-v1",
        },
    },
    "ch2": {
        "source": EVALUATION_DIR / "core-first-date-golden-v0.2.0",
        "version": "0.5.0",
        "profile": "han-seoyun-first-date-r1",
        "chapter": "FIRST_DATE_MUSICAL",
        "prompts": {
            "DIALOGUE": "first-date-dialogue-writer-r5-v1",
            "ASSESSOR": "first-date-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "first-date-final-dialogue-writer-r5-v1",
        },
    },
    "ch3": {
        "source": EVALUATION_DIR / "core-some-date-golden-v0.2.0",
        "version": "0.5.0",
        "profile": "han-seoyun-some-date-r1",
        "chapter": "SOME_DATE_YAJANG",
        "prompts": {
            "DIALOGUE": "some-date-dialogue-writer-r5-v1",
            "ASSESSOR": "some-date-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "some-date-final-dialogue-writer-r5-v1",
        },
    },
}
_LEGACY_MODELS = {
    "DIALOGUE": "dialogue-gemini-3-6-flash-minimal-v1",
    "ASSESSOR": "assessor-gemini-3-6-flash-low-v1",
    "FINAL_DIALOGUE": "final-dialogue-gemini-3-6-flash-minimal-v1",
}
_MODELS = {
    **_LEGACY_MODELS,
    "DIALOGUE": "dialogue-gemini-3-6-flash-minimal-v1",
}
_REAL_CANDIDATES = {
    "ch1": EVALUATION_DIR / "core-split-chapter-golden-v5.7.0",
    "ch2": EVALUATION_DIR / "core-first-date-golden-v0.5.0",
    "ch3": EVALUATION_DIR / "core-some-date-golden-v0.5.0",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _archive(
    chapter_id: str,
    resulting_stage: Stage,
    *,
    run_id: str,
) -> ChapterDialogueArchive:
    return EvaluationChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-r5-loader",
        run_id=run_id,
        chapter_uid=evaluation_chapter_uid(chapter_id),
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(role=ChatRole.USER, content=f"{chapter_id} 사용자 원문"),
            ChatMessage(role=ChatRole.ASSISTANT, content=f"{chapter_id} 캐릭터 원문"),
        ),
    )


def _archives_for(chapter: str) -> tuple[ChapterDialogueArchive, ...]:
    ch1 = _archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE, run_id="run-ch1")
    ch2 = _archive("FIRST_DATE_MUSICAL", Stage.FLIRTING, run_id="run-ch2")
    return {"ch1": (), "ch2": (ch1,), "ch3": (ch1, ch2)}[chapter]


def _write_candidate(tmp_path: Path, chapter: str) -> Path:
    config = _CHAPTERS[chapter]
    source = config["source"]
    shutil.copy(source / "scenarios.jsonl", tmp_path / "scenarios.jsonl")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    archives = _archives_for(chapter)
    profile_revision = str(config["profile"])
    manifest.update(
        {
            "version": config["version"],
            "status": "DRAFT_PRODUCT_CANDIDATE",
            "personaRevision": "han-seoyun-musical-r5",
            "personaDigest": _sha256(PERSONA_PATH),
            "relationshipProfileRevision": profile_revision,
            "relationshipProfileDigest": _sha256(
                PROFILE_DIR / f"{profile_revision}.json"
            ),
            "transcriptPolicyVersion": SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            "priorChapterIds": [
                evaluation_chapter_key(archive.chapter_uid) for archive in archives
            ],
            "priorArchiveDigests": [archive.digest for archive in archives],
            "priorTranscriptFixture": None if chapter == "ch1" else "prior.json",
            "promptVersions": config["prompts"],
            "modelConfigVersions": _MODELS if chapter == "ch1" else _LEGACY_MODELS,
        }
    )
    if chapter != "ch1":
        (tmp_path / "prior.json").write_text(
            json.dumps(
                {
                    "schemaVersion": MODULAR_GOLDEN_TRANSCRIPT_FIXTURE_SCHEMA_VERSION,
                    "archives": [archive.as_dict() for archive in archives],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    (tmp_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return tmp_path


def _load(chapter: str, directory: Path):
    if chapter == "ch1":
        return SplitGoldenDatasetLoader().load(directory)
    if chapter == "ch2":
        return load_first_date_golden(directory)
    return load_some_date_golden(directory)


@pytest.mark.parametrize("chapter", ["ch1", "ch2", "ch3"])
def test_r5_candidate_manifest_loads_exact_modular_context(
    tmp_path: Path, chapter: str
) -> None:
    snapshot = _load(chapter, _write_candidate(tmp_path, chapter))

    context = snapshot.manifest.modular_context
    assert context is not None
    assert context.persona_revision == "han-seoyun-musical-r5"
    assert context.persona_digest == _sha256(PERSONA_PATH)
    assert context.relationship_profile_revision == _CHAPTERS[chapter]["profile"]
    assert context.transcript_policy_version == (
        SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )
    assert context.prior_chapter_ids == tuple(
        evaluation_chapter_key(archive.chapter_uid) for archive in _archives_for(chapter)
    )
    assert context.prior_archive_digests == tuple(
        archive.digest for archive in _archives_for(chapter)
    )
    assert context.prior_archives == _archives_for(chapter)
    assert dict(context.prompt_versions) == _CHAPTERS[chapter]["prompts"]
    assert dict(context.model_config_versions) == (
        _MODELS if chapter == "ch1" else _LEGACY_MODELS
    )


@pytest.mark.parametrize(
    ("chapter", "archive_count", "scenario_count"),
    [("ch1", 0, 4), ("ch2", 1, 3), ("ch3", 2, 3)],
)
def test_repository_r5_candidate_loads_with_pinned_raw_archives(
    chapter: str,
    archive_count: int,
    scenario_count: int,
) -> None:
    snapshot = _load(chapter, _REAL_CANDIDATES[chapter])

    context = snapshot.manifest.modular_context
    assert context is not None
    assert snapshot.manifest.version == _CHAPTERS[chapter]["version"]
    assert len(snapshot.scenarios) == scenario_count
    assert len(context.prior_archives) == archive_count
    assert context.prior_archive_digests == tuple(
        archive.digest for archive in context.prior_archives
    )


@pytest.mark.parametrize(
    ("chapter", "loader"),
    [
        ("ch1", lambda path: SplitGoldenDatasetLoader().load(path)),
        ("ch2", load_first_date_golden),
        ("ch3", load_some_date_golden),
    ],
)
def test_legacy_manifest_path_remains_non_modular(
    chapter: str, loader: Callable[[Path], object]
) -> None:
    snapshot = loader(_CHAPTERS[chapter]["source"])

    assert snapshot.manifest.modular_context is None


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("personaDigest", "0" * 64, "personaDigest"),
        ("relationshipProfileDigest", "0" * 64, "relationshipProfileDigest"),
        (
            "relationshipProfileRevision",
            "han-seoyun-first-meeting-r1",
            "relationshipProfileRevision",
        ),
        ("version", "0.4.0", "candidate version"),
    ],
)
def test_r5_candidate_rejects_asset_and_version_mismatch(
    tmp_path: Path, field: str, value: str, match: str
) -> None:
    directory = _write_candidate(tmp_path, "ch2")
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest[field] = value
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(FirstDateGoldenDatasetError, match=match):
        load_first_date_golden(directory)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("priorChapterIds", ["FIRST_DATE_MUSICAL", "FIRST_MEETING_CAFE"]),
        ("priorArchiveDigests", []),
        ("priorTranscriptFixture", "../prior.json"),
        ("priorTranscriptFixture", "/tmp/prior.json"),
        ("priorTranscriptFixture", "nested/prior.json"),
        ("promptVersions", _MODELS),
    ],
)
def test_r5_candidate_rejects_missing_reordered_or_wrong_context_pin(
    tmp_path: Path, field: str, value: object
) -> None:
    directory = _write_candidate(tmp_path, "ch3")
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest[field] = value
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SomeDateGoldenDatasetError):
        load_some_date_golden(directory)


def test_r5_candidate_rejects_fixture_summary_relationship_canon_and_tampering(
    tmp_path: Path,
) -> None:
    directory = _write_candidate(tmp_path, "ch2")
    fixture_path = directory / "prior.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    fixture["summary"] = "요약은 허용되지 않는다"
    fixture["relationshipCanon"] = ["정적 관계 정본도 허용되지 않는다"]
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(FirstDateGoldenDatasetError, match="fixture fields differ"):
        load_first_date_golden(directory)

    directory = _write_candidate(tmp_path, "ch2")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    fixture["archives"][0]["messages"][0]["content"] += " 변조"
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(FirstDateGoldenDatasetError, match="priorArchiveDigests"):
        load_first_date_golden(directory)


def test_r5_candidate_rejects_archive_stage_and_message_order_mismatch(
    tmp_path: Path,
) -> None:
    directory = _write_candidate(tmp_path, "ch3")
    fixture_path = directory / "prior.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    fixture["archives"][0]["resultingStage"] = "FLIRTING"
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SomeDateGoldenDatasetError, match="resultingStage"):
        load_some_date_golden(directory)

    directory = _write_candidate(tmp_path, "ch3")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    fixture["archives"][0]["messages"].reverse()
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SomeDateGoldenDatasetError, match="alternate user then assistant"):
        load_some_date_golden(directory)


def test_r5_candidate_rejects_unknown_manifest_field(tmp_path: Path) -> None:
    directory = _write_candidate(tmp_path, "ch1")
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["relationshipCanon"] = ["legacy fallback"]
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SplitGoldenDatasetError, match="unknown=.*relationshipCanon"):
        SplitGoldenDatasetLoader().load(directory)


def test_r5_candidate_rejects_non_candidate_status(tmp_path: Path) -> None:
    directory = _write_candidate(tmp_path, "ch3")
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["status"] = "DRAFT_PRE_RUNTIME"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(SomeDateGoldenDatasetError, match="DRAFT_PRODUCT_CANDIDATE"):
        load_some_date_golden(directory)


def test_r5_candidate_manifest_hash_includes_exact_fixture_bytes(
    tmp_path: Path,
) -> None:
    directory = _write_candidate(tmp_path, "ch2")
    before = load_first_date_golden(directory)
    fixture_path = directory / "prior.json"
    fixture_path.write_bytes(fixture_path.read_bytes() + b"\n")

    after = load_first_date_golden(directory)

    assert after.manifest.modular_context == before.manifest.modular_context
    assert after.manifest_hash != before.manifest_hash
