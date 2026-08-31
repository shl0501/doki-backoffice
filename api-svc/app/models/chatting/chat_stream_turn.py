from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    StreamOperationKind,
    StreamTurnStatus,
)


class ChatStreamTurn(Base):
    __tablename__ = "chat_stream_turn"
    __table_args__ = (
        UniqueConstraint(
            "member_id",
            "client_message_id",
            name="uq_chat_stream_turn_member_client_message",
        ),
        CheckConstraint(
            "status IN ('pending','streaming','completed','failed')",
            name="ck_chat_stream_turn_status",
        ),
        CheckConstraint(
            "generation_attempt >= 0",
            name="ck_chat_stream_turn_generation_attempt",
        ),
        CheckConstraint(
            "execution_mode IS NULL OR execution_mode IN ('worker','inline')",
            name="ck_chat_stream_turn_execution_mode",
        ),
        CheckConstraint(
            "(failure_code IS NULL AND failure_retryable IS NULL) OR "
            "(failure_code IS NOT NULL AND failure_retryable IS NOT NULL)",
            name="ck_chat_stream_turn_failure_pair",
        ),
        CheckConstraint(
            "operation_kind IN ('message','opening')",
            name="ck_chat_stream_turn_operation_kind",
        ),
        Index("ix_chat_stream_turn_status", "status"),
        Index(
            "ix_chat_stream_turn_unfinished_mode",
            "execution_mode",
            "status",
            "created_at",
            "id",
        ),
        Index(
            "ix_chat_stream_turn_run_operation_status",
            "chat_svc_run_id",
            "operation_kind",
            "status",
        ),
        Index(
            "ix_chat_stream_turn_member_character_created",
            "member_id",
            "character_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        nullable=False,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
    )
    chatting_room_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chatting_room.id", ondelete="CASCADE"),
        nullable=False,
    )
    client_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    operation_kind: Mapped[StreamOperationKind] = mapped_column(
        String(16),
        nullable=False,
        default=StreamOperationKind.MESSAGE,
        server_default=StreamOperationKind.MESSAGE,
    )
    chat_svc_run_id: Mapped[str | None] = mapped_column(String(128))
    generation_job_id: Mapped[str | None] = mapped_column(String(128))
    generation_attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    execution_mode: Mapped[GenerationExecutionMode | None] = mapped_column(String(16))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_retryable: Mapped[bool | None] = mapped_column(Boolean)
    status: Mapped[StreamTurnStatus] = mapped_column(
        String(24),
        nullable=False,
        default=StreamTurnStatus.PENDING,
        server_default=StreamTurnStatus.PENDING.value,
    )
    last_event_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )
    terminal_event_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=func.now(),
        nullable=False,
    )
