"""Read-only preflight for the isolated character content editor."""

import asyncio

from sqlalchemy import text

from app.config import get_settings
from app.db.session import engine


TABLE_PRIVILEGES = {
    "shorts": ("SELECT", "INSERT", "DELETE"),
    "gallery": ("SELECT", "INSERT", "DELETE"),
    "gallery_media": ("SELECT", "INSERT"),
    "media": ("SELECT", "INSERT"),
    "file_store": ("SELECT", "INSERT"),
}
READ_COLUMN_PRIVILEGES = {"character": ("id", "name", "is_active")}
COLUMN_PRIVILEGES = {
    "shorts": ("caption", "sound"),
    "gallery": ("caption",),
    "file_store": ("key", "size_byte"),
}


async def check() -> None:
    settings = get_settings()
    if settings.debug or not settings.admin_password or not settings.allowed_host_list:
        raise RuntimeError("Content editor security settings are incomplete")
    if not settings.aws_s3_bucket or not settings.aws_s3_region:
        raise RuntimeError("Content editor media storage settings are incomplete")
    try:
        async with engine.connect() as connection:
            role = (await connection.execute(text("SELECT current_user"))).scalar_one()
            if role != "content_editor":
                raise RuntimeError(f"Unexpected content editor DB role: {role}")
            for table, privileges in TABLE_PRIVILEGES.items():
                for privilege in privileges:
                    allowed = (await connection.execute(
                        text("SELECT has_table_privilege(current_user, :table, :privilege)"),
                        {"table": f"public.{table}", "privilege": privilege},
                    )).scalar_one()
                    if not allowed:
                        raise RuntimeError(f"Missing {privilege} on {table}")
            for table, columns in READ_COLUMN_PRIVILEGES.items():
                for column in columns:
                    allowed = (await connection.execute(
                        text("SELECT has_column_privilege(current_user, :table, :column, 'SELECT')"),
                        {"table": f"public.{table}", "column": column},
                    )).scalar_one()
                    if not allowed:
                        raise RuntimeError(f"Missing SELECT on {table}.{column}")
            for table, columns in COLUMN_PRIVILEGES.items():
                for column in columns:
                    allowed = (await connection.execute(
                        text("SELECT has_column_privilege(current_user, :table, :column, 'UPDATE')"),
                        {"table": f"public.{table}", "column": column},
                    )).scalar_one()
                    if not allowed:
                        raise RuntimeError(f"Missing UPDATE on {table}.{column}")
            owner = (await connection.execute(text("SELECT pg_has_role(current_user, 'api_owner', 'member')"))).scalar_one()
            if owner:
                raise RuntimeError("Content editor unexpectedly inherits the API owner role")
    finally:
        await engine.dispose()
    print("content editor check passed")


if __name__ == "__main__":
    asyncio.run(check())
