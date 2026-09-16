"""Generation job enqueue — the checks the legacy router ran before touching the mailbox.

``http/v1/routes.mjs`` validated the three required fields and then asked the ledger whether the
``voice_id``/``baseline_version_id`` pair exists. There is no foreign key (a mailbox row must not
keep a ledger row alive), so this lookup is what turns a typo into a 400 instead of a job nobody
can run. The checks live here rather than in the router because the worker CLI will enqueue jobs
through the same path.
"""

from typing import Any

from app.api.errors import ApiError
from app.domain.js_values import coalesce, js_truthy, obj_get

CONFIG_SET_REQUIRED = "config_set이 필요합니다."
VOICE_ID_REQUIRED = "voice_id가 필요합니다."
BASELINE_VERSION_ID_REQUIRED = "baseline_version_id가 필요합니다."
NOT_IN_LEDGER = "voice_id/baseline_version_id가 원장에 없습니다."


async def enqueue_job(
    jobs: Any, ledger: Any, job_id: str, body: Any = None
) -> dict[str, Any]:
    """Validate and insert. ``flags`` and ``review`` are stored without being interpreted."""

    body = body if body is not None else {}
    config_set = obj_get(body, "config_set")
    voice_id = obj_get(body, "voice_id")
    baseline_version_id = obj_get(body, "baseline_version_id")
    if not js_truthy(config_set):
        raise ApiError(400, CONFIG_SET_REQUIRED)
    if not js_truthy(voice_id):
        raise ApiError(400, VOICE_ID_REQUIRED)
    if not js_truthy(baseline_version_id):
        raise ApiError(400, BASELINE_VERSION_ID_REQUIRED)
    if ledger is not None and not await ledger.get_baseline(voice_id, baseline_version_id):
        raise ApiError(400, NOT_IN_LEDGER)
    return await jobs.enqueue_job(
        job_id,
        {
            "config_set": config_set,
            "voice_id": voice_id,
            "baseline_version_id": baseline_version_id,
            "flags": coalesce(obj_get(body, "flags"), None),
            "review": coalesce(obj_get(body, "review"), None),
        },
    )
