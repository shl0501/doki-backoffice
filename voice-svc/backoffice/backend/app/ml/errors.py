"""Errors the ML adapters raise. Imported by ``app.ml`` itself, so it must stay dependency-free."""


class MlError(RuntimeError):
    """A measurement could not be produced (bad input, too few pairs, unusable audio)."""


class MlDependencyError(MlError):
    """The optional ``ml`` extra is not installed in this environment."""

    def __init__(self, package: str, purpose: str) -> None:
        super().__init__(
            f"{purpose}에는 {package} 가 필요합니다. `uv sync --extra ml` 로 설치하세요."
        )
        self.package = package
