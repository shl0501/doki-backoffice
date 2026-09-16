"""Errors raised by the pure voice rules."""


class VoiceDomainError(ValueError):
    """A voice rule rejected its input. The message is the operator-facing sentence."""

    name = "Error"

    @property
    def message(self) -> str:
        return str(self.args[0]) if self.args else ""
