import hmac
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status
from jwt import PyJWTError

from app.config import get_settings

AUTH_FAILED_MESSAGE = "Authentication failed"
ADMIN_TOKEN_TYPE = "admin"


def verify_admin_password(password: str) -> bool:
    """.env의 ADMIN_PASSWORD와 상수 시간 비교. 비밀번호 미설정 시 항상 거부."""
    expected = get_settings().admin_password
    if not expected:
        return False
    return hmac.compare_digest(password, expected)


def create_admin_token() -> str:
    settings = get_settings()
    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=settings.admin_token_expire_minutes)
    payload = {
        "sub": "admin",
        "iss": settings.app_name,
        "iat": issued_at,
        "exp": expires_at,
        "type": ADMIN_TOKEN_TYPE,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_admin_token(token: str) -> dict:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.app_name,
            options={"require": ["exp", "sub", "iat", "iss", "type"]},
        )
    except PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("type") != ADMIN_TOKEN_TYPE:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    return payload
