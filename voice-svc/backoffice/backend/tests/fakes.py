"""Test doubles for the storage layer: a scripted SQL executor and an in-memory object store."""

import copy
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

Response = list[dict[str, Any]] | BaseException | Callable[[str, dict[str, Any]], Any]


def normalize_sql(sql: str) -> str:
    return " ".join(sql.split())


class FakeExecutor:
    """Records every statement; answers from the first handler whose regex matches the SQL."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.transactions = 0
        self.rolled_back = 0
        self._handlers: list[tuple[re.Pattern[str], Response]] = []

    def on(self, pattern: str, response: Response) -> "FakeExecutor":
        self._handlers.append((re.compile(pattern, re.IGNORECASE | re.DOTALL), response))
        return self

    def sql(self) -> list[str]:
        return [sql for sql, _ in self.calls]

    def matching(self, pattern: str) -> list[tuple[str, dict[str, Any]]]:
        compiled = re.compile(pattern, re.IGNORECASE | re.DOTALL)
        return [call for call in self.calls if compiled.search(call[0])]

    async def query(
        self, sql: str, params: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        normalized = normalize_sql(sql)
        bound = dict(params or {})
        self.calls.append((normalized, bound))
        for pattern, response in self._handlers:
            if pattern.search(normalized):
                if isinstance(response, BaseException):
                    raise response
                if callable(response):
                    return response(normalized, bound)
                return copy.deepcopy(response)
        return []

    async def query_many(self, *statements: tuple[str, Mapping[str, Any] | None]) -> list[Any]:
        return [await self.query(sql, params) for sql, params in statements]

    async def transaction(self, work: Callable[[Any], Awaitable[Any]]) -> Any:
        self.transactions += 1
        try:
            return await work(self.query)
        except BaseException:
            self.rolled_back += 1
            raise


class FakeObjectStore:
    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes, str]] = []

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> dict[str, Any]:
        self.puts.append((key, data, content_type))
        return {"key": key, "bytes": len(data)}


def sequence(*responses: Any) -> Callable[[str, dict[str, Any]], Any]:
    """Handler answering successive calls with successive responses (the last one repeats)."""

    remaining = list(responses)

    def respond(_sql: str, _params: dict[str, Any]) -> Any:
        value = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(value, BaseException):
            raise value
        return copy.deepcopy(value)

    return respond
