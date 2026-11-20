"""Anonymous installation timelines, protected by the existing admin login."""

from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.deps import require_admin
from app.services import user_journeys

router = APIRouter(prefix="/api/v1/admin/dashboard/journeys", tags=["admin-dashboard"], dependencies=[Depends(require_admin)])
page_router = APIRouter(tags=["admin-dashboard"])
_PAGE = Path(__file__).resolve().parents[2] / "static" / "dashboard_journeys.html"


@page_router.get("/admin/journeys", response_class=HTMLResponse, include_in_schema=False)
def journeys_page():
    return HTMLResponse(_PAGE.read_text(encoding="utf-8"))


@router.get("/status")
def status():
    return user_journeys.source_status()


def _read(fn, start, end, app_version, *args):
    try:
        start, end = user_journeys.window(start, end)
        return {**fn(start, end, app_version, *args), "start": str(start), "end": str(end), "app_version": app_version}
    except user_journeys.AnalyticsUnavailable as error:
        return JSONResponse({"detail": error.message, "code": error.code}, status_code=error.status)


@router.get("/users")
def users(start: date | None = None, end: date | None = None,
          segment: Literal["unconfirmed", "no_signup", "new_no_signup", "signup", "member", "unknown", "all"] = "unconfirmed",
          dropoff_stage: Literal["all", "launch", "explore", "login", "auth", "unknown"] = "all",
          app_version: str = Query("all", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._+-]+$"),
          account_id: str | None = Query(None, pattern=r"^[1-9][0-9]{0,18}$")):
    return _read(user_journeys.list_users, start, end, app_version, segment, dropoff_stage, account_id)


@router.get("/coverage")
def coverage(start: date | None = None, end: date | None = None,
             app_version: str = Query("all", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._+-]+$")):
    return _read(user_journeys.coverage, start, end, app_version)


@router.get("/funnel")
def funnel(start: date | None = None, end: date | None = None,
           app_version: str = Query("all", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._+-]+$")):
    return _read(user_journeys.funnel, start, end, app_version)


@router.get("/timeline")
def timeline(user_id: str = Query(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
             start: date | None = None, end: date | None = None,
             app_version: str = Query("all", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._+-]+$")):
    return _read(user_journeys.timeline, start, end, app_version, user_id)
