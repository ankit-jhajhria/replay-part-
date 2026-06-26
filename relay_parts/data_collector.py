"""
Collects user-supplied data for Smart Fill.

Two sources:
  1. Text — user typed values in the chat input (parsed as key=value or natural language)
  2. Files — attached photos/documents; Gemini vision extracts field values from them

Returns a flat dict: { "FIELD_KEY": "value", ... }
"""
import base64
import mimetypes
import re
from pathlib import Path

from . import runtime as rt


# ── Vision extraction ─────────────────────────────────────────────────────────

def _mime_for_file(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    if mime and mime.startswith("image/"):
        return mime
    suffix = Path(path).suffix.lower()
    return {"jpg": "image/jpeg", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png", ".webp": "image/webp", ".pdf": "application/pdf"}.get(suffix, "image/jpeg")


def _build_extract_prompt(required_inputs: list[dict]) -> str:
    lines = ["Extract the following fields from this document. Return ONLY a JSON object with the field keys and their values. If a field is not found or not legible, omit it from the JSON.\n"]
    lines.append("Fields to extract:")
    for inp in required_inputs:
        hint = f" (format: {inp['format']})" if inp.get("format") else ""
        hint += f" — {inp['description']}" if inp.get("description") else ""
        lines.append(f"  {inp['key']}{hint}")
    lines.append("\nReturn only valid JSON, no markdown fences, no explanation.")
    return "\n".join(lines)


async def _extract_from_file(file_path: str, required_inputs: list[dict]) -> dict:
    """Use Gemini vision to extract field values from an image or PDF."""
    if not rt._GEMINI_API_KEY:
        rt.log.warning("data_collector: no GEMINI_API_KEY, skipping vision extraction for %s", file_path)
        return {}

    path = Path(file_path)
    if not path.exists():
        rt.log.warning("data_collector: file not found: %s", file_path)
        return {}

    try:
        from google import genai
        from google.genai import types as genai_types

        client = genai.Client(api_key=rt._GEMINI_API_KEY)
        file_bytes = path.read_bytes()
        mime = _mime_for_file(file_path)
        prompt = _build_extract_prompt(required_inputs)

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                genai_types.Part.from_bytes(data=file_bytes, mime_type=mime),
                prompt,
            ],
        )
        raw = (response.text or "").strip()

        # Strip markdown fences if present
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

        extracted = rt.json.loads(raw)
        rt.log.info("data_collector: extracted %d fields from %s", len(extracted), path.name)
        return {k.upper().strip(): str(v).strip() for k, v in extracted.items() if v}

    except Exception as exc:
        rt.log.error("data_collector: vision extraction failed for %s: %s", file_path, exc)
        return {}


# ── Text parsing ──────────────────────────────────────────────────────────────

def _parse_text_values(text: str, required_inputs: list[dict]) -> dict:
    """
    Parse key=value pairs from user text, and also ask Gemini to extract
    values stated in natural language if we can't parse them directly.

    Examples that parse directly:
      "arrival date: 20 June 2026, address: Cinnamon Grand, Colombo"
      "INTENDED_ARRIVAL_DATE=06/20/2026"
    """
    values: dict = {}

    # Pattern 1: KEY=value or KEY: value (colon or equals, any case)
    kv_pattern = re.compile(
        r'([A-Za-z][A-Za-z0-9_ ]{2,})\s*[:=]\s*([^\n,;]+)',
        re.MULTILINE,
    )
    for match in kv_pattern.finditer(text):
        raw_key = match.group(1).strip().upper().replace(" ", "_")
        raw_val = match.group(2).strip().rstrip(",;")
        if raw_val:
            values[raw_key] = raw_val

    # Match against known required_input keys (fuzzy: strip non-alpha)
    def _normalize(s: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", s.upper())

    for inp in required_inputs:
        norm_key = _normalize(inp["key"])
        for parsed_key, val in list(values.items()):
            if _normalize(parsed_key) == norm_key or _normalize(inp.get("label", "")) == _normalize(parsed_key):
                values[inp["key"]] = val
                break

    return values


async def _extract_text_values_via_llm(text: str, required_inputs: list[dict]) -> dict:
    """Use Gemini text to extract values from natural-language user input."""
    if not rt._GEMINI_API_KEY or not required_inputs:
        return {}

    try:
        from google import genai

        client = genai.Client(api_key=rt._GEMINI_API_KEY)
        fields_desc = "\n".join(
            f"  {inp['key']}: {inp.get('label', inp['key'])} — {inp.get('description', '')} {('(format: ' + inp['format'] + ')') if inp.get('format') else ''}"
            for inp in required_inputs
        )

        # When only a few fields remain, frame it as a direct question-answer mapping
        if len(required_inputs) <= 4:
            asked = ", ".join(f"{i['label']} ({i['key']})" for i in required_inputs)
            prompt = (
                f"A form assistant asked the user to provide: {asked}\n\n"
                f"The user replied: \"{text}\"\n\n"
                f"Map the user's reply to the correct field(s) below. "
                f"For yes/no fields the value should be 'yes' or 'no'. "
                f"Return ONLY a JSON object. No markdown, no explanation.\n\nFields:\n{fields_desc}"
            )
        else:
            prompt = (
                f"The user provided this text describing their form details:\n\n\"{text}\"\n\n"
                f"Extract values for the fields below. Include any field whose value is stated or clearly implied. "
                f"For yes/no fields use 'yes' or 'no'. "
                f"Return ONLY a JSON object with field keys and their values. No markdown, no explanation.\n\nFields:\n{fields_desc}"
            )

        response = client.models.generate_content(model="gemini-2.5-flash", contents=[prompt])
        raw = (response.text or "").strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        extracted = rt.json.loads(raw)
        # Use `is not None` so "no"/false/0 values are not dropped
        result = {k.upper().strip(): str(v).strip() for k, v in extracted.items() if v is not None and str(v).strip()}
        # Sanitize phone/fax fields — LLM sometimes bleeds adjacent text into the value.
        # A phone number is digits, spaces, +, -, (, ) only. Truncate at the first word
        # boundary where non-phone characters appear.
        # Normalize nationality adjectives → country names (passport says "INDIAN", forms say "India")
        from .prompt_generator import _normalize_nationality_to_country
        nat_keys = {k for k in result if "NATIONAL" in k or "CITIZENSHIP" in k}
        for k in nat_keys:
            normalized = _normalize_nationality_to_country(result[k])
            if normalized != result[k]:
                rt.log.info("data_collector: normalized nationality %r → %r", result[k], normalized)
                result[k] = normalized

        phone_keys = {k for k in result if any(w in k for w in ("PHONE", "MOBILE", "FAX", "TEL"))}
        for k in phone_keys:
            v = result[k]
            # Keep only the leading phone-number portion (stop at first letter sequence)
            m = re.match(r'^[\d\s\+\-\(\)\.]+', v)
            if m:
                cleaned = m.group(0).strip()
                if cleaned and cleaned != v:
                    rt.log.info("data_collector: sanitized %s from %r to %r", k, v, cleaned)
                    result[k] = cleaned
        return result
    except Exception as exc:
        rt.log.debug("data_collector: LLM text extraction failed: %s", exc)
        return {}


async def _detect_dummy_intent(text: str) -> bool:
    """Ask Gemini if the user wants dummy/placeholder values — handles typos and any phrasing."""
    if not rt._GEMINI_API_KEY:
        return False
    try:
        from google import genai
        client = genai.Client(api_key=rt._GEMINI_API_KEY)
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                f'User message: "{text}"\n\n'
                f'Is the user asking to fill the remaining/missing form fields with dummy, fake, '
                f'test, or placeholder values? Answer YES or NO only.'
            ],
        )
        result = (response.text or "").strip().upper().startswith("YES")
        if result:
            rt.log.info("data_collector: LLM detected dummy intent from: %.100r", text)
        return result
    except Exception as exc:
        rt.log.debug("data_collector: dummy intent LLM check failed: %s", exc)
        return False


# ── Main entry point ──────────────────────────────────────────────────────────

async def collect(
    text: str,
    file_paths: list[str],
    required_inputs: list[dict],
    already_have: dict | None = None,
) -> tuple[dict, list[str]]:
    """
    Collect user-supplied values from text and attached files.

    already_have: values already accumulated from previous rounds (used to narrow
                  the LLM extraction context to only the fields still missing).

    Returns:
        values  — dict of {FIELD_KEY: value} for all resolved fields
        missing — list of required_input keys that are still not resolved
    """
    values: dict = {}
    accumulated = already_have or {}

    # 1. Parse direct key=value from text
    values.update(_parse_text_values(text, required_inputs))

    # 2. Vision-extract from each attached file (do before LLM so LLM has fewer gaps)
    for fp in file_paths:
        file_vals = await _extract_from_file(fp, required_inputs)
        for k, v in file_vals.items():
            if k not in values:
                values[k] = v

    # 3. LLM-extract: only for fields still missing after regex + files + accumulated
    if text.strip():
        # Narrow the context to only the fields not yet resolved
        still_needed = [
            inp for inp in required_inputs
            if not values.get(inp["key"]) and not accumulated.get(inp["key"])
        ]
        llm_inputs = still_needed if still_needed else required_inputs
        rt.log.info("data_collector: LLM extraction context — %d fields (%s)",
                    len(llm_inputs), [i["key"] for i in llm_inputs])
        llm_vals = await _extract_text_values_via_llm(text, llm_inputs)
        for k, v in llm_vals.items():
            if k not in values:
                values[k] = v

    # 4. If user asked for dummy/test data, generate placeholders for missing fields
    rt.log.info("data_collector: text received (first 300 chars): %.300r", text)
    wants_dummy = bool(re.search(
        r'\b(dumm\w*|fake|test\s+data|sample|placeholder|random|'
        r'fill\s+(?:the\s+)?rest|proceed|go\s+ahead|auto\s*fill|'
        r'use\s+default|just\s+fill|fill\s+remaining|rest\s+fill|'
        r'use\s+fake|use\s+test)\b',
        text, re.IGNORECASE,
    ))
    # Fallback: LLM intent detection handles any phrasing/typo the regex misses
    if not wants_dummy and text.strip():
        wants_dummy = await _detect_dummy_intent(text)
    rt.log.info("data_collector: wants_dummy=%s", wants_dummy)
    if wants_dummy:
        dummy_vals = await _generate_dummy_values(required_inputs, values)
        if dummy_vals:
            for k, v in dummy_vals.items():
                if k not in values or not values[k]:
                    values[k] = v
            rt.log.info("data_collector: filled %d fields with dummy values", len(dummy_vals))
        else:
            rt.log.warning("data_collector: wants_dummy=True but _generate_dummy_values returned empty")

    # 5. Compute which required fields are still missing
    missing = [
        inp["key"]
        for inp in required_inputs
        if inp["key"] not in values or not values[inp["key"]]
    ]

    rt.log.info(
        "data_collector: collected %d values, %d still missing: %s",
        len(values), len(missing), missing,
    )
    return values, missing


async def _generate_dummy_values(required_inputs: list[dict], existing: dict) -> dict:
    """Ask Gemini to generate realistic dummy/test values for all missing required fields."""
    if not rt._GEMINI_API_KEY:
        return {}
    missing_inputs = [inp for inp in required_inputs if not existing.get(inp["key"])]
    if not missing_inputs:
        return {}
    try:
        from google import genai
        client = genai.Client(api_key=rt._GEMINI_API_KEY)
        fields_desc = "\n".join(
            f"  {inp['key']}: {inp.get('label', '')} — {inp.get('description', '')} {('(format: ' + inp['format'] + ')') if inp.get('format') else ''}"
            for inp in missing_inputs
        )
        prompt = (
            "Generate realistic but clearly fictional test values for the following form fields. "
            "Use a fictional person named 'John Test Doe', born 01/15/1990, with a fictional passport. "
            "Return ONLY a JSON object with field keys and their values. No markdown, no explanation.\n\n"
            f"Fields:\n{fields_desc}"
        )
        response = client.models.generate_content(model="gemini-2.5-flash", contents=[prompt])
        raw = (response.text or "").strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        extracted = rt.json.loads(raw)
        return {k.upper().strip(): str(v).strip() for k, v in extracted.items() if v}
    except Exception as exc:
        rt.log.warning("data_collector: dummy value generation failed: %s", exc, exc_info=True)
        return {}
