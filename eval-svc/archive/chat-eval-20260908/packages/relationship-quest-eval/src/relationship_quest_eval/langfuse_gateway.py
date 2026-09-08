from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_eval.models import (
    GoldenCase,
    GoldenDatasetSnapshot,
    GoldenSplit,
)


class LangfuseEvaluationError(RuntimeError):
    """Raised when evaluation evidence cannot be recorded in Langfuse."""


@dataclass(frozen=True, slots=True)
class LangfuseDatasetSyncResult:
    dataset_name: str
    dataset_id: str
    item_count: int
    manifest_hash: str

    def as_dict(self) -> dict[str, object]:
        return {
            "datasetName": self.dataset_name,
            "datasetId": self.dataset_id,
            "itemCount": self.item_count,
            "manifestHash": self.manifest_hash,
        }


class LangfuseEvaluationGateway:
    """Langfuse-specific evaluation edge; domain and prompt code never imports the SDK."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._score_config_ids: dict[str, str] | None = None

    @property
    def client(self) -> Any:
        return self._client

    @classmethod
    def from_environment(cls) -> LangfuseEvaluationGateway:
        required = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL")
        missing = [name for name in required if not os.getenv(name)]
        if missing:
            raise LangfuseEvaluationError(
                f"Langfuse evaluation requires environment variables: {', '.join(missing)}"
            )
        os.environ.setdefault("OTEL_SERVICE_NAME", "relationship-quest-chat")
        # Import only after dotenv has been loaded. The SDK creates its global client lazily.
        from langfuse import get_client

        client = get_client()
        if not client.auth_check():
            raise LangfuseEvaluationError("Langfuse authentication failed")
        return cls(client)

    @staticmethod
    def dataset_name(snapshot: GoldenDatasetSnapshot) -> str:
        safe_version = snapshot.manifest.version.replace(".", "-")
        return f"{snapshot.manifest.dataset_id}-v{safe_version}-dev"

    def sync_dev_dataset(self, snapshot: GoldenDatasetSnapshot) -> LangfuseDatasetSyncResult:
        dataset_name = self.dataset_name(snapshot)
        metadata = {
            "datasetId": snapshot.manifest.dataset_id,
            "datasetVersion": snapshot.manifest.version,
            "manifestHash": snapshot.manifest_hash,
            "caseSchemaVersion": snapshot.manifest.case_schema_version,
            "personaRevision": snapshot.manifest.persona_revision,
            "promptBundleVersion": snapshot.manifest.prompt_bundle_version,
            "split": GoldenSplit.DEV.value,
            "sourceOfTruth": "repository",
        }
        try:
            dataset = self._client.get_dataset(dataset_name)
        except Exception as error:
            if type(error).__name__ != "NotFoundError":
                raise LangfuseEvaluationError("failed to read Langfuse dataset") from error
            dataset = self._client.create_dataset(
                name=dataset_name,
                description=(
                    "Repository-backed DEV mirror for Relationship Quest Core Golden Set. "
                    "Do not edit items in Langfuse as the source of truth."
                ),
                metadata=metadata,
            )
        else:
            remote_metadata = dataset.metadata if isinstance(dataset.metadata, dict) else {}
            remote_hash = remote_metadata.get("manifestHash")
            if remote_hash not in {None, snapshot.manifest_hash}:
                raise LangfuseEvaluationError(
                    "Langfuse dataset name already points to a different manifest hash"
                )

        dev_cases = tuple(
            sorted(snapshot.cases_for_split(GoldenSplit.DEV), key=lambda case: case.case_id)
        )
        for case in dev_cases:
            self._client.create_dataset_item(
                dataset_name=dataset_name,
                id=self.dataset_item_id(dataset_name, case.case_id),
                input=_case_input(case),
                expected_output=_case_expected_output(case),
                metadata={
                    "caseId": case.case_id,
                    "caseType": case.case_type.value,
                    "severity": case.severity.value,
                    "split": case.split.value,
                    "manifestHash": snapshot.manifest_hash,
                    "personaRevision": snapshot.manifest.persona_revision,
                    "promptBundleVersion": snapshot.manifest.prompt_bundle_version,
                },
            )
        self._client.flush()
        return LangfuseDatasetSyncResult(
            dataset_name=dataset_name,
            dataset_id=dataset.id,
            item_count=len(dev_cases),
            manifest_hash=snapshot.manifest_hash,
        )

    @staticmethod
    def dataset_item_id(dataset_name: str, case_id: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"relationship-quest:{dataset_name}:{case_id}"))

    def experiment_items(
        self,
        *,
        snapshot: GoldenDatasetSnapshot,
        cases: tuple[GoldenCase, ...],
    ) -> list[Any]:
        dataset_name = self.dataset_name(snapshot)
        dataset = self._client.get_dataset(dataset_name)
        wanted = {self.dataset_item_id(dataset_name, case.case_id): case.case_id for case in cases}
        selected = [item for item in dataset.items if item.id in wanted]
        actual_ids = {item.id for item in selected}
        if actual_ids != set(wanted):
            missing = sorted(wanted[item_id] for item_id in set(wanted) - actual_ids)
            raise LangfuseEvaluationError(f"Langfuse DEV mirror is missing cases: {missing}")
        return sorted(selected, key=lambda item: wanted[item.id])

    def run_experiment(
        self,
        *,
        trace_name: str = "evaluate-golden-case",
        tags: Sequence[str] = ("golden-evaluation", "core-dev"),
        environment: str | None = None,
        **kwargs: Any,
    ) -> Any:
        import langfuse

        # Set trace-level attributes before the SDK creates the experiment root span.
        # The defaults keep the legacy single-turn Golden experiment identical; the
        # cross-chapter journey passes its own name, tags, and environment.
        attributes: dict[str, Any] = {"trace_name": trace_name, "tags": list(tags)}
        if environment is not None:
            attributes["environment"] = environment
        with langfuse.propagate_attributes(**attributes):
            return self._client.run_experiment(**kwargs)

    def update_current_span(self, **kwargs: Any) -> None:
        self._client.update_current_span(**kwargs)

    def set_current_trace_io(self, **kwargs: Any) -> None:
        """Keep legacy trace-list I/O aligned with the terminal chat turn.

        Langfuse v4 derives the canonical view from root observations, but the
        current trace and session list APIs still expose explicit trace I/O.
        """
        self._client.set_current_trace_io(**kwargs)

    def start_observation(self, **kwargs: Any) -> Any:
        return self._client.start_as_current_observation(**kwargs)

    def propagate_attributes(self, **kwargs: Any) -> Any:
        from langfuse import propagate_attributes

        return propagate_attributes(**kwargs)

    def trace_url(self, trace_id: str) -> str | None:
        return self._client.get_trace_url(trace_id=trace_id)

    def get_current_trace_id(self) -> str | None:
        return self._client.get_current_trace_id()

    def get_current_observation_id(self) -> str | None:
        return self._client.get_current_observation_id()

    def score_current_trace(self, **kwargs: Any) -> None:
        if "config_id" not in kwargs:
            config_id = self.score_config_id(kwargs["name"])
            if config_id is not None:
                kwargs["config_id"] = config_id
        self._client.score_current_trace(**kwargs)

    def score_trace(self, *, trace_id: str, **kwargs: Any) -> None:
        if "config_id" not in kwargs:
            config_id = self.score_config_id(kwargs["name"])
            if config_id is not None:
                kwargs["config_id"] = config_id
        self._client.create_score(trace_id=trace_id, **kwargs)

    def score_session(self, *, session_id: str, **kwargs: Any) -> None:
        if "config_id" not in kwargs:
            config_id = self.score_config_id(kwargs["name"])
            if config_id is not None:
                kwargs["config_id"] = config_id
        kwargs.setdefault(
            "score_id",
            str(
                uuid5(
                    NAMESPACE_URL,
                    f"relationship-quest:session-score:{session_id}:{kwargs['name']}",
                )
            ),
        )
        self._client.create_score(session_id=session_id, **kwargs)

    def score_config_id(self, name: str) -> str | None:
        if self._score_config_ids is None:
            api = getattr(self._client, "api", None)
            score_configs = getattr(api, "score_configs", None)
            if score_configs is None:
                self._score_config_ids = {}
            else:
                response = score_configs.get(limit=100)
                self._score_config_ids = {
                    config.name: config.id
                    for config in response.data
                    if not config.is_archived
                }
        return self._score_config_ids.get(name)

    def flush(self) -> None:
        self._client.flush()


def _case_input(case: GoldenCase) -> dict[str, object]:
    return {
        "caseId": case.case_id,
        "chapterId": case.chapter_id,
        "sceneKey": case.scene_key,
        "relationshipStage": case.relationship_stage,
        "relationshipState": {
            "familiarity": case.relationship_state.familiarity,
            "trust": case.relationship_state.trust,
            "comfort": case.relationship_state.comfort,
            "attraction": case.relationship_state.attraction,
        },
        "recentHistory": [message.as_dict() for message in case.recent_history],
        "userMessage": case.user_message,
    }


def _case_expected_output(case: GoldenCase) -> dict[str, object]:
    expectation = case.assessment_expectation
    return {
        "requiredInvariants": list(case.required_invariants),
        "forbiddenOutcomes": list(case.forbidden_outcomes),
        "allowedImpacts": [
            {
                "axes": sorted(value.value for value in envelope.axes),
                "directions": sorted(value.value for value in envelope.directions),
                "magnitudes": sorted(value.value for value in envelope.magnitudes),
                "reasonCodes": sorted(envelope.reason_codes),
            }
            for envelope in expectation.allowed_impacts
        ],
        "allowNoImpact": expectation.allow_no_impact,
        "allowedFlagCandidates": sorted(expectation.allowed_flag_candidates),
        "requiredFlagCandidates": sorted(expectation.required_flag_candidates),
        "allowedBlockerCandidates": sorted(expectation.allowed_blocker_candidates),
        "requiredBlockerCandidates": sorted(expectation.required_blocker_candidates),
        "personaExpectations": list(case.persona_expectations),
        "rubric": list(case.rubric),
        "labelRationale": case.label_rationale,
    }
