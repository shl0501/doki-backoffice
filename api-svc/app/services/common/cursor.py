import base64
import json
from typing import Any

from fastapi import HTTPException, status


def encode_cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode()


def decode_cursor(cursor: str) -> dict[str, Any]:
    try:
        data = base64.urlsafe_b64decode(cursor.encode() + b"==")
        return json.loads(data)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cursor가 유효하지 않습니다.",
        )
