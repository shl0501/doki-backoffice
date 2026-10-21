"""The shipped ``resources/voice`` tree and the allowlist that resolves a config set name."""

import json
from pathlib import Path

import pytest

from app import resources
from app.domain.voice.emotion_map import EMOTION_IDS
from app.domain.voice.pipeline_config import validate_pipeline_config
from app.generation.pipeline import load_config
from app.generation.run_state import WorkRoot, resolve_config_set, state_config_path

SHIPPED_SETS = ["1ai", "3ai", "anyvoice", "smoke", "standard"]
SHIPPED_ASSETS = [
    "acceptance-emotional-script-hi.json",
    "acceptance-emotional-script-ko.json",
    "acceptance-script-hi.json",
    "acceptance-script-ko.json",
    "calibration-script-en.json",
    "calibration-script-hi.json",
    "calibration-script-ja.json",
    "emotion-coverage-script-hi.txt",
    "emotion-coverage-script.txt",
    "neutral-pool-en.json",
    "neutral-pool-ja.json",
    "neutral-pool-ko.json",
    "prosody-stress-script-hi.json",
    "prosody-stress-script-ko.json",
]


def test_the_shipped_config_sets_are_the_allowlist() -> None:
    assert resources.available_config_sets() == SHIPPED_SETS


@pytest.mark.parametrize("set_name", SHIPPED_SETS)
def test_every_shipped_config_set_loads_and_validates(set_name: str) -> None:
    config = load_config(set_name)

    assert validate_pipeline_config(config) is config
    assert config["set_name"] == set_name


@pytest.mark.parametrize("set_name", SHIPPED_SETS)
def test_every_file_a_shipped_set_names_exists(set_name: str) -> None:
    config = load_config(set_name)
    # Emotion and validation scripts live in emotion_script_lines (DB), not in the config.
    assert not {"script_file", "validation_file", "signature_file"} & set(config["emotion_loop"])
    referenced = [
        config["base"]["script_file"],
        *config["base"].get("script_file_by_voice_language", {}).values(),
        *([config["calibration"]["artifact"]] if "artifact" in config["calibration"] else []),
    ]
    for relative in referenced:
        assert resources.resource_path(relative).is_file(), relative
    # output_file is written, so only its directory has to exist.
    assert resources.resource_path(config["output_file"]).parent.is_dir()


@pytest.mark.parametrize("set_name", SHIPPED_SETS)
def test_every_calibration_language_a_shipped_set_maps_to_has_a_script(set_name: str) -> None:
    config = load_config(set_name)
    mapping = config["calibration"]["language_by_voice_language"]
    # Hindi must calibrate on Hindi voices; other languages keep their existing catalogues.
    assert mapping == {"ko": "ja", "ja": "ja", "en": "en", "hi": "hi"}
    for language in set(mapping.values()):
        script_path = resources.resource_path(f"assets/calibration-script-{language}.json")
        assert script_path.is_file(), script_path
        script = json.loads(script_path.read_text(encoding="utf-8"))
        assert script["language"] == language
        for emotion in EMOTION_IDS:
            pool = [line for line in script["lines"] if line["emotion"] == emotion]
            assert len(pool) >= config["calibration"]["lines_per_emotion"], (language, emotion)


def test_the_assets_and_artifacts_the_pipeline_reads_are_shipped() -> None:
    assert sorted(path.name for path in resources.VOICE_ASSET_DIR.iterdir()) == SHIPPED_ASSETS
    assert sorted(path.name for path in resources.VOICE_ARTIFACT_DIR.iterdir()) == [
        "emotion-voices.1ai.json",
        "emotion-voices.3ai.json",
    ]
    reference = resources.VOICE_RESOURCES / "data" / "emotion-reference"
    assert [path.name for path in reference.iterdir()] == ["emotion-reference.ravdess.json"]


def test_hindi_evidence_scripts_are_complete_judged_and_held_out() -> None:
    from app.domain.voice.prosody_rules import JUDGED_EXPECTATIONS, expectation_for_text
    from app.domain.voice.script_lint import normalize_for_compare

    seed = json.loads((resources.EMOTION_SCRIPT_SEED_DIR / "hi.json").read_text(encoding="utf-8"))
    training = {normalize_for_compare(text) for pool in seed["emotions"].values() for text in pool}
    for name in (
        "acceptance-script-hi.json",
        "acceptance-emotional-script-hi.json",
        "prosody-stress-script-hi.json",
    ):
        asset = json.loads((resources.VOICE_ASSET_DIR / name).read_text(encoding="utf-8"))
        assert asset["language"] == "hi"
        if isinstance(asset["lines"], dict):
            assert list(asset["lines"]) == EMOTION_IDS
            pools = list(asset["lines"].values())
            assert all(len(pool) == (12 if name.startswith("prosody") else 6) for pool in pools)
        else:
            pools = [asset["lines"]]
            assert len(pools[0]) == 12
        for pool in pools:
            assert len(set(pool)) == len(pool)
            for text in pool:
                assert any("\u0900" <= char <= "\u097f" for char in text)
                assert not text.startswith("[")
                assert expectation_for_text(text) in JUDGED_EXPECTATIONS
                assert normalize_for_compare(text) not in training


@pytest.mark.parametrize(
    "name", ["../secret", "a/b", "nope", "", "pipeline-config", "1ai.json", "..", "1ai "]
)
def test_a_config_set_name_is_never_a_free_path(name: str) -> None:
    with pytest.raises(resources.ResourceError):
        resources.config_path_for(name)


def test_the_legacy_generation_prefix_is_dropped(tmp_path: Path) -> None:
    assert resources.strip_legacy_prefix("generation/artifacts/x.json") == "artifacts/x.json"
    assert resources.strip_legacy_prefix("assets/x.txt") == "assets/x.txt"
    assert resources.resource_path("generation/artifacts/x.json", root=tmp_path) == (
        tmp_path / "artifacts" / "x.json"
    )


@pytest.mark.parametrize("relative", ["../outside.json", "/etc/passwd", "a/../../b", ""])
def test_a_resource_path_cannot_escape_the_resources_root(relative: str, tmp_path: Path) -> None:
    with pytest.raises(resources.ResourceError):
        resources.resource_path(relative, root=tmp_path)


def test_config_set_of_reads_the_set_out_of_any_path_shape() -> None:
    assert resources.config_set_of("config/pipeline-config.1ai.json") == "1ai"
    legacy = r"C:\voice-lab\generation\config\pipeline-config.smoke.json"
    assert resources.config_set_of(legacy) == "smoke"
    assert resources.config_set_of("pipeline-config.json") is None


def test_the_config_set_priority_is_flag_then_state_then_default(tmp_path: Path) -> None:
    stored = {"config_path": state_config_path("3ai")}

    assert resolve_config_set({"config": "smoke"}, stored, default="1ai") == "smoke"
    assert resolve_config_set({}, stored, default="1ai") == "3ai"
    assert resolve_config_set({}, None, default="1ai") == "1ai"
    # A legacy absolute path in an old state file still resolves through the allowlist.
    legacy = {"config_path": "/voice-lab/generation/config/pipeline-config.anyvoice.json"}
    assert resolve_config_set({}, legacy, default="1ai") == "anyvoice"


def test_a_bare_config_flag_and_an_unreadable_state_path_are_refused() -> None:
    with pytest.raises(resources.ResourceError, match="--config=<세트 이름>"):
        resolve_config_set({"config": True}, None, default="1ai")
    with pytest.raises(resources.ResourceError, match="설정 세트를 읽지 못했습니다"):
        resolve_config_set({}, {"config_path": "config/whatever.json"}, default="1ai")


def test_the_work_root_layout_and_atomic_write(tmp_path: Path) -> None:
    work = WorkRoot(tmp_path / "work")

    assert work.state_path("r1") == tmp_path / "work" / "state" / "r1" / "state.json"
    assert work.run_dir("r1") == tmp_path / "work" / "runs" / "r1"
    assert work.known_run_ids() == []

    work.save_state({"run_id": "r1", "stage": "calibration"}, now="2026-01-01T00:00:00.000Z")

    assert work.known_run_ids() == ["r1"]
    assert work.load_state("r1") == {
        "run_id": "r1",
        "stage": "calibration",
        "updated_at": "2026-01-01T00:00:00.000Z",
    }
    # No temp file left behind, and the file ends with a newline like the JS writer.
    assert [path.name for path in work.state_dir("r1").iterdir()] == ["state.json"]
    assert work.state_path("r1").read_text(encoding="utf-8").endswith("}\n")


def test_a_failed_write_removes_the_temp_file(tmp_path: Path) -> None:
    work = WorkRoot(tmp_path / "work")
    target = work.state_path("r1")
    target.parent.mkdir(parents=True)

    with pytest.raises(TypeError):
        WorkRoot.write_state_file(target, {"run_id": "r1", "bad": object()})

    assert list(target.parent.iterdir()) == []


def test_paths_are_stored_relative_and_resolved_against_the_current_root(tmp_path: Path) -> None:
    work = WorkRoot(tmp_path / "work")
    clip = work.run_dir("r1") / "emotions" / "sad" / "clips" / "sad-s0-a0.mp3"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"ID3")

    stored = work.rel(clip)

    assert stored == "runs/r1/emotions/sad/clips/sad-s0-a0.mp3"
    assert Path(work.abs(stored)) == clip
    # Another machine's work root resolves the same string under itself.
    other = WorkRoot(tmp_path / "elsewhere")
    assert Path(other.abs(stored)) == other.root / "runs/r1/emotions/sad/clips/sad-s0-a0.mp3"
    # An absolute path (a state file from before the change) is left alone.
    assert Path(work.abs(str(clip))) == clip


def test_the_shipped_artifacts_match_the_voice_lab_originals() -> None:
    """The copies under ``resources/voice`` are what finalize writes and the seed reads."""

    artifact = json.loads(
        (resources.VOICE_ARTIFACT_DIR / "emotion-voices.1ai.json").read_text(encoding="utf-8")
    )
    assert artifact["version"] == 1
    assert len(artifact["profiles"]) == 6


def test_generation_profiles_put_new_job_profiles_first() -> None:
    profiles = resources.generation_profiles()
    names = [p["name"] for p in profiles]
    assert sorted(names) == SHIPPED_SETS
    new_jobs = [p["name"] for p in profiles if p["new_jobs"]]
    assert new_jobs == ["standard", "smoke"]
    assert names[:2] == ["standard", "smoke"]
    standard = profiles[0]
    assert standard["label"] == "표준" and standard["description"]


def test_a_set_the_registry_does_not_name_is_listed_bare(tmp_path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "pipeline-config.extra.json").write_text("{}", encoding="utf-8")
    assert resources.generation_profiles(root=tmp_path) == [
        {"name": "extra", "label": "extra", "description": "", "new_jobs": False}
    ]


def test_the_standard_profile_is_a_valid_config_named_after_the_voice() -> None:
    from app.domain.voice.stage_helpers import clone_title
    from app.generation.pipeline import load_config

    config = load_config("standard")
    assert config["base"]["promotion"] == "neutral_clone"
    assert config["emotion_loop"]["human_review"] is True
    # 계정의 Fish 비공개 슬롯이 다 찼다(2026-10-21) — 감정 클론은 공개로 만든다.
    assert config["emotion_loop"]["visibility"] == "public"
    named = {**config, "voice_actor_name": "테스트음성"}
    title = clone_title(named, {"id": "sad", "label_ko": "슬픔", "title_ko": "슬픔"}, 2)
    assert title == "테스트음성-슬픔-2"
