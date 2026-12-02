"""사내 도구의 DB 풀 상한 — dev RDS(db.t4g.micro, max_connections 79)를 넘지 않게 작게 둔다.

SQLAlchemy 기본값(5+10)이면 사내 도구 셋이 합쳐 연결 62개까지 열 수 있었다(2026-12-02).
"""

from app.config import get_settings
from app.db import reporting, session
from app.services.factory_import import db as factory_db


def _cap(engine):
    return engine.pool.size(), engine.pool._max_overflow


def test_shared_session_engine_is_small():
    assert _cap(session.engine) == (1, 4)


def test_reporting_engine_is_small():
    assert reporting.reporting_engine is not None
    assert _cap(reporting.reporting_engine) == (1, 4)


def test_factory_import_engines_are_small(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "chat_db_host", "chat.example", raising=False)
    monkeypatch.setattr(settings, "chat_db_content_user", "content", raising=False)
    factory_db.use_engines(None, None)
    try:
        assert _cap(factory_db.api_engine()) == (1, 2)
        assert _cap(factory_db.chat_engine()) == (1, 2)
    finally:
        factory_db.use_engines(None, None)
