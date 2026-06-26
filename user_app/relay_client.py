"""Thin async HTTP client around the relay's REST surface."""
from __future__ import annotations

import os
from typing import Any

import httpx

RELAY_BASE_URL = os.environ.get("AUTOWSER_RELAY_URL", "http://127.0.0.1:9121")


class RelayError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"relay returned {status}: {body}")
        self.status = status
        self.body = body


async def get_template(country: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=RELAY_BASE_URL, timeout=10.0) as client:
        r = await client.get(f"/api/templates/{country.lower()}")
    if r.status_code == 404:
        raise RelayError(404, f"no template deployed for country {country}")
    if r.status_code != 200:
        raise RelayError(r.status_code, r.text)
    return r.json()


async def launch_replay(workflow_filename: str, parameters: dict, application_id: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=RELAY_BASE_URL, timeout=30.0) as client:
        r = await client.post("/api/replay/launch", json={
            "workflow_filename": workflow_filename,
            "parameters": parameters,
            "application_id": application_id,
        })
    if r.status_code != 200:
        raise RelayError(r.status_code, r.text)
    return r.json()


async def get_status(application_id: str) -> dict[str, Any] | None:
    async with httpx.AsyncClient(base_url=RELAY_BASE_URL, timeout=10.0) as client:
        r = await client.get(f"/api/replay/status/{application_id}")
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise RelayError(r.status_code, r.text)
    return r.json()


async def cancel_replay(application_id: str) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=RELAY_BASE_URL, timeout=10.0) as client:
        r = await client.post(f"/api/replay/cancel/{application_id}")
    if r.status_code == 404:
        raise RelayError(404, f"no active replay for {application_id}")
    if r.status_code != 200:
        raise RelayError(r.status_code, r.text)
    return r.json()
