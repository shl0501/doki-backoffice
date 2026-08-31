from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StreamTurnStatus(StrEnum):
    PENDING = "pending"
    STREAMING = "streaming"
    COMPLETED = "completed"
    FAILED = "failed"


class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


class StreamOperationKind(StrEnum):
    MESSAGE = "message"
    OPENING = "opening"


class OpeningSource(StrEnum):
    GENERATED = "generated"
    FALLBACK = "fallback"
    PINNED = "pinned"


TERMINAL_STREAM_EVENTS = frozenset({"output_ready", "failed"})


@dataclass(frozen=True, slots=True)
class ParsedSSEFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    data: dict[str, Any] | None
    # False means an explicit id field was present but was not a safe signed
    # BigInteger cursor. Missing ids remain valid for ephemeral frames.
    event_id_valid: bool = True


@dataclass(frozen=True, slots=True)
class NormalizedStreamFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    generation_job_id: str | None
    attempt: int | None
    data: dict[str, object] | None
    terminal: bool = False
    ignored: bool = False


@dataclass(slots=True)
class RelayContractState:
    generation_job_id: str | None
    attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    terminal: bool = False
    allow_next_attempt: bool = False
    operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE


class UpstreamProtocolError(ValueError):
    pass
