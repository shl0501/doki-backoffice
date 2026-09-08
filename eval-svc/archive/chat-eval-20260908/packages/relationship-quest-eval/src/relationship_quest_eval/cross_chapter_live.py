from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import Stage

from relationship_quest_eval.chapter_identity import (
    EvaluationChapterDialogueArchive,
    evaluation_chapter_uid,
)
from relationship_quest_eval.cross_chapter_journey import (
    CrossChapterJourney,
    CrossChapterJourneySnapshot,
    JourneyAttempt,
    JourneyChapter,
    JourneyExpectation,
    JourneySourceDataset,
)
from relationship_quest_eval.donor_quest import donor_chapter
from relationship_quest_eval.first_date_chapter_live import (
    FirstDateChapterLiveEvaluationRunner,
)
from relationship_quest_eval.first_date_golden_loader import (
    FirstDateGoldenExpectation,
    load_first_date_golden,
)
from relationship_quest_eval.r5_candidate import ExperimentArm
from relationship_quest_eval.some_date_chapter_live import (
    SomeDateChapterLiveEvaluationRunner,
)
from relationship_quest_eval.some_date_golden_loader import (
    SomeDateGoldenExpectation,
    load_some_date_golden,
)
from relationship_quest_eval.split_chapter_live import (
    EvaluationArmRuntimeContext,
    SplitChapterLiveEvaluationOutcome,
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
    SplitProviderCallBudget,
)
from relationship_quest_eval.split_golden_loader import (
    SplitGoldenDatasetLoader,
)
from relationship_quest_eval.split_golden_models import (
    SplitGoldenExpectation,
)


class CrossChapterLiveEvaluationError(ValueError):
    pass


def _published_prompt_versions(project_root: Path, chapter_id: str) -> dict[str, str]:
    source = FileContentSource(project_root / "data")
    bundle = donor_chapter(source, chapter_id).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.prompt_version,
        "ASSESSOR": bundle.assessment.prompt_version,
        "FINAL_DIALOGUE": bundle.final_dialogue.prompt_version,
    }


def _published_model_config_versions(project_root: Path, chapter_id: str) -> dict[str, str]:
    source = FileContentSource(project_root / "data")
    bundle = donor_chapter(source, chapter_id).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.model_config_revision,
        "ASSESSOR": bundle.assessment.model_config_revision,
        "FINAL_DIALOGUE": bundle.final_dialogue.model_config_revision,
    }


def cross_chapter_provider_call_budget(
    snapshot: CrossChapterJourneySnapshot,
    *,
    arm_count: int = 1,
    journey_ids: Sequence[str] | None = None,
) -> SplitProviderCallBudget:
    """Count every attempt of the selected journeys once per arm.

    A journey only omits downstream chapters that its loader already forbids, and a
    PASS attempt is always last, so every authored attempt runs exactly once. That
    makes the budget a pure function of the pinned suite rather than a run estimate.
    ``journey_ids`` scopes it to an explicit subset so a limited smoke is not approved
    against the whole suite's number.
    """

    if arm_count < 1:
        raise CrossChapterLiveEvaluationError("call budget requires at least one arm")
    journeys = snapshot.journeys
    if journey_ids is not None:
        wanted = tuple(dict.fromkeys(journey_ids))
        by_id = snapshot.journey_map()
        unknown = [journey_id for journey_id in wanted if journey_id not in by_id]
        if unknown:
            raise CrossChapterLiveEvaluationError(f"unknown journeyId: {sorted(unknown)}")
        journeys = tuple(by_id[journey_id] for journey_id in wanted)
    normal_turns = 0
    final_turns = 0
    for journey in journeys:
        for chapter in journey.chapters:
            for attempt in chapter.attempts:
                has_terminal = attempt.expectation.expected_character_act is not None
                normal_turns += len(attempt.turns) - int(has_terminal)
                final_turns += int(has_terminal)
    return SplitProviderCallBudget(
        normal_dialogue=normal_turns * arm_count,
        assessment=normal_turns * arm_count,
        final_dialogue=final_turns * arm_count,
    )


@dataclass(frozen=True, slots=True)
class ChapterAttemptIdentity:
    journey_evaluation_id: str
    evaluation_quest_session_id: str
    chapter_attempt_id: str
    chapter_run_id: str
    chapter_session_id: str
    turn_trace_ids: tuple[tuple[int, str], ...]


@dataclass(frozen=True, slots=True)
class CrossChapterAttemptRequest:
    arm: str
    experiment_arm: ExperimentArm
    journey_id: str
    chapter: JourneyChapter
    attempt: JourneyAttempt
    identity: ChapterAttemptIdentity
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]


@dataclass(frozen=True, slots=True)
class AttemptRuntime:
    pipeline: ChapterModelPipeline
    arm_runtime_context: EvaluationArmRuntimeContext


@dataclass(frozen=True, slots=True)
class CrossChapterAttemptResult:
    chapter_id: str
    attempt_id: str
    identity: ChapterAttemptIdentity
    actual_outcome: str
    reason_codes: tuple[str, ...]
    archive: ChapterDialogueArchive | None
    live_outcome: SplitChapterLiveEvaluationOutcome


@dataclass(frozen=True, slots=True)
class CrossChapterLiveEvaluationOutcome:
    arm: str
    journey_id: str
    journey_evaluation_id: str
    evaluation_quest_session_id: str
    attempts: tuple[CrossChapterAttemptResult, ...]
    archives: tuple[ChapterDialogueArchive, ...]
    completed: bool
    final_stage: Stage | None


AttemptRuntimeFactory = Callable[[CrossChapterAttemptRequest], AttemptRuntime]
ArchiveBuilder = Callable[[ChapterSnapshot, str], ChapterDialogueArchive]


def build_evaluation_chapter_archive(
    terminal: ChapterSnapshot,
    quest_session_id: str,
) -> ChapterDialogueArchive:
    archive = build_successful_chapter_archive(
        terminal,
        chapter_uid=evaluation_chapter_uid(terminal.contract.chapter_key),
    )
    return EvaluationChapterDialogueArchive(
        schema_version=archive.schema_version,
        # 서빙 아카이브는 회차를 들지 않는다 — 평가 표현에만 붙인다.
        quest_session_id=quest_session_id,
        run_id=archive.run_id,
        chapter_uid=archive.chapter_uid,
        resulting_stage=archive.resulting_stage,
        messages=archive.messages,
    )


class CrossChapterLiveEvaluationRunner:
    """Orchestrate repository journeys through the shared per-chapter live runner.

    The runner owns only attempt ordering, stable evaluation identity, and canonical
    PASS archive construction. Model clients and the immutable arm context are injected
    per attempt, so this local seam never resolves credentials or creates a remote
    Langfuse client.
    """

    def __init__(
        self,
        *,
        project_root: Path,
        snapshot: CrossChapterJourneySnapshot,
        experiment_arm: ExperimentArm,
        attempt_runtime_factory: AttemptRuntimeFactory,
        output_directory: Path,
        archive_builder: ArchiveBuilder = build_evaluation_chapter_archive,
        source_snapshots: Mapping[str, Any] | None = None,
    ) -> None:
        if experiment_arm.arm not in {"baseline", "candidate"}:
            raise CrossChapterLiveEvaluationError("unsupported experiment arm")
        expected_journey = (
            snapshot.manifest.dataset_id,
            snapshot.manifest.version,
            snapshot.manifest_hash,
        )
        actual_journey = (
            experiment_arm.journey_dataset.dataset_id,
            experiment_arm.journey_dataset.version,
            experiment_arm.journey_dataset.manifest_hash,
        )
        if actual_journey != expected_journey:
            raise CrossChapterLiveEvaluationError(
                "experiment arm journey pin differs from runner snapshot"
            )
        expected_policy = {
            "baseline": "legacy-relationship-canon-v1",
            "candidate": "successful-chapter-transcript-v1",
        }[experiment_arm.arm]
        if experiment_arm.transcript_policy_version != expected_policy:
            raise CrossChapterLiveEvaluationError(
                "experiment arm transcript policy differs from runner"
            )
        self._project_root = project_root
        self._snapshot = snapshot
        self._experiment_arm = experiment_arm
        self._arm = experiment_arm.arm
        self._transcript_policy_version = experiment_arm.transcript_policy_version
        self._attempt_runtime_factory = attempt_runtime_factory
        self._output_directory = output_directory
        self._archive_builder = archive_builder
        canonical_source_snapshots = _load_source_snapshots(project_root, snapshot)
        self._source_snapshots = dict(
            source_snapshots if source_snapshots is not None else canonical_source_snapshots
        )
        if tuple(self._source_snapshots) != tuple(
            source.chapter_id for source in snapshot.manifest.source_datasets
        ):
            raise CrossChapterLiveEvaluationError(
                "source snapshot chapter coverage differs from journey manifest"
            )
        if self._source_snapshots != canonical_source_snapshots:
            raise CrossChapterLiveEvaluationError(
                "injected source snapshot differs from pinned repository source"
            )

    def run(self, journey_id: str) -> CrossChapterLiveEvaluationOutcome:
        journey = self._snapshot.journey_map().get(journey_id)
        if journey is None:
            raise CrossChapterLiveEvaluationError(f"unknown journeyId: {journey_id}")
        journey_evaluation_id = _stable_id(
            "journey-evaluation",
            self._snapshot.manifest.dataset_id,
            self._snapshot.manifest.version,
            self._snapshot.manifest_hash,
            journey.journey_id,
        )
        quest_session_id = _stable_id(
            "evaluation-quest-session",
            self._arm,
            self._snapshot.manifest_hash,
            journey.journey_id,
        )
        archives: list[ChapterDialogueArchive] = []
        results: list[CrossChapterAttemptResult] = []
        last_stage: Stage | None = None

        for chapter in journey.chapters:
            chapter_passed = False
            for attempt in chapter.attempts:
                identity = _attempt_identity(
                    arm=self._arm,
                    journey=journey,
                    chapter=chapter,
                    attempt=attempt,
                    journey_evaluation_id=journey_evaluation_id,
                    quest_session_id=quest_session_id,
                )
                prior = (
                    tuple(archives)
                    if self._transcript_policy_version == "successful-chapter-transcript-v1"
                    else ()
                )
                request = CrossChapterAttemptRequest(
                    arm=self._arm,
                    experiment_arm=self._experiment_arm,
                    journey_id=journey.journey_id,
                    chapter=chapter,
                    attempt=attempt,
                    identity=identity,
                    prior_chapter_transcripts=prior,
                )
                runtime = self._attempt_runtime_factory(request)
                self._validate_attempt_runtime(runtime, request)
                source_snapshot, scenario = _materialize_attempt_scenario(
                    source_snapshot=self._source_snapshots[chapter.chapter_id],
                    journey=journey,
                    chapter=chapter,
                    attempt=attempt,
                )
                runner_type = {
                    "FIRST_MEETING_CAFE": SplitChapterLiveEvaluationRunner,
                    "FIRST_DATE_MUSICAL": FirstDateChapterLiveEvaluationRunner,
                    "SOME_DATE_YAJANG": SomeDateChapterLiveEvaluationRunner,
                }[chapter.chapter_id]
                live_runner = runner_type(
                    project_root=self._project_root,
                    snapshot=source_snapshot,
                    pipeline=runtime.pipeline,
                    output_directory=(
                        self._output_directory
                        / self._arm
                        / chapter.chapter_id
                        / identity.chapter_run_id
                    ),
                    arm_runtime_context=runtime.arm_runtime_context,
                )
                live_outcome = live_runner.run(
                    SplitChapterLiveEvaluationRequest(
                        run_id=identity.chapter_run_id,
                        scenario_id=scenario.scenario_id,
                        session_id=identity.chapter_session_id,
                        turn_trace_ids=identity.turn_trace_ids,
                    )
                )
                self._validate_live_outcome(live_outcome, request)
                if live_outcome.summary["goldenStatus"] != "PASS":
                    raise CrossChapterLiveEvaluationError(
                        f"deterministic Golden evaluation failed for {attempt.attempt_id}"
                    )
                terminal = live_outcome.terminal_snapshot
                settlement = terminal.settlement
                if settlement is None:
                    raise CrossChapterLiveEvaluationError(
                        f"attempt did not settle: {attempt.attempt_id}"
                    )
                archive: ChapterDialogueArchive | None = None
                if settlement.outcome is ChapterOutcome.PASS:
                    if settlement.target_stage is None:
                        raise CrossChapterLiveEvaluationError(
                            f"PASS attempt has no target stage: {attempt.attempt_id}"
                        )
                    if self._transcript_policy_version == "successful-chapter-transcript-v1":
                        canonical_archive = build_evaluation_chapter_archive(
                            terminal, quest_session_id
                        )
                        if self._archive_builder is not build_evaluation_chapter_archive:
                            observed_archive = self._archive_builder(terminal, quest_session_id)
                            if observed_archive != canonical_archive:
                                raise CrossChapterLiveEvaluationError(
                                    "archive callback differs from canonical snapshot projection"
                                )
                        archive = canonical_archive
                        archives.append(archive)
                    chapter_passed = True
                    last_stage = settlement.target_stage
                result = CrossChapterAttemptResult(
                    chapter_id=chapter.chapter_id,
                    attempt_id=attempt.attempt_id,
                    identity=identity,
                    actual_outcome=settlement.outcome.value,
                    reason_codes=tuple(settlement.reason_codes),
                    archive=archive,
                    live_outcome=live_outcome,
                )
                results.append(result)
                if chapter_passed:
                    break

            if not chapter_passed:
                return CrossChapterLiveEvaluationOutcome(
                    arm=self._arm,
                    journey_id=journey.journey_id,
                    journey_evaluation_id=journey_evaluation_id,
                    evaluation_quest_session_id=quest_session_id,
                    attempts=tuple(results),
                    archives=tuple(archives),
                    completed=False,
                    final_stage=last_stage,
                )

        completed = (
            len(journey.chapters) == 3
            and last_stage is Stage.DATING
            and results[-1].actual_outcome == ChapterOutcome.PASS.value
        )
        return CrossChapterLiveEvaluationOutcome(
            arm=self._arm,
            journey_id=journey.journey_id,
            journey_evaluation_id=journey_evaluation_id,
            evaluation_quest_session_id=quest_session_id,
            attempts=tuple(results),
            archives=tuple(archives),
            completed=completed,
            final_stage=last_stage,
        )

    def _validate_attempt_runtime(
        self,
        runtime: AttemptRuntime,
        request: CrossChapterAttemptRequest,
    ) -> None:
        context = runtime.arm_runtime_context
        if context.arm != request.arm:
            raise CrossChapterLiveEvaluationError("attempt runtime arm differs from journey arm")
        if context.chapter_id != request.chapter.chapter_id:
            raise CrossChapterLiveEvaluationError(
                "attempt runtime chapter differs from journey chapter"
            )
        try:
            expected_assets = load_chapter_assets(
                request.chapter.chapter_id,
                directory=self._project_root / "data" / "chapters",
            )
        except (OSError, ValueError) as error:
            raise CrossChapterLiveEvaluationError(
                "unable to resolve attempt chapter assets"
            ) from error
        expected_contract = {
            "FIRST_MEETING_CAFE": first_meeting_contract,
            "FIRST_DATE_MUSICAL": first_date_contract,
            "SOME_DATE_YAJANG": some_date_contract,
        }[request.chapter.chapter_id](assets=expected_assets)
        if runtime.pipeline.contract != expected_contract:
            raise CrossChapterLiveEvaluationError(
                "attempt pipeline contract differs from journey chapter"
            )
        if runtime.pipeline.assets != expected_assets:
            raise CrossChapterLiveEvaluationError(
                "attempt pipeline assets differ from journey chapter"
            )
        asset_pin = next(
            (
                pin
                for pin in self._experiment_arm.chapter_asset_digests
                if pin.chapter_id == request.chapter.chapter_id
            ),
            None,
        )
        if (
            asset_pin is None
            or _local_chapter_asset_digest(
                self._project_root,
                request.chapter.chapter_id,
            )
            != asset_pin.digest
        ):
            raise CrossChapterLiveEvaluationError(
                "attempt chapter asset differs from experiment arm pin"
            )
        persona = context.persona
        if (
            persona.revision != self._experiment_arm.persona_revision
            or persona.source_digest != self._experiment_arm.persona_digest
        ):
            raise CrossChapterLiveEvaluationError(
                "attempt runtime persona differs from experiment arm pin"
            )
        expected_prompt_versions = tuple(
            (pin.prompt_kind.value, pin.prompt_version)
            for pin in self._experiment_arm.prompt_definitions
            if pin.chapter_id == request.chapter.chapter_id
        )
        if context.prompt_versions != expected_prompt_versions:
            raise CrossChapterLiveEvaluationError(
                "attempt runtime prompt versions differ from experiment arm pins"
            )
        expected_model_configs = tuple(
            (pin.prompt_kind.value, pin.version)
            for pin in self._experiment_arm.model_configs
        )
        if context.model_config_versions != expected_model_configs:
            raise CrossChapterLiveEvaluationError(
                "attempt runtime model configs differ from experiment arm pins"
            )
        generation_context = context.r5_generation_context
        if request.arm == "candidate":
            if generation_context is None:
                raise CrossChapterLiveEvaluationError(
                    "candidate attempt requires an r5 generation context"
                )
            if context.prior_chapter_transcripts is not request.prior_chapter_transcripts:
                raise CrossChapterLiveEvaluationError(
                    "candidate attempt must reuse the exact prior archive tuple"
                )
            if generation_context.relationship_profile.chapter_key != request.chapter.chapter_id:
                raise CrossChapterLiveEvaluationError(
                    "candidate relationship profile differs from attempt chapter"
                )
            profile_by_chapter = {
                pin.chapter_id: pin for pin in self._experiment_arm.relationship_profiles
            }
            profile_pin = profile_by_chapter.get(request.chapter.chapter_id)
            profile = generation_context.relationship_profile
            if (
                profile_pin is None
                or profile.revision != profile_pin.revision
                or profile.source_digest != profile_pin.digest
            ):
                raise CrossChapterLiveEvaluationError(
                    "candidate relationship profile differs from experiment arm pin"
                )
        elif generation_context is not None:
            raise CrossChapterLiveEvaluationError(
                "baseline attempt cannot carry r5 generation context"
            )

    def _validate_live_outcome(
        self,
        outcome: SplitChapterLiveEvaluationOutcome,
        request: CrossChapterAttemptRequest,
    ) -> None:
        if outcome.terminal_snapshot.contract.chapter_key != request.chapter.chapter_id:
            raise CrossChapterLiveEvaluationError(
                "live outcome chapter differs from journey chapter"
            )
        expected_prompt_versions = {
            pin.prompt_kind.value: pin.prompt_version
            for pin in self._experiment_arm.prompt_definitions
            if pin.chapter_id == request.chapter.chapter_id
        }
        if outcome.run_config["prompts"]["versions"] != expected_prompt_versions:
            raise CrossChapterLiveEvaluationError(
                "live prompt versions differ from experiment arm pins"
            )
        expected_models = {
            pin.prompt_kind.value: (pin.version, pin.digest)
            for pin in self._experiment_arm.model_configs
        }
        actual_models = outcome.run_config["models"]
        if {
            role: (metadata["configVersion"], metadata["configDigest"])
            for role, metadata in actual_models.items()
        } != expected_models:
            raise CrossChapterLiveEvaluationError(
                "live model configs differ from experiment arm pins"
            )
        if outcome.run_config["persona"] != {
            "revision": self._experiment_arm.persona_revision,
            "digest": self._experiment_arm.persona_digest,
        }:
            raise CrossChapterLiveEvaluationError(
                "live persona differs from experiment arm pin"
            )
        generated_fields = (
            ("dialogueGeneration", "DIALOGUE"),
            ("assessment", "ASSESSOR"),
            ("finalDialogue", "FINAL_DIALOGUE"),
        )
        # Historical Golden pins keep r5-v1 names. The product compiler stamps
        # published split_prompt_bundle versions (Task 9).
        # See docs/superpowers/specs/2026-08-15-legacy-content-path-retirement-design.md.
        compiled_prompt_versions = (
            _published_prompt_versions(self._project_root, request.chapter.chapter_id)
            if self._experiment_arm.arm == "candidate"
            else expected_prompt_versions
        )
        compiled_model_versions = _published_model_config_versions(
            self._project_root, request.chapter.chapter_id
        )
        for turn in outcome.turn_results:
            for field, role in generated_fields:
                generated = turn.get(field)
                if generated is None:
                    continue
                if (
                    generated["promptVersion"] != compiled_prompt_versions[role]
                    or generated["modelConfigVersion"] != compiled_model_versions[role]
                ):
                    raise CrossChapterLiveEvaluationError(
                        f"compiled {role} pin differs from experiment arm"
                    )


def _load_source_snapshots(
    project_root: Path,
    snapshot: CrossChapterJourneySnapshot,
) -> dict[str, Any]:
    evaluation_root = project_root / "data" / "evaluation"
    result: dict[str, Any] = {}
    for pin in snapshot.manifest.source_datasets:
        directory = _resolve_source_directory(evaluation_root, pin)
        if pin.chapter_id == "FIRST_MEETING_CAFE":
            loaded = SplitGoldenDatasetLoader().load(directory)
        elif pin.chapter_id == "FIRST_DATE_MUSICAL":
            loaded = load_first_date_golden(directory)
        elif pin.chapter_id == "SOME_DATE_YAJANG":
            loaded = load_some_date_golden(directory)
        else:
            raise CrossChapterLiveEvaluationError(f"unsupported source chapter: {pin.chapter_id}")
        if loaded.manifest_hash != pin.manifest_hash:
            raise CrossChapterLiveEvaluationError(f"source dataset hash drift for {pin.chapter_id}")
        result[pin.chapter_id] = loaded
    return result


def _local_chapter_asset_digest(project_root: Path, chapter_id: str) -> str:
    chapter_directory = project_root / "data" / "chapters"
    matches: list[Path] = []
    for path in sorted(chapter_directory.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("chapterId") == chapter_id:
            matches.append(path)
    if len(matches) != 1:
        raise CrossChapterLiveEvaluationError(
            f"chapter asset resolution differs for {chapter_id}"
        )
    return hashlib.sha256(matches[0].read_bytes()).hexdigest()


def _resolve_source_directory(root: Path, pin: JourneySourceDataset) -> Path:
    matches: list[Path] = []
    for candidate in sorted(root.iterdir()):
        path = candidate / "manifest.json"
        if not candidate.is_dir() or not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (
            isinstance(payload, dict)
            and payload.get("datasetId") == pin.dataset_id
            and payload.get("version") == pin.version
        ):
            matches.append(candidate)
    if len(matches) != 1:
        raise CrossChapterLiveEvaluationError(
            f"source dataset resolution failed for {pin.dataset_id}@{pin.version}"
        )
    return matches[0]


def _materialize_attempt_scenario(
    *,
    source_snapshot: Any,
    journey: CrossChapterJourney,
    chapter: JourneyChapter,
    attempt: JourneyAttempt,
) -> tuple[Any, Any]:
    source = source_snapshot.scenario_map().get(attempt.source_scenario_id)
    if source is None:
        raise CrossChapterLiveEvaluationError(
            f"source scenario disappeared: {attempt.source_scenario_id}"
        )
    expectation = _materialize_expectation(chapter.chapter_id, attempt.expectation)
    scenario = replace(
        source,
        scenario_id=f"{journey.journey_id}--{attempt.attempt_id}",
        initial_state=chapter.initial_state,
        turns=attempt.turns,
        expectation=expectation,
        rubric=journey.rubric,
        label_rationale=journey.label_rationale,
    )
    return replace(source_snapshot, scenarios=(scenario,)), scenario


def _materialize_expectation(
    chapter_id: str,
    expectation: JourneyExpectation,
) -> object:
    expected_character_act = expectation.expected_character_act
    required_reason_codes = expectation.required_reason_codes
    if chapter_id == "FIRST_DATE_MUSICAL" and required_reason_codes == (
        "FAIL_BEFORE_SHOW",
    ):
        # Preserve historical source bytes while evaluating against the current
        # chapter contract, which has no fixed show phase.
        expected_character_act = ObjectiveAct.DECLINE
        required_reason_codes = ("FAIL_AFFECTION_NOT_DISCLOSED",)
    common = {
        "outcome": expectation.outcome,
        "terminal_turn": expectation.terminal_turn,
        "minimum_positive_meaningful_turns": (expectation.minimum_positive_meaningful_turns),
        "minimum_distinct_positive_reasons": (expectation.minimum_distinct_positive_reasons),
        "required_terminal_blockers": expectation.required_terminal_blockers,
        "forbidden_terminal_blockers": expectation.forbidden_terminal_blockers,
        "expected_character_act": expected_character_act,
        "required_settlement_reason_codes": frozenset(required_reason_codes),
    }
    if chapter_id == "FIRST_MEETING_CAFE":
        return SplitGoldenExpectation(
            expected_final_route=ProposalRoute(expectation.expected_final_route),
            requires_musical_preference_disclosed=(expectation.requires_prerequisite_disclosed),
            **common,
        )
    if chapter_id == "FIRST_DATE_MUSICAL":
        return FirstDateGoldenExpectation(
            expected_final_route=expectation.expected_final_route,
            expected_beat_variant=expectation.expected_beat_variant,
            expected_selected_candidate_id=(expectation.expected_selected_candidate_id),
            requires_affection_disclosed=(expectation.requires_prerequisite_disclosed),
            **common,
        )
    if chapter_id == "SOME_DATE_YAJANG":
        return SomeDateGoldenExpectation(
            expected_final_route=expectation.expected_final_route,
            requires_vulnerability_disclosed=(expectation.requires_prerequisite_disclosed),
            requires_thoughtful_self_disclosure_reason=(expectation.requires_required_reason_code),
            **common,
        )
    raise CrossChapterLiveEvaluationError(f"unsupported journey chapter: {chapter_id}")


def _attempt_identity(
    *,
    arm: str,
    journey: CrossChapterJourney,
    chapter: JourneyChapter,
    attempt: JourneyAttempt,
    journey_evaluation_id: str,
    quest_session_id: str,
) -> ChapterAttemptIdentity:
    return ChapterAttemptIdentity(
        journey_evaluation_id=journey_evaluation_id,
        evaluation_quest_session_id=quest_session_id,
        chapter_attempt_id=attempt.attempt_id,
        chapter_run_id=_stable_id(
            "chapter-run",
            arm,
            journey_evaluation_id,
            chapter.chapter_id,
            attempt.attempt_id,
        ),
        chapter_session_id=_stable_id(
            "chapter-session",
            arm,
            journey_evaluation_id,
            chapter.chapter_id,
            attempt.attempt_id,
        ),
        turn_trace_ids=tuple(
            (
                turn.turn_no,
                _stable_trace_id(
                    arm,
                    journey_evaluation_id,
                    chapter.chapter_id,
                    attempt.attempt_id,
                    str(turn.turn_no),
                ),
            )
            for turn in attempt.turns
        ),
    )


def _stable_id(kind: str, *parts: str) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            ":".join(("relationship-quest", kind, *parts)),
        )
    )


def _stable_trace_id(*parts: str) -> str:
    return hashlib.sha256(
        ":".join(("relationship-quest", "turn-trace", *parts)).encode("utf-8")
    ).hexdigest()[:32]


__all__ = [
    "AttemptRuntime",
    "AttemptRuntimeFactory",
    "ChapterAttemptIdentity",
    "CrossChapterAttemptRequest",
    "CrossChapterAttemptResult",
    "CrossChapterLiveEvaluationError",
    "CrossChapterLiveEvaluationOutcome",
    "CrossChapterLiveEvaluationRunner",
    "cross_chapter_provider_call_budget",
]
