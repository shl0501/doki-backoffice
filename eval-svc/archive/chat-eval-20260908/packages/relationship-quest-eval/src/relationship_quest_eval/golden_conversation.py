from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from relationship_quest_chat.domain.chapter_output_contracts import (
    SplitOutputValidationError,
    validate_plain_text_dialogue_format,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct

from relationship_quest_eval.chapter_models import (
    GoldenAssumptionContract,
    GoldenAssumptionSource,
    GoldenChapterTurn,
    GoldenClaimPolicy,
    GoldenClaimPolicyMode,
    GoldenClaimSourcePolicy,
    GoldenNextUserConnection,
    GoldenNextUserConnectionMode,
    GoldenProtectedFactDomain,
    GoldenResponseContract,
    GoldenResponseMeaning,
    GoldenResponseMode,
)

LEGACY_RESPONSE_CONTRACT_FIELDS = frozenset(
    {
        "responseMode",
        "requiredCharacterAct",
        "referenceMessage",
        "actSequence",
        "requiredMeanings",
        "allowedMeanings",
        "forbiddenMeanings",
        "assumptions",
        "nextUserConnection",
    }
)
RESPONSE_CONTRACT_FIELDS = LEGACY_RESPONSE_CONTRACT_FIELDS | {"claimPolicy"}
MEANING_FIELDS = frozenset({"id", "description"})
ASSUMPTION_FIELDS = frozenset({"allowedSources", "allowed", "forbidden"})
NEXT_USER_CONNECTION_FIELDS = frozenset({"mode", "requiredMeaningIds", "evidence"})
CLAIM_POLICY_FIELDS = frozenset({"mode", "sourcePolicy", "protectedFactDomains"})
DEFAULT_PROTECTED_FACT_DOMAINS = frozenset(GoldenProtectedFactDomain)
PLAIN_TEXT_WRITER_FORBIDDEN_MEANING_IDS = (
    "do_not_emit_json_envelope",
    "do_not_emit_speaker_label",
    "do_not_emit_aside_or_explanation",
)
class GoldenConversationContractError(ValueError):
    """Raised when a v2 Golden round-trip response contract is inconsistent."""


def parse_response_contract(value: object, path: str) -> GoldenResponseContract:
    payload = _object(value, path)
    if frozenset(payload) not in {
        LEGACY_RESPONSE_CONTRACT_FIELDS,
        RESPONSE_CONTRACT_FIELDS,
    }:
        _exact_fields(payload, RESPONSE_CONTRACT_FIELDS, path)
    try:
        response_mode = GoldenResponseMode(payload["responseMode"])
    except (TypeError, ValueError) as error:
        raise GoldenConversationContractError(
            f"invalid responseMode at {path}.responseMode"
        ) from error

    raw_character_act = payload["requiredCharacterAct"]
    try:
        required_character_act = (
            ObjectiveAct(raw_character_act) if raw_character_act is not None else None
        )
    except (TypeError, ValueError) as error:
        raise GoldenConversationContractError(
            f"invalid requiredCharacterAct at {path}.requiredCharacterAct"
        ) from error

    reference_message = _text(payload["referenceMessage"], f"{path}.referenceMessage")
    validate_plain_text_writer_output(reference_message, f"{path}.referenceMessage")
    act_sequence = _non_empty_text_sequence(payload["actSequence"], f"{path}.actSequence")
    required_meanings = _meanings(
        payload["requiredMeanings"],
        f"{path}.requiredMeanings",
        require_non_empty=True,
    )
    allowed_meanings = _meanings(
        payload["allowedMeanings"],
        f"{path}.allowedMeanings",
        require_non_empty=False,
    )
    forbidden_meanings = _meanings(
        payload["forbiddenMeanings"],
        f"{path}.forbiddenMeanings",
        require_non_empty=True,
    )
    _validate_meaning_partitions(
        required_meanings,
        allowed_meanings,
        forbidden_meanings,
        path=path,
    )
    assumptions = _assumptions(payload["assumptions"], f"{path}.assumptions")
    next_user_connection = _next_user_connection(
        payload["nextUserConnection"], f"{path}.nextUserConnection"
    )
    claim_policy = _claim_policy(payload.get("claimPolicy"), f"{path}.claimPolicy")

    if response_mode is GoldenResponseMode.DIALOGUE and required_character_act is not None:
        raise GoldenConversationContractError(
            f"DIALOGUE response cannot require a character act at {path}"
        )
    if response_mode is GoldenResponseMode.FINAL and required_character_act is None:
        raise GoldenConversationContractError(
            f"FINAL response requires requiredCharacterAct at {path}"
        )

    return GoldenResponseContract(
        response_mode=response_mode,
        required_character_act=required_character_act,
        reference_message=reference_message,
        act_sequence=act_sequence,
        required_meanings=required_meanings,
        allowed_meanings=allowed_meanings,
        forbidden_meanings=forbidden_meanings,
        assumptions=assumptions,
        next_user_connection=next_user_connection,
        claim_policy=claim_policy,
    )


def response_contract_dict(contract: GoldenResponseContract) -> dict[str, Any]:
    """Serialize a parsed contract into its canonical JSON-compatible wire shape."""
    return {
        "responseMode": contract.response_mode.value,
        "requiredCharacterAct": (
            contract.required_character_act.value
            if contract.required_character_act is not None
            else None
        ),
        "referenceMessage": contract.reference_message,
        "actSequence": list(contract.act_sequence),
        "requiredMeanings": _meaning_dicts(contract.required_meanings),
        "allowedMeanings": _meaning_dicts(contract.allowed_meanings),
        "forbiddenMeanings": _meaning_dicts(contract.forbidden_meanings),
        "assumptions": {
            "allowedSources": sorted(
                source.value for source in contract.assumptions.allowed_sources
            ),
            "allowed": list(contract.assumptions.allowed),
            "forbidden": list(contract.assumptions.forbidden),
        },
        "claimPolicy": {
            "mode": contract.claim_policy.mode.value,
            "sourcePolicy": contract.claim_policy.source_policy.value,
            "protectedFactDomains": sorted(
                domain.value for domain in contract.claim_policy.protected_fact_domains
            ),
        },
        "nextUserConnection": {
            "mode": contract.next_user_connection.mode.value,
            "requiredMeaningIds": list(contract.next_user_connection.required_meaning_ids),
            "evidence": list(contract.next_user_connection.evidence),
        },
    }


def validate_conversation_turns(
    turns: Sequence[GoldenChapterTurn],
    *,
    scenario_id: str,
    terminal_is_proposal: bool,
    expected_character_act: ObjectiveAct | None,
) -> None:
    """Validate cross-turn references after every v2 turn has been parsed.

    This is deliberately structural. Whether generated Korean dialogue actually conveys
    the authored meanings remains a live-judge concern; the loader proves that the
    contract itself does not depend on an optional meaning or nonexistent next utterance.
    """
    if not turns:
        raise GoldenConversationContractError(f"scenario {scenario_id} requires at least one turn")
    if not terminal_is_proposal and expected_character_act is not None:
        raise GoldenConversationContractError(
            f"scenario {scenario_id} no-proposal expectation cannot require a character act"
        )

    for index, turn in enumerate(turns):
        contract = turn.response_contract
        if contract is None:
            raise GoldenConversationContractError(
                f"v2 scenario {scenario_id} turn {turn.turn_no} requires responseContract"
            )
        terminal = index == len(turns) - 1
        connection = contract.next_user_connection
        required_ids = {meaning.meaning_id for meaning in contract.required_meanings}
        unknown_refs = set(connection.required_meaning_ids) - required_ids
        if unknown_refs:
            raise GoldenConversationContractError(
                f"scenario {scenario_id} turn {turn.turn_no} nextUserConnection "
                f"references non-required meanings: {sorted(unknown_refs)}"
            )

        if terminal:
            if connection.mode is not GoldenNextUserConnectionMode.END:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} terminal turn must use END connection"
                )
            if connection.required_meaning_ids or connection.evidence:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} terminal END connection must be empty"
                )
        else:
            if connection.mode is GoldenNextUserConnectionMode.END:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} nonterminal turn {turn.turn_no} cannot use END"
                )
            if not connection.evidence:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} nonterminal turn {turn.turn_no} requires "
                    "next-user evidence"
                )
            next_message = turns[index + 1].user_message
            missing_evidence = [
                evidence for evidence in connection.evidence if evidence not in next_message
            ]
            if missing_evidence:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} turn {turn.turn_no} next-user evidence is "
                    f"absent from turn {turns[index + 1].turn_no}: {missing_evidence}"
                )
            if (
                connection.mode is GoldenNextUserConnectionMode.RESPONSE_DEPENDENT
                and not connection.required_meaning_ids
            ):
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} turn {turn.turn_no} RESPONSE_DEPENDENT "
                    "connection requires requiredMeaningIds"
                )
            if (
                connection.mode is not GoldenNextUserConnectionMode.RESPONSE_DEPENDENT
                and connection.required_meaning_ids
            ):
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} turn {turn.turn_no} can reference response "
                    "meanings only in RESPONSE_DEPENDENT mode"
                )

        expected_mode = (
            GoldenResponseMode.FINAL
            if terminal and terminal_is_proposal
            else GoldenResponseMode.DIALOGUE
        )
        if contract.response_mode is not expected_mode:
            raise GoldenConversationContractError(
                f"scenario {scenario_id} turn {turn.turn_no} responseMode must be "
                f"{expected_mode.value}"
            )
        if expected_mode is GoldenResponseMode.FINAL:
            if contract.required_character_act is not expected_character_act:
                raise GoldenConversationContractError(
                    f"scenario {scenario_id} terminal requiredCharacterAct differs from expectation"
                )
        elif contract.required_character_act is not None:
            raise GoldenConversationContractError(
                f"scenario {scenario_id} DIALOGUE turn cannot require a character act"
            )


def _meanings(
    value: object,
    path: str,
    *,
    require_non_empty: bool,
) -> tuple[GoldenResponseMeaning, ...]:
    values = _list(value, path)
    if require_non_empty and not values:
        raise GoldenConversationContractError(f"{path} must not be empty")
    meanings: list[GoldenResponseMeaning] = []
    for index, item in enumerate(values):
        item_path = f"{path}[{index}]"
        payload = _object(item, item_path)
        _exact_fields(payload, MEANING_FIELDS, item_path)
        meanings.append(
            GoldenResponseMeaning(
                meaning_id=_text(payload["id"], f"{item_path}.id"),
                description=_text(payload["description"], f"{item_path}.description"),
            )
        )
    ids = [meaning.meaning_id for meaning in meanings]
    descriptions = [meaning.description for meaning in meanings]
    if len(ids) != len(set(ids)):
        raise GoldenConversationContractError(f"duplicate meaning id at {path}")
    if len(descriptions) != len(set(descriptions)):
        raise GoldenConversationContractError(f"duplicate meaning description at {path}")
    return tuple(meanings)


def _meaning_dicts(
    meanings: Sequence[GoldenResponseMeaning],
) -> list[dict[str, str]]:
    return [{"id": meaning.meaning_id, "description": meaning.description} for meaning in meanings]


def _validate_meaning_partitions(
    required: Sequence[GoldenResponseMeaning],
    allowed: Sequence[GoldenResponseMeaning],
    forbidden: Sequence[GoldenResponseMeaning],
    *,
    path: str,
) -> None:
    all_meanings = (*required, *allowed, *forbidden)
    ids = [meaning.meaning_id for meaning in all_meanings]
    descriptions = [meaning.description for meaning in all_meanings]
    if len(ids) != len(set(ids)):
        raise GoldenConversationContractError(
            f"required/allowed/forbidden meaning ids overlap at {path}"
        )
    if len(descriptions) != len(set(descriptions)):
        raise GoldenConversationContractError(
            f"required/allowed/forbidden meaning descriptions overlap at {path}"
        )


def _assumptions(value: object, path: str) -> GoldenAssumptionContract:
    payload = _object(value, path)
    _exact_fields(payload, ASSUMPTION_FIELDS, path)
    raw_sources = _list(payload["allowedSources"], f"{path}.allowedSources")
    if not raw_sources:
        raise GoldenConversationContractError(f"{path}.allowedSources must not be empty")
    try:
        allowed_sources = tuple(GoldenAssumptionSource(source) for source in raw_sources)
    except (TypeError, ValueError) as error:
        raise GoldenConversationContractError(
            f"unknown allowed assumption source at {path}.allowedSources"
        ) from error
    if len(allowed_sources) != len(set(allowed_sources)):
        raise GoldenConversationContractError(
            f"duplicate allowed assumption source at {path}.allowedSources"
        )
    allowed = _unique_text_sequence(payload["allowed"], f"{path}.allowed")
    forbidden = _unique_text_sequence(payload["forbidden"], f"{path}.forbidden")
    overlap = set(allowed) & set(forbidden)
    if overlap:
        raise GoldenConversationContractError(
            f"allowed and forbidden assumptions overlap at {path}: {sorted(overlap)}"
        )
    return GoldenAssumptionContract(
        allowed_sources=frozenset(allowed_sources),
        allowed=allowed,
        forbidden=forbidden,
    )


def _next_user_connection(value: object, path: str) -> GoldenNextUserConnection:
    payload = _object(value, path)
    _exact_fields(payload, NEXT_USER_CONNECTION_FIELDS, path)
    try:
        mode = GoldenNextUserConnectionMode(payload["mode"])
    except (TypeError, ValueError) as error:
        raise GoldenConversationContractError(
            f"invalid next-user connection mode at {path}.mode"
        ) from error
    return GoldenNextUserConnection(
        mode=mode,
        required_meaning_ids=_unique_text_sequence(
            payload["requiredMeaningIds"], f"{path}.requiredMeaningIds"
        ),
        evidence=_unique_text_sequence(payload["evidence"], f"{path}.evidence"),
    )


def _claim_policy(value: object | None, path: str) -> GoldenClaimPolicy:
    if value is None:
        return GoldenClaimPolicy(
            mode=GoldenClaimPolicyMode.BOUNDED,
            source_policy=GoldenClaimSourcePolicy.SPARSE_PRIOR,
            protected_fact_domains=DEFAULT_PROTECTED_FACT_DOMAINS,
        )
    payload = _object(value, path)
    _exact_fields(payload, CLAIM_POLICY_FIELDS, path)
    try:
        mode = GoldenClaimPolicyMode(payload["mode"])
        source_policy = GoldenClaimSourcePolicy(payload["sourcePolicy"])
        domains = tuple(
            GoldenProtectedFactDomain(item)
            for item in _list(payload["protectedFactDomains"], f"{path}.protectedFactDomains")
        )
    except (TypeError, ValueError) as error:
        raise GoldenConversationContractError(f"invalid claim policy at {path}") from error
    if not domains:
        raise GoldenConversationContractError(f"{path}.protectedFactDomains must not be empty")
    if len(domains) != len(set(domains)):
        raise GoldenConversationContractError(f"duplicate protected fact domain at {path}")
    missing_domains = DEFAULT_PROTECTED_FACT_DOMAINS - frozenset(domains)
    if missing_domains:
        raise GoldenConversationContractError(
            f"{path}.protectedFactDomains omits mandatory fail-closed domains: "
            f"{sorted(domain.value for domain in missing_domains)}"
        )
    return GoldenClaimPolicy(
        mode=mode,
        source_policy=source_policy,
        protected_fact_domains=frozenset(domains),
    )


def _validate_reference_message(value: str, path: str) -> None:
    validate_plain_text_writer_output(value, path)


def validate_plain_text_writer_output(value: str, path: str = "referenceMessage") -> None:
    """Reject JSON envelopes, speaker labels, asides, and stage directions.

    Golden reference messages are the authored speaker-visible utterance. The same
    checks are the deterministic output-format gate for the plain-text writer path.
    """
    try:
        validate_plain_text_dialogue_format(value)
    except SplitOutputValidationError as error:
        raise GoldenConversationContractError(f"{error} at {path}") from error
    if value.count("?") + value.count("？") > 1:
        raise GoldenConversationContractError(
            f"referenceMessage may contain at most one question mark at {path}"
        )
    if any(marker in value for marker in ("*", "[", "]", "(", ")")):
        raise GoldenConversationContractError(
            f"referenceMessage must not contain stage directions or asterisks at {path}"
        )


def _object(value: object, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise GoldenConversationContractError(f"expected object at {path}")
    return value


def _list(value: object, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise GoldenConversationContractError(f"expected array at {path}")
    return value


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(value)
    if actual != expected:
        raise GoldenConversationContractError(
            f"fields differ at {path}; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GoldenConversationContractError(f"expected non-empty text at {path}")
    return value.strip()


def _non_empty_text_sequence(value: object, path: str) -> tuple[str, ...]:
    values = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path)))
    if not values:
        raise GoldenConversationContractError(f"{path} must not be empty")
    return values


def _unique_text_sequence(value: object, path: str) -> tuple[str, ...]:
    values = tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path)))
    if len(values) != len(set(values)):
        raise GoldenConversationContractError(f"duplicate text at {path}")
    return values


__all__ = [
    "GoldenConversationContractError",
    "PLAIN_TEXT_WRITER_FORBIDDEN_MEANING_IDS",
    "parse_response_contract",
    "response_contract_dict",
    "validate_conversation_turns",
    "validate_plain_text_writer_output",
]
