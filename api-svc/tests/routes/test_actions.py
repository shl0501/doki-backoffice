from app.models.character.character import Character


def _auth_token():
    # admin.py 테스트 헬퍼와 동일 흐름
    return None


async def _seed_character(db, cid=1):
    db.add(Character(id=cid, name="Minji"))
    await db.flush()
    return cid


async def _token(client):
    r = await client.post("/api/v1/admin/login", json={"password": "testpw"})
    return r.json()["access_token"]


def _hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


async def test_action_create_list_public_delete(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)

    # 생성 (영상 + label + icon + order)
    up = await client.post(
        f"/api/v1/admin/characters/{cid}/actions",
        headers=_hdr(tok),
        data={
            "label": "머리 쓰다듬기",
            "icon": "hand.wave",
            "sort_order": "0",
            "access_tier": "paid",
            "audience_rating": "ADULT",
            "action_category": "touch",
        },
        files={"file": ("act.mp4", b"x" * 10, "video/mp4")},
    )
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["label"] == "머리 쓰다듬기"
    assert body["icon"] == "hand.wave"
    assert body["access_tier"] == "paid"
    assert body["audience_rating"] == "ADULT"
    assert body["action_category"] == "touch"
    aid = body["asset_id"]

    # 두 번째(순서 자동 append)
    up2 = await client.post(
        f"/api/v1/admin/characters/{cid}/actions",
        headers=_hdr(tok),
        data={"label": "하트 뿅"},
        files={"file": ("act2.mp4", b"y" * 10, "video/mp4")},
    )
    assert up2.status_code == 201
    assert up2.json()["sort_order"] == 1  # append

    # admin 목록
    lst = await client.get(f"/api/v1/admin/characters/{cid}/actions", headers=_hdr(tok))
    assert lst.json()["count"] == 2
    assert [a["label"] for a in lst.json()["actions"]] == ["머리 쓰다듬기", "하트 뿅"]

    update = await client.patch(
        f"/api/v1/admin/characters/{cid}/actions/{aid}/content-flags",
        headers=_hdr(tok),
        json={
            "access_tier": "free",
            "audience_rating": "ALL",
            "action_category": "private",
        },
    )
    assert update.status_code == 200, update.text
    assert update.json()["access_tier"] == "free"
    assert update.json()["audience_rating"] == "ALL"
    assert update.json()["action_category"] == "private"

    # 삭제
    dele = await client.delete(
        f"/api/v1/admin/characters/{cid}/actions/{aid}", headers=_hdr(tok)
    )
    assert dele.json()["deleted"] is True
    lst2 = await client.get(f"/api/v1/admin/characters/{cid}/actions", headers=_hdr(tok))
    assert lst2.json()["count"] == 1


async def test_action_requires_label(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)
    r = await client.post(
        f"/api/v1/admin/characters/{cid}/actions",
        headers=_hdr(tok),
        data={"label": "   "},
        files={"file": ("act.mp4", b"x" * 10, "video/mp4")},
    )
    assert r.status_code == 400


async def test_action_missing_character_404(client, db, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post(
        "/api/v1/admin/characters/999/actions",
        headers=_hdr(tok),
        data={"label": "x"},
        files={"file": ("act.mp4", b"x" * 10, "video/mp4")},
    )
    assert r.status_code == 404
