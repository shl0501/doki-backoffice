import json

from sqlalchemy import func, select

from app.models.character.character import Character
from app.models.character.character_clip import CharacterClip
from app.models.character.character_clip_slot import CharacterClipSlot
from app.models.media.media import Media


async def _seed_character(db, cid=1):
    db.add(Character(id=cid, name="Minji"))
    await db.flush()
    from app.models.character.character_stage import CharacterStage
    db.add(CharacterStage(character_id=cid, stage_no=1, mode="MISSION", entry_relationship_stage="STRANGER", turn_limit=10))
    await db.flush()
    return cid


async def _token(client):
    r = await client.post("/api/v1/admin/login", json={"password": "testpw"})
    return r.json()["access_token"]


def _hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


async def _upload(client, tok, cid, clip_key, **data):
    return await client.post(
        f"/api/v1/admin/characters/{cid}/clips",
        headers=_hdr(tok),
        data={"clip_key": clip_key, **data},
        files={"file": (f"{clip_key}.mp4", b"x" * 10, "video/mp4")},
    )


async def test_clip_upload_carries_metadata_and_clip_key_in_key(client, db, admin_pw, s3_on):
    """등록한 클립은 S3 키에 clip_key가 들어가고 생성 메타가 그대로 남는다."""
    cid = await _seed_character(db)
    tok = await _token(client)

    meta = {"motion_prompt": "Bow from the waist...", "category": "greeting", "tier": "core"}
    r = await _upload(
        client, tok, cid, "bow",
        play_type="reaction",
        title="허리 숙여 인사",
        description="정중하게 인사한다",
        mood="good",
        source="pipeline",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="aegyo",
        trigger="greeting,farewell",
        width="1080", height="1920", duration="10",
        meta=json.dumps(meta),
    )
    assert r.status_code == 201, r.text
    body = r.json()

    assert body["key"] == f"api-svc/characters/{cid}/calls/bow/original"  # 경로만 봐도 무슨 클립인지 안다
    assert body["clip_key"] == "bow"
    assert body["generation"] == "v1"
    assert body["status"] == "draft"          # 검수 전이라 기본은 draft
    assert body["mood"] == "good"
    assert body["source"] == "pipeline"
    assert body["access_tier"] == "paid"
    assert body["audience_rating"] == "ADULT"
    assert body["action_category"] == "aegyo"
    assert body["triggers"] == ["greeting", "farewell"]
    assert [s["play_type"] for s in body["slots"]] == ["reaction"]
    assert (body["width"], body["height"], body["duration"]) == (1080, 1920, 10)
    assert body["meta"] == meta


async def test_one_clip_can_hold_multiple_slots(client, db, admin_pw, s3_on):
    """같은 영상을 말하기 후 연출과 유저 버튼 양쪽에 배치해도 파일·media는 하나다."""
    cid = await _seed_character(db)
    tok = await _token(client)

    slots = [
        {"play_type": "followup"},
        {"play_type": "action", "label": "하트 뿅", "icon": "heart.fill", "sort_order": 0},
    ]
    r = await _upload(
        client, tok, cid, "finger_heart", slots=json.dumps(slots), mood="good", clip_status="live"
    )
    assert r.status_code == 201, r.text
    assert sorted(s["play_type"] for s in r.json()["slots"]) == ["action", "followup"]

    assert await db.scalar(select(func.count()).select_from(Media)) == 1
    assert await db.scalar(select(func.count()).select_from(CharacterClipSlot)) == 2


async def test_reupload_same_clip_key_updates_in_place(client, db, admin_pw, s3_on):
    """같은 clip_key를 다시 올리면 행이 늘지 않고 갱신된다(파이프라인 재실행 안전)."""
    cid = await _seed_character(db)
    tok = await _token(client)

    await _upload(
        client,
        tok,
        cid,
        "wave",
        play_type="reaction",
        title="손 흔들기",
        mood="good",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="touch",
    )
    r2 = await _upload(
        client, tok, cid, "wave", play_type="followup", title="손 흔들기 v2", mood="bad"
    )
    assert r2.status_code == 201, r2.text

    assert await db.scalar(select(func.count()).select_from(CharacterClip)) == 1
    assert await db.scalar(select(func.count()).select_from(Media)) == 1
    assert r2.json()["title"] == "손 흔들기 v2"
    assert r2.json()["access_tier"] == "paid"
    assert r2.json()["audience_rating"] == "ADULT"
    assert r2.json()["action_category"] == "touch"
    assert [s["play_type"] for s in r2.json()["slots"]] == ["followup"]  # 슬롯도 교체된다


async def test_update_clip_content_flags(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)
    await _upload(client, tok, cid, "cheek_poke", play_type="followup")

    response = await client.patch(
        f"/api/v1/admin/characters/{cid}/clips/cheek_poke/content-flags?stage=1",
        headers=_hdr(tok),
        json={
            "access_tier": "paid",
            "audience_rating": "ADULT",
            "action_category": "sexy",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["access_tier"] == "paid"
    assert response.json()["audience_rating"] == "ADULT"
    assert response.json()["action_category"] == "sexy"
    clip = await db.scalar(
        select(CharacterClip).where(CharacterClip.clip_key == "cheek_poke")
    )
    await db.refresh(clip)
    assert (clip.access_tier, clip.audience_rating, clip.action_category) == (
        "paid",
        "ADULT",
        "sexy",
    )


async def test_generation_keeps_previous_take(client, db, admin_pw, s3_on):
    """세대(generation)가 다르면 별도 자산으로 남아 이전 결과물을 보존한다."""
    cid = await _seed_character(db)
    tok = await _token(client)

    await _upload(client, tok, cid, "bow", play_type="reaction", generation="v1")
    r2 = await _upload(client, tok, cid, "bow", play_type="reaction", generation="v2")
    assert r2.status_code == 201
    assert await db.scalar(select(func.count()).select_from(CharacterClip)) == 2


async def test_admin_list_and_delete(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)
    await _upload(client, tok, cid, "bow", play_type="reaction", clip_status="live")
    await _upload(client, tok, cid, "wave", play_type="reaction")

    lst = await client.get(f"/api/v1/admin/characters/{cid}/clips", headers=_hdr(tok))
    assert lst.json()["count"] == 2
    live = await client.get(
        f"/api/v1/admin/characters/{cid}/clips?clip_status=live", headers=_hdr(tok)
    )
    assert [c["clip_key"] for c in live.json()["items"]] == ["bow"]

    dele = await client.delete(f"/api/v1/admin/characters/{cid}/clips/bow", headers=_hdr(tok))
    assert dele.status_code == 200, dele.text
    assert dele.json()["deleted"] is True
    assert await db.scalar(select(func.count()).select_from(CharacterClip)) == 1
    assert await db.scalar(select(func.count()).select_from(Media)) == 1


async def test_validation_rules(client, db, admin_pw, s3_on):
    cid = await _seed_character(db)
    tok = await _token(client)

    assert (await _upload(client, tok, cid, "Bow Clip", play_type="reaction")).status_code == 400
    assert (await _upload(client, tok, cid, "bow", play_type="nope")).status_code == 400
    assert (await _upload(client, tok, cid, "bow")).status_code == 400  # 배치 없음
    assert (await _upload(client, tok, cid, "bow", play_type="idle", mood="sad")).status_code == 400
    # action 슬롯은 버튼 이름이 필수
    r = await _upload(client, tok, cid, "bow", slots=json.dumps([{"play_type": "action"}]))
    assert r.status_code == 400
    # 없는 캐릭터
    assert (await _upload(client, tok, 999, "bow", play_type="reaction")).status_code == 404
