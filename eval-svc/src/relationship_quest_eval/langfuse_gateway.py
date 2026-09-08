"""Authenticated Langfuse edge shared by evaluation CLI commands."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, uuid5


class LangfuseEvaluationError(RuntimeError):
    """Raised when evaluation credentials or Langfuse operations are invalid."""


@dataclass(frozen=True, slots=True)
class EvaluationCredentials:
    public_key: str
    secret_key: str
    base_url: str

    @classmethod
    def from_environment(cls) -> EvaluationCredentials:
        names = (
            "LANGFUSE_PUBLIC_KEY",
            "LANGFUSE_SECRET_KEY",
            "LANGFUSE_BASE_URL",
        )
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise LangfuseEvaluationError(
                "Langfuse evaluation requires explicit environment variables: "
                + ", ".join(missing)
            )
        return cls(*(os.environ[name] for name in names))


class LangfuseEvaluationGateway:
    """Small Langfuse adapter with score-config lookup and explicit credentials."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._score_config_ids: dict[str, str] | None = None

    @property
    def client(self) -> Any:
        return self._client

    @classmethod
    def from_environment(cls) -> LangfuseEvaluationGateway:
        credentials = EvaluationCredentials.from_environment()
        os.environ.setdefault("OTEL_SERVICE_NAME", "relationship-quest-eval")
        from langfuse import Langfuse

        client = Langfuse(
            public_key=credentials.public_key,
            secret_key=credentials.secret_key,
            base_url=credentials.base_url,
        )
        if not client.auth_check():
            raise LangfuseEvaluationError("Langfuse authentication failed")
        return cls(client)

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


__all__ = [
    "EvaluationCredentials",
    "LangfuseEvaluationError",
    "LangfuseEvaluationGateway",
]
