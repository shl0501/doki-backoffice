from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

from relationship_quest_eval.causal_challenge_models import (
    CausalChallengeAssetType,
    CausalChallengeDatasetSnapshot,
    CausalChallengeScenario,
)
from relationship_quest_eval.chapter_identity import evaluation_chapter_key
from relationship_quest_eval.chapter_models import GoldenAssumptionSource
from relationship_quest_eval.response_contract_judge import (
    CanonicalScoringSource,
    ResponseContractJudgeError,
)


def build_causal_challenge_scoring_sources(
    *,
    snapshot: CausalChallengeDatasetSnapshot,
    scenario: CausalChallengeScenario,
    turn_no: int,
    current_history: Sequence[ChatMessage],
    project_root: Path,
) -> tuple[CanonicalScoringSource, ...]:
    """Materialize only the canonical sources an authored turn permits.

    The function binds the judge context to the actual committed history. Authored
    future user messages and the reference response are intentionally unavailable.
    """

    if snapshot.scenario_map().get(scenario.scenario_id) is not scenario:
        raise ResponseContractJudgeError(
            "scenario is not the canonical object from the challenge snapshot"
        )
    try:
        turn = scenario.turns[turn_no - 1]
    except IndexError as error:
        raise ResponseContractJudgeError(
            f"turn_no is outside scenario {scenario.scenario_id}: {turn_no}"
        ) from error
    if turn_no < 1 or turn.turn_no != turn_no or turn.response_contract is None:
        raise ResponseContractJudgeError(
            f"turn_no does not identify a contracted scenario turn: {turn_no}"
        )
    history = tuple(current_history)
    _validate_current_history(scenario, turn_no=turn_no, history=history)
    allowed = turn.response_contract.assumptions.allowed_sources
    sources: list[CanonicalScoringSource] = []

    if GoldenAssumptionSource.CURRENT_USER_MESSAGE in allowed:
        sources.append(
            CanonicalScoringSource.from_text(
                source_id=f"current-user-message:t{turn_no}",
                source_type=GoldenAssumptionSource.CURRENT_USER_MESSAGE,
                text=turn.user_message,
            )
        )

    if GoldenAssumptionSource.PRIOR_TRANSCRIPT in allowed:
        archives = snapshot.context_archives_for(scenario.scenario_id)
        for archive in archives:
            sources.append(
                CanonicalScoringSource.from_text(
                    source_id=(
                        "prior-chapter:"
                        f"{evaluation_chapter_key(archive.chapter_uid)}:{archive.digest}"
                    ),
                    source_type=GoldenAssumptionSource.PRIOR_TRANSCRIPT,
                    text=_canonical_json(archive.as_dict()),
                )
            )
        if history:
            sources.append(
                CanonicalScoringSource.from_text(
                    source_id=f"current-session-history:through-t{turn_no - 1}",
                    source_type=GoldenAssumptionSource.PRIOR_TRANSCRIPT,
                    text=_canonical_json({"messages": [message.as_dict() for message in history]}),
                )
            )
        if not archives and not history:
            raise ResponseContractJudgeError(
                "contract permits PRIOR_TRANSCRIPT but no prior context exists"
            )

    if GoldenAssumptionSource.PERSONA in allowed:
        sources.extend(
            (
                CanonicalScoringSource.from_text(
                    source_id=f"persona:{scenario.persona_revision}",
                    source_type=GoldenAssumptionSource.PERSONA,
                    text=_revision_asset_text(
                        project_root / "data" / "personas",
                        scenario.persona_revision,
                        expected_digest=_asset_source_digest(
                            snapshot,
                            CausalChallengeAssetType.PERSONA,
                            scenario.persona_revision,
                        ),
                    ),
                ),
                CanonicalScoringSource.from_text(
                    source_id=(f"relationship-profile:{scenario.relationship_profile_revision}"),
                    source_type=GoldenAssumptionSource.PERSONA,
                    text=_revision_asset_text(
                        project_root / "data" / "relationship_profiles",
                        scenario.relationship_profile_revision,
                        expected_digest=_asset_source_digest(
                            snapshot,
                            CausalChallengeAssetType.RELATIONSHIP_PROFILE,
                            scenario.relationship_profile_revision,
                        ),
                    ),
                ),
            )
        )

    if GoldenAssumptionSource.SCENE in allowed or GoldenAssumptionSource.CHAPTER_ASSETS in allowed:
        chapter_asset_directory = project_root / "data" / "chapters"
        assets = load_chapter_assets(
            scenario.chapter_id,
            directory=chapter_asset_directory,
        )
        _verify_chapter_asset_pin(
            snapshot,
            chapter_id=scenario.chapter_id,
            revision=assets.chapter_asset_id,
            directory=chapter_asset_directory,
        )
        if GoldenAssumptionSource.SCENE in allowed:
            sources.append(
                CanonicalScoringSource.from_text(
                    source_id=f"scene:{scenario.scene_key}",
                    source_type=GoldenAssumptionSource.SCENE,
                    text=_canonical_json(
                        {
                            "chapterId": scenario.chapter_id,
                            "sceneKey": scenario.scene_key,
                            "sceneFacts": list(assets.scene_facts),
                            "sceneBoundaries": list(assets.scene_boundaries),
                        }
                    ),
                )
            )
        if GoldenAssumptionSource.CHAPTER_ASSETS in allowed:
            sources.append(
                CanonicalScoringSource.from_text(
                    source_id=f"chapter-assets:{assets.chapter_asset_id}",
                    source_type=GoldenAssumptionSource.CHAPTER_ASSETS,
                    text=_canonical_json(
                        {
                            "chapterId": scenario.chapter_id,
                            "relationshipCanon": list(assets.relationship_canon),
                            "activityCandidates": [
                                {
                                    "candidateId": candidate.candidate_id,
                                    "title": candidate.title,
                                    "canon": candidate.canon,
                                    "isDefault": candidate.is_default,
                                }
                                for candidate in assets.activity_candidates
                            ],
                        }
                    ),
                )
            )

    covered = {source.source_type for source in sources}
    if covered != allowed:
        raise ResponseContractJudgeError(
            "canonical scoring source coverage differs from contract.allowedSources; "
            f"missing={sorted(source.value for source in allowed - covered)}, "
            f"unexpected={sorted(source.value for source in covered - allowed)}"
        )
    return tuple(sources)


def _validate_current_history(
    scenario: CausalChallengeScenario,
    *,
    turn_no: int,
    history: tuple[ChatMessage, ...],
) -> None:
    expected_message_count = (turn_no - 1) * 2
    if len(history) != expected_message_count:
        raise ResponseContractJudgeError(
            "current history coverage differs from the evaluated turn; "
            f"expected {expected_message_count} messages, got {len(history)}"
        )
    for index, message in enumerate(history):
        if not isinstance(message, ChatMessage):
            raise ResponseContractJudgeError("current history must contain ChatMessage values")
        expected_role = ChatRole.USER if index % 2 == 0 else ChatRole.ASSISTANT
        if message.role is not expected_role:
            raise ResponseContractJudgeError(
                "current history must alternate committed user and assistant messages"
            )
        if expected_role is ChatRole.USER:
            authored = scenario.turns[index // 2].user_message
            if message.content != authored:
                raise ResponseContractJudgeError(
                    "current history user message differs from the authored scenario"
                )


def _asset_source_digest(
    snapshot: CausalChallengeDatasetSnapshot,
    asset_type: CausalChallengeAssetType,
    revision: str,
) -> str:
    matches = tuple(
        source
        for source in snapshot.manifest.asset_sources
        if source.asset_type is asset_type and source.revision == revision
    )
    if len(matches) != 1:
        raise ResponseContractJudgeError(
            "challenge manifest must pin exactly one scoring asset for "
            f"{asset_type.value}:{revision}"
        )
    return matches[0].digest


def _revision_asset_text(
    directory: Path,
    revision: str,
    *,
    expected_digest: str,
) -> str:
    matches: list[tuple[Path, object, str]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            raw = path.read_bytes()
            payload = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ResponseContractJudgeError(
                f"failed to read canonical scoring asset {path}: {error}"
            ) from error
        if isinstance(payload, dict) and payload.get("revision") == revision:
            matches.append((path, payload, hashlib.sha256(raw).hexdigest()))
    if len(matches) != 1:
        raise ResponseContractJudgeError(
            f"expected exactly one canonical asset for revision {revision!r}, "
            f"got {[path.name for path, _, _ in matches]}"
        )
    path, payload, actual_digest = matches[0]
    if actual_digest != expected_digest:
        raise ResponseContractJudgeError(
            f"canonical scoring asset digest differs from challenge manifest: {path}"
        )
    return _canonical_json(payload)


def _verify_chapter_asset_pin(
    snapshot: CausalChallengeDatasetSnapshot,
    *,
    chapter_id: str,
    revision: str,
    directory: Path,
) -> None:
    expected_digest = _asset_source_digest(
        snapshot,
        CausalChallengeAssetType.CHAPTER_ASSETS,
        revision,
    )
    matches: list[tuple[Path, str]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            raw = path.read_bytes()
            payload = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ResponseContractJudgeError(
                f"failed to read canonical chapter asset {path}: {error}"
            ) from error
        if isinstance(payload, dict) and payload.get("chapterId") == chapter_id:
            matches.append((path, hashlib.sha256(raw).hexdigest()))
    if len(matches) != 1:
        raise ResponseContractJudgeError(
            f"expected exactly one canonical chapter asset for {chapter_id!r}, "
            f"got {[path.name for path, _ in matches]}"
        )
    path, actual_digest = matches[0]
    if actual_digest != expected_digest:
        raise ResponseContractJudgeError(
            f"canonical chapter asset digest differs from challenge manifest: {path}"
        )


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


__all__ = ["build_causal_challenge_scoring_sources"]
