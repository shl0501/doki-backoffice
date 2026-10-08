"""Emotion script routes — HTTP adaptation plus the thin service, over a stubbed repository."""

from typing import Any

from app.api.deps import EMOTION_SCRIPTS_UNAVAILABLE
from tests.conftest import AUTH_HEADER
from tests.route_fakes import CallLog, Stub, route_client

SCRIPTS = "/api/v1/emotion-scripts"
LINE_ID = "eeeeeeee-5555-4555-8555-555555555555"
TEXT = (
    "오늘 회의는 세 가지 안건을 순서대로 다룰 예정이야. "
    "먼저 지난주에 정리한 자료부터 같이 확인해 보자."
)
ROW = {
    "id": LINE_ID,
    "language": "ko",
    "kind": "emotion",
    "emotion": "neutral",
    "text": TEXT,
    "position": 0,
    "enabled": True,
    "created_at": "2026-09-25T00:00:00.000Z",
    "updated_at": "2026-09-25T00:00:00.000Z",
}


def client(**methods: Any) -> tuple[Any, CallLog]:
    log = CallLog()
    return route_client(emotion_scripts=Stub(log, "scripts", **methods)), log


def test_catalog_lists_languages_axes_cues_and_rules() -> None:
    c, _ = client(catalog=[{"language": "ko", "emotion_lines": 63}])
    body = c.get(f"{SCRIPTS}/catalog", headers=AUTH_HEADER).json()
    assert body["languages"] == [{"language": "ko", "emotion_lines": 63}]
    assert [e["id"] for e in body["emotions"]][:2] == ["neutral", "sad"]
    assert "sobbing" in body["cues"]
    assert body["rules"] == {
        "min_clip_seconds": 2,
        "min_chars": 17,
        "min_chars_by_language": {"ja": 13},
        "marginal_chars": 20,
        "gate_lines": 4,
    }


def test_list_needs_a_language_and_marks_tagged_lines() -> None:
    c, log = client(list_lines=[ROW, {**ROW, "id": "t", "text": "[sobbing]" + TEXT}])
    body = c.get(SCRIPTS, params={"language": "ko"}, headers=AUTH_HEADER).json()
    assert [line["tagged"] for line in body["lines"]] == [False, True]
    assert log.args("scripts.list_lines") == ("ko",)
    assert c.get(SCRIPTS, headers=AUTH_HEADER).status_code == 400


def test_create_validates_then_stores_and_returns_warnings() -> None:
    c, log = client(list_lines=[], create=lambda row: {**ROW, **row})
    response = c.post(
        SCRIPTS,
        json={"language": "ko", "kind": "emotion", "emotion": "neutral", "text": f"  {TEXT} "},
        headers=AUTH_HEADER,
    )
    assert response.status_code == 201
    body = response.json()
    assert (body["line"]["text"], body["line"]["tagged"], body["warnings"]) == (TEXT, False, [])
    stored = log.args("scripts.create")[0]
    assert (stored["language"], stored["kind"], stored["emotion"]) == ("ko", "emotion", "neutral")
    assert (stored["position"], stored["enabled"]) == (0, True)
    # Siblings of the same axis and the language's validation lines were both consulted.
    assert [call.args for call in log.calls if call.name == "scripts.list_lines"] == [
        ("ko",),
        ("ko",),
    ]


def test_create_refuses_a_rule_violation_before_touching_the_store() -> None:
    c, log = client(list_lines=[], create=ROW)
    response = c.post(
        SCRIPTS,
        json={"language": "ko", "kind": "emotion", "emotion": "neutral", "text": "짧다."},
        headers=AUTH_HEADER,
    )
    assert response.status_code == 400
    assert response.json()["error"].startswith("line-too-short")
    assert "scripts.create" not in log.names


def test_create_refuses_a_duplicate_of_a_sibling() -> None:
    c, log = client(list_lines=[ROW], create=ROW)
    response = c.post(
        SCRIPTS,
        json={"language": "ko", "kind": "emotion", "emotion": "neutral", "text": TEXT + "!"},
        headers=AUTH_HEADER,
    )
    assert response.status_code == 400
    assert response.json()["error"].startswith("duplicate-line")
    assert "scripts.create" not in log.names


def test_patch_updates_fields_and_404s_when_missing() -> None:
    c, log = client(
        get=ROW,
        list_lines=[ROW],
        update=lambda *_a, **kw: {**ROW, **{k: v for k, v in kw.items() if v is not None}},
    )
    response = c.patch(
        f"{SCRIPTS}/{LINE_ID}", json={"enabled": False, "position": 2}, headers=AUTH_HEADER
    )
    assert response.status_code == 200
    assert (response.json()["line"]["enabled"], response.json()["line"]["position"]) == (False, 2)
    assert log.calls[-1].kwargs == {"text": None, "position": 2, "enabled": False}

    empty = c.patch(f"{SCRIPTS}/{LINE_ID}", json={}, headers=AUTH_HEADER)
    assert empty.status_code == 400

    missing, _ = client(get=None)
    assert (
        missing.patch(
            f"{SCRIPTS}/{LINE_ID}", json={"enabled": False}, headers=AUTH_HEADER
        ).status_code
        == 404
    )


def test_delete_is_204_or_404() -> None:
    c, log = client(delete=True)
    assert c.delete(f"{SCRIPTS}/{LINE_ID}", headers=AUTH_HEADER).status_code == 204
    assert log.args("scripts.delete") == (LINE_ID,)
    gone, _ = client(delete=False)
    assert gone.delete(f"{SCRIPTS}/{LINE_ID}", headers=AUTH_HEADER).status_code == 404


def test_the_face_needs_the_token_and_wiring() -> None:
    c, log = client(catalog=[])
    assert c.get(f"{SCRIPTS}/catalog").status_code == 401
    assert log.names == []
    unwired = route_client().get(f"{SCRIPTS}/catalog", headers=AUTH_HEADER)
    assert (unwired.status_code, unwired.json()["error"]) == (501, EMOTION_SCRIPTS_UNAVAILABLE)
