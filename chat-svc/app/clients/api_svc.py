"""Authenticated client for the authoritative platform character ledger."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringLedger,
    PlatformLedgerMismatch,
)
from app.services.platform_sync import PlatformChapterSyncResult, PlatformSyncFailed


class ApiSvcClient:
    def __init__(
        self,
        base_url: str,
        admin_token: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.admin_token = admin_token
        self.client = client

    async def get_authoring_ledger(self, platform_character_id: int) -> AuthoringLedger:
        path = f"/api/v1/admin/characters/{platform_character_id}/authoring-ledger"
        try:
            response = await self._get(path)
        except (httpx.HTTPError, TimeoutError):
            raise AdminDependencyUnavailable() from None
        if response.status_code == 404:
            raise PlatformLedgerMismatch()
        if response.status_code != 200:
            raise AdminDependencyUnavailable()
        try:
            value: Any = response.json()
            if not isinstance(value, dict):
                raise ValueError
            ledger = AuthoringLedger.from_json(value)
        except (ValueError, TypeError):
            raise AdminDependencyUnavailable() from None
        if ledger.platform_character_id != platform_character_id:
            raise PlatformLedgerMismatch()
        return ledger

    async def sync_character_chapters(
        self, platform_character_id: int
    ) -> PlatformChapterSyncResult:
        path = f"/api/v1/admin/characters/{platform_character_id}/chapters/sync"
        try:
            response = await self._post(path)
            if response.status_code != 200:
                raise ValueError
            value: Any = response.json()
            if not isinstance(value, dict):
                raise ValueError
            raw_uid = value["characterUid"]
            synced = value["synced"]
            if not isinstance(raw_uid, str) or type(synced) is not int or synced < 1:
                raise ValueError
            character_uid = uuid.UUID(raw_uid)
            if str(character_uid) != raw_uid:
                raise ValueError
            return PlatformChapterSyncResult(character_uid, synced)
        except (httpx.HTTPError, KeyError, TimeoutError, TypeError, ValueError):
            raise PlatformSyncFailed() from None

    async def _get(self, path: str) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        if self.client is not None:
            return await self.client.get(path, headers=headers, timeout=3.0)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=3.0) as client:
            return await client.get(path, headers=headers)

    async def _post(self, path: str) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        if self.client is not None:
            return await self.client.post(path, headers=headers, timeout=3.0)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=3.0) as client:
            return await client.post(path, headers=headers)


__all__ = ["ApiSvcClient"]
