"""Passport image extraction via Gemini.

Hardcoded to google-genai for now. The plan calls this out as the future swap
point — keep all Gemini-specific imports and request shape inside this module
so other code only sees `extract_passport(image_bytes, mime_type) -> dict`.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

# Reuse the same .env source the relay uses for GEMINI_API_KEY so deployments
# only need one key configured.
_ENV_FILE = Path("/home/user/crm_agent_setup/crm/.env")
_GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
if not _GEMINI_API_KEY and _ENV_FILE.exists():
    for line in _ENV_FILE.read_text().splitlines():
        if line.startswith("GEMINI_API_KEY="):
            _GEMINI_API_KEY = line.split("=", 1)[1].strip()
            break

def _build_prompt(fields_schema: list[dict[str, Any]]) -> str:
    """Render the form's field schema into a Gemini instruction.

    The schema names (placeholder keys like SURNAME, DATE_OF_BIRTH_VALUE) become
    the JSON keys Gemini must return; the labels/placeholders captured from the
    real form give Gemini the semantic context it needs to find the right value
    on the passport. Any field the passport doesn't reveal must come back empty.
    """
    if not fields_schema:
        raise ValueError("fields_schema must be non-empty to drive Gemini extraction")
    lines = []
    for f in fields_schema:
        name = f.get("name") or ""
        if not name:
            continue
        label = (f.get("label") or "").strip()
        placeholder = (f.get("placeholder") or "").strip()
        hint = label or placeholder or name
        lines.append(f'- "{name}": {hint}')
    schema_block = "\n".join(lines)
    return (
        "You are looking at a passport photo page. Extract whatever the passport "
        "shows for the fields listed below. Return ONLY a JSON object (no prose, "
        "no markdown fences) keyed by the exact field name in quotes. For any "
        "field the passport does not show, return the empty string for that key. "
        "Do not invent values. Dates that come from the passport must be returned "
        "in DD/MM/YYYY format. Names must keep their original case as printed.\n\n"
        "Fields:\n" + schema_block
    )


def _strip_json_fences(text: str) -> str:
    """Gemini sometimes wraps JSON in ```json ... ``` fences despite the prompt."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def is_configured() -> bool:
    return bool(_GEMINI_API_KEY)


def extract_passport(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    fields_schema: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run Gemini against a passport image, asking for the placeholders the form needs.

    The caller passes the deployed template's fields_schema; Gemini sees the
    placeholder names + their original form labels and returns a dict keyed by
    those placeholder names. Fields the passport doesn't supply come back as
    empty strings (which the caller can filter out).

    Raises RuntimeError if the API key is missing or no schema was provided.
    Returns {"_error": ..., "_raw": ...} when Gemini's body can't be parsed.
    """
    if not _GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not configured")
    if not fields_schema:
        raise RuntimeError("fields_schema is required to extract — deploy a template first")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=_GEMINI_API_KEY)
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            _build_prompt(fields_schema),
        ],
    )
    text = (response.text or "").strip()
    if not text:
        return {"_error": "empty response from Gemini"}
    try:
        parsed = json.loads(_strip_json_fences(text))
    except json.JSONDecodeError as exc:
        return {"_error": f"could not parse Gemini response as JSON: {exc}", "_raw": text}
    if not isinstance(parsed, dict):
        return {"_error": "Gemini response was not a JSON object", "_raw": text}
    return parsed
