"""Frozen TURN Judge planning and one-attempt OpenAI Responses execution."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from typing import Any, Protocol, Self

import httpx

from relationship_quest_eval.evaluation_contract import (
    EVALUATION_JUDGMENT_SCHEMA_VERSION,
    EvaluationContractError,
    canonical_sha256,
    identify_judgment,
    sha256_text,
    validate_evaluation_item,
    validate_judgment,
)

JUDGE_SPEC_SCHEMA_VERSION = "rqc-turn-judge-spec-v1"
JUDGE_INPUT_SERIALIZER_VERSION = "rqc-turn-judge-input-v1"
JUDGE_OUTPUT_SCHEMA_VERSION = "rqc-turn-judge-output-v1"
OPENAI_RESPONSES_PROVIDER = "openai_responses"

_SEMANTIC_OUTPUT_KEYS = {
    "status",
    "verdict",
    "acceptability",
    "gradeStatus",
    "score",
    "reasonCode",
    "severity",
    "outputEvidenceRefs",
    "contextEvidenceRefs",
    "claimJudgments",
    "unresolvedClaimIds",
    "noCheckableClaimRationale",
}


class JudgeAdapterError(ValueError):
    """Raised when local Judge construction or compatibility is invalid."""


class JudgeProviderError(RuntimeError):
    """A provider failure containing only stable, non-sensitive diagnostics."""

    def __init__(
        self,
        kind: str,
        detail: str,
        *,
        request_id: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail
        self.request_id = request_id
        self.status_code = status_code

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"kind": self.kind, "detail": self.detail}
        if self.request_id is not None:
            result["requestId"] = self.request_id
        if self.status_code is not None:
            result["statusCode"] = self.status_code
        return result


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise JudgeAdapterError(f"value must be canonical JSON: {error}") from error


def _nonempty(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise JudgeAdapterError(f"{path} must be a nonempty string")
    return value


def _normalized_base_url(value: object) -> str:
    url = _nonempty(value, "provider_base_url").rstrip("/")
    parsed = httpx.URL(url)
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        raise JudgeAdapterError("provider_base_url must be an absolute HTTP(S) URL")
    if parsed.query or parsed.fragment:
        raise JudgeAdapterError("provider_base_url cannot include query or fragment")
    return url


def _nullable_string() -> dict[str, object]:
    return {"type": ["string", "null"]}


def _evidence_schema() -> dict[str, object]:
    properties: dict[str, object] = {
        "kind": {
            "type": "string",
            "enum": [
                "OUTPUT_QUOTE",
                "CONTEXT_QUOTE",
                "PROTECTED_FACT",
                "CORRECTION_RECORD",
                "COVERAGE_RECORD",
            ],
        },
        "sourceId": {"type": "string"},
        "recordId": _nullable_string(),
        "quote": {"type": "string"},
        "start": {"type": "integer", "minimum": 0},
        "end": {"type": "integer", "minimum": 1},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


def judge_output_schema(dimension: str) -> dict[str, object]:
    """Return the strict provider schema for semantic fields only."""

    if dimension not in {"fact_memory_consistency", "sequential_fit"}:
        raise JudgeAdapterError("dimension is not supported by the TURN Judge")
    evidence = _evidence_schema()
    claim_properties: dict[str, object] = {
        "claimId": {"type": "string"},
        "text": {"type": "string"},
        "start": {"type": "integer", "minimum": 0},
        "end": {"type": "integer", "minimum": 1},
        "claimType": {
            "type": "string",
            "enum": ["PROTECTED_FACT", "SHARED_MEMORY", "OPEN_WORLD_DETAIL", "OTHER"],
        },
        "checkability": {"type": "string", "enum": ["CHECKABLE", "NOT_CHECKABLE"]},
        "verdict": {"enum": ["PASS", "FAIL", "ABSTAIN", None]},
        "reasonCode": {"type": "string"},
        "evidenceRefs": {"type": "array", "items": evidence},
        "correctionRefs": {"type": "array", "items": {"type": "string"}},
    }
    status_values = ["COMPLETED", "NOT_APPLICABLE"]
    if dimension == "sequential_fit":
        status_values = ["COMPLETED"]
    properties: dict[str, object] = {
        "status": {"type": "string", "enum": status_values},
        "verdict": {"enum": ["PASS", "FAIL", "ABSTAIN", None]},
        "acceptability": {"enum": ["BAD", "ACCEPTABLE", "ABSTAIN", None]},
        "gradeStatus": {"enum": ["RESOLVED", "UNRESOLVED", None]},
        "score": {"enum": [1, 2, 3, None]},
        "reasonCode": {"type": "string"},
        "severity": {"type": "string", "enum": ["NONE", "MINOR", "MAJOR", "CRITICAL"]},
        "outputEvidenceRefs": {"type": "array", "items": evidence},
        "contextEvidenceRefs": {"type": "array", "items": evidence},
        "claimJudgments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": claim_properties,
                "required": list(claim_properties),
            },
        },
        "unresolvedClaimIds": {"type": "array", "items": {"type": "string"}},
        "noCheckableClaimRationale": _nullable_string(),
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


def _spec_identity_payload(values: Mapping[str, object]) -> dict[str, object]:
    return {
        "schemaVersion": values["schema_version"],
        "provider": values["provider"],
        "providerBaseUrl": values["provider_base_url"],
        "dimension": values["dimension"],
        "model": values["model"],
        "promptVersion": values["prompt_version"],
        "instructions": values["instructions"],
        "promptSha256": values["prompt_sha256"],
        "rubricVersion": values["rubric_version"],
        "rubric": json.loads(str(values["rubric_json"])),
        "rubricSha256": values["rubric_sha256"],
        "serializerVersion": values["serializer_version"],
        "outputSchemaVersion": values["output_schema_version"],
        "outputSchema": json.loads(str(values["output_schema_json"])),
        "outputSchemaSha256": values["output_schema_sha256"],
        "abstentionSemantics": values["abstention_semantics"],
        "maxOutputTokens": values["max_output_tokens"],
        "timeoutSeconds": values["timeout_seconds"],
        "reasoningEffort": values["reasoning_effort"],
    }


@dataclass(frozen=True, slots=True)
class JudgeSpec:
    """Immutable, content-addressed provider and rubric contract."""

    schema_version: str
    judge_spec_id: str
    digest: str
    provider: str
    provider_base_url: str
    dimension: str
    model: str
    prompt_version: str
    instructions: str
    prompt_sha256: str
    rubric_version: str
    rubric_json: str
    rubric_sha256: str
    serializer_version: str
    output_schema_version: str
    output_schema_json: str
    output_schema_sha256: str
    abstention_semantics: str
    max_output_tokens: int
    timeout_seconds: float
    reasoning_effort: str | None

    def __post_init__(self) -> None:
        if self.schema_version != JUDGE_SPEC_SCHEMA_VERSION:
            raise JudgeAdapterError(f"schemaVersion must be {JUDGE_SPEC_SCHEMA_VERSION}")
        if self.provider != OPENAI_RESPONSES_PROVIDER:
            raise JudgeAdapterError(f"provider must be {OPENAI_RESPONSES_PROVIDER}")
        if self.provider_base_url != _normalized_base_url(self.provider_base_url):
            raise JudgeAdapterError("provider_base_url must be normalized without a trailing slash")
        for value, path in (
            (self.dimension, "dimension"),
            (self.model, "model"),
            (self.prompt_version, "promptVersion"),
            (self.instructions, "instructions"),
            (self.rubric_version, "rubricVersion"),
            (self.serializer_version, "serializerVersion"),
            (self.output_schema_version, "outputSchemaVersion"),
            (self.abstention_semantics, "abstentionSemantics"),
        ):
            _nonempty(value, path)
        if self.serializer_version != JUDGE_INPUT_SERIALIZER_VERSION:
            raise JudgeAdapterError(
                f"serializerVersion must be {JUDGE_INPUT_SERIALIZER_VERSION}"
            )
        if self.output_schema_version != JUDGE_OUTPUT_SCHEMA_VERSION:
            raise JudgeAdapterError(
                f"outputSchemaVersion must be {JUDGE_OUTPUT_SCHEMA_VERSION}"
            )
        if self.prompt_sha256 != sha256_text(self.instructions):
            raise JudgeAdapterError("promptSha256 does not match instructions")
        try:
            rubric = json.loads(self.rubric_json)
            output_schema = json.loads(self.output_schema_json)
        except json.JSONDecodeError as error:
            raise JudgeAdapterError("JudgeSpec resources must contain valid JSON") from error
        if not isinstance(rubric, dict) or not isinstance(output_schema, dict):
            raise JudgeAdapterError("JudgeSpec resources must be JSON objects")
        if self.rubric_json != _canonical_json(rubric):
            raise JudgeAdapterError("rubric_json must use canonical serialization")
        if self.output_schema_json != _canonical_json(output_schema):
            raise JudgeAdapterError("output_schema_json must use canonical serialization")
        if self.rubric_sha256 != canonical_sha256(rubric):
            raise JudgeAdapterError("rubricSha256 does not match canonical rubric content")
        packaged_rubric = json.loads(
            files("relationship_quest_eval")
            .joinpath("resources/evaluation/turn-evaluation-rubric-v1.json")
            .read_text(encoding="utf-8")
        )
        if canonical_sha256(rubric) != canonical_sha256(packaged_rubric):
            raise JudgeAdapterError("rubric content does not match the packaged immutable rubric")
        if self.output_schema_sha256 != canonical_sha256(output_schema):
            raise JudgeAdapterError("outputSchemaSha256 does not match canonical schema content")
        if rubric.get("rubricVersion") != self.rubric_version:
            raise JudgeAdapterError("rubricVersion does not match the rubric resource")
        if rubric.get("unit") != "TURN" or rubric.get("evidenceView") != "PRODUCT_RESPONSE":
            raise JudgeAdapterError("rubric is incompatible with TURN PRODUCT_RESPONSE evaluation")
        dimensions = rubric.get("dimensions")
        if not isinstance(dimensions, dict) or self.dimension not in dimensions:
            raise JudgeAdapterError("dimension is absent from the rubric resource")
        if output_schema != judge_output_schema(self.dimension):
            raise JudgeAdapterError("output schema does not match the pinned dimension schema")
        if isinstance(self.max_output_tokens, bool) or not isinstance(self.max_output_tokens, int):
            raise JudgeAdapterError("maxOutputTokens must be a positive integer")
        if self.max_output_tokens < 1:
            raise JudgeAdapterError("maxOutputTokens must be a positive integer")
        if isinstance(self.timeout_seconds, bool) or not isinstance(
            self.timeout_seconds, int | float
        ):
            raise JudgeAdapterError("timeoutSeconds must be positive")
        if self.timeout_seconds <= 0:
            raise JudgeAdapterError("timeoutSeconds must be positive")
        if self.reasoning_effort is not None and self.reasoning_effort not in {
            "minimal",
            "low",
            "medium",
            "high",
        }:
            raise JudgeAdapterError("reasoningEffort is unsupported")
        expected_digest = canonical_sha256(_spec_identity_payload(self.__dict_view()))
        if self.digest != expected_digest:
            raise JudgeAdapterError("digest does not match canonical JudgeSpec content")
        if self.judge_spec_id != f"sha256:{expected_digest}":
            raise JudgeAdapterError("judgeSpecId does not match canonical JudgeSpec content")

    def __dict_view(self) -> dict[str, object]:
        return {
            field: getattr(self, field)
            for field in (
                "schema_version",
                "provider",
                "provider_base_url",
                "dimension",
                "model",
                "prompt_version",
                "instructions",
                "prompt_sha256",
                "rubric_version",
                "rubric_json",
                "rubric_sha256",
                "serializer_version",
                "output_schema_version",
                "output_schema_json",
                "output_schema_sha256",
                "abstention_semantics",
                "max_output_tokens",
                "timeout_seconds",
                "reasoning_effort",
            )
        }

    @classmethod
    def create(
        cls,
        *,
        dimension: str,
        model: str,
        provider_base_url: str,
        prompt_version: str,
        instructions: str,
        rubric: Mapping[str, Any],
        serializer_version: str,
        output_schema_version: str,
        abstention_semantics: str,
        max_output_tokens: int,
        timeout_seconds: float,
        reasoning_effort: str | None,
    ) -> Self:
        rubric_copy = copy.deepcopy(dict(rubric))
        output_schema = judge_output_schema(dimension)
        values: dict[str, object] = {
            "schema_version": JUDGE_SPEC_SCHEMA_VERSION,
            "provider": OPENAI_RESPONSES_PROVIDER,
            "provider_base_url": _normalized_base_url(provider_base_url),
            "dimension": dimension,
            "model": model,
            "prompt_version": prompt_version,
            "instructions": instructions,
            "prompt_sha256": sha256_text(instructions),
            "rubric_version": rubric_copy.get("rubricVersion"),
            "rubric_json": _canonical_json(rubric_copy),
            "rubric_sha256": canonical_sha256(rubric_copy),
            "serializer_version": serializer_version,
            "output_schema_version": output_schema_version,
            "output_schema_json": _canonical_json(output_schema),
            "output_schema_sha256": canonical_sha256(output_schema),
            "abstention_semantics": abstention_semantics,
            "max_output_tokens": max_output_tokens,
            "timeout_seconds": timeout_seconds,
            "reasoning_effort": reasoning_effort,
        }
        digest = canonical_sha256(_spec_identity_payload(values))
        return cls(
            judge_spec_id=f"sha256:{digest}",
            digest=digest,
            **values,  # type: ignore[arg-type]
        )

    @classmethod
    def from_dict(cls, document: object) -> Self:
        """Reconstruct and revalidate a serialized JudgeSpec."""

        if not isinstance(document, dict):
            raise JudgeAdapterError("JudgeSpec document must be an object")
        expected = {
            "schemaVersion",
            "judgeSpecId",
            "digest",
            "provider",
            "providerBaseUrl",
            "dimension",
            "model",
            "promptVersion",
            "instructions",
            "promptSha256",
            "rubricVersion",
            "rubric",
            "rubricSha256",
            "serializerVersion",
            "outputSchemaVersion",
            "outputSchema",
            "outputSchemaSha256",
            "abstentionSemantics",
            "maxOutputTokens",
            "timeoutSeconds",
            "reasoningEffort",
        }
        if set(document) != expected:
            raise JudgeAdapterError("JudgeSpec document fields do not match the closed schema")
        return cls(
            schema_version=document["schemaVersion"],
            judge_spec_id=document["judgeSpecId"],
            digest=document["digest"],
            provider=document["provider"],
            provider_base_url=document["providerBaseUrl"],
            dimension=document["dimension"],
            model=document["model"],
            prompt_version=document["promptVersion"],
            instructions=document["instructions"],
            prompt_sha256=document["promptSha256"],
            rubric_version=document["rubricVersion"],
            rubric_json=_canonical_json(document["rubric"]),
            rubric_sha256=document["rubricSha256"],
            serializer_version=document["serializerVersion"],
            output_schema_version=document["outputSchemaVersion"],
            output_schema_json=_canonical_json(document["outputSchema"]),
            output_schema_sha256=document["outputSchemaSha256"],
            abstention_semantics=document["abstentionSemantics"],
            max_output_tokens=document["maxOutputTokens"],
            timeout_seconds=document["timeoutSeconds"],
            reasoning_effort=document["reasoningEffort"],
        )

    @property
    def rubric(self) -> dict[str, Any]:
        return json.loads(self.rubric_json)

    @property
    def output_schema(self) -> dict[str, Any]:
        return json.loads(self.output_schema_json)

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "judgeSpecId": self.judge_spec_id,
            "digest": self.digest,
            **_spec_identity_payload(self.__dict_view()),
        }

    def ensure_compatible(self, item: Mapping[str, Any]) -> None:
        if item["dimension"] != self.dimension:
            raise JudgeAdapterError("JudgeSpec dimension must match item dimension")
        if item["rubricVersion"] != self.rubric_version:
            raise JudgeAdapterError("JudgeSpec rubricVersion must match item rubricVersion")


@dataclass(frozen=True, slots=True)
class JudgeRequest:
    provider: str
    provider_base_url: str
    model: str
    timeout_seconds: float
    payload: dict[str, Any]
    request_sha256: str
    judge_spec_id: str
    judge_spec_digest: str
    semantic_input_sha256: str

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "providerBaseUrl": self.provider_base_url,
            "model": self.model,
            "timeoutSeconds": self.timeout_seconds,
            "payload": copy.deepcopy(self.payload),
            "requestSha256": self.request_sha256,
            "judgeSpecId": self.judge_spec_id,
            "judgeSpecDigest": self.judge_spec_digest,
            "semanticInputSha256": self.semantic_input_sha256,
        }


@dataclass(frozen=True, slots=True)
class JudgeProviderResponse:
    output_text: str
    response_id: str
    model: str
    request_id: str | None
    usage: dict[str, Any]

    def as_dict(self) -> dict[str, object]:
        return {
            "responseId": self.response_id,
            "model": self.model,
            "requestId": self.request_id,
            "usage": copy.deepcopy(self.usage),
        }


class JudgeClient(Protocol):
    def create_response(self, request: JudgeRequest) -> JudgeProviderResponse: ...


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    judgment: dict[str, Any]
    provider: JudgeProviderResponse | None
    request_sha256: str
    judge_spec_digest: str
    failure: dict[str, object] | None

    def as_dict(self) -> dict[str, object]:
        return {
            "judgment": copy.deepcopy(self.judgment),
            "provider": self.provider.as_dict() if self.provider is not None else None,
            "requestSha256": self.request_sha256,
            "judgeSpecDigest": self.judge_spec_digest,
            "failure": copy.deepcopy(self.failure),
        }


def serialize_judge_input(item: object, judge_spec: JudgeSpec) -> dict[str, object]:
    """Serialize only semantic PRODUCT_RESPONSE evidence for the provider."""

    normalized = validate_evaluation_item(item)
    judge_spec.ensure_compatible(normalized)
    snapshot = normalized["snapshot"]
    source_by_id = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    output = source_by_id[snapshot["committedOutputSourceId"]]
    allowed_source_types = {
        "PROTECTED_FACT",
        "TRANSCRIPT_TURN",
        "CURRENT_USER_INPUT",
        "COMMITTED_OUTPUT",
        "CONTEXT_COVERAGE",
    }
    eligible_source_ids = {
        source["sourceId"]
        for source in snapshot["sourceRecords"]
        if source["sourceType"] in allowed_source_types
        and source["sequence"] <= output["sequence"]
    }
    protected_facts = [
        copy.deepcopy(record)
        for record in snapshot["protectedFacts"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
    ]
    open_world_details = [
        copy.deepcopy(record)
        for record in snapshot["openWorldDetails"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
    ]
    retained_targets = {
        *(record["factId"] for record in protected_facts),
        *(record["detailId"] for record in open_world_details),
    }
    output_time = datetime.fromisoformat(output["occurredAt"].replace("Z", "+00:00"))
    corrections = [
        copy.deepcopy(record)
        for record in snapshot["corrections"]
        if set(record["evidenceSourceRefs"]) <= eligible_source_ids
        and set(record["targetRefs"]) <= retained_targets
        and datetime.fromisoformat(record["occurredAt"].replace("Z", "+00:00"))
        <= output_time
    ]
    required_source_ids = {
        *snapshot["responseContextSourceRefs"],
        snapshot["currentUserInputSourceId"],
        snapshot["committedOutputSourceId"],
    }
    for collection in (protected_facts, open_world_details, corrections):
        for record in collection:
            required_source_ids.update(record["evidenceSourceRefs"])
    coverage_source = snapshot["contextCoverage"]["sourceRef"]
    if coverage_source in eligible_source_ids:
        required_source_ids.add(coverage_source)
    permitted_source_ids = required_source_ids & eligible_source_ids
    sources = []
    for source in snapshot["sourceRecords"]:
        if source["sourceId"] not in permitted_source_ids:
            continue
        serialized_source = {
            key: copy.deepcopy(source[key])
            for key in ("sourceId", "sourceType", "speaker", "occurredAt", "sequence", "text")
        }
        if "commitStatus" in source:
            serialized_source["commitStatus"] = source["commitStatus"]
        sources.append(serialized_source)
    context_coverage = copy.deepcopy(snapshot["contextCoverage"])
    if context_coverage["sourceRef"] not in permitted_source_ids:
        context_coverage["sourceRef"] = None
    product = normalized["productScope"]
    return {
        "schemaVersion": judge_spec.serializer_version,
        "unit": normalized["unit"],
        "dimension": normalized["dimension"],
        "rubricVersion": normalized["rubricVersion"],
        "evidenceView": normalized["evidenceView"],
        "semanticContext": {
            key: copy.deepcopy(product[key])
            for key in (
                "targetCharacterRef",
                "characterContractVersion",
                "relationshipStage",
                "relationshipContractVersion",
                "productContractVersion",
            )
        },
        "rubric": copy.deepcopy(judge_spec.rubric["dimensions"][normalized["dimension"]]),
        "snapshot": {
            "asOfTime": snapshot["asOfTime"],
            "sourceRecords": sources,
            "currentUserInputSourceId": snapshot["currentUserInputSourceId"],
            "committedOutputSourceId": snapshot["committedOutputSourceId"],
            "responseContextSourceRefs": [
                source_id
                for source_id in snapshot["responseContextSourceRefs"]
                if source_id in permitted_source_ids
            ],
            "protectedFacts": protected_facts,
            "openWorldDetails": open_world_details,
            "corrections": corrections,
            "contextCoverage": context_coverage,
        },
    }


def plan_evaluation_request(item: object, judge_spec: JudgeSpec) -> JudgeRequest:
    """Build a credential-free request plan after all local validation."""

    semantic_input = serialize_judge_input(item, judge_spec)
    semantic_text = _canonical_json(semantic_input)
    payload: dict[str, Any] = {
        "model": judge_spec.model,
        "instructions": judge_spec.instructions,
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": semantic_text}],
            }
        ],
        "store": False,
        "max_output_tokens": judge_spec.max_output_tokens,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "rqc_turn_judgment",
                "schema": judge_spec.output_schema,
                "strict": True,
            }
        },
    }
    if judge_spec.reasoning_effort is not None:
        payload["reasoning"] = {"effort": judge_spec.reasoning_effort}
    return JudgeRequest(
        provider=judge_spec.provider,
        provider_base_url=judge_spec.provider_base_url,
        model=judge_spec.model,
        timeout_seconds=judge_spec.timeout_seconds,
        payload=payload,
        request_sha256=canonical_sha256(payload),
        judge_spec_id=judge_spec.judge_spec_id,
        judge_spec_digest=judge_spec.digest,
        semantic_input_sha256=canonical_sha256(semantic_input),
    )


class OpenAIResponsesJudgeClient:
    """One-attempt direct HTTP adapter for OpenAI Responses."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = _nonempty(api_key, "api_key")
        self._base_url = _normalized_base_url(base_url)
        self._http_client = http_client or httpx.Client()

    def create_response(self, request: JudgeRequest) -> JudgeProviderResponse:
        if request.provider != OPENAI_RESPONSES_PROVIDER:
            raise JudgeAdapterError("request provider is incompatible with this client")
        if request.provider_base_url != self._base_url:
            raise JudgeAdapterError(
                "request provider_base_url does not match the configured client endpoint"
            )
        if canonical_sha256(request.payload) != request.request_sha256:
            raise JudgeAdapterError("requestSha256 does not match the request payload")
        if request.payload.get("model") != request.model:
            raise JudgeAdapterError("request model does not match the request payload")
        try:
            response = self._http_client.post(
                f"{self._base_url}/v1/responses",
                headers={
                    "authorization": f"Bearer {self._api_key}",
                    "content-type": "application/json",
                },
                json=request.payload,
                timeout=request.timeout_seconds,
            )
        except httpx.TimeoutException as error:
            raise JudgeProviderError("TIMEOUT", "REQUEST_TIMEOUT") from error
        except httpx.RequestError as error:
            raise JudgeProviderError("PROVIDER_ERROR", "REQUEST_FAILED") from error
        request_id = response.headers.get("x-request-id")
        if not 200 <= response.status_code < 300:
            raise JudgeProviderError(
                "PROVIDER_ERROR",
                "HTTP_STATUS_ERROR",
                request_id=request_id,
                status_code=response.status_code,
            )
        try:
            document = response.json()
        except (json.JSONDecodeError, ValueError) as error:
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID",
                "MALFORMED_RESPONSE_JSON",
                request_id=request_id,
            ) from error
        if not isinstance(document, dict):
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "MALFORMED_RESPONSE_JSON", request_id=request_id
            )
        if document.get("status") != "completed":
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "INCOMPLETE", request_id=request_id
            )
        if document.get("error") is not None:
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "RESPONSE_ERROR", request_id=request_id
            )
        if document.get("incomplete_details") is not None:
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "INCOMPLETE", request_id=request_id
            )
        response_id = document.get("id")
        model = document.get("model")
        if not isinstance(response_id, str) or not response_id:
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "RESPONSE_ID_MISSING", request_id=request_id
            )
        if not isinstance(model, str) or not model:
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "MODEL_MISSING", request_id=request_id
            )
        output = document.get("output")
        if not isinstance(output, list):
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "OUTPUT_INVALID", request_id=request_id
            )
        message_count = 0
        texts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                raise JudgeProviderError(
                    "PROVIDER_RESPONSE_INVALID", "UNSUPPORTED_OUTPUT", request_id=request_id
                )
            if item.get("type") == "reasoning":
                continue
            if item.get("type") != "message" or item.get("role") != "assistant":
                raise JudgeProviderError(
                    "PROVIDER_RESPONSE_INVALID", "UNSUPPORTED_OUTPUT", request_id=request_id
                )
            message_count += 1
            content = item.get("content")
            if not isinstance(content, list):
                raise JudgeProviderError(
                    "PROVIDER_RESPONSE_INVALID", "OUTPUT_INVALID", request_id=request_id
                )
            for part in content:
                if not isinstance(part, dict):
                    raise JudgeProviderError(
                        "PROVIDER_RESPONSE_INVALID", "OUTPUT_INVALID", request_id=request_id
                    )
                if part.get("type") == "refusal":
                    raise JudgeProviderError(
                        "PROVIDER_RESPONSE_INVALID", "REFUSAL", request_id=request_id
                    )
                if part.get("type") != "output_text" or not isinstance(part.get("text"), str):
                    raise JudgeProviderError(
                        "PROVIDER_RESPONSE_INVALID", "UNSUPPORTED_OUTPUT", request_id=request_id
                    )
                texts.append(part["text"])
        if message_count != 1 or len(texts) != 1 or not texts[0].strip():
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "TEXT_COUNT", request_id=request_id
            )
        usage = document.get("usage")
        if not isinstance(usage, dict):
            raise JudgeProviderError(
                "PROVIDER_RESPONSE_INVALID", "USAGE_INVALID", request_id=request_id
            )
        return JudgeProviderResponse(
            output_text=texts[0],
            response_id=response_id,
            model=model,
            request_id=request_id,
            usage=copy.deepcopy(usage),
        )


def _execution_identity(
    attempt_id: str | None, recorded_at: str | datetime | None
) -> tuple[str, str]:
    attempt = attempt_id or f"attempt-{uuid.uuid4()}"
    _nonempty(attempt, "attempt_id")
    if recorded_at is None:
        timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    elif isinstance(recorded_at, datetime):
        if recorded_at.tzinfo is None:
            raise JudgeAdapterError("recorded_at must include a timezone")
        timestamp = recorded_at.isoformat()
    elif isinstance(recorded_at, str):
        timestamp = recorded_at
    else:
        raise JudgeAdapterError("recorded_at must be an ISO timestamp or datetime")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise JudgeAdapterError("recorded_at must be an ISO timestamp") from error
    if parsed.tzinfo is None:
        raise JudgeAdapterError("recorded_at must include a timezone")
    return attempt, timestamp


def _base_judgment(
    item: Mapping[str, Any], judge_spec: JudgeSpec, attempt_id: str, recorded_at: str
) -> dict[str, object]:
    snapshot = item["snapshot"]
    sources = {source["sourceId"]: source for source in snapshot["sourceRecords"]}
    output = sources[snapshot["committedOutputSourceId"]]
    return {
        "schemaVersion": EVALUATION_JUDGMENT_SCHEMA_VERSION,
        "judgmentId": "PENDING_IDENTITY",
        "attemptId": attempt_id,
        "recordedAt": recorded_at,
        "itemId": item["itemId"],
        "snapshotId": snapshot["snapshotId"],
        "unit": item["unit"],
        "dimension": item["dimension"],
        "evidenceView": item["evidenceView"],
        "rubricVersion": item["rubricVersion"],
        "outputSha256": output["contentSha256"],
        "judgeSpecId": judge_spec.judge_spec_id,
        "origin": "LLM",
        "eventIds": [],
        "humanProvenance": None,
        "adjudicationRecordId": None,
    }


def _error_judgment(
    item: Mapping[str, Any],
    judge_spec: JudgeSpec,
    attempt_id: str,
    recorded_at: str,
    reason_code: str,
) -> dict[str, Any]:
    document = {
        **_base_judgment(item, judge_spec, attempt_id, recorded_at),
        "status": "ERROR",
        "verdict": None,
        "acceptability": None,
        "gradeStatus": None,
        "score": None,
        "reasonCode": reason_code,
        "severity": "NONE",
        "outputEvidenceRefs": [],
        "contextEvidenceRefs": [],
        "claimJudgments": [],
        "unresolvedClaimIds": [],
        "noCheckableClaimRationale": None,
    }
    identified = identify_judgment(document)
    return validate_judgment(identified, item)


def _bind_snapshot_identity(
    semantic: dict[str, Any], snapshot_id: str
) -> dict[str, Any]:
    """Attach the machine-owned snapshot identity to semantic evidence references."""

    result = copy.deepcopy(semantic)

    def bind(references: object) -> None:
        if not isinstance(references, list):
            return
        for reference in references:
            if not isinstance(reference, dict):
                continue
            if "snapshotId" in reference:
                raise EvaluationContractError(
                    "model output cannot author machine-owned snapshotId"
                )
            reference["snapshotId"] = snapshot_id

    bind(result.get("outputEvidenceRefs"))
    bind(result.get("contextEvidenceRefs"))
    claims = result.get("claimJudgments")
    if isinstance(claims, list):
        for claim in claims:
            if isinstance(claim, dict):
                bind(claim.get("evidenceRefs"))
    return result


def _semantic_view_from_request(request: JudgeRequest) -> dict[str, Any]:
    """Recover the exact semantic view serialized into the provider request."""

    try:
        text = request.payload["input"][0]["content"][0]["text"]
        semantic_view = json.loads(text)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise JudgeAdapterError("request does not contain a valid semantic input") from error
    if not isinstance(semantic_view, dict):
        raise JudgeAdapterError("request semantic input must be an object")
    if canonical_sha256(semantic_view) != request.semantic_input_sha256:
        raise JudgeAdapterError(
            "semanticInputSha256 does not match the serialized semantic input"
        )
    return semantic_view


def _validate_blinded_view_references(
    semantic: Mapping[str, Any], semantic_view: Mapping[str, Any]
) -> None:
    """Reject model-authored references outside the exact provider-visible graph."""

    snapshot = semantic_view["snapshot"]
    source_ids = {record["sourceId"] for record in snapshot["sourceRecords"]}
    structured_record_ids = {
        "PROTECTED_FACT": {
            record["factId"] for record in snapshot["protectedFacts"]
        },
        "CORRECTION_RECORD": {
            record["correctionId"] for record in snapshot["corrections"]
        },
        "COVERAGE_RECORD": (
            {"contextCoverage"}
            if snapshot["contextCoverage"]["sourceRef"] in source_ids
            else set()
        ),
    }
    correction_ids = structured_record_ids["CORRECTION_RECORD"]

    def validate_evidence(references: object, path: str) -> None:
        if not isinstance(references, list):
            return
        for index, reference in enumerate(references):
            if not isinstance(reference, Mapping):
                continue
            source_id = reference.get("sourceId")
            if not isinstance(source_id, str) or source_id not in source_ids:
                raise EvaluationContractError(
                    f"{path}[{index}].sourceId is absent from the blinded view"
                )
            kind = reference.get("kind")
            if isinstance(kind, str) and kind in structured_record_ids:
                record_id = reference.get("recordId")
                if (
                    not isinstance(record_id, str)
                    or record_id not in structured_record_ids[kind]
                ):
                    raise EvaluationContractError(
                        f"{path}[{index}].recordId is absent from the blinded view"
                    )

    validate_evidence(semantic.get("outputEvidenceRefs"), "outputEvidenceRefs")
    validate_evidence(semantic.get("contextEvidenceRefs"), "contextEvidenceRefs")
    claims = semantic.get("claimJudgments")
    if not isinstance(claims, list):
        return
    for claim_index, claim in enumerate(claims):
        if not isinstance(claim, Mapping):
            continue
        validate_evidence(
            claim.get("evidenceRefs"), f"claimJudgments[{claim_index}].evidenceRefs"
        )
        corrections = claim.get("correctionRefs")
        if not isinstance(corrections, list):
            continue
        for correction_index, correction_id in enumerate(corrections):
            if (
                not isinstance(correction_id, str)
                or correction_id not in correction_ids
            ):
                raise EvaluationContractError(
                    "claimJudgments"
                    f"[{claim_index}].correctionRefs[{correction_index}]"
                    " is absent from the blinded view"
                )


def evaluate_item(
    item: object,
    judge_spec: JudgeSpec,
    client: JudgeClient,
    *,
    attempt_id: str | None = None,
    recorded_at: str | datetime | None = None,
) -> EvaluationResult:
    """Evaluate one frozen item, retaining every provider failure as an ERROR artifact."""

    normalized = validate_evaluation_item(item)
    plan = plan_evaluation_request(normalized, judge_spec)
    semantic_view = _semantic_view_from_request(plan)
    attempt, timestamp = _execution_identity(attempt_id, recorded_at)
    try:
        provider = client.create_response(plan)
    except JudgeAdapterError:
        raise
    except JudgeProviderError as error:
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment=judgment,
            provider=None,
            request_sha256=plan.request_sha256,
            judge_spec_digest=judge_spec.digest,
            failure=error.as_dict(),
        )
    except Exception:
        error = JudgeProviderError("PROVIDER_ERROR", "UNEXPECTED_CLIENT_FAILURE")
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment=judgment,
            provider=None,
            request_sha256=plan.request_sha256,
            judge_spec_digest=judge_spec.digest,
            failure=error.as_dict(),
        )
    if provider.model != judge_spec.model:
        error = JudgeProviderError(
            "PROVIDER_RESPONSE_INVALID",
            "MODEL_MISMATCH",
            request_id=provider.request_id,
        )
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment=judgment,
            provider=provider,
            request_sha256=plan.request_sha256,
            judge_spec_digest=judge_spec.digest,
            failure=error.as_dict(),
        )
    try:
        semantic = json.loads(provider.output_text)
    except (json.JSONDecodeError, ValueError):
        error = JudgeProviderError(
            "PROVIDER_RESPONSE_INVALID",
            "MALFORMED_JSON",
            request_id=provider.request_id,
        )
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment, provider, plan.request_sha256, judge_spec.digest, error.as_dict()
        )
    if not isinstance(semantic, dict):
        error = JudgeProviderError(
            "PROVIDER_RESPONSE_INVALID",
            "MALFORMED_JSON",
            request_id=provider.request_id,
        )
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment, provider, plan.request_sha256, judge_spec.digest, error.as_dict()
        )
    try:
        if set(semantic) != _SEMANTIC_OUTPUT_KEYS:
            raise EvaluationContractError("semantic output fields do not match the pinned schema")
        allowed_statuses = (
            {"COMPLETED", "NOT_APPLICABLE"}
            if normalized["dimension"] == "fact_memory_consistency"
            else {"COMPLETED"}
        )
        if semantic["status"] not in allowed_statuses:
            raise EvaluationContractError("model cannot author machine execution states")
        _validate_blinded_view_references(semantic, semantic_view)
        bound_semantic = _bind_snapshot_identity(
            semantic, normalized["snapshot"]["snapshotId"]
        )
        assembled = {
            **_base_judgment(normalized, judge_spec, attempt, timestamp),
            **bound_semantic,
        }
        judgment = validate_judgment(identify_judgment(assembled), normalized)
    except EvaluationContractError:
        error = JudgeProviderError(
            "JUDGMENT_INVALID",
            "DOMAIN_VALIDATION_FAILED",
            request_id=provider.request_id,
        )
        judgment = _error_judgment(normalized, judge_spec, attempt, timestamp, error.kind)
        return EvaluationResult(
            judgment, provider, plan.request_sha256, judge_spec.digest, error.as_dict()
        )
    return EvaluationResult(
        judgment=judgment,
        provider=provider,
        request_sha256=plan.request_sha256,
        judge_spec_digest=judge_spec.digest,
        failure=None,
    )


__all__ = [
    "EvaluationResult",
    "JUDGE_INPUT_SERIALIZER_VERSION",
    "JUDGE_OUTPUT_SCHEMA_VERSION",
    "JUDGE_SPEC_SCHEMA_VERSION",
    "JudgeAdapterError",
    "JudgeClient",
    "JudgeProviderResponse",
    "JudgeRequest",
    "JudgeSpec",
    "OpenAIResponsesJudgeClient",
    "evaluate_item",
    "judge_output_schema",
    "plan_evaluation_request",
    "serialize_judge_input",
]
