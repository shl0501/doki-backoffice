"""넣기 서비스 오류. 메시지는 호출한 공장 화면에 그대로 보여도 되는 문장이다."""

from __future__ import annotations


class FactoryImportError(Exception):
    status_code = 422
    code = "FACTORY_IMPORT_INVALID"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code


class Conflict(FactoryImportError):
    status_code = 409
    code = "FACTORY_IMPORT_CONFLICT"


class NotFound(FactoryImportError):
    status_code = 404
    code = "FACTORY_IMPORT_NOT_FOUND"


class Unavailable(FactoryImportError):
    status_code = 503
    code = "FACTORY_IMPORT_UNAVAILABLE"
