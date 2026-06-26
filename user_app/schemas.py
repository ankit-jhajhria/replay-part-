"""Pydantic models for user_app request/response bodies."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CreateApplicationRequest(BaseModel):
    country: str = Field(..., min_length=1, max_length=64)


class UpdateFieldsRequest(BaseModel):
    fields: dict[str, Any]


class SubmitRequest(BaseModel):
    # Optional last-mile field override; merged on top of stored fields_json.
    overrides: dict[str, Any] = Field(default_factory=dict)


class ApplicationOut(BaseModel):
    id: str
    country: str
    status: str
    fields: dict[str, Any] = Field(default_factory=dict)
    extracted: dict[str, Any] = Field(default_factory=dict)
    passport_path: str | None = None
    photo_path: str | None = None
    relay_session_id: str | None = None
    error_message: str | None = None
    created_at: float
    updated_at: float
    # Joined live status from the relay; populated by GET handler.
    live_status: dict[str, Any] | None = None
