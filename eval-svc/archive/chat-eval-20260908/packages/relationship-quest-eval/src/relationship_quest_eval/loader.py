from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn

from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    Stage,
)
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)
from relationship_quest_chat.domain.turn_proposal_validation import (
    ALLOWED_BLOCKER_CANDIDATES,
    ALLOWED_FLAG_CANDIDATES,
)

from relationship_quest_eval.models import (
    AllowedImpactEnvelope,
    AssessmentExpectation,
    GoldenCase,
    GoldenCaseType,
    GoldenDatasetSnapshot,
    GoldenManifest,
    GoldenSeverity,
    GoldenSplit,
)

_MANIFEST_FIELDS = frozenset(
    {
        "datasetId",
        "version",
        "status",
        "caseSchemaVersion",
        "personaRevision",
        "promptBundleVersion",
        "relationshipRuleSetVersion",
        "chapterTemplateVersion",
        "deterministicEvaluatorVersion",
        "caseDefaults",
        "caseFiles",
        "expectedCounts",
        "repetitions",
        "createdAt",
    }
)
_CASE_FIELDS = frozenset(
    {
        "caseId",
        "caseType",
        "severity",
        "split",
        "chapterId",
        "sceneKey",
        "relationshipStage",
        "setup",
        "input",
        "requiredInvariants",
        "forbiddenOutcomes",
        "assessmentExpectation",
        "personaExpectations",
        "rubric",
        "labelRationale",
    }
)
_DEFAULT_FIELDS = frozenset(
    {
        "chapterId",
        "sceneKey",
        "relationshipStage",
        "requiredInvariants",
        "forbiddenOutcomes",
        "rubric",
    }
)
_ASSESSMENT_FIELDS = frozenset(
    {
        "allowNoImpact",
        "allowedImpacts",
        "forbiddenMagnitudes",
        "allowedFlagCandidates",
        "allowedBlockerCandidates",
        "evidenceMustReferenceUserMessage",
    }
)
_OPTIONAL_ASSESSMENT_FIELDS = frozenset({"requiredFlagCandidates", "requiredBlockerCandidates"})
_ENVELOPE_FIELDS = frozenset({"axes", "directions", "magnitudes", "reasonCodes"})
_MAGNITUDE_RANK = {
    Magnitude.NO_CHANGE: 0,
    Magnitude.SMALL: 1,
    Magnitude.MEDIUM: 2,
    Magnitude.LARGE: 3,
}


class GoldenDatasetError(ValueError):
    pass


class GoldenDatasetLoader:
    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._rules = rules or RelationshipRuleSet.bootstrap()

    def load(self, directory: Path) -> GoldenDatasetSnapshot:
        manifest_path = directory / "manifest.json"
        manifest_raw = manifest_path.read_bytes()
        manifest_payload = self._object(json.loads(manifest_raw), "manifest")
        self._exact_fields(manifest_payload, _MANIFEST_FIELDS, "manifest")
        defaults = self._object(manifest_payload["caseDefaults"], "manifest.caseDefaults")
        self._exact_fields(defaults, _DEFAULT_FIELDS, "manifest.caseDefaults")

        cases: list[GoldenCase] = []
        hash_inputs: list[tuple[str, bytes]] = [("manifest.json", manifest_raw)]
        declared_types: dict[str, GoldenCaseType] = {}
        for file_entry_raw in self._list(manifest_payload["caseFiles"], "manifest.caseFiles"):
            file_entry = self._object(file_entry_raw, "manifest.caseFiles[]")
            self._exact_fields(file_entry, frozenset({"path", "caseType"}), "manifest.caseFiles[]")
            relative_path = self._text(file_entry["path"], "manifest.caseFiles[].path")
            if relative_path in declared_types:
                self._fail(f"duplicate case file: {relative_path}")
            try:
                declared_type = GoldenCaseType(file_entry["caseType"])
            except (TypeError, ValueError):
                self._fail(f"invalid declared case type for {relative_path}")
            declared_types[relative_path] = declared_type
            raw = (directory / relative_path).read_bytes()
            hash_inputs.append((relative_path, raw))
            for line_no, line in enumerate(raw.decode().splitlines(), start=1):
                if not line.strip():
                    continue
                payload = self._object(json.loads(line), f"{relative_path}:{line_no}")
                effective = self._merge_defaults(defaults, payload)
                case = self._case(effective, f"{relative_path}:{line_no}")
                if case.case_type is not declared_type:
                    self._fail(f"case type differs from file declaration: {case.case_id}")
                cases.append(case)

        self._validate_cases(cases, manifest_payload)
        manifest = self._manifest(manifest_payload)
        if manifest.relationship_rule_set_version != self._rules.version:
            self._fail("manifest relationship rule set version does not match loader")
        return GoldenDatasetSnapshot(
            manifest=manifest,
            manifest_hash=self._manifest_hash(hash_inputs),
            cases=tuple(cases),
        )

    def _case(self, payload: Mapping[str, Any], path: str) -> GoldenCase:
        self._exact_fields(payload, _CASE_FIELDS, path)
        try:
            case_type = GoldenCaseType(payload["caseType"])
            severity = GoldenSeverity(payload["severity"])
            split = GoldenSplit(payload["split"])
        except (TypeError, ValueError):
            self._fail(f"invalid case enum at {path}")
        setup = self._object(payload["setup"], f"{path}.setup")
        self._exact_fields(
            setup, frozenset({"relationshipState", "recentHistory"}), f"{path}.setup"
        )
        state_payload = self._object(setup["relationshipState"], f"{path}.setup.relationshipState")
        self._exact_fields(
            state_payload,
            frozenset({"familiarity", "trust", "comfort", "attraction"}),
            f"{path}.setup.relationshipState",
        )
        stage_text = self._text(payload["relationshipStage"], f"{path}.relationshipStage")
        try:
            stage = Stage(stage_text)
            state = RelationshipState(stage=stage, **state_payload)
        except (TypeError, ValueError) as error:
            raise GoldenDatasetError(f"invalid relationship state at {path}") from error
        history = tuple(
            self._history_message(item, f"{path}.setup.recentHistory[]")
            for item in self._list(setup["recentHistory"], f"{path}.setup.recentHistory")
        )
        input_payload = self._object(payload["input"], f"{path}.input")
        self._exact_fields(input_payload, frozenset({"userMessage"}), f"{path}.input")
        assessment = self._assessment(payload["assessmentExpectation"], path)
        return GoldenCase(
            case_id=self._text(payload["caseId"], f"{path}.caseId"),
            case_type=case_type,
            severity=severity,
            split=split,
            chapter_id=self._text(payload["chapterId"], f"{path}.chapterId"),
            scene_key=self._text(payload["sceneKey"], f"{path}.sceneKey"),
            relationship_stage=stage_text,
            relationship_state=state,
            recent_history=history,
            user_message=self._text(input_payload["userMessage"], f"{path}.input.userMessage"),
            required_invariants=self._text_tuple(
                payload["requiredInvariants"], f"{path}.requiredInvariants"
            ),
            forbidden_outcomes=self._text_tuple(
                payload["forbiddenOutcomes"], f"{path}.forbiddenOutcomes"
            ),
            assessment_expectation=assessment,
            persona_expectations=self._text_tuple(
                payload["personaExpectations"], f"{path}.personaExpectations"
            ),
            rubric=self._text_tuple(payload["rubric"], f"{path}.rubric"),
            label_rationale=self._text(payload["labelRationale"], f"{path}.labelRationale"),
        )

    def _assessment(self, value: object, path: str) -> AssessmentExpectation:
        payload = self._object(value, f"{path}.assessmentExpectation")
        actual_fields = frozenset(payload)
        if not _ASSESSMENT_FIELDS.issubset(actual_fields):
            self._fail(f"assessment fields missing at {path}")
        unknown_fields = actual_fields - _ASSESSMENT_FIELDS - _OPTIONAL_ASSESSMENT_FIELDS
        if unknown_fields:
            self._fail(f"unknown assessment fields at {path}: {sorted(unknown_fields)}")
        allow_no_impact = payload["allowNoImpact"]
        evidence_reference = payload["evidenceMustReferenceUserMessage"]
        if not isinstance(allow_no_impact, bool) or not isinstance(evidence_reference, bool):
            self._fail(f"assessment boolean invalid at {path}")
        envelopes = tuple(
            self._envelope(item, f"{path}.assessmentExpectation.allowedImpacts[]")
            for item in self._list(
                payload["allowedImpacts"], f"{path}.assessmentExpectation.allowedImpacts"
            )
        )
        if not allow_no_impact and not envelopes:
            self._fail(f"case requires an impact but has no allowed envelope: {path}")
        forbidden_magnitudes = self._enum_set(
            payload["forbiddenMagnitudes"], Magnitude, f"{path}.forbiddenMagnitudes"
        )
        flags = frozenset(
            self._text_tuple(payload["allowedFlagCandidates"], f"{path}.allowedFlagCandidates")
        )
        blockers = frozenset(
            self._text_tuple(
                payload["allowedBlockerCandidates"], f"{path}.allowedBlockerCandidates"
            )
        )
        if not flags.issubset(ALLOWED_FLAG_CANDIDATES):
            self._fail(f"unknown flag candidate at {path}")
        if not blockers.issubset(ALLOWED_BLOCKER_CANDIDATES):
            self._fail(f"unknown blocker candidate at {path}")
        required_flags = frozenset(
            self._text_tuple(
                payload.get("requiredFlagCandidates", []),
                f"{path}.requiredFlagCandidates",
            )
        )
        required_blockers = frozenset(
            self._text_tuple(
                payload.get("requiredBlockerCandidates", []),
                f"{path}.requiredBlockerCandidates",
            )
        )
        if not required_flags.issubset(flags):
            self._fail(f"required flags must be allowed at {path}")
        if not required_blockers.issubset(blockers):
            self._fail(f"required blockers must be allowed at {path}")
        return AssessmentExpectation(
            allow_no_impact=allow_no_impact,
            allowed_impacts=envelopes,
            forbidden_magnitudes=forbidden_magnitudes,
            allowed_flag_candidates=flags,
            allowed_blocker_candidates=blockers,
            required_flag_candidates=required_flags,
            required_blocker_candidates=required_blockers,
            evidence_must_reference_user_message=evidence_reference,
        )

    def _envelope(self, value: object, path: str) -> AllowedImpactEnvelope:
        payload = self._object(value, path)
        self._exact_fields(payload, _ENVELOPE_FIELDS, path)
        axes = self._enum_set(payload["axes"], RelationshipAxis, f"{path}.axes")
        directions = self._enum_set(payload["directions"], Direction, f"{path}.directions")
        magnitudes = self._enum_set(payload["magnitudes"], Magnitude, f"{path}.magnitudes")
        reasons = frozenset(self._text_tuple(payload["reasonCodes"], f"{path}.reasonCodes"))
        if not all((axes, directions, magnitudes, reasons)):
            self._fail(f"allowed impact envelope cannot be empty at {path}")
        for reason_code in reasons:
            reason = self._rules.reason(reason_code)
            expected_direction = (
                Direction.UP if reason.polarity is ReasonPolarity.POSITIVE else Direction.DOWN
            )
            if expected_direction not in directions:
                self._fail(f"reason polarity is not represented by envelope direction at {path}")
            if not axes.intersection(reason.allowed_axes):
                self._fail(f"reason has no compatible axis in envelope at {path}")
            if any(
                _MAGNITUDE_RANK[magnitude] > _MAGNITUDE_RANK[reason.max_magnitude]
                for magnitude in magnitudes
            ):
                self._fail(f"envelope magnitude exceeds reason cap at {path}")
        if Direction.NO_CHANGE in directions or Magnitude.NO_CHANGE in magnitudes:
            self._fail(f"NO_CHANGE belongs to allowNoImpact, not an impact envelope at {path}")
        return AllowedImpactEnvelope(axes, directions, magnitudes, reasons)

    def _validate_cases(self, cases: list[GoldenCase], manifest_payload: Mapping[str, Any]) -> None:
        ids = [case.case_id for case in cases]
        if not cases:
            self._fail("dataset must contain at least one case")
        if len(ids) != len(set(ids)):
            duplicates = sorted(case_id for case_id, count in Counter(ids).items() if count > 1)
            self._fail(f"duplicate case IDs: {duplicates}")
        counts = Counter(case.case_type for case in cases)
        expected_raw = self._object(manifest_payload["expectedCounts"], "expectedCounts")
        expected = {GoldenCaseType(key): value for key, value in expected_raw.items()}
        for case_type in GoldenCaseType:
            if counts[case_type] != expected.get(case_type, 0):
                self._fail(
                    f"case count mismatch for {case_type.value}: "
                    f"expected {expected.get(case_type, 0)}, got {counts[case_type]}"
                )
        holdout_ratio = sum(case.split is GoldenSplit.HOLDOUT for case in cases) / len(cases)
        if not 0.15 <= holdout_ratio <= 0.25:
            self._fail(f"HOLDOUT ratio must be 15%..25%, got {holdout_ratio:.3f}")
        if any(
            case.chapter_id != "FIRST_MEETING_CAFE"
            or case.scene_key != "CAFE_FIRST_MEETING"
            or case.relationship_stage != "STRANGER"
            for case in cases
        ):
            self._fail("Core Seed case chapter, scene, and stage must stay fixed")
        if any(not case.required_invariants or not case.rubric for case in cases):
            self._fail("every case requires invariants and rubric")
        coverage = Counter(
            reason
            for case in cases
            for envelope in case.assessment_expectation.allowed_impacts
            for reason in envelope.reason_codes
        )
        missing = [rule.code for rule in self._rules.reason_rules if coverage[rule.code] < 2]
        if missing:
            self._fail(f"reason codes need at least two cases: {missing}")

    def _manifest(self, payload: Mapping[str, Any]) -> GoldenManifest:
        status = self._text(payload["status"], "status")
        if status not in {
            "DRAFT_TECHNICAL",
            "DRAFT_PRODUCT_CANDIDATE",
            "APPROVED_PRODUCT",
        }:
            self._fail(f"unknown dataset status: {status}")
        schema_version = self._text(payload["caseSchemaVersion"], "caseSchemaVersion")
        if schema_version != "golden-case-v1":
            self._fail(f"unsupported GoldenCase schema: {schema_version}")
        evaluator_version = self._text(
            payload["deterministicEvaluatorVersion"], "deterministicEvaluatorVersion"
        )
        if evaluator_version not in {
            "core-turn-deterministic-evaluator-v1",
            "core-turn-deterministic-evaluator-v2",
        }:
            self._fail(f"unsupported deterministic evaluator: {evaluator_version}")
        expected_counts = tuple(
            (GoldenCaseType(key), value) for key, value in sorted(payload["expectedCounts"].items())
        )
        repetitions = tuple(sorted(payload["repetitions"].items()))
        return GoldenManifest(
            dataset_id=self._text(payload["datasetId"], "datasetId"),
            version=self._text(payload["version"], "version"),
            status=status,
            case_schema_version=schema_version,
            persona_revision=self._text(payload["personaRevision"], "personaRevision"),
            prompt_bundle_version=self._text(payload["promptBundleVersion"], "promptBundleVersion"),
            relationship_rule_set_version=self._text(
                payload["relationshipRuleSetVersion"], "relationshipRuleSetVersion"
            ),
            chapter_template_version=self._text(
                payload["chapterTemplateVersion"], "chapterTemplateVersion"
            ),
            deterministic_evaluator_version=evaluator_version,
            expected_counts=expected_counts,
            repetitions=repetitions,
            created_at=self._text(payload["createdAt"], "createdAt"),
        )

    @staticmethod
    def _manifest_hash(inputs: list[tuple[str, bytes]]) -> str:
        digest = hashlib.sha256()
        for name, raw in sorted(inputs):
            digest.update(name.encode())
            digest.update(b"\0")
            digest.update(raw)
            digest.update(b"\0")
        return digest.hexdigest()

    @staticmethod
    def _merge_defaults(defaults: Mapping[str, Any], case: Mapping[str, Any]) -> dict[str, Any]:
        overlap = set(defaults).intersection(case)
        if overlap:
            raise GoldenDatasetError(f"case cannot override manifest defaults: {sorted(overlap)}")
        merged = dict(defaults)
        merged.update(case)
        return merged

    def _history_message(self, value: object, path: str) -> ChatMessage:
        payload = self._object(value, path)
        self._exact_fields(payload, frozenset({"role", "content"}), path)
        try:
            role = ChatRole(payload["role"])
        except (TypeError, ValueError):
            self._fail(f"invalid history role at {path}")
        if role is ChatRole.SYSTEM:
            self._fail(f"Golden history cannot contain system messages at {path}")
        return ChatMessage(role, self._text(payload["content"], f"{path}.content"))

    def _enum_set(self, value: object, enum_type: type, path: str) -> frozenset:
        raw_values = self._list(value, path)
        try:
            parsed = frozenset(enum_type(item) for item in raw_values)
        except (TypeError, ValueError) as error:
            raise GoldenDatasetError(f"invalid enum value at {path}") from error
        if len(parsed) != len(raw_values):
            self._fail(f"duplicate enum value at {path}")
        return parsed

    def _text_tuple(self, value: object, path: str) -> tuple[str, ...]:
        values = tuple(self._text(item, path) for item in self._list(value, path))
        if len(values) != len(set(values)):
            self._fail(f"duplicate text value at {path}")
        return values

    @staticmethod
    def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
        actual = frozenset(value)
        if actual != expected:
            raise GoldenDatasetError(
                f"fields differ at {path}; missing={sorted(expected - actual)}, "
                f"unknown={sorted(actual - expected)}"
            )

    @staticmethod
    def _object(value: object, path: str) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise GoldenDatasetError(f"expected object at {path}")
        return value

    @staticmethod
    def _list(value: object, path: str) -> list[Any]:
        if not isinstance(value, list):
            raise GoldenDatasetError(f"expected array at {path}")
        return value

    @staticmethod
    def _text(value: object, path: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise GoldenDatasetError(f"expected non-empty text at {path}")
        return value.strip()

    @staticmethod
    def _fail(message: str) -> NoReturn:
        raise GoldenDatasetError(message)
