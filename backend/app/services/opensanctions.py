"""OpenSanctions match client. A transport failure is FAILED, never a clean miss."""

from __future__ import annotations

import time
from typing import Any

import asyncpg
import httpx

from app.config import get_settings
from app.db.queries import fuzzy_watchlist_lookup

MATCH_URL = "https://api.opensanctions.org/match/default"
_CACHE: dict[str, tuple[float, dict]] = {}
CACHE_SECONDS = 300


def _cache_get(name: str) -> dict | None:
    cached = _CACHE.get(name.casefold())
    if cached and cached[0] > time.monotonic():
        return cached[1]
    return None


def _cache_put(name: str, value: dict) -> None:
    _CACHE[name.casefold()] = (time.monotonic() + CACHE_SECONDS, value)


def party_schema(party_name: str) -> str:
    lowered = party_name.casefold()
    if lowered.startswith(("corporation", "partnership", "sole proprietorship")):
        return "Company"
    return "Person"


async def screen_party(
    conn: asyncpg.Connection,
    party_name: str,
    client: httpx.AsyncClient | None = None,
    schema: str | None = None,
) -> dict[str, Any]:
    local_hits = await fuzzy_watchlist_lookup(conn, party_name)
    cached = _cache_get(party_name)
    if cached is not None and client is None:
        cached = {**cached, "local_hits": local_hits, "cached": True}
        return cached

    settings = get_settings()
    if not settings.opensanctions_api_key and client is None:
        return {
            "status": "FAILED",
            "reason": "OPENSANCTIONS_API_KEY is not set",
            "hits": [],
            "local_hits": local_hits,
        }

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=5.0)
    try:
        response = await http.post(
            MATCH_URL,
            headers={"Authorization": f"ApiKey {settings.opensanctions_api_key}"},
            json={"queries": {"q1": {"schema": schema or party_schema(party_name), "properties": {"name": [party_name]}}}},
        )
        response.raise_for_status()
        body = response.json()
        results = body.get("responses", {}).get("q1", {}).get("results", [])
        hits = [
            {
                "hit_id": item.get("id"),
                "caption": item.get("caption"),
                "score": item.get("score"),
                "datasets": item.get("datasets", []),
            }
            for item in results
        ]
        payload = {"status": "OK", "reason": None, "hits": hits, "local_hits": local_hits}
        if owns_client:
            _cache_put(party_name, {"status": "OK", "reason": None, "hits": hits})
        return payload
    except httpx.HTTPError as exc:
        return {
            "status": "FAILED",
            "reason": type(exc).__name__,
            "hits": [],
            "local_hits": local_hits,
        }
    finally:
        if owns_client:
            await http.aclose()
