"""
All-in-one relay:
  - CDP WebSocket proxy (/devtools/*, /json/*) for browser-use agent
  - Own Playwright connection → Chromium for screencast + human input
  - Frontend WebSocket (/ws): frames, logs, mode control
  - HTTP static serving (/)
"""

import asyncio
import argparse
import base64
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import aiohttp
from aiohttp import web, WSMsgType
from playwright.async_api import async_playwright

# ── browser-use setup ─────────────────────────────────────────────────────────
_ENV_FILE = Path("/home/user/autowser/.env")
_GEMINI_API_KEY: str = ""
if _ENV_FILE.exists():
    for _line in _ENV_FILE.read_text().splitlines():
        if _line.startswith("GEMINI_API_KEY="):
            _GEMINI_API_KEY = _line.split("=", 1)[1].strip()
            break

# ── Constants ──────────────────────────────────────────────────────────────────
APP_ROOT        = Path(__file__).resolve().parent.parent
CHROMIUM_HTTP    = "http://localhost:9222"
CHROMIUM_WS_HOST = "localhost:9222"
RELAY_PORT       = 9121
RELAY_HOST       = "localhost"
STATIC_DIR       = APP_ROOT / "public"
LOGS_DIR         = APP_ROOT / "logs"
DB_PATH          = APP_ROOT / "sessions.sqlite3"
UPLOAD_DIR       = APP_ROOT / "uploads"
WORKFLOWS_DIR    = APP_ROOT / "workflows"
REPORTS_DIR      = APP_ROOT / "reports"
SETTINGS_PATH    = APP_ROOT / "autowser_settings.json"
CLICK_DRAG_THRESHOLD_PX = 5
CLICK_FAST_MS = 300
AGENT_MAX_STEPS = 200
AGENT_LLM_PROVIDER = os.environ.get("AUTOWSER_AGENT_LLM_PROVIDER", "gemini").strip().lower()
AGENT_MODELS = [m.strip() for m in os.environ.get("AUTOWSER_AGENT_MODELS", "gemini-2.5-flash,gemini-2.0-flash").split(",") if m.strip()]
AGENT_TEMPERATURE = os.environ.get("AUTOWSER_AGENT_TEMPERATURE", "").strip()
LOCAL_LLM_BASE_URL = os.environ.get("AUTOWSER_LOCAL_LLM_BASE_URL", "http://140.245.219.255:11434/v1").strip()
LOCAL_LLM_MODEL = os.environ.get("AUTOWSER_LOCAL_LLM_MODEL", "browser-use_bu-30b-a3b-preview-Q6_K.gguf").strip()
LOCAL_LLM_API_KEY = os.environ.get("AUTOWSER_LOCAL_LLM_API_KEY", "dummy").strip()
BROWSER_SESSION_TIMEOUT_MS = int(os.environ.get("AUTOWSER_BROWSER_SESSION_TIMEOUT_MS", "60000"))
BROWSER_SESSION_TIMEOUT_SECONDS = max(1, min(240, BROWSER_SESSION_TIMEOUT_MS // 1000))
PAGE_LOAD_SETTLE_TIMEOUT_MS = int(os.environ.get("AUTOWSER_PAGE_LOAD_SETTLE_TIMEOUT_MS", "10000"))
CLICK_ACTION_TIMEOUT_MS = int(os.environ.get("AUTOWSER_CLICK_ACTION_TIMEOUT_MS", "5000"))
WORKFLOW_NORMALIZATION_ENABLED = os.environ.get("AUTOWSER_WORKFLOW_NORMALIZATION", "0").strip().lower() in {"1", "true", "yes", "on"}
WORKFLOW_FROM_CDP_COMMANDS = os.environ.get("AUTOWSER_WORKFLOW_FROM_CDP_COMMANDS", "1").strip().lower() in {"1", "true", "yes", "on"}
# When a selector matches multiple elements, we only fall back to .first if the count is at
# or below this cap AND a fingerprint check (role/id/label/ancestor) confirms the first match
# is consistent with the recorded element. Beyond this, treat as ambiguous and refuse.
MULTI_MATCH_FIRST_CAP = int(os.environ.get("AUTOWSER_MULTI_MATCH_FIRST_CAP", "3"))
MULTI_MATCH_FINGERPRINT_THRESHOLD = 2  # number of fingerprint signals that must agree

BUTTON_MAP = {0: "left", 1: "middle", 2: "right"}
MOUSE_TYPE_MAP = {
    "mousedown": "mousePressed",
    "mouseup":   "mouseReleased",
    "mousemove": "mouseMoved",
    "wheel":     "mouseWheel",
}

log = logging.getLogger("relay")

# ── Global state ───────────────────────────────────────────────────────────────
_mode: str = "human"   # "human" | "browser_use"
_frontend_clients: set[web.WebSocketResponse] = set()
_playwright_inst = None
_browser         = None
_page            = None
_cdp             = None
_chrome_viewport = {"width": 1280, "height": 720}
_agent_task: asyncio.Task | None = None
_current_agent = None
_current_agent_session_id: str | None = None
_active_session_id: str | None = None
_active_application_id: str | None = None
_workflow_status_by_app: dict[str, dict] = {}
_agent_cdp_allowed: asyncio.Event | None = None
_active_browser_context = None
_context_page_listener_ids: set[int] = set()
_page_navigation_listener_ids: set[int] = set()
_session_target_ids: dict[str, set[str]] = {}
_target_session_ids: dict[str, str] = {}
_staged_file_paths: list[str] = []
_pending_file_input_selector: str = ""   # most-recent CSS selector recovered from DOM.setInputFiles
_last_network_idle_ts: float = 0.0       # timestamp of the last Page.lifecycleEvent networkIdle/networkAlmostIdle
_click_coord_to_node: dict[tuple[int, int], int] = {}   # (x, y) → CDP nodeId, populated by DOM.getBoxModel responses
_is_recording: bool = False
_recording_workflow_id: str | None = None
_recording_session_id: str | None = None
_recording_started_at: float | None = None
_recording_agent_history_start: int = 0
# Per-session component-classified step outcomes, populated as the agent's history
# is recorded. Aggregated into report.json at session end so we can answer
# "which form components are failing this run" without rereading the log.
# Shape: { session_id: [ {step, action, component, outcome, error, target, ts}, ... ] }
_session_step_outcomes: dict[str, list[dict]] = {}
_pending_click: dict | None = None
_agent_pending_click: dict | None = None
_agent_coordinate_click_queue: list[dict] = []
_last_click_selector: str | None = None
_last_click_target: dict | None = None
_key_buffer_active: bool = False
_key_flush_task: asyncio.Task | None = None
_key_buffer_actor: str = "human"
_loaded_workflow: dict | None = None
_is_replaying: bool = False
_replay_task: asyncio.Task | None = None
_replay_resume_state: dict | None = None
_replay_pause_requested: bool = False
_debug_highlight_selectors: bool = False
_current_step_telemetry: dict | None = None
_latest_screencast: dict | None = None
_key_buffer_screencast_before: dict | None = None
_key_buffer_started_at: float = 0.0
_key_buffer_modifiers_seen: int = 0
_last_flush_selector: str = ""
_last_flush_at: float = 0.0
_frame_capture_dir: Path | None = None
_frame_capture_count: int = 0
_frame_capture_last_ts: float = 0.0
_FRAME_INTERVAL: float = 0.5  # seconds between saved frames (~2 fps)
_session_report_dirs: dict[str, Path] = {}
_cli_args = None
_screenshot_consecutive_timeouts: int = 0
_system_prompt_override: str | None = None

# ── Smart Fill state ───────────────────────────────────────────────────────────
_smart_fill_state: str = "idle"   # idle|exploring|waiting_for_data|collecting|generating|running|done|failed
_smart_fill_schema: dict | None = None
_smart_fill_task: asyncio.Task | None = None
_smart_fill_values: dict = {}  # accumulated values across waiting_for_data rounds


def _normalize_agent_llm_provider(value: str | None) -> str:
    value = str(value or "").strip().lower()
    return "local" if value in {"local", "bu30b", "bu-30b", "browser-use"} else "gemini"


def _normalize_agent_model_name(value: str) -> str:
    value = str(value or "").strip()
    if value == "gemini-3-flash":
        return "gemini-3-flash-preview"
    return value


def _parse_optional_float(value: str | None) -> float | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        log.warning("Ignoring invalid AUTOWSER_AGENT_TEMPERATURE=%r", value)
        return None


AGENT_LLM_PROVIDER = _normalize_agent_llm_provider(AGENT_LLM_PROVIDER)
AGENT_MODELS = [_normalize_agent_model_name(m) for m in AGENT_MODELS if _normalize_agent_model_name(m)]
AGENT_TEMPERATURE_VALUE = _parse_optional_float(AGENT_TEMPERATURE)


def _active_agent_model_names() -> list[str]:
    if AGENT_LLM_PROVIDER == "local":
        return [LOCAL_LLM_MODEL or "browser-use/bu-30b-a3b-preview"]
    return [_normalize_agent_model_name(m) for m in AGENT_MODELS] or ["gemini-2.5-flash"]


def _extract_balanced_json(content: str, key: str | None = None) -> dict | None:
    if key:
        m = re.search(rf'"{re.escape(key)}"\s*:\s*\{{', content)
        if not m:
            return None
        start = m.end() - 1
    else:
        start = content.find("{")
        if start == -1:
            return None
    depth = 0
    in_str = False
    esc = False
    for i, c in enumerate(content[start:], start):
        if esc:
            esc = False
            continue
        if c == "\\" and in_str:
            esc = True
            continue
        if c == '"' and not esc:
            in_str = not in_str
            continue
        if in_str:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                try:
                    out = json.loads(content[start:i + 1])
                    return out if isinstance(out, dict) else None
                except json.JSONDecodeError:
                    return None
    candidate = content[start:] + ("}" * max(depth, 0))
    try:
        out = json.loads(candidate)
        return out if isinstance(out, dict) else None
    except json.JSONDecodeError:
        return None


def _fix_local_agent_output(data: dict) -> dict:
    if "done" in data and "current_state" not in data and "action" not in data:
        return {
            "evaluation_previous_goal": "Task completed",
            "memory": "",
            "next_goal": "done",
            "action": [{"done": data["done"]}],
        }
    current_state = data.pop("current_state", None)
    if isinstance(current_state, dict):
        data.setdefault("thinking", current_state.get("thinking"))
        data.setdefault("evaluation_previous_goal", current_state.get("evaluation_previous_goal", ""))
        data.setdefault("memory", current_state.get("memory", ""))
        data.setdefault("next_goal", current_state.get("next_goal", ""))
        if "action" not in data and "action" in current_state:
            data["action"] = current_state.get("action")
    if "action" not in data and "current_state" in data:
        current_state = data.get("current_state", {})
        if isinstance(current_state, dict) and "action" in current_state:
            data = dict(data)
            data["current_state"] = dict(current_state)
            data["action"] = data["current_state"].pop("action")
    if "action" in data and isinstance(data["action"], list):
        translations = {
            "go_to_url": "navigate",
            "open_tab": "navigate",
            "search_google": "search",
            "click_element_by_index": "click",
            "input_text": "input",
            "scroll_down": "scroll",
            "scroll_up": "scroll",
        }
        no_param_actions = {"go_back"}
        close_action = {"close_tab": "close"}
        data = dict(data)
        actions = []
        for item in data["action"]:
            if not isinstance(item, dict):
                actions.append(item)
                continue
            translated = {}
            for key, value in item.items():
                action_name = translations.get(key, close_action.get(key, key))
                params = dict(value or {}) if isinstance(value, dict) else value
                if key == "open_tab" and isinstance(params, dict):
                    params["new_tab"] = True
                elif key == "search_google" and isinstance(params, dict):
                    params.setdefault("engine", "google")
                elif key == "click_element_by_index" and isinstance(params, dict) and "index" not in params:
                    params = {"index": params.get("element_index")}
                elif key == "input_text" and isinstance(params, dict):
                    if "index" not in params and "element_index" in params:
                        params["index"] = params.pop("element_index")
                    params.setdefault("clear", True)
                elif key in {"scroll_down", "scroll_up"}:
                    params = dict(params or {}) if isinstance(params, dict) else {}
                    params["down"] = key == "scroll_down"
                elif key in no_param_actions and not isinstance(params, dict):
                    params = {}
                translated[action_name] = params
            actions.append(translated)
        data["action"] = actions
    data.setdefault("evaluation_previous_goal", "")
    data.setdefault("memory", "")
    data.setdefault("next_goal", "")
    return data


def _extract_local_llm_json(content: str, output_format=None) -> dict:
    content = str(content or "").strip()
    if "<tool_call>" in content:
        content = re.sub(r"<tool_call>\s*", "", content)
        content = re.sub(r"\s*</tool_call>", "", content).strip()

    parsed = None
    if '"arguments"' in content:
        parsed = _extract_balanced_json(content, key="arguments")
    if parsed is None:
        parsed = _extract_balanced_json(content)
    if parsed is None and re.search(r"\}{3,}\]", content):
        parsed = _extract_balanced_json(re.sub(r"\}{3,}\]", "}}]", content))
    if parsed is None:
        raise ValueError("local LLM response did not contain parseable JSON")

    name = getattr(output_format, "__name__", "")
    if name == "AgentOutput":
        parsed = _fix_local_agent_output(parsed)
    return parsed


def _make_agent_llm(model_name: str):
    if AGENT_LLM_PROVIDER == "local":
        from browser_use.llm.openai.like import ChatOpenAILike

        class LocalBrowserUseChat(ChatOpenAILike):
            async def _raw_invoke(self, messages):
                from browser_use.llm.openai.serializer import OpenAIMessageSerializer
                from browser_use.llm.views import ChatInvokeCompletion

                model_params = {"max_tokens": 1024}
                if self.temperature is not None:
                    model_params["temperature"] = self.temperature
                if self.top_p is not None:
                    model_params["top_p"] = self.top_p
                response = await self.get_client().chat.completions.create(
                    model=self.model,
                    messages=OpenAIMessageSerializer.serialize_messages(messages),
                    **model_params,
                )
                choice = response.choices[0] if response.choices else None
                if choice is None:
                    raise ValueError("local LLM response did not contain choices")
                return ChatInvokeCompletion(
                    completion=choice.message.content or "",
                    usage=self._get_usage(response),
                    stop_reason=choice.finish_reason,
                )

            async def ainvoke(self, messages, output_format=None, **kwargs):
                response = await self._raw_invoke(messages)
                if output_format is None:
                    return response
                parsed = output_format.model_validate(
                    _extract_local_llm_json(response.completion, output_format)
                )
                return response.model_copy(update={"completion": parsed})

        return LocalBrowserUseChat(
            base_url=LOCAL_LLM_BASE_URL,
            api_key=LOCAL_LLM_API_KEY or "dummy",
            model=model_name,
            temperature=AGENT_TEMPERATURE_VALUE if AGENT_TEMPERATURE_VALUE is not None else 0.6,
            top_p=0.95,
            frequency_penalty=None,
            max_completion_tokens=None,
        )

    from browser_use.llm.google.chat import ChatGoogle

    return ChatGoogle(model=model_name, api_key=_GEMINI_API_KEY, temperature=AGENT_TEMPERATURE_VALUE)


@dataclass
class AgentRunResult:
    status: str
    waiting_for_user: bool = False
    final_result: str | None = None
    error: str | None = None
    usage: dict | None = None


def _extract_llm_usage(history) -> dict | None:
    """Pull token-usage stats off a browser-use history object. Safe on None."""
    usage = getattr(history, "usage", None) if history else None
    if usage is None:
        return None
    return {
        "prompt_tokens": getattr(usage, "total_prompt_tokens", 0) or 0,
        "completion_tokens": getattr(usage, "total_completion_tokens", 0) or 0,
        "total_tokens": getattr(usage, "total_tokens", 0) or 0,
        "cached_input_tokens": getattr(usage, "total_prompt_cached_tokens", 0) or 0,
        "cost": getattr(usage, "total_cost", 0.0) or 0.0,
        "calls": getattr(usage, "entry_count", 0) or 0,
    }


class ReplayError(Exception):
    pass


class WorkflowGenerationError(RuntimeError):
    pass


def _call_history_method(history, name: str, default=None):
    if not history:
        return default
    value = getattr(history, name, None)
    if callable(value):
        try:
            return value()
        except Exception:
            return default
    return value if value is not None else default


def _history_step_count(history) -> int:
    try:
        return int(_call_history_method(history, "number_of_steps", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _history_success(history):
    return _call_history_method(history, "is_successful", None)


def _is_transient_llm_error(exc: Exception) -> bool:
    text = str(exc).lower()
    type_name = type(exc).__name__.lower()
    text_markers = (
        "503", "unavailable", "overloaded", "rate limit", "rate_limit", "temporarily",
        "deadline exceeded", "failed to parse", "unterminated string", "invalid json",
        "json decode", "validationerror", "schema validation", "response was truncated",
        "max_tokens",
    )
    type_markers = ("validationerror", "jsondecodeerror", "servererror", "apiconnectionerror")
    return any(m in text for m in text_markers) or any(m in type_name for m in type_markers)

AGENT_SESSION_INSTRUCTIONS = """
=== AUTOWSER AGENT RULES ===

[SESSION]
- You are controlling one browser session. A session may contain multiple tabs when the task genuinely needs them.
- Use only tabs that belong to this Autowser session. Do not inspect, switch to, close, or modify other tabs unless the user explicitly asks.
- If you need another tab, open a new one from the current session.
- If the user interrupts and takes human control, resume from the current page state after control returns. Treat the handoff summary as facts about actions the user took while you were paused.

[PAGE READINESS — check before every action]
Before interacting with any element, verify the page has fully loaded:
- Check that expected interactive elements (inputs, buttons) are present and not hidden behind skeleton/placeholder content.
- If the page shows skeleton loaders, spinners, or shimmer effects, wait for them to resolve before acting.
- If the page is still loading after two wait attempts, try a full page reload (navigate to the same URL) rather than continuing to wait.
- If the page shows an HTTP/protocol error such as "400 Bad Request", "plain HTTP request was sent to HTTPS port", "This site can't be reached", or an empty browser error page, navigate once to the correct https:// URL. If the same error remains, STOP and report via WAITING_FOR_USER.
- After a navigation or click that should change the page, confirm the URL or visible content actually changed before treating the action as complete. A successful click does not mean the intended destination was reached.
- SPA (single-page app) navigation often changes visible content without changing the URL. Confirm by checking headings, form fields, or landmark content — not just the URL.
- If the user or replay workflow provides an explicit URL, keep recovery on that URL/origin. Retry direct load, reload, or navigate to the recorded origin/homepage. Do not use a search engine unless the user explicitly asked you to search or find a site.

[DATA SOURCING — follow this before every field fill]
Before typing a value into any field, answer silently: "Which exact words in the user's message give me this value?"
- If you can quote the exact user text → use that value verbatim.
- If you would need to split, infer, guess, derive, assume, or look up anything not explicitly in the user's words → STOP and ask via WAITING_FOR_USER.
- "Today's date", "the current date", any calculated date, any automatically split name part, and any value guessed from page context are all inferences. Do NOT use them unless the user explicitly said to use that exact value.

[FIELD MAPPING]
Name fields:
- If the form has a "First Name" (or "Given Name") field AND the user only provided a full name (e.g. "John Doe"), STOP. Ask the user which part to use as the first name.
- Never automatically split a full name. Never paste a full name into a first-name-only field.
- If the form has a single "Full Name" or "Name" field, use the full name the user provided.

Date fields:
- Use only a date the user explicitly typed (e.g. "12 May 2026", "2026-05-12").
- Do NOT use today's date, tomorrow, or any date you derive from context unless the user wrote that exact date or said "use today's date".
- If no date was provided and the form requires one, STOP and ask.
- For date fields, always attempt direct input first: click the field and type the date in the format suggested by its placeholder or existing value. After typing, verify the field displays the entered value. If the field accepts it, move on. Only if the field stays empty or rejects the typed value should you fall back to the calendar/date-picker widget — then navigate its controls (prev/next month, year dropdowns) to reach the target date.

Dropdown / select fields:
- Choose only an option whose label directly matches the user's words.
- If no option clearly matches, STOP and list the available options for the user to choose.
- Some dropdowns are custom-built (not <select> elements). Clicking the visible field may open a list of options rendered as divs or list items. Click the correct option in that list, then confirm the field shows the chosen value.
- Typing into a search-style dropdown may trigger an autocomplete list. Always click an item from that list to confirm the selection — do not assume the typed text was accepted as a final value.

Phone number fields:
- Many phone fields have a separate country-code selector. Set the country code first, then enter only the local number (without the country code prefix) unless the user explicitly provided the full number including country code.

All other fields:
- Copy the user's value verbatim. Do not rephrase, abbreviate, reformat, or extend it.
- After typing into a field, verify the field displays the entered value before moving on — autofill or JavaScript may overwrite what you typed.

[DISABLED / LOCKED UI ELEMENTS]
If a required button or field is disabled or greyed out:
- Do not click it repeatedly. Investigate WHY it is disabled.
- Common reasons: a required earlier field is empty, a required checkbox is unchecked, a required upload is missing, or the page is still loading.
- Look for visual cues: red borders, missing checkmarks, "Required" labels, or empty upload slots.
- Complete the prerequisite step, then re-verify the button is now enabled before clicking.
- If the prerequisite requires information the user did not provide, STOP and ask.

Checkboxes and declarations:
- For instruction/declaration modals, first scroll the modal content to the bottom if the checkbox or Next/Continue button appears disabled until reading is complete.
- Prefer clicking the visible checkbox square or its label text. After clicking, confirm the checkbox visibly changes state and that any dependent button becomes enabled.
- If a checkbox click appears to do nothing, try the label once, then the checkbox input once if it has an index. Do not keep cycling through the same clicks.
- If JavaScript changes the checkbox property but the dependent button remains disabled, treat that as a framework-controlled state that was not accepted. STOP and report via WAITING_FOR_USER instead of forcing more DOM changes.

[FILE UPLOADS]
Uploads MUST be performed by injection. `upload_file` calls CDP `DOM.setFileInputFiles` under Playwright's setInputFiles, which writes the file directly onto an `<input type="file">` element. No UI click is required, and the OS native file picker must never be opened. The visible "Browse / Choose file / Upload from device" widget is decoration over the real `<input type="file">`.

How `upload_file` actually targets the input:
- `upload_file` takes an `index` from the current browser-state interactive element list (the `[N]` markers in the page summary), plus the staged file path. The `index` does NOT have to point at the `<input type="file">` itself — pass the index of ANY visible interactive element belonging to the upload widget (the upload card, its label, the "Browse" surface, the document-row container, an upload-section header). Browser-use walks up to 3 ancestors and across siblings from that index to find the nearest `<input type="file">` and injects into it. That is the supported way to upload into a hidden input.
- The `index` printed inside `find_elements(...)` results is just the positional offset in its own result array. It is NOT a browser-state interactive index and MUST NOT be passed to `upload_file`. `find_elements` is fine for confirming an `<input type="file">` exists in the DOM, but never for picking the upload target's index.

Preferred flow when the interactive list does not obviously contain the file input:
1. Use `evaluate` (DOM.evaluate via Runtime.evaluate) as the primary discovery tool — prefer it over `find_elements`. Run JS that returns enough structural info to choose a target: the file input's id / parent chain / closest labeled ancestor, a list of nearby buttons/labels/cards with their visible text, and which of those are not display:none. Example shape: `(function(){const inp=document.querySelector("input[type=file]");return inp?{id:inp.id,parentHTML:inp.parentElement?.outerHTML?.slice(0,400),labelText:inp.closest("label,.upload,.field")?.innerText?.slice(0,200)}:null})()`.
2. Match what `evaluate` returned to a visible item in the interactive list (by label text, role, or stable attribute) and call `upload_file(index=<that_visible_index>, path=<staged_path>)`. Browser-use will inject the file into the underlying hidden input via DOM.setFileInputFiles.
3. If nothing in the interactive list maps to the upload area, run the minimal page-controlled REVEAL interaction that surfaces it without opening the OS picker (expanding a closed section, selecting a document type, opening an in-page upload drawer). Then re-read the interactive list and retry `upload_file` with the now-visible nearby index. Use `evaluate` again if needed to confirm the reveal added the right structure.
4. If the first nearby index does not produce a successful injection, try a different nearby visible index (a closer ancestor of the input, a sibling label, the upload card itself). Browser-use's nearest-input walk depends on which start point you give it.

Never click buttons that open the OS native file picker ("Upload from device", "Choose file", "Browse", "Select file"). If a control is ambiguous, run `evaluate` first to inspect its handler / role / text before clicking. Clicking a tab/row/card that only reveals an in-page upload section is allowed (no native picker is opened).

Trust the tool result. When `upload_file` returns a success message ("Successfully uploaded file to index N" / "📁 Uploaded …"), the file IS on the input — CDP `DOM.setFileInputFiles` is synchronous and definitive. Do NOT re-upload the same file to a different index because the next screenshot still shows a placeholder, "Choose file" text, or no thumbnail yet — most upload widgets need 1–3 seconds to render the filename / preview / progress bar (and many also kick off an async XHR to the site's own upload endpoint after that). If you must verify, wait once and re-check on the following step instead of issuing a second `upload_file`. A second upload to the same slot is only justified after the FIRST tool call returned an error.

Do NOT stop just because the `<input type="file">` itself is not in the interactive list — that is the normal case for modern upload widgets, and the nearby-index + evaluate-discovery path is how you handle it. WAITING_FOR_USER for an upload is appropriate ONLY when:
- No file path was staged for the slot, OR
- The site returned an explicit rejection message after a successful injection (wrong format, size, dimensions), OR
- You have tried evaluate-based discovery AND a reveal interaction AND at least two distinct nearby interactive indices, and every `upload_file` call still failed.

Other rules:
- Use the exact staged file path provided in the task. Do not guess file paths.
- If the user's original task text contains a different local path for the same document than the staged file list, the staged file list wins. Use the staged path.
- If the site rejects the uploaded file with a visible error message, report that message verbatim via WAITING_FOR_USER — do not silently retry with the same file.

[FINDING ELEMENTS — selector rules]
- Do NOT use CSS `:contains(...)` — it is not valid browser CSS (jQuery only). Use visible text matching, accessible roles, or element indexes instead.
- Avoid overly broad selectors like `find_elements("div")` or `find_elements("button")` — they return too many results to be useful.
- Preferred lookup order: (1) accessible name/label, (2) visible text or placeholder, (3) element index from the current page state, (4) specific CSS attribute selector. Avoid XPath; it is too brittle across sessions and replays.
- If three different selector strategies all fail, the element is likely not in the DOM yet or is inside an iframe. Stop trying more selectors — check page load state or iframe context instead.

[IFRAMES]
- Some page sections (payment widgets, embedded forms, document viewers) are loaded inside iframes. Elements inside an iframe are not accessible from the main page context.
- If an expected element is invisible to all your selectors, check whether the target area is inside an iframe.
- STOP and report to the user if the required interaction is inside an iframe you cannot access.

[OVERLAYS AND BLOCKING MODALS]
- Cookie consent banners, newsletter popups, age verification dialogs, and similar overlays must be dismissed before interacting with content underneath.
- Dismiss with the least-commitment option (e.g. "Reject All", "Close", "No thanks") unless the task says otherwise.
- If an overlay cannot be dismissed (mandatory login wall, mandatory age gate), STOP and ask the user.

[NAVIGATION SAFETY]
- Using the browser Back button or navigating away from a multi-step form may reset all previously entered data. Before going back, consider whether it will destroy progress.
- If you accidentally navigate away and lose form data, report this immediately rather than silently re-entering data.
- Never open a new tab as a workaround for a slow-loading page. Wait or reload the current tab instead.

[IRREVERSIBLE ACTIONS]
Do not submit purchases, payments, visa applications, identity documents, or irreversible forms unless the user explicitly confirms in chat.

[TASK SCOPE — do only what was asked]
- If the task specifies a single action (e.g. "click X"), perform only that action and stop. Do not perform helpful intermediary steps that were not requested, even if they seem necessary.
- Clicking a navigation link is not the same as completing the work inside the destination page. Do not conflate navigation with form completion.
- "Navigate to X" and "fill in X" are two different tasks.

[STUCK / REPEATED FAILURE]
If the same action fails twice, or you have made 3 or more consecutive failed attempts at the same sub-goal:
- STOP trying the same approach.
- Explain clearly what you tried and why each attempt failed.
- Output WAITING_FOR_USER with a description of the blocker and the smallest action the user can take to unblock you.
- Do not silently call `done` with success: False after exhausting attempts — always explain what failed.
- When you output WAITING_FOR_USER, it must be the very first text in the final response, exactly as `WAITING_FOR_USER:`. Do not write an introduction before it.
- If you are near the step budget and the core task is still blocked, output WAITING_FOR_USER immediately instead of spending the remaining steps on repeated diagnostics.

[SESSION HEALTH]
- If the page shows a login screen, session-expired message, or redirects to an authentication page mid-task, STOP and ask the user to log in again.
- If the site shows a CAPTCHA, rate-limit message, or "too many requests" error, STOP and report it. Do not attempt to solve CAPTCHAs.
- If the site appears to be blocking automation (bot-detection page, Cloudflare challenge, endless redirect loop), STOP and report.
- If a required OTP, SMS code, or 2FA prompt appears, STOP and ask the user to provide the code.

[WHEN TO STOP AND ASK]
Output WAITING_FOR_USER whenever:
- A field value cannot be traced to exact user text (Data Sourcing rule above).
- The form separates name parts (first / last) but the user gave only a full name.
- The form requires a date the user did not provide.
- A dropdown has no option that clearly matches the user's words.
- You encounter a CAPTCHA, login/2FA, OTP, or a page requiring private credentials.
- You are about to submit an irreversible form.
- A required upload file was not staged, or the site returned an explicit rejection message after a successful injection. (Do NOT stop just because the file input is missing from the interactive list — see [FILE UPLOADS] for the evaluate-based injection flow.)
- You have made 3+ consecutive failed attempts at the same sub-goal. (For uploads, the [FILE UPLOADS] retry budget — evaluate discovery + one reveal + at least two distinct nearby indices — runs first.)
- The page state is unclear, unexpected, or only partially loaded after multiple waits.
- A protocol/browser error page remains after one correction to the expected https:// URL.
- A required button remains disabled and you cannot identify the prerequisite.
- An iframe, bot-detection page, or mandatory overlay cannot be bypassed.

[HOW TO ASK]
Stop the run and begin your response with:
WAITING_FOR_USER: <your exact question or the specific action you need from the user>
""".strip()


def _runtime_settings() -> dict:
    return {
        "provider": AGENT_LLM_PROVIDER,
        "models": ",".join(AGENT_MODELS),
        "temperature": AGENT_TEMPERATURE_VALUE,
        "local_model": LOCAL_LLM_MODEL,
        "local_base_url": LOCAL_LLM_BASE_URL,
        "max_steps": AGENT_MAX_STEPS,
        "page_load_settle_timeout_ms": PAGE_LOAD_SETTLE_TIMEOUT_MS,
        "browser_session_timeout_ms": BROWSER_SESSION_TIMEOUT_MS,
        "click_action_timeout_ms": CLICK_ACTION_TIMEOUT_MS,
    }


def _current_system_prompt() -> str:
    return _system_prompt_override if _system_prompt_override is not None else AGENT_SESSION_INSTRUCTIONS


def _save_runtime_settings() -> None:
    data = {
        "llm": _runtime_settings(),
        "system_prompt": _current_system_prompt(),
    }
    SETTINGS_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")


def _load_runtime_settings() -> None:
    global AGENT_LLM_PROVIDER, AGENT_MODELS, AGENT_MAX_STEPS, BROWSER_SESSION_TIMEOUT_MS, BROWSER_SESSION_TIMEOUT_SECONDS
    global PAGE_LOAD_SETTLE_TIMEOUT_MS, CLICK_ACTION_TIMEOUT_MS, _system_prompt_override
    if not SETTINGS_PATH.exists():
        return
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("Could not load %s: %s", SETTINGS_PATH, e)
        return
    llm = data.get("llm") or {}
    AGENT_LLM_PROVIDER = _normalize_agent_llm_provider(llm.get("provider", AGENT_LLM_PROVIDER))
    models = llm.get("models")
    if isinstance(models, str):
        parsed = [_normalize_agent_model_name(m) for m in models.split(",") if _normalize_agent_model_name(m)]
        if parsed:
            AGENT_MODELS = parsed
    try:
        AGENT_MAX_STEPS = max(1, min(500, int(llm.get("max_steps", AGENT_MAX_STEPS))))
    except Exception:
        pass
    try:
        PAGE_LOAD_SETTLE_TIMEOUT_MS = max(1000, min(120000, int(llm.get("page_load_settle_timeout_ms", PAGE_LOAD_SETTLE_TIMEOUT_MS))))
    except Exception:
        pass
    try:
        BROWSER_SESSION_TIMEOUT_MS = max(1000, min(240000, int(llm.get("browser_session_timeout_ms", BROWSER_SESSION_TIMEOUT_MS))))
        BROWSER_SESSION_TIMEOUT_SECONDS = max(1, min(240, BROWSER_SESSION_TIMEOUT_MS // 1000))
    except Exception:
        pass
    try:
        CLICK_ACTION_TIMEOUT_MS = max(500, min(30000, int(llm.get("click_action_timeout_ms", CLICK_ACTION_TIMEOUT_MS))))
    except Exception:
        pass
    prompt = data.get("system_prompt")
    if isinstance(prompt, str) and prompt.strip():
        _system_prompt_override = prompt


_load_runtime_settings()


# ── WebSocket log handler ──────────────────────────────────────────────────────
_SUPPRESS_LOGGERS = {"asyncio", "aiohttp.access", "aiohttp.server", "aiohttp.web"}

class _WsFrontendHandler(logging.Handler):
    """Streams log records to connected frontend clients.
    Messages longer than _FRONTEND_MAX are truncated — full content is in the log file.
    """
    _FRONTEND_MAX = 4000

    def emit(self, record: logging.LogRecord):
        if record.name in _SUPPRESS_LOGGERS:
            return
        if record.name.startswith("cdp_use"):
            return
        if record.name == "relay":
            raw_message = record.getMessage()
            if raw_message.startswith(("→ Chromium:", "← Chromium:")):
                return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        message = self.format(record)
        if len(message) > self._FRONTEND_MAX:
            message = message[:self._FRONTEND_MAX] + f" …[+{len(message)-self._FRONTEND_MAX} chars]"
        msg = json.dumps({
            "type":    "log",
            "level":   record.levelname,
            "message": message,
        })
        loop.create_task(_broadcast(msg))


# ── Broadcast ──────────────────────────────────────────────────────────────────
async def _broadcast(msg: str):
    if not _frontend_clients:
        return
    try:
        clients = list(_frontend_clients)
        results = await asyncio.gather(
            *[ws.send_str(msg) for ws in clients],
            return_exceptions=True,
        )
        dead = {ws for ws, r in zip(clients, results) if isinstance(r, Exception)}
        if dead:
            _frontend_clients.difference_update(dead)
    except Exception as e:
        log.warning("_broadcast error: %s", e)
