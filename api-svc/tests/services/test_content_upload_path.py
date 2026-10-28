from app.services.storage import s3


def test_content_upload_uses_live_api_protected_key(monkeypatch):
    objects = []

    class Client:
        def put_object(self, **kwargs):
            objects.append(kwargs)

    monkeypatch.setattr(s3, "s3_enabled", lambda: True)
    monkeypatch.setattr(s3, "_client", lambda: Client())
    monkeypatch.setattr(s3, "get_settings", lambda: type("Settings", (), {"aws_s3_bucket": "media"})())
    monkeypatch.setattr(s3, "public_url", lambda key: "https://cdn.test/" + key)

    result = s3.upload_content(character_id=7, content=b"video", filename="clip.MP4", content_type="video/mp4")

    assert objects[0]["Bucket"] == "media"
    assert objects[0]["Key"] == result["key"]
    assert result["key"].startswith("api-svc/protected/characters/7/")
    assert result["key"].endswith("/original.mp4")
    assert "/shorts/" not in result["key"]  # one asset is shared by feed and profile
