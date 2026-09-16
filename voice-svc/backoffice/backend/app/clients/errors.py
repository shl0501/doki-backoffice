"""The error shape the legacy JS clients threw, as a Python exception.

The JS clients attached ``status`` (the code *this* service answers with), ``upstream_status``
(the code the remote answered with) and ``upstream_body`` to a plain ``Error``. ``voice-publisher``
splits 4xx from 5xx on ``upstream_status``, and the golden fixtures compare ``name``/``message``
plus those own properties, so the port keeps all four.
"""

from typing import Any


class ClientError(Exception):
    """A failed outbound call. ``message`` is the operator-facing sentence."""

    # The goldens record JS `error.name`; every client error was a plain Error.
    name = "Error"

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        upstream_status: int | None = None,
        upstream_body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.upstream_status = upstream_status
        self.upstream_body = upstream_body

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.message!r}, status={self.status})"
