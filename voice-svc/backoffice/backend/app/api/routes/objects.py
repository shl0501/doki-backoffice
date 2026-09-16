"""``GET /objects?key=…`` — the S3 proxy the audio elements play from.

The bucket is never exposed: the server streams the object so the same token check applies. This
is the only path that also accepts ``?token=`` (a browser media request cannot send headers); the
request gate does that check before routing. A missing key is 404 from the object store, and a
failure after the headers are out drops the connection instead of writing JSON over the audio.
Range requests are not supported — the body is streamed from the start.
"""

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from app.api.deps import object_store
from app.api.errors import ApiError
from app.api.paths import OBJECTS_PATH
from app.api.wire import first_query
from app.domain.js_values import js_truthy

router = APIRouter()

KEY_REQUIRED = "key가 필요합니다."


@router.get(OBJECTS_PATH)
async def stream_object(request: Request) -> Response:
    store = object_store(request)
    key = first_query(request, "key")
    if not js_truthy(key):
        raise ApiError(400, KEY_REQUIRED)
    stored = await store.open(key)
    headers = (
        {"content-length": str(stored.content_length)}
        if stored.content_length is not None
        else {}
    )
    return StreamingResponse(stored.chunks, media_type=stored.content_type, headers=headers)
