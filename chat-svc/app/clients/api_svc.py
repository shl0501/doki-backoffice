"""Authenticated client for the authoritative platform character ledger."""

from __future__ import annotations

from typing import Any

import httpx

from app.domain.authoring import (
    AdminDependencyUnavailable,
    AuthoringLedger,
    PlatformLedgerMismatch,
)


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
        if response.status_code >= 400:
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

    async def _get(self, path: str) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        if self.client is not None:
            return await self.client.get(path, headers=headers, timeout=3.0)
        async with httpx.AsyncClient(base_url=self.base_url, timeout=3.0) as client:
            return await client.get(path, headers=headers)


__all__ = ["ApiSvcClient"]
