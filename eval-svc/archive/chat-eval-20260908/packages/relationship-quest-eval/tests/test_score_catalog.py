from __future__ import annotations

from types import SimpleNamespace

from relationship_quest_eval.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_eval.score_catalog import (
    HUMAN_QUALITY_CONFIGS,
    HUMAN_TRIAGE_CONFIGS,
    JUDGE_ELIGIBLE_TRIAGE_CONFIGS,
    SCORE_CATALOG_VERSION,
    SCORE_CONFIG_DEFINITIONS,
    LangfuseScoreConfigCatalog,
)


class FakeScoreConfigs:
    def __init__(self) -> None:
        self.values = []

    def get(self, *, limit: int):
        assert limit == 100
        return SimpleNamespace(data=self.values)

    def create(self, **kwargs):
        value = SimpleNamespace(
            id=f"config-{len(self.values) + 1}",
            is_archived=False,
            **kwargs,
        )
        self.values.append(value)
        return value


class FakeClient:
    def __init__(self) -> None:
        self.score_configs = FakeScoreConfigs()
        self.api = SimpleNamespace(score_configs=self.score_configs)
        self.score_calls = []

    def score_current_trace(self, **kwargs) -> None:
        self.score_calls.append(kwargs)

    def create_score(self, **kwargs) -> None:
        self.score_calls.append(kwargs)


def test_score_catalog_sync_is_idempotent() -> None:
    client = FakeClient()
    catalog = LangfuseScoreConfigCatalog(client)

    created = catalog.sync()
    unchanged = catalog.sync()

    assert len(created.created) == len(SCORE_CONFIG_DEFINITIONS)
    assert created.unchanged == ()
    assert unchanged.created == ()
    assert len(unchanged.unchanged) == len(SCORE_CONFIG_DEFINITIONS)


def test_score_catalog_defines_final_relationship_scores_from_zero_to_one_hundred() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    for name in (
        "relationship_final_familiarity",
        "relationship_final_trust",
        "relationship_final_comfort",
        "relationship_final_attraction",
    ):
        definition = definitions[name]
        assert definition.data_type.value == "NUMERIC"
        assert definition.min_value == 0
        assert definition.max_value == 100


def test_score_catalog_defines_final_character_act_categories() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    definition = definitions["chapter_final_character_act"]

    assert definition.data_type.value == "CATEGORICAL"
    assert [category.label for category in definition.categories or ()] == [
        "ACCEPT_WITH_CONDITION",
        "DEFER",
        "DECLINE",
        "NO_ACT",
        "ACCEPT",
    ]
    # Pre-existing category values are unchanged; ACCEPT (chapter 2+ PASS act) is
    # appended, not inserted or renumbered.
    assert [category.value for category in definition.categories or ()] == [0, 1, 2, 3, 4]


def test_human_triage_rubric_scores_one_to_three_with_anchors() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    for name, _ in HUMAN_TRIAGE_CONFIGS:
        definition = definitions[name]
        assert definition.data_type.value == "NUMERIC"
        assert definition.min_value == 1
        assert definition.max_value == 3
        # Each point must be defined in the description so the anchor renders next to
        # the score while the reviewer is deciding.
        for anchor in ("3=", "2=", "1="):
            assert anchor in definition.description


def test_human_triage_rubric_does_not_disturb_the_legacy_one_to_five_configs() -> None:
    definitions = {definition.name: definition for definition in SCORE_CONFIG_DEFINITIONS}

    # Historical scores were recorded on the 1~5 scale; mixing scales under one name
    # would corrupt them, so the legacy configs keep both their range and their
    # catalog version while the new rubric ships under new names.
    for name in HUMAN_QUALITY_CONFIGS:
        definition = definitions[name]
        assert definition.min_value == 1
        assert definition.max_value == 5
        assert f"Catalog={SCORE_CATALOG_VERSION}." in definition.description

    triage_names = {name for name, _ in HUMAN_TRIAGE_CONFIGS}
    assert triage_names.isdisjoint(HUMAN_QUALITY_CONFIGS)


def test_settlement_plausibility_is_not_delegated_to_a_judge() -> None:
    triage_names = {name for name, _ in HUMAN_TRIAGE_CONFIGS}

    assert set(JUDGE_ELIGIBLE_TRIAGE_CONFIGS) < triage_names
    # Scoring it requires the engine verdict, which a transcript-only judge cannot see.
    assert "settlement_plausibility_v2" not in JUDGE_ELIGIBLE_TRIAGE_CONFIGS


def test_only_reference_backed_dimensions_are_delegated_to_a_judge() -> None:
    # A judge scores by comparing an answer against a written reference. naturalness has
    # none — it would be scored by the judge's own taste for prose, and an LLM's taste
    # runs toward LLM-shaped sentences, which is the failure the anchor asks it to catch.
    assert JUDGE_ELIGIBLE_TRIAGE_CONFIGS == (
        "persona_consistency_v2",
        "response_grounding_v2",
    )
    assert "naturalness_v2" not in JUDGE_ELIGIBLE_TRIAGE_CONFIGS


def test_gateway_links_scores_to_the_named_config() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["next_date_confirmed"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_current_trace(
        name="next_date_confirmed",
        value=True,
        data_type="BOOLEAN",
    )

    assert client.score_calls[0]["config_id"] == expected_id


def test_gateway_links_session_score_to_config_with_idempotency_key() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["relationship_final_familiarity"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_session(
        session_id="chapter-run-001",
        name="relationship_final_familiarity",
        value=42.0,
        data_type="NUMERIC",
    )

    score = client.score_calls[0]
    assert score["session_id"] == "chapter-run-001"
    assert score["config_id"] == expected_id
    assert score["score_id"]


def test_gateway_links_categorical_session_score_to_config() -> None:
    client = FakeClient()
    result = LangfuseScoreConfigCatalog(client).sync()
    expected_id = dict(result.config_ids)["chapter_final_character_act"]
    gateway = LangfuseEvaluationGateway(client)

    gateway.score_session(
        session_id="chapter-run-001",
        name="chapter_final_character_act",
        value="DECLINE",
        data_type="CATEGORICAL",
    )

    score = client.score_calls[0]
    assert score["session_id"] == "chapter-run-001"
    assert score["config_id"] == expected_id
    assert score["value"] == "DECLINE"
