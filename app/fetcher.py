from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx


class FetchError(Exception):
    pass


class Fetcher:
    def __init__(
        self,
        bases: Sequence[str],
        client: httpx.AsyncClient,
        *,
        retries: int = 2,
        backoff_seconds: float = 0.5,
        timeout: float = 15.0,
    ) -> None:
        self._bases = tuple(bases)
        self._client = client
        self._retries = retries
        self._backoff_seconds = backoff_seconds
        self._timeout = timeout

    async def fetch_json(self, path: str) -> Any:
        for base in self._bases:
            url = base.rstrip("/") + "/" + path.lstrip("/")
            for attempt in range(self._retries + 1):
                try:
                    resp = await self._client.get(url, timeout=self._timeout)
                    if resp.status_code == 200:
                        return resp.json()
                except (httpx.HTTPError, ValueError):
                    pass
                if attempt < self._retries:
                    await asyncio.sleep(self._backoff_seconds * (2**attempt))
        raise FetchError(f"failed to fetch {path}")

    async def fetch_text_from(self, bases: Sequence[str], path: str) -> str:
        for base in bases:
            url = base.rstrip("/") + "/" + path.lstrip("/")
            for attempt in range(self._retries + 1):
                try:
                    resp = await self._client.get(url, timeout=self._timeout)
                    if resp.status_code == 200:
                        return resp.content.decode("utf-8")
                except (httpx.HTTPError, UnicodeDecodeError):
                    pass
                if attempt < self._retries:
                    await asyncio.sleep(self._backoff_seconds * (2**attempt))
        raise FetchError(f"failed to fetch {path}")

    async def fetch_text(self, path: str) -> str:
        return await self.fetch_text_from(self._bases, path)

    async def fetch_countries_metadata(self) -> dict[str, Any]:
        return await self.fetch_json("tv/countries_metadata.json")

    async def fetch_languages_metadata(self) -> dict[str, Any]:
        return await self.fetch_json("tv/languages_metadata.json")

    async def fetch_country(self, cc: str) -> list[Any]:
        return await self.fetch_json(f"tv/countries/{cc.lower()}.json")
