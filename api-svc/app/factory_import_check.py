"""넣기 서비스 기동 전 점검(읽기 전용). 배포 manifest 의 check 명령으로 돈다."""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.services.factory_import import db
from app.services.factory_import import voice_svc
from app.services.factory_import.api_rows import INSERT_ORDER
from app.services.factory_import.segments import SEGMENTS_KEY


async def check() -> None:
    s = get_settings()
    if s.debug or len(s.factory_import_token.strip()) < 32 or not s.allowed_host_list:
        raise RuntimeError("factory import security settings are incomplete")
    if not s.aws_s3_bucket or not s.aws_s3_region:
        raise RuntimeError("factory import media storage settings are incomplete")
    voice = await voice_svc.summary()
    if not voice["reachable"]:
        raise RuntimeError(f"voice-svc backoffice API is not reachable: {voice.get('detail')}")
    try:
        async with db.api_engine().connect() as conn:
            for table in INSERT_ORDER:
                ok = (
                    await conn.execute(
                        text("SELECT has_table_privilege(current_user, :t, 'INSERT')"), {"t": f"public.{table}"}
                    )
                ).scalar_one()
                if not ok:
                    raise RuntimeError(f"Missing INSERT on {table}")
            row = (
                await conn.execute(text("SELECT 1 FROM app_config WHERE key = :k"), {"k": SEGMENTS_KEY})
            ).first()
            if row is None:
                raise RuntimeError("content.segments row is missing")
        async with db.chat_engine().connect() as conn:
            for table, privilege in (
                ("release_characters", "INSERT"),
                ("release_chapters", "INSERT"),
                ("content_releases", "INSERT"),
                ("character_versions", "INSERT"),
                ("chapter_versions", "INSERT"),
                ("generation_profile_versions", "INSERT"),
                ("content_release_head", "UPDATE"),
            ):
                ok = (
                    await conn.execute(
                        text("SELECT has_table_privilege(current_user, :t, :p)"),
                        {"t": f"content.{table}", "p": privilege},
                    )
                ).scalar_one()
                if not ok:
                    raise RuntimeError(f"Missing {privilege} on content.{table}")
    finally:
        await db.dispose()
    print("factory import check passed")


if __name__ == "__main__":
    asyncio.run(check())
