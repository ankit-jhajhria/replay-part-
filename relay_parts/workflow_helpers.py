from . import runtime as rt
from . import persistence as persistence
from . import workflow_building as workflow_building

# ── Workflow helpers ───────────────────────────────────────────────────────────
def _workflow_id() -> str:
    return f"wf_{rt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{rt.uuid.uuid4().hex[:4]}"


def _safe_workflow_filename(name: str) -> str:
    stem = rt.re.sub(r"[^a-zA-Z0-9_\-]", "_", rt.Path(name).stem).strip("_")[:64]
    if not stem:
        stem = "workflow"
    return f"{stem}_{int(rt.time.time())}.json"


def _proposed_workflow_path() -> rt.Path | None:
    if rt._loaded_workflow is None:
        return None
    src = (rt._loaded_workflow.get("metadata") or {}).get("loaded_from_cli")
    if src:
        p = rt.Path(src)
        return p.with_name(p.stem + ".proposed.json")
    name = rt._loaded_workflow.get("name") or rt._loaded_workflow.get("workflow_id") or "workflow"
    stem = rt.re.sub(r"[^a-zA-Z0-9_\-]", "_", rt.Path(name).stem).strip("_")[:64] or "workflow"
    return rt.WORKFLOWS_DIR / f"{stem}.proposed.json"


def _write_proposed_workflow() -> rt.Path | None:
    if rt._loaded_workflow is None:
        return None
    path = _proposed_workflow_path()
    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rt.json.dumps(rt._loaded_workflow, indent=2, ensure_ascii=True), encoding="utf-8")
        return path
    except Exception as e:
        rt.log.debug("Failed to write proposed workflow at %s: %s", path, e)
        return None


def _apply_selector_writeback(step_id, new_selector: str, max_fallbacks: int = 8) -> bool:
    if rt._loaded_workflow is None or not new_selector:
        return False
    for s in rt._loaded_workflow.get("steps", []):
        if s.get("step_id") == step_id:
            action = s.setdefault("action", {})
            fallbacks = action.get("fallback_selectors")
            if not isinstance(fallbacks, list):
                fallbacks = []
                action["fallback_selectors"] = fallbacks
            if new_selector in fallbacks or new_selector == action.get("selector"):
                return False
            fallbacks.insert(0, new_selector)
            del fallbacks[max_fallbacks:]
            return True
    return False


async def _read_validation_target_value(page, validation: dict | None) -> str | None:
    if not validation:
        return None
    vtype = validation.get("type")
    if vtype not in {"valueEquals", "checked", "selected", "fileSelected"}:
        return None
    selector = validation.get("selector")
    if not selector:
        return None
    if isinstance(selector, str) and selector.startswith("role="):
        return None
    try:
        loc = page.locator(selector)
        if await loc.count() == 0:
            return None
        el = loc.first
        if vtype in {"valueEquals", "fileSelected"}:
            return await el.input_value(timeout=500)
        if vtype == "checked":
            return "true" if await el.is_checked(timeout=500) else "false"
        return ""
    except Exception:
        return None


async def _broadcast_workflow_status(state: str, **extra):
    msg = {"type": "workflow_status", "state": state, **extra}
    if rt._active_application_id and "application_id" not in msg:
        msg["application_id"] = rt._active_application_id
    app_id = msg.get("application_id")
    if app_id:
        snapshot = dict(msg)
        snapshot["session_id"] = rt._active_session_id
        snapshot["ts"] = persistence._now()
        rt._workflow_status_by_app[app_id] = snapshot
    await rt._broadcast(rt.json.dumps(msg))


def _action_goal(action: dict | None, description: str = "") -> str:
    action = action or {}
    atype = action.get("type", "")
    if description:
        base = description
    elif atype == "navigate":
        base = f"Navigate to {action.get('url', '')}"
    elif atype == "click":
        label = action.get("element_name") or action.get("element_text") or action.get("selector") or "target"
        base = f"Click {label}"
    elif atype == "fill":
        label = action.get("element_name") or action.get("element_text") or action.get("selector") or "field"
        base = f"Fill {label}"
    elif atype == "antd_select":
        label = action.get("label_text") or action.get("element_name") or action.get("selector") or "select"
        value = action.get("value") or action.get("text") or ""
        base = f"Select {value} in {label}".strip()
    elif atype in {"upload", "upload_file"}:
        base = f"Upload {rt.Path(action.get('path', '')).name or 'file'}"
    elif atype == "press":
        base = f"Press {action.get('key', '')}"
    elif atype == "scrollIntoView":
        base = f"Scroll to {action.get('target_selector', '')}"
    elif atype == "scroll":
        base = "Scroll the page"
    elif atype == "switchToNewTab":
        base = "Switch to the newly opened tab"
    elif atype == "accept_declaration_modal":
        base = "Accept the declaration modal"
    else:
        base = atype or "Run workflow step"
    base = _clean_text(base, 220)
    if not base:
        return "Run workflow step"
    if base[:1].islower():
        base = base[:1].upper() + base[1:]
    return base


async def _replay_trace(phase: str, message: str, **extra):
    payload = {"type": "workflow_trace", "phase": phase, "message": message, **extra}
    rt.log.info("Replay trace [%s] %s", phase, message)
    await rt._broadcast(rt.json.dumps(payload))


async def _broadcast_selector_highlight(loc, label: str = "", source: str = ""):
    if not rt._debug_highlight_selectors:
        return
    boxes = []
    try:
        count = await loc.count()
    except Exception:
        count = 1
    for idx in range(min(max(int(count or 1), 1), 5)):
        try:
            item = loc.nth(idx) if hasattr(loc, "nth") and count and count > 1 else loc.first
            box = await item.bounding_box(timeout=1000)
            if box:
                boxes.append({
                    "x": round(box.get("x", 0), 1),
                    "y": round(box.get("y", 0), 1),
                    "width": round(box.get("width", 0), 1),
                    "height": round(box.get("height", 0), 1),
                })
        except Exception:
            continue
    if boxes:
        await rt._broadcast(rt.json.dumps({
            "type": "selector_highlight",
            "boxes": boxes,
            "label": label,
            "source": source,
            "step_id": (rt._current_step_telemetry or {}).get("step_id"),
        }))


async def _broadcast_workflow_snapshot(reason: str = "updated"):
    if not (rt._is_recording and rt._recording_session_id and rt._recording_started_at):
        return
    try:
        workflow = workflow_building._build_workflow_from_events(rt._recording_session_id, rt._recording_started_at, persistence._now(), rt._recording_workflow_id)
        await rt._broadcast(rt.json.dumps({
            "type": "workflow_snapshot",
            "reason": reason,
            "step_count": len(workflow.get("steps", [])),
            "workflow": workflow,
        }))
    except Exception as e:
        rt.log.debug("Could not build live workflow snapshot: %s", e)


def _schedule_workflow_snapshot(reason: str = "updated") -> None:
    try:
        loop = rt.asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_broadcast_workflow_snapshot(reason))


def _normalize_legacy_action(action: str) -> dict:
    action = (action or "").strip()
    if not action:
        raise ValueError("empty action")
    verb = action.split(" ", 1)[0]
    if verb == "navigate":
        parts = action.split(" ", 1)
        if len(parts) != 2:
            raise ValueError("navigate requires url")
        return {"type": "navigate", "url": parts[1]}
    if verb == "click":
        parts = action.split(" ", 1)
        if len(parts) != 2:
            raise ValueError("click requires selector")
        return {"type": "click", "selector": parts[1]}
    if verb == "type":
        parts = action.split(" ", 2)
        if len(parts) < 3:
            raise ValueError("type requires selector and text")
        return {"type": "fill", "selector": parts[1], "text": parts[2]}
    if verb == "scroll":
        parts = action.split()
        if len(parts) != 3:
            raise ValueError("scroll requires dx dy")
        return {"type": "scroll", "dx": int(parts[1]), "dy": int(parts[2])}
    if verb == "key":
        parts = action.split(" ", 1)
        if len(parts) != 2:
            raise ValueError("key requires key name")
        return {"type": "press", "key": parts[1]}
    raise ValueError(f"unknown action verb {verb!r}")


def _normalize_legacy_validation(method: str | None) -> dict:
    method = (method or "none").strip()
    if not method or method == "none":
        return {"type": "none"}
    parts = method.split(" ", 1)
    verb = parts[0]
    selector = parts[1] if len(parts) > 1 else ""
    if verb in {"ifExists", "notExist", "createdNew"}:
        out = {"type": verb, "selector": selector, "timeout_ms": 5000}
        if verb == "createdNew":
            out["min_delta"] = 1
        return out
    return {"type": "none"}


def _normalize_workflow(workflow) -> dict:
    if isinstance(workflow, list):
        steps = []
        for idx, item in enumerate(workflow, start=1):
            action = item.get("action", "") if isinstance(item, dict) else ""
            normalized_action = _normalize_legacy_action(action) if isinstance(action, str) else (action or {"type": "wait", "ms": 0})
            if isinstance(normalized_action, dict) and normalized_action.get("type") == "upload":
                normalized_action = dict(normalized_action)
                normalized_action["type"] = "upload_file"
            validation = item.get("validation_method", "none") if isinstance(item, dict) else "none"
            steps.append({
                "step_id": item.get("step_id", idx) if isinstance(item, dict) else idx,
                "action": normalized_action,
                "validation": _normalize_legacy_validation(validation),
                "description": item.get("description", "") if isinstance(item, dict) else "",
                "source": item.get("source", {"actor": "legacy", "event_ids": []}) if isinstance(item, dict) else {"actor": "legacy", "event_ids": []},
                "metadata": item.get("metadata", {}) if isinstance(item, dict) else {},
            })
        return {
            "schema_version": 1,
            "workflow_id": _workflow_id(),
            "source_session_id": rt._active_session_id,
            "created_at": rt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "name": "imported-workflow",
            "start_url": steps[0]["action"].get("url", "") if steps and steps[0]["action"].get("type") == "navigate" else "",
            "parameters": {},
            "steps": steps,
        }
    if not isinstance(workflow, dict):
        raise ValueError("workflow must be an object or legacy array")
    normalized = dict(workflow)
    normalized.setdefault("schema_version", 1)
    normalized.setdefault("workflow_id", _workflow_id())
    normalized.setdefault("created_at", rt.datetime.now().astimezone().isoformat(timespec="seconds"))
    normalized.setdefault("parameters", {})
    normalized.setdefault("steps", [])
    normalized_steps = []
    for idx, step in enumerate(normalized["steps"], start=1):
        step = dict(step)
        action = step.get("action")
        if isinstance(action, str):
            action = _normalize_legacy_action(action)
        if isinstance(action, dict) and action.get("type") == "upload":
            action = dict(action)
            action["type"] = "upload_file"
        validation = step.get("validation")
        if not validation and "validation_method" in step:
            validation = _normalize_legacy_validation(step.get("validation_method"))
        step["step_id"] = step.get("step_id", idx)
        step["action"] = action or {"type": "wait", "ms": 0}
        step["validation"] = validation or {"type": "none"}
        step.setdefault("description", "")
        step.setdefault("goal", _action_goal(action, step.get("description", "")))
        step.setdefault("source", {"actor": "unknown", "event_ids": []})
        step.setdefault("metadata", {})
        _demote_xpath_selectors(step)
        normalized_steps.append(step)
    normalized["steps"] = normalized_steps
    return normalized


def _prepare_workflow_for_runtime(workflow) -> dict:
    if rt.WORKFLOW_NORMALIZATION_ENABLED or isinstance(workflow, list):
        prepared = _normalize_workflow(workflow)
        warnings = prepared.setdefault("metadata", {}).setdefault("runtime_normalization_warnings", [])
        prepared["steps"] = _light_normalize_replay_steps(prepared.get("steps", []), warnings)
        return prepared
    if not isinstance(workflow, dict):
        raise ValueError("workflow must be an object or legacy array")
    prepared = dict(workflow)
    prepared.setdefault("schema_version", 1)
    prepared.setdefault("workflow_id", _workflow_id())
    prepared.setdefault("created_at", rt.datetime.now().astimezone().isoformat(timespec="seconds"))
    prepared.setdefault("parameters", {})
    prepared.setdefault("steps", [])
    prepared_steps = []
    for idx, step in enumerate(prepared["steps"], start=1):
        step = dict(step)
        step.setdefault("step_id", idx)
        step.setdefault("validation", {"type": "none"})
        step.setdefault("metadata", {})
        step.setdefault("source", {"actor": "raw", "event_ids": []})
        action = step.get("action") or {"type": "wait", "ms": 0}
        step["action"] = action
        step.setdefault("goal", _action_goal(action, step.get("description", "")))
        prepared_steps.append(step)
    prepared.setdefault("metadata", {})
    warnings = prepared["metadata"].setdefault("runtime_normalization_warnings", [])
    prepared["steps"] = _light_normalize_replay_steps(prepared_steps, warnings)
    prepared["metadata"].setdefault("workflow_normalization_enabled", False)
    prepared["metadata"].setdefault("workflow_generation_mode", "raw_microsteps")
    return prepared


def _validate_workflow_schema(workflow) -> list[dict]:
    errors = []
    try:
        workflow = _prepare_workflow_for_runtime(workflow)
    except Exception as e:
        return [{"step_id": None, "field": "workflow", "reason": str(e)}]
    steps = workflow.get("steps")
    if not isinstance(steps, list) or not steps:
        return [{"step_id": None, "field": "steps", "reason": "steps must be a non-empty list"}]
    actions = {
        "navigate", "click", "fill", "antd_select", "press", "scroll", "scrollIntoView",
        "wait", "canvas_click", "upload", "upload_file",
        "accept_declaration_modal", "switchToNewTab",
    }
    validations = {"none", "ifExists", "notExist", "createdNew", "urlMatches", "textExists", "checked", "enabled", "selected", "expanded", "valueEquals", "fileSelected", "pageChanged", "clickEffect", "modalGone"}
    for idx, step in enumerate(steps, start=1):
        sid = step.get("step_id", idx)
        if not isinstance(sid, int):
            errors.append({"step_id": sid, "field": "step_id", "reason": "must be int"})
        action = step.get("action") or {}
        validation = step.get("validation") or {}
        atype = action.get("type")
        vtype = validation.get("type")
        if atype not in actions:
            errors.append({"step_id": sid, "field": "action.type", "reason": "unknown action type"})
        if vtype not in validations:
            errors.append({"step_id": sid, "field": "validation.type", "reason": "unknown validation type"})
        has_selector = isinstance(action.get("selector"), str) and bool(action.get("selector"))
        has_chain = isinstance(action.get("selector_chain"), list) and all(isinstance(x, str) and x for x in action.get("selector_chain", [])) and bool(action.get("selector_chain"))
        has_frame = isinstance(action.get("frame_selector"), str) and bool(action.get("frame_selector"))
        has_semantic = any(action.get(k) for k in ("role", "name", "aria_label", "text", "label_text", "nearby_label_text"))
        has_coordinates = atype == "click" and isinstance(action.get("x"), (int, float)) and isinstance(action.get("y"), (int, float))
        if atype in {"click", "fill", "antd_select"} and not (has_selector or has_chain or (has_frame and (has_selector or has_chain)) or has_semantic or has_coordinates):
            errors.append({"step_id": sid, "field": "action.selector", "reason": "click/fill/select require selector, selector_chain, frame target, semantic target, or click coordinates"})
        if atype == "antd_select" and not (action.get("value") or action.get("text")):
            errors.append({"step_id": sid, "field": "action.value", "reason": "antd_select requires value or text"})
        if atype in {"upload", "upload_file"}:
            has_file_selector = isinstance(action.get("file_selector"), str) and bool(action.get("file_selector"))
            has_open_selector = isinstance(action.get("open_selector"), str) and bool(action.get("open_selector"))
            has_open_text = isinstance(action.get("open_text"), str) and bool(action.get("open_text"))
            if not (has_selector or has_chain or (has_frame and (has_selector or has_chain)) or has_file_selector or has_open_selector or has_open_text):
                errors.append({"step_id": sid, "field": "action.selector", "reason": "upload_file requires selector, file_selector, open_selector, open_text, selector_chain, or frame target"})
            if not action.get("path"):
                errors.append({"step_id": sid, "field": "action.path", "reason": "upload_file requires path"})
        if atype == "canvas_click":
            if not has_selector:
                errors.append({"step_id": sid, "field": "action.selector", "reason": "canvas_click requires selector"})
            if not isinstance(action.get("x"), (int, float)) or not isinstance(action.get("y"), (int, float)):
                errors.append({"step_id": sid, "field": "action.x/y", "reason": "canvas_click requires numeric x and y"})
        if atype == "navigate" and not action.get("url"):
            errors.append({"step_id": sid, "field": "action.url", "reason": "navigate requires url"})
        if atype == "press" and not action.get("key"):
            errors.append({"step_id": sid, "field": "action.key", "reason": "press requires key"})
        if atype == "wait" and not isinstance(action.get("ms"), (int, float)):
            errors.append({"step_id": sid, "field": "action.ms", "reason": "wait requires ms"})
        if atype == "scrollIntoView" and not action.get("target_selector"):
            errors.append({"step_id": sid, "field": "action.target_selector", "reason": "scrollIntoView requires target_selector"})
        if atype == "switchToNewTab" and not action.get("match_url"):
            errors.append({"step_id": sid, "field": "action.match_url", "reason": "switchToNewTab requires match_url"})
        if vtype in {"ifExists", "notExist", "createdNew", "textExists", "checked", "enabled", "selected", "expanded", "valueEquals", "fileSelected"} and not (validation.get("selector") or validation.get("role") or validation.get("name") or validation.get("label_text")):
            errors.append({"step_id": sid, "field": "validation.selector", "reason": "validation requires selector"})
        if vtype == "urlMatches" and not validation.get("pattern"):
            errors.append({"step_id": sid, "field": "validation.pattern", "reason": "urlMatches requires pattern"})
        if vtype == "textExists" and "text" not in validation:
            errors.append({"step_id": sid, "field": "validation.text", "reason": "textExists requires text"})
    return errors


def _extract_placeholders(value) -> set[str]:
    found = set()
    if isinstance(value, str):
        found.update(rt.re.findall(r"\{\{([a-zA-Z0-9_\-]+)\}\}", value))
    elif isinstance(value, dict):
        for v in value.values():
            found.update(_extract_placeholders(v))
    elif isinstance(value, list):
        for v in value:
            found.update(_extract_placeholders(v))
    return found


def _apply_params_to_value(value, params: dict):
    if isinstance(value, str):
        for key, val in params.items():
            value = value.replace("{{" + key + "}}", str(val))
        return value
    if isinstance(value, dict):
        return {k: _apply_params_to_value(v, params) for k, v in value.items()}
    if isinstance(value, list):
        return [_apply_params_to_value(v, params) for v in value]
    return value


def _collapse_wheel_events(events: list[dict], window_s: float = 0.35) -> list[dict]:
    collapsed = []
    pending = None
    pending_ids: list[int] = []

    def flush_pending():
        nonlocal pending, pending_ids
        if not pending:
            return
        pending["details"]["_event_ids"] = list(pending_ids)
        collapsed.append(pending)
        pending = None
        pending_ids = []

    for event in events:
        details = event.get("details") or {}
        is_wheel = event.get("type") == "mouse" and details.get("eventType") == "wheel"
        if not is_wheel:
            flush_pending()
            collapsed.append(event)
            continue
        dx = details.get("deltaX") or 0
        dy = details.get("deltaY") or 0
        if pending and event.get("url") == pending.get("url") and event.get("ts", 0) - pending.get("ts", 0) <= window_s:
            pending["details"]["deltaX"] = (pending["details"].get("deltaX") or 0) + dx
            pending["details"]["deltaY"] = (pending["details"].get("deltaY") or 0) + dy
            pending["ts"] = event.get("ts", pending.get("ts"))
            pending_ids.append(event["id"])
            continue
        flush_pending()
        pending = dict(event)
        pending["details"] = dict(details)
        pending_ids = [event["id"]]
    flush_pending()
    return collapsed


_INPUT_METADATA_KEYS = (
    "input_type",
    "input_placeholder",
    "input_required",
    "input_autocomplete",
    "input_min",
    "input_max",
    "input_maxlength",
    "input_pattern",
    "input_options",
)


_PROMPT_KV_RE = rt.re.compile(r"^([A-Z][A-Z0-9_]*)\s*=\s*(.+)$")


def _parse_prompt_kv_pairs(text: str) -> dict[str, str]:
    """Parse `KEY=VALUE` lines (KEY in UPPER_SNAKE_CASE) from a prompt markdown.

    Skips section headers, code fences, and any line that doesn't match the
    KEY=VALUE shape. Strips surrounding quotes from values. Later occurrences
    of the same key win (matches dotenv semantics).
    """
    pairs: dict[str, str] = {}
    in_fence = False
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line or line.startswith(("#", "-", ">")):
            continue
        m = _PROMPT_KV_RE.match(line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"', "`"):
            value = value[1:-1]
        if value:
            pairs[key] = value
    return pairs


_SELECTOR_ID_RE = rt.re.compile(r'\[id="([^"]+)"\]|#([\w-]+)')


def _selector_id(action: dict) -> str:
    """Extract the DOM id targeted by a step's action, regardless of recording shape."""
    fid = action.get("id") or ""
    if fid:
        return fid
    sel = action.get("selector") or action.get("file_selector") or ""
    m = _SELECTOR_ID_RE.search(sel)
    if m:
        return m.group(1) or m.group(2) or ""
    return ""


def _label_to_placeholder_name(label: str, fallback_id: str) -> str:
    """Derive a placeholder identifier from a site label.

    Strip parenthesised qualifiers, drop trailing asterisks/colons, uppercase,
    and squash non-alphanumerics to underscores. Falls back to a sanitised
    selector id when the label is empty or looks like a value (digits/slashes).
    """
    core = (label or "").strip().replace("\xa0", " ")
    core = rt.re.sub(r"\s*\*\s*$", "", core)
    core = rt.re.sub(r"\([^)]*\)", " ", core)
    core = rt.re.sub(r"[^A-Za-z0-9]+", "_", core).strip("_")
    if not core or rt.re.fullmatch(r"[\d_]+", core) or len(core) > 60:
        core = rt.re.sub(r"^basic_", "", fallback_id)
        core = rt.re.sub(r"[^A-Za-z0-9]+", "_", core).strip("_")
    return core.upper()


def _parameterize_workflow(workflow: dict, kv_map: dict[str, str] | None = None) -> tuple[dict, list[str]]:
    """Rewrite each fill/upload step as a `{{PLACEHOLDER}}`, one per site field.

    Placeholder names are derived from each site field's label (with the
    selector id as a fallback). Every distinct DOM field gets its own
    placeholder — no value-based collisions where two fields with the same
    recorded value collapse to the same key. The `kv_map` argument is accepted
    for backwards compat with the parameterize REST endpoint but unused; the
    site's own structure is the source of truth.
    """
    del kv_map  # kept for signature compatibility
    out = rt.json.loads(rt.json.dumps(workflow))

    # Pass 1: collect the best label per selector. Steps from different actors
    # (CDP keyboard vs browser_use_action vs CDP-evaluate) record labels with
    # varying quality; we prefer the first non-empty, non-value-looking label
    # for each selector so the cdp-evaluate fills inherit a meaningful name.
    selector_labels: dict[str, str] = {}
    for step in out.get("steps", []):
        action = step.get("action") or {}
        sid = _selector_id(action)
        if not sid:
            continue
        raw_label = (action.get("nearby_label_text") or action.get("element_name") or "").strip()
        raw_label = raw_label.replace("\xa0", " ")
        if not raw_label or rt.re.fullmatch(r"[\d/\-:\s]+", raw_label):
            continue
        selector_labels.setdefault(sid, raw_label)

    # Pass 2: assign a unique placeholder name per selector
    selector_to_name: dict[str, str] = {}
    name_usage: dict[str, int] = {}
    for sid in sorted(selector_labels) + [s for s in sorted({_selector_id(s.get("action") or {}) for s in out.get("steps", [])}) if s and s not in selector_labels]:
        if sid in selector_to_name or not sid:
            continue
        base = _label_to_placeholder_name(selector_labels.get(sid, ""), sid)
        if not base:
            continue
        count = name_usage.get(base, 0)
        name = base if count == 0 else f"{base}_{count + 1}"
        name_usage[base] = count + 1
        selector_to_name[sid] = name

    # Pass 3: rewrite each step whose selector got a name. We touch
    # action.text and action.path (user-entered values + upload paths),
    # validation.text, and the embedded JS expression inside cdp_params for
    # the CDP-evaluate fills. Rewrites are unconditional — if the field
    # already held a {{PLACEHOLDER}} from an earlier parameterize, we overwrite
    # with the new selector-based name so re-parameterize converges on the
    # correct mapping. action.url is intentionally NOT touched — navigation
    # targets are fixed across runs.
    replaced: set[str] = set()

    def write_placeholder(container: dict, key: str, name: str) -> None:
        value = container.get(key)
        if not isinstance(value, str) or not value:
            return
        container[key] = "{{" + name + "}}"
        replaced.add(name)

    for step in out.get("steps", []):
        action = step.get("action") or {}
        sid = _selector_id(action)
        name = selector_to_name.get(sid)
        if not name:
            continue
        for field in ("text", "path"):
            write_placeholder(action, field, name)
        validation = step.get("validation") or {}
        write_placeholder(validation, "text", name)
        # CDP-evaluate fills hardcode the value inside an `el.value='...'`
        # JS expression; swap that literal for the placeholder so the replay
        # substitution can rewrite it at run time. Use a sentinel that won't
        # conflict with any inline JS punctuation we're substituting around.
        cdp = action.get("cdp_params") or {}
        expr = cdp.get("expression")
        if isinstance(expr, str):
            new_expr, n = rt.re.subn(
                r"(el\.value\s*=\s*)(['\"])([^'\"]*)\2",
                lambda m: f"{m.group(1)}{m.group(2)}{{{{{name}}}}}{m.group(2)}",
                expr,
            )
            if n:
                cdp["expression"] = new_expr
                replaced.add(name)

    out["parameters"] = {k: "" for k in sorted(replaced)}
    return out, sorted(replaced)


def _carry_input_metadata(metadata: dict, details: dict) -> None:
    """Forward captured input attributes from a recorded event onto a workflow step."""
    for key in _INPUT_METADATA_KEYS:
        if key in details and details.get(key) not in (None, ""):
            metadata[key] = details[key]


def _extract_fields_schema(workflow: dict) -> list[dict]:
    """Derive a user-facing field schema from a workflow.

    Walks each step that uses a {{PLACEHOLDER}} and uses input metadata captured at
    recording time (input_type/placeholder/required/options) to describe the field.
    No name-pattern guessing — if metadata wasn't captured, the field defaults to
    type=string and admin can edit the schema before deploying.
    """
    defaults = workflow.get("parameters") or {}
    seen: dict[str, dict] = {}
    for step in workflow.get("steps", []):
        metadata = step.get("metadata") or {}
        action = step.get("action") or {}
        for parent_key, field_key in (
            ("action", "text"),
            ("action", "url"),
            ("action", "path"),
            ("validation", "text"),
        ):
            parent = step.get(parent_key) or {}
            value = parent.get(field_key)
            if not isinstance(value, str):
                continue
            for name in _extract_placeholders(value):
                entry = seen.get(name)
                if entry is None:
                    entry = {
                        "name": name,
                        "type": "string",
                        "label": "",
                        "placeholder": "",
                        "required": True,
                        "default": defaults.get(name, ""),
                        "options": [],
                    }
                    seen[name] = entry
                if field_key == "path" and action.get("type") == "upload_file":
                    entry["type"] = "file"
                    continue
                captured_type = str(metadata.get("input_type") or "").lower()
                if captured_type and entry["type"] == "string":
                    entry["type"] = captured_type
                label = action.get("element_name") or metadata.get("nearby_label_text") or ""
                if label and not entry["label"]:
                    entry["label"] = str(label)
                placeholder = metadata.get("input_placeholder") or ""
                if placeholder and not entry["placeholder"]:
                    entry["placeholder"] = str(placeholder)
                # Required: captured boolean wins if True; otherwise fall back to "label ends
                # with *" convention (rescues older recordings without input_required wiring).
                if metadata.get("input_required") is True:
                    entry["required"] = True
                elif rt.re.search(r"\*\s*$", str(label)) or rt.re.search(r"\*\s*$", str(metadata.get("nearby_label_text") or "")):
                    entry["required"] = True
                elif metadata.get("input_required") is False:
                    entry["required"] = False
                options = metadata.get("input_options") or []
                if options and not entry["options"]:
                    entry["options"] = options
    return sorted(seen.values(), key=lambda f: f["name"])


def _apply_workflow_params(workflow: dict, overrides: dict | None) -> tuple[dict | None, list[str]]:
    overrides = overrides or {}
    params = {**workflow.get("parameters", {}), **overrides}
    allowed = []
    for step in workflow.get("steps", []):
        for field in (("action", "text"), ("action", "url"), ("action", "path"), ("validation", "text")):
            parent = step.get(field[0], {})
            if field[1] in parent:
                allowed.append(parent[field[1]])
        cdp = (step.get("action") or {}).get("cdp_params") or {}
        if isinstance(cdp.get("expression"), str):
            allowed.append(cdp["expression"])
    missing = sorted({p for value in allowed for p in _extract_placeholders(value) if p not in params})
    if missing:
        return None, missing
    data = rt.json.loads(rt.json.dumps(workflow))
    for step in data.get("steps", []):
        for field in (("action", "text"), ("action", "url"), ("action", "path"), ("validation", "text")):
            parent = step.get(field[0], {})
            if field[1] in parent:
                parent[field[1]] = _apply_params_to_value(parent[field[1]], params)
        cdp = (step.get("action") or {}).get("cdp_params") or {}
        if isinstance(cdp.get("expression"), str):
            cdp["expression"] = _apply_params_to_value(cdp["expression"], params)
    return data, []


def _url_pattern(url: str) -> str:
    parsed = rt.urlparse(url)
    prefix = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    return rt.re.escape(prefix) + ".*"


def _url_matches(current: str, expected: str) -> bool:
    if not expected:
        return True
    if current == expected or current.startswith(expected.rstrip("/") + "/"):
        return True
    try:
        c = rt.urlparse(current)
        e = rt.urlparse(expected)
    except Exception:
        return False
    return bool(c.scheme and e.scheme and c.scheme == e.scheme and c.netloc == e.netloc and c.path.rstrip("/") == e.path.rstrip("/"))


def _css_attr_value(value: str) -> str:
    return str(value or "").replace("\\", "\\\\").replace('"', '\\"')


# Matches getElementById('id').value = 'val' patterns inside evaluate JS snippets.
_SET_VALUE_RE = rt.re.compile(
    r"getElementById\(['\"](?P<id>[^'\"]+)['\"]\).*?\.value\s*=\s*['\"](?P<value>[^'\"]+)['\"]",
    rt.re.S,
)


def _scoped_option_selector(details: dict) -> str:
    """Build a selector for an option/listitem click.

    Tiers (most stable first):
      1. value/data-value attribute — survives i18n and visible-text changes
      2. aria-label — set by many ARIA combobox implementations as the canonical option name
      3. visible text — fragile but ubiquitous

    Each tier is scoped to a visible listbox/menu container so adjacent matches
    elsewhere on the page can't be picked up. The container is `[role="listbox"],
    [role="menu"], [role="combobox"]` rather than listbox alone — ARIA combobox
    widgets often render options inside their own combobox tree.
    """
    value = details.get("value") or details.get("data_value")
    aria = _clean_text(details.get("aria_label") or "")
    text = _clean_text(details.get("element_text") or details.get("element_name") or details.get("role_name") or "")
    # `:is(...)` applies the visibility pseudo and the descendant value/aria filter
    # to ALL three container roles simultaneously. A plain comma list would only
    # apply the suffix to the last entry.
    container = ':is([role="listbox"], [role="menu"], [role="combobox"]):visible'
    if value:
        return f'{container} [value="{_css_attr_value(value)}"]'
    if aria:
        return f'{container} [aria-label="{_css_attr_value(aria)}"]'
    if text:
        return f'{container} >> text="{_css_attr_value(text)}"'
    return ""


def _date_cell_selector(details: dict) -> str:
    aria = details.get("aria_label")
    day = details.get("date_picker_day")
    month = details.get("date_picker_month")
    year = details.get("date_picker_year")
    try:
        iso = f"{int(year):04d}-{int(month):02d}-{int(day):02d}" if (day is not None and month is not None and year is not None) else None
    except (TypeError, ValueError):
        iso = None
    if aria:
        escaped = _css_attr_value(aria)
        return f'.ant-picker-dropdown [aria-label="{escaped}"], [role="dialog"] [aria-label="{escaped}"]'
    if iso:
        escaped = _css_attr_value(iso)
        return f'.ant-picker-dropdown [title="{escaped}"], [role="dialog"] [title="{escaped}"]'
    if day:
        return f'button:has-text("{_css_attr_value(str(day))}")'
    return ""


def _element_attrs(element) -> dict:
    if not element:
        return {}
    if isinstance(element, dict):
        return element.get("attributes") or {}
    return getattr(element, "attributes", None) or {}


def _element_attr(element, name: str) -> str:
    return str((_element_attrs(element) or {}).get(name) or "")


def _element_tag(element) -> str:
    if not element:
        return ""
    value = element.get("node_name") if isinstance(element, dict) else getattr(element, "node_name", "")
    return str(value or "").lower()


def _element_name(element) -> str:
    if not element:
        return ""
    attrs = _element_attrs(element)
    ax_name = element.get("ax_name") if isinstance(element, dict) else getattr(element, "ax_name", "")
    return str(
        ax_name
        or attrs.get("aria-label")
        or attrs.get("title")
        or attrs.get("alt")
        or attrs.get("placeholder")
        or attrs.get("value")
        or ""
    ).strip()


def _clean_text(value, limit: int = 160) -> str:
    return rt.re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _normalize_for_validation(value: str, mode: str = "text") -> str:
    raw = str(value or "").strip()
    collapsed = rt.re.sub(r"\s+", " ", raw)
    if mode == "case":
        return collapsed.casefold()
    if mode == "phone":
        return rt.re.sub(r"\D+", "", collapsed)
    if mode == "number":
        return rt.re.sub(r"[^0-9.\-]+", "", collapsed)
    if mode == "date":
        digits = rt.re.sub(r"\D+", "", collapsed)
        return digits
    if mode == "masked":
        return rt.re.sub(r"[\s\-()_./]+", "", collapsed).casefold()
    return collapsed


def _check_value_mode(actual: str, expected: str, mode: str) -> bool:
    """Compare two values under a single normalization mode. Returns True iff equal under that mode."""
    if mode == "date_fragment":
        # Match if expected (digits only) appears as a complete digit-segment in actual.
        # E.g. expected="15" matches actual="15/06/2026" (segment "15"), but not "150/06/26".
        actual_segments = rt.re.findall(r"\d+", str(actual or ""))
        expected_digits = rt.re.sub(r"\D+", "", str(expected or ""))
        return bool(expected_digits) and expected_digits in actual_segments
    if mode == "date_components":
        # Format-agnostic full-date check using a multiset (not set) so repeated components
        # don't collapse. Leading zeros are normalised so "6" matches "06".
        # expected="15/06/2026" matches actual="15-06-2026" AND actual="2026/06/15", but
        # rejects actual="15/07/2026" (wrong month) AND actual="01/02/2026" vs expected
        # "1/1/2026" (the original set-based bug — '1' appearing once should not satisfy
        # an expectation of '1' twice).
        def _norm_seg(s: str) -> str:
            try:
                return str(int(s))
            except ValueError:
                return s
        from collections import Counter
        actual_counter = Counter(_norm_seg(s) for s in rt.re.findall(r"\d+", str(actual or "")))
        expected_counter = Counter(_norm_seg(s) for s in rt.re.findall(r"\d+", str(expected or "")))
        if not expected_counter or not actual_counter:
            return False
        for seg, need in expected_counter.items():
            if actual_counter.get(seg, 0) < need:
                return False
        return True
    left = _normalize_for_validation(actual, mode)
    right = _normalize_for_validation(expected, mode)
    if mode in {"phone", "number", "date"} and not (left and right):
        return False
    return left == right


_GENERIC_MODES: tuple[str, ...] = ("text", "case", "masked", "phone", "number", "date")


def _date_order_from_sample(sample: str | None) -> str | None:
    text = str(sample or "").strip()
    if not text:
        return None
    hinted = _date_order_from_text_hint(text)
    if hinted:
        return hinted
    parts = rt.re.findall(r"\d+", text)
    if len(parts) < 3:
        return None
    if len(parts[0]) == 4:
        return "YMD"
    if len(parts[2]) == 4:
        first = int(parts[0])
        second = int(parts[1])
        if first > 12 and 1 <= second <= 12:
            return "DMY"
        if second > 12 and 1 <= first <= 12:
            return "MDY"
    return None


def _date_order_from_text_hint(value: str | None) -> str | None:
    text = str(value or "").casefold()
    if not text:
        return None
    compact = rt.re.sub(r"[^a-z]+", " ", text)
    tokens = compact.split()
    joined = " ".join(tokens)
    if rt.re.search(r"\by{2,4}\b.*\bm{1,2}\b.*\bd{1,2}\b", joined):
        return "YMD"
    if rt.re.search(r"\bd{1,2}\b.*\bm{1,2}\b.*\by{2,4}\b", joined):
        return "DMY"
    if rt.re.search(r"\bm{1,2}\b.*\bd{1,2}\b.*\by{2,4}\b", joined):
        return "MDY"
    if "year" in tokens and "month" in tokens and "day" in tokens:
        positions = {name: tokens.index(name) for name in ("year", "month", "day")}
        ordered = "".join(k[0].upper() for k, _ in sorted(positions.items(), key=lambda item: item[1]))
        return ordered if ordered in {"YMD", "DMY", "MDY"} else None
    return None


def _date_order_hint(*values: str | None) -> str | None:
    for value in values:
        hinted = _date_order_from_sample(value)
        if hinted:
            return hinted
    return None


def _date_is_ambiguous(day, month) -> bool:
    try:
        d = int(day)
        m = int(month)
    except (TypeError, ValueError):
        return True
    return d != m and 1 <= d <= 12 and 1 <= m <= 12


def _date_tuple_from_value(value: str, order_hint: str | None = None) -> tuple[int, int, int] | None:
    parts = rt.re.findall(r"\d+", str(value or ""))
    if len(parts) < 3:
        return None
    nums = [int(p) for p in parts[:3]]
    order = (order_hint or "").upper()
    if not order:
        if len(parts[0]) == 4:
            order = "YMD"
        elif len(parts[2]) == 4:
            if nums[0] > 12 and 1 <= nums[1] <= 12:
                order = "DMY"
            elif nums[1] > 12 and 1 <= nums[0] <= 12:
                order = "MDY"
            elif nums[0] == nums[1] and 1 <= nums[0] <= 12:
                order = "DMY"
            else:
                return None
    if order == "YMD":
        year, month, day = nums[0], nums[1], nums[2]
    elif order == "DMY":
        day, month, year = nums[0], nums[1], nums[2]
    elif order == "MDY":
        month, day, year = nums[0], nums[1], nums[2]
    else:
        return None
    if not (1 <= day <= 31 and 1 <= month <= 12 and 1900 <= year <= 2100):
        return None
    return day, month, year


def _date_tuple_matches(actual: str, day, month, year, order_hint: str | None = None) -> bool:
    try:
        expected = (int(day), int(month), int(year))
    except (TypeError, ValueError):
        return False
    return _date_tuple_from_value(actual, order_hint) == expected


def _values_equivalent(actual: str, expected: str, normalization: str | None = None, strict: bool = False) -> bool:
    """Compare two values for equivalence.

    When ``normalization`` is set, try that mode first. If it fails and ``strict`` is False,
    fall through to the generic mode list (text/case/masked/phone/number/date) so a
    pinned mode is a *preference*, not an exclusion. Validations that genuinely require
    exact-mode equality opt in via ``strict=True``.
    """
    if normalization:
        if _check_value_mode(actual, expected, normalization):
            return True
        if strict:
            return False
    for mode in _GENERIC_MODES:
        if mode == normalization:
            continue
        if _check_value_mode(actual, expected, mode):
            return True
    return False


def _looks_like_date_value(value: str) -> bool:
    text = str(value or "").strip()
    if rt.re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", text):
        return True
    if rt.re.fullmatch(r"\d{4}[/-]\d{1,2}[/-]\d{1,2}", text):
        return True
    return False


def _same_date_value(a: str, b: str) -> bool:
    digits_a = rt.re.sub(r"\D", "", str(a or ""))
    digits_b = rt.re.sub(r"\D", "", str(b or ""))
    return bool(digits_a and digits_b and digits_a == digits_b)


def _looks_like_date_picker_context(details: dict, params: dict) -> bool:
    text = params.get("text", params.get("value", ""))
    if not _looks_like_date_value(text):
        return False
    haystack = " ".join(
        str(details.get(k) or "")
        for k in ("selector", "element_name", "role_name", "nearby_label_text", "aria_label", "id", "name")
    ).lower()
    return any(token in haystack for token in ("date", "birth", "dob", "calendar", "picker", "ngay", "thang", "nam"))


def _selector_fingerprint_from_details(details: dict) -> dict:
    selector = details.get("selector") or ""
    if _is_xpath_selector(selector):
        selector = ""
    fallback_selectors = [
        s for s in list(details.get("fallback_selectors") or [])
        if isinstance(s, str) and not _is_xpath_selector(s)
    ]
    semantic_selectors = [
        s for s in list(details.get("semantic_selectors") or [])
        if isinstance(s, str) and not _is_xpath_selector(s)
    ]
    x = details.get("x")
    y = details.get("y")
    bounds = details.get("bounds")
    if (x is None or y is None) and isinstance(bounds, dict):
        bx = bounds.get("x", bounds.get("left"))
        by = bounds.get("y", bounds.get("top"))
        bw = bounds.get("width")
        bh = bounds.get("height")
        if isinstance(bx, (int, float)) and isinstance(by, (int, float)) and isinstance(bw, (int, float)) and isinstance(bh, (int, float)):
            x = bx + bw / 2
            y = by + bh / 2
    return {
        "selector": selector,
        "selector_source": "" if str(details.get("selector_source") or "") == "xpath" else (details.get("selector_source") or ""),
        "selector_audit": list(details.get("selector_audit") or []),
        "fallback_selectors": fallback_selectors,
        "semantic_selectors": semantic_selectors,
        "id": details.get("id") or "",
        "name": details.get("name") or "",
        "aria_label": details.get("aria_label") or "",
        "role": details.get("element_role") or details.get("role") or "",
        "role_name": details.get("role_name") or details.get("element_name") or "",
        "visible_text": details.get("visible_text") or details.get("element_text") or "",
        "nearby_label_text": details.get("nearby_label_text") or details.get("label_text") or "",
        "aria_expanded": details.get("aria_expanded") or "",
        "aria_haspopup": details.get("aria_haspopup") or "",
        "css_path": details.get("css_path") or "",
        "xpath": "",
        # Coordinate + structural fingerprint (used by coordinate-replay tier and the
        # multi-match fingerprint check in _resolve_replay_locator).
        "x": x,
        "y": y,
        "ancestor_roles": list(details.get("ancestor_roles") or []),
        "element_signature": details.get("element_signature") or "",
        "parent_section_text": details.get("parent_section_text") or "",
        "row_label": details.get("row_label") or "",
        "column_label": details.get("column_label") or "",
    }


def _apply_selector_fingerprint(target: dict, details: dict):
    fp = _selector_fingerprint_from_details(details)
    for key, value in fp.items():
        if value not in ("", [], None):
            target[key] = value


def _is_xpath_selector(selector) -> bool:
    return isinstance(selector, str) and selector.strip().startswith(("xpath=", "//", "/html/"))


def _non_xpath_list(values) -> list[str]:
    out = []
    for value in values or []:
        if isinstance(value, str) and value and not _is_xpath_selector(value) and value not in out:
            out.append(value)
    return out


def _selector_candidates_from_context(action: dict, metadata: dict | None = None) -> list[str]:
    metadata = metadata or {}
    candidates = []
    candidates.extend(_non_xpath_list(action.get("semantic_selectors")))
    candidates.extend(_non_xpath_list(metadata.get("semantic_selectors")))
    candidates.extend(_non_xpath_list(action.get("fallback_selectors")))
    candidates.extend(_non_xpath_list(metadata.get("fallback_selectors")))
    stable = _stable_field_selector(action)
    if stable:
        candidates.append(stable)

    tag = (action.get("tag") or metadata.get("tag") or "").strip().lower()
    role = (action.get("role") or action.get("element_role") or metadata.get("role") or metadata.get("element_role") or "").strip()
    name = (
        action.get("role_name") or action.get("element_name")
        or metadata.get("role_name") or metadata.get("element_name")
        or metadata.get("visible_text") or action.get("visible_text") or ""
    )
    name = _clean_text(name, 120)
    aria_label = _clean_text(action.get("aria_label") or metadata.get("aria_label") or "", 120)
    element_id = str(action.get("id") or metadata.get("id") or "").strip()
    element_name_attr = str(action.get("name") or metadata.get("name") or "").strip()
    css_path = str(action.get("css_path") or metadata.get("css_path") or "").strip()

    if role and name:
        candidates.append(f"role={role}:name={name}")
    if aria_label and tag:
        candidates.append(f'{tag}[aria-label="{_css_attr_value(aria_label)}"]')
    elif aria_label:
        candidates.append(f'[aria-label="{_css_attr_value(aria_label)}"]')
    if element_id and not rt.re.search(r"(^:r|^(react|mui|radix)-|[0-9a-f]{8,}|-\d+$)", element_id, rt.re.I):
        candidates.append(f'#{_css_attr_value(element_id)}')
        if tag:
            candidates.append(f'{tag}[id="{_css_attr_value(element_id)}"]')
    if element_name_attr and tag:
        candidates.append(f'{tag}[name="{_css_attr_value(element_name_attr)}"]')
    if css_path and not _is_xpath_selector(css_path):
        candidates.append(css_path)
    # Class-based fallback
    element_class = str(action.get("element_class") or metadata.get("element_class") or "")
    stable_classes = [c for c in element_class.split() if c and not rt.re.search(
        r"\d|^(active|hover|focus|selected|disabled|open|closed|loading|expanded|"
        r"collapsed|hidden|visible|error|success|is-|has-|ng-|v-)", c, rt.re.I
    )][:3]
    if stable_classes and tag and tag not in ("div", "span"):
        candidates.append(f'{tag}.{".".join(stable_classes)}')
    # Text/ax_name fallback
    ax = _clean_text(
        action.get("ax_name") or metadata.get("ax_name") or
        action.get("visible_text") or metadata.get("visible_text") or "", 80
    )
    if ax and len(ax) >= 2 and tag:
        candidates.append(f'{tag}:has-text("{_css_attr_value(ax)}")')

    return [s for i, s in enumerate(candidates) if s and not _is_xpath_selector(s) and s not in candidates[:i]]


def _primary_non_xpath_selector(details: dict) -> str:
    selector = details.get("selector") or ""
    if isinstance(selector, str) and selector and not _is_xpath_selector(selector):
        return selector
    for selector in [*(details.get("semantic_selectors") or []), *(details.get("fallback_selectors") or [])]:
        if isinstance(selector, str) and selector and not _is_xpath_selector(selector):
            return selector
    context_action = {
        "type": details.get("action") or "click",
        "tag": details.get("tag") or "",
        "role": details.get("element_role") or details.get("role") or "",
        "element_role": details.get("element_role") or details.get("role") or "",
        "role_name": details.get("role_name") or details.get("element_name") or "",
        "element_name": details.get("element_name") or "",
        "visible_text": details.get("visible_text") or details.get("element_text") or "",
        "aria_label": details.get("aria_label") or "",
        "id": details.get("id") or "",
        "name": details.get("name") or "",
        "css_path": details.get("css_path") or "",
        "fallback_selectors": details.get("fallback_selectors") or [],
        "semantic_selectors": details.get("semantic_selectors") or [],
    }
    candidates = _selector_candidates_from_context(context_action, details)
    return candidates[0] if candidates else ""


def _primary_workflow_selector(details: dict) -> str:
    selector = details.get("selector") or ""
    if isinstance(selector, str) and selector and not _is_xpath_selector(selector):
        return selector
    for selector in [*(details.get("semantic_selectors") or []), *(details.get("fallback_selectors") or [])]:
        if isinstance(selector, str) and selector and not _is_xpath_selector(selector):
            return selector
    return _primary_non_xpath_selector(details)


def _demote_xpath_selectors(step: dict, warnings: list[dict] | None = None) -> None:
    action = step.get("action") or {}
    validation = step.get("validation") or {}
    metadata = step.get("metadata") or {}
    warnings = warnings if warnings is not None else []

    for holder in (action, metadata):
        if isinstance(holder.get("fallback_selectors"), list):
            holder["fallback_selectors"] = _non_xpath_list(holder.get("fallback_selectors"))
        if isinstance(holder.get("semantic_selectors"), list):
            holder["semantic_selectors"] = _non_xpath_list(holder.get("semantic_selectors"))

    old_selector = action.get("selector")
    old_file_selector = action.get("file_selector")
    old_validation_selector = validation.get("selector")
    primary_field = "file_selector" if action.get("type") in {"upload", "upload_file"} and _is_xpath_selector(old_file_selector) else "selector"
    primary_value = action.get(primary_field)
    if not _is_xpath_selector(primary_value):
        if _is_xpath_selector(old_validation_selector):
            replacement = action.get("selector") or action.get("file_selector")
            if replacement and not _is_xpath_selector(replacement):
                validation["selector"] = replacement
            else:
                validation.pop("selector", None)
        action.pop("xpath", None)
        metadata.pop("xpath", None)
        return

    candidates = _selector_candidates_from_context(action, metadata)
    if candidates:
        replacement = candidates[0]
        action[primary_field] = replacement
        if _is_xpath_selector(old_selector) and primary_field != "selector":
            action.pop("selector", None)
        if old_validation_selector == primary_value or _is_xpath_selector(old_validation_selector):
            validation["selector"] = replacement
        action.setdefault("fallback_selectors", [])
        action["fallback_selectors"] = _non_xpath_list([*candidates[1:], *action.get("fallback_selectors", [])])[:8]
        step["description"] = _action_goal(action, step.get("description", ""))
        step["goal"] = _action_goal(action, step.get("goal") or step.get("description", ""))
        warnings.append({
            "event_id": None,
            "step_id": step.get("step_id"),
            "reason": "demoted xpath selector to semantic/css selector",
        })
    else:
        warnings.append({
            "event_id": None,
            "step_id": step.get("step_id"),
            "reason": "xpath selector had no semantic/css replacement",
        })
    action.pop("xpath", None)
    metadata.pop("xpath", None)


def _demote_xpath_selectors_in_steps(steps: list[dict], warnings: list[dict] | None = None) -> list[dict]:
    for step in steps:
        _demote_xpath_selectors(step, warnings)
    return steps


def _css_id_selector(element_id: str) -> str:
    element_id = str(element_id or "")
    if not element_id:
        return ""
    if rt.re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", element_id):
        return f"#{element_id}"
    return f'[id="{_css_attr_value(element_id)}"]'


def _selector_targets_id(selector: str, element_id: str) -> bool:
    selector = str(selector or "")
    element_id = str(element_id or "")
    if not selector or not element_id:
        return False
    escaped = rt.re.escape(element_id)
    return bool(
        selector == _css_id_selector(element_id)
        or rt.re.search(rf"#({escaped})(?![A-Za-z0-9_-])", selector)
        or rt.re.search(rf"\[\s*id\s*=\s*['\"]{escaped}['\"]\s*\]", selector)
    )


def _stable_field_selector(action: dict, id_only: bool = False) -> str:
    atype = action.get("type")
    if atype not in {"fill", "upload_file"}:
        return ""
    tag = "input"
    input_type = ""
    selector = str(action.get("selector") or action.get("file_selector") or "")
    type_match = rt.re.search(r'input\[type=["\']?([^"\']+)["\']?\]', selector)
    if type_match:
        input_type = type_match.group(1)
    if atype == "upload_file":
        input_type = "file"
    prefix = f'{tag}[type="{_css_attr_value(input_type)}"]' if input_type else tag
    element_id = str(action.get("id") or "")
    if element_id and not rt.re.search(r"(^:r|^(react|mui|radix)-|[0-9a-f]{8,}|-\d+$)", element_id, rt.re.I):
        return _css_id_selector(element_id)
    if id_only:
        return ""
    name = str(action.get("name") or "")
    if name:
        return f'{prefix}[name="{_css_attr_value(name)}"]'
    return ""


def _promote_stable_field_selector(action: dict, validation: dict, warnings: list[dict], event_id=None, id_only: bool = False) -> tuple[dict, dict]:
    stable = _stable_field_selector(action, id_only=id_only)
    current = action.get("file_selector") if action.get("type") == "upload_file" else action.get("selector")
    if not stable or stable == current:
        return action, validation
    fallbacks = list(action.get("fallback_selectors") or [])
    if current and current not in fallbacks:
        fallbacks.insert(0, current)
    action["fallback_selectors"] = fallbacks
    if action.get("type") == "upload_file":
        action["file_selector"] = stable
    else:
        action["selector"] = stable
    if validation.get("type") in {"valueEquals", "fileSelected", "ifExists"}:
        validation["selector"] = stable
    reason = "promoted generated field selector to stable id selector" if id_only else "promoted generated field selector to stable id/name selector"
    warnings.append({"event_id": event_id, "reason": reason})
    return action, validation


_MODAL_CONTAINER_SELECTOR = '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]'
_MODAL_DISMISS_RE = rt.re.compile(r"^(cancel|close|dismiss|not now|no thanks|maybe later|later)$", rt.re.I)


def _action_label_text(action: dict | None, metadata: dict | None = None) -> str:
    action = action or {}
    metadata = metadata or {}
    parts = [
        action.get("role_name"),
        action.get("element_name"),
        action.get("nearby_label_text"),
        action.get("visible_text"),
        action.get("element_text"),
        metadata.get("role_name"),
        metadata.get("element_name"),
        metadata.get("nearby_label_text"),
        metadata.get("visible_text"),
        metadata.get("element_text"),
    ]
    for part in parts:
        cleaned = _clean_text(part)
        if cleaned:
            return cleaned
    return ""


def _looks_like_modal_dismiss_action(action: dict | None, metadata: dict | None = None) -> bool:
    action = action or {}
    metadata = metadata or {}
    if action.get("type") != "click":
        return False
    label = _action_label_text(action, metadata)
    if not label or not _MODAL_DISMISS_RE.search(label):
        return False
    role = (action.get("role") or action.get("element_role") or metadata.get("role") or metadata.get("element_role") or "").lower()
    tag = (action.get("tag") or metadata.get("tag") or "").lower()
    selector = str(action.get("selector") or metadata.get("selector") or "").lower()
    return role in {"button", "link", "menuitem"} or tag in {"button", "a"} or "button" in selector or label.casefold() in {"cancel", "close"}


def _has_modal_context(action: dict | None, metadata: dict | None = None) -> bool:
    action = action or {}
    metadata = metadata or {}
    context = " ".join([
        str(action.get("selector") or metadata.get("selector") or ""),
        str(action.get("modal_selector") or metadata.get("modal_selector") or ""),
        str(action.get("parent_section_text") or metadata.get("parent_section_text") or ""),
        " ".join(map(str, action.get("ancestor_roles") or metadata.get("ancestor_roles") or [])),
    ]).casefold()
    return any(word in context for word in ("modal", "dialog", "popup"))


def _state_validation_for_action(action: dict, metadata: dict | None = None) -> dict | None:
    metadata = metadata or {}
    tag = (action.get("tag") or metadata.get("tag") or "").lower()
    role = (action.get("role") or metadata.get("role") or metadata.get("element_role") or "").lower()
    text = _clean_text(action.get("visible_text") or action.get("element_text") or metadata.get("visible_text") or metadata.get("element_text"))
    name = _clean_text(action.get("role_name") or action.get("element_name") or metadata.get("role_name") or metadata.get("element_name"))
    label_text = _clean_text(action.get("nearby_label_text") or metadata.get("nearby_label_text") or text or name)
    selector = action.get("selector") or metadata.get("selector") or ""
    if action.get("type") == "click" and action.get("date_picker_day") and action.get("date_picker_input_selector"):
        day = str(action.get("date_picker_day") or "")
        month = action.get("date_picker_month")
        year = action.get("date_picker_year")
        if month and year:
            # Full date captured: validate the roles of day/month/year, not just the presence
            # of the same digit components. This prevents accepting 01/02 as 02/01.
            target = f"{int(day)}/{int(month)}/{int(year)}"
            return {"type": "valueEquals", "selector": action["date_picker_input_selector"],
                    "text": target, "normalization": "date_tuple",
                    "date_parts": {"day": int(day), "month": int(month), "year": int(year)},
                    "date_order": action.get("date_order"),
                    "timeout_ms": 5000}
        # Legacy: only day was captured. date_fragment mode (fixed in thread 2) checks the day
        # appears as a complete segment in the input value — better than nothing but cannot
        # detect wrong-month errors.
        return {"type": "valueEquals", "selector": action["date_picker_input_selector"], "text": day, "normalization": "date_fragment", "timeout_ms": 5000}
    if action.get("type") == "click" and (role == "checkbox" or tag == "label" or "checkbox" in selector):
        return {"type": "checked", "selector": selector, "label_text": label_text, "timeout_ms": 5000}
    if action.get("type") == "click" and role in {"tab", "menuitemradio", "radio"}:
        return {"type": "selected", "selector": selector, "role": role, "name": name or text, "timeout_ms": 5000}
    if action.get("type") == "click" and (action.get("aria_expanded") or metadata.get("aria_expanded") or action.get("aria_haspopup") or metadata.get("aria_haspopup")):
        return {"type": "expanded", "selector": selector, "role": role or None, "name": name or text, "timeout_ms": 5000}
    if action.get("type") == "click" and _looks_like_modal_dismiss_action(action, metadata):
        if _has_modal_context(action, metadata):
            return {"type": "modalGone", "selector": _MODAL_CONTAINER_SELECTOR, "timeout_ms": 5000}
    if action.get("type") == "click" and (role in {"button", "link", "menuitem"} or tag in {"button", "a"}):
        return {"type": "clickEffect", "selector": selector, "timeout_ms": 5000}
    if action.get("type") == "fill":
        # No pinned normalization: let _values_equivalent walk its full mode list,
        # so framework canonicalisations (case-fold, mask removal) match by default.
        return {"type": "valueEquals", "selector": selector, "text": action.get("text", ""), "timeout_ms": 5000}
    return None


def _is_weak_self_existence_validation(validation: dict, action: dict) -> bool:
    if action.get("type") != "click" or (validation or {}).get("type") != "ifExists":
        return False
    selector = (validation or {}).get("selector") or ""
    return bool(selector and selector == action.get("selector"))


def _selector_from_agent_element(element) -> tuple[str, list[str], str]:
    if not element:
        return "", [], "missing"
    attrs = _element_attrs(element)
    tag = _element_tag(element) or "*"
    candidates: list[tuple[str, str]] = []
    name = _clean_text(_element_name(element))
    text = _clean_text(attrs.get("innerText") or attrs.get("text") or attrs.get("value") or "")
    role = _clean_text(attrs.get("role") or "")
    label = _clean_text(attrs.get("aria-label") or attrs.get("label") or "")
    if tag == "label" and (text or name):
        candidates.append((f'label:has-text("{_css_attr_value(text or name)}")', "label-text"))
    if tag == "input" and (label or name):
        input_type = attrs.get("type")
        prefix = f'input[type="{_css_attr_value(input_type)}"]' if input_type else "input"
        candidates.append((f'{prefix}:near(:text("{_css_attr_value(label or name)}"))', "near-label"))
    if role and name:
        candidates.append((f'role={role}:name={name}', "role-name"))
    element_id = attrs.get("id")
    if element_id and not rt.re.search(r"[0-9a-f]{8,}", element_id, rt.re.I) and not rt.re.search(r"-\d+$", element_id):
        candidates.append((f'{tag}[id="{_css_attr_value(element_id)}"]', "id"))
    for attr, source in (("data-testid", "data-testid"), ("aria-label", "aria"), ("name", "tag-attr")):
        if attrs.get(attr):
            candidates.append((f'{tag}[{attr}="{_css_attr_value(attrs[attr])}"]', source))
    if tag == "a" and attrs.get("href"):
        href = attrs["href"]
        candidates.append((f'a[href="{_css_attr_value(href)}"]', "href"))
        path = rt.urlparse(href).path
        if path:
            candidates.append((f'a[href*="{_css_attr_value(path)}"]', "href"))
    # Class-based fallback: stable (non-dynamic) class tokens on non-generic tags
    css_classes = str(attrs.get("class") or "").split()
    stable_classes = [c for c in css_classes if c and not rt.re.search(
        r"\d|^(active|hover|focus|selected|disabled|open|closed|loading|expanded|"
        r"collapsed|hidden|visible|error|success|is-|has-|ng-|v-)", c, rt.re.I
    )][:3]
    if stable_classes and tag and tag not in ("div", "span", ""):
        candidates.append((f'{tag}.{".".join(stable_classes)}', "class"))
    # Text/ax_name fallback: element's accessibility label or visible text
    ax_name = element.get("ax_name") if isinstance(element, dict) else getattr(element, "ax_name", None)
    node_text = _clean_text(ax_name or attrs.get("innerText") or "", 80)
    if node_text and len(node_text) >= 2 and tag:
        candidates.append((f'{tag}:has-text("{_css_attr_value(node_text)}")', "text-content"))
    if not candidates:
        return "", [], "missing"
    primary, source = candidates[0]
    return primary, [selector for selector, _ in candidates[1:3]], source


def _agent_action_payload(action_obj) -> tuple[str, dict]:
    action = action_obj.model_dump(exclude_none=True, mode="json") if hasattr(action_obj, "model_dump") else dict(action_obj or {})
    action.pop("interacted_element", None)
    for name, params in action.items():
        if params is not None:
            return name, params if isinstance(params, dict) else {}
    return "", {}


def _queue_agent_coordinate_clicks(output):
    actions = list(getattr(output, "action", []) or [])
    for action_obj in actions:
        name, params = _agent_action_payload(action_obj)
        if name != "click":
            continue
        x = params.get("coordinate_x")
        y = params.get("coordinate_y")
        if x is None or y is None:
            continue
        try:
            rt._agent_coordinate_click_queue.append({"x": int(x), "y": int(y)})
        except (TypeError, ValueError):
            continue


def _pop_matching_agent_coordinate_click(x: int, y: int, tolerance: int = 4) -> dict | None:
    for idx, item in enumerate(list(rt._agent_coordinate_click_queue)):
        if abs(int(item.get("x", -99999)) - x) <= tolerance and abs(int(item.get("y", -99999)) - y) <= tolerance:
            return rt._agent_coordinate_click_queue.pop(idx)
    return None


def _is_browser_internal_url(url: str | None) -> bool:
    return bool(url) and url.startswith(("chrome://", "edge://", "about:", "devtools://"))


async def _navigate_current_page(url: str, timeout_ms: int = rt.BROWSER_SESSION_TIMEOUT_MS):
    if not url:
        return
    if "://" not in url and not url.startswith("about:"):
        url = "https://" + url
    try:
        await rt._page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        await rt._page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    except Exception:
        if not _is_browser_internal_url(url):
            raise
        await rt._cdp.send("Page.navigate", {"url": url})
        await rt._page.wait_for_timeout(500)


def _workflow_initial_url_from_steps(steps: list[dict]) -> str:
    if not steps:
        return ""
    first = steps[0]
    action = first.get("action") or {}
    if action.get("type") == "navigate":
        return action.get("url", "")
    metadata_url = (first.get("metadata") or {}).get("url_before") or ""
    if metadata_url:
        return metadata_url
    return ""


def _step_url_before(step: dict) -> str:
    return ((step.get("metadata") or {}).get("url_before") or "").strip()


def _step_url_after(step: dict) -> str:
    metadata = step.get("metadata") or {}
    action = step.get("action") or {}
    if metadata.get("url_after"):
        return str(metadata.get("url_after") or "").strip()
    if action.get("type") == "navigate":
        return str(action.get("url") or "").strip()
    return ""


def _same_origin(left: str, right: str) -> bool:
    try:
        a = rt.urlparse(left)
        b = rt.urlparse(right)
        return bool(a.scheme and b.scheme and a.scheme == b.scheme and a.netloc == b.netloc)
    except Exception:
        return False


def _remove_redundant_reentry_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(steps):
        step = steps[i]
        action = step.get("action") or {}
        before = _step_url_before(step)
        after = _step_url_after(step)
        current_url = ""
        if out:
            prev = out[-1]
            prev_action = prev.get("action") or {}
            current_url = _step_url_after(prev)
            if not current_url and prev_action.get("type") != "accept_declaration_modal":
                current_url = _step_url_before(prev)

        if action.get("type") == "navigate" and action.get("url") and before and _url_matches(before, action.get("url")):
            warnings.append({"event_id": ((step.get("source") or {}).get("event_ids") or [None])[-1], "reason": "removed no-op navigation during workflow generation"})
            i += 1
            continue

        if (
            current_url
            and action.get("type") == "click"
            and before
            and after
            and _url_matches(current_url, after)
            and _same_origin(before, after)
            and not _url_matches(before, after)
        ):
            next_before = _step_url_before(steps[i + 1]) if i + 1 < len(steps) else ""
            if not next_before or _url_matches(next_before, after):
                warnings.append({"event_id": ((step.get("source") or {}).get("event_ids") or [None])[-1], "reason": "removed duplicated origin re-entry click captured after target page was already reached"})
                i += 1
                continue

        if current_url and i + 1 < len(steps):
            modal_step = steps[i]
            click_step = steps[i + 1]
            modal_action = modal_step.get("action") or {}
            click_action = click_step.get("action") or {}
            modal_before = _step_url_before(modal_step)
            click_before = _step_url_before(click_step)
            click_after = _step_url_after(click_step)
            next_before = _step_url_before(steps[i + 2]) if i + 2 < len(steps) else ""
            is_origin_reentry = (
                modal_action.get("type") == "accept_declaration_modal"
                and click_action.get("type") == "click"
                and click_after
                and _url_matches(current_url, click_after)
                and (not next_before or _url_matches(next_before, click_after))
                and modal_before
                and click_before
                and _same_origin(modal_before, click_after)
                and _same_origin(click_before, click_after)
                and not _url_matches(modal_before, click_after)
            )
            if is_origin_reentry:
                event_ids = []
                event_ids.extend((modal_step.get("source") or {}).get("event_ids") or [])
                event_ids.extend((click_step.get("source") or {}).get("event_ids") or [])
                warnings.append({"event_id": event_ids[-1] if event_ids else None, "reason": "removed duplicated origin re-entry flow captured after target page was already reached"})
                i += 2
                continue

        out.append(step)
        i += 1

    for idx, step in enumerate(out, start=1):
        step["step_id"] = idx
    return out


def _norm_label(value) -> str:
    """Collapse whitespace (incl. \\xa0 non-breaking space) and trim. Two pathways
    (workflow_fill from CDP-keyboard vs browser_use_action from agent history) record
    the same label with different whitespace, which broke exact-string dedup."""
    if not value:
        return ""
    return rt.re.sub(r"\s+", " ", str(value)).strip()


def _norm_label_for_match(value) -> str:
    """Same as _norm_label, but also strips trailing asterisk(s) used as required-marker.
    Use this for same-target comparison only — keep the original label for required detection."""
    return rt.re.sub(r"\s*\*+\s*$", "", _norm_label(value))


def _same_fill_target(a: dict, b: dict) -> bool:
    sel_a, sel_b = a.get("selector") or "", b.get("selector") or ""
    if sel_a and sel_a == sel_b:
        return True
    stable_a = _stable_field_selector(a, id_only=True)
    stable_b = _stable_field_selector(b, id_only=True)
    if stable_a and stable_b and stable_a == stable_b:
        return True
    id_a, id_b = str(a.get("id") or ""), str(b.get("id") or "")
    if id_a and id_b and id_a == id_b:
        return True
    if id_a and _selector_targets_id(sel_b, id_a):
        return True
    if id_b and _selector_targets_id(sel_a, id_b):
        return True
    # Whitespace- and asterisk-insensitive label match catches the dual-pathway capture:
    # workflow_fill records "Email", browser_use_action records "Email *" (asterisk = required
    # marker, not a different field). Strip both for the comparison — the asterisk is kept
    # in the original element_name for downstream required-field detection.
    name_a, name_b = _norm_label_for_match(a.get("element_name")), _norm_label_for_match(b.get("element_name"))
    if name_a and name_a == name_b:
        return True
    return False


def _compact_fill_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    # Always-on pass: collapse consecutive same-target fills into one.
    # Boundary is implicit — any non-fill step (click/press/navigate/scroll/upload)
    # between two fills lands in `compacted` and breaks the chain.
    compacted: list[dict] = []
    merged_count = 0
    last_merged_event_id = None
    for step in steps:
        action = step.get("action") or {}
        if action.get("type") == "fill" and compacted:
            prev = compacted[-1]
            prev_action = prev.get("action") or {}
            if prev_action.get("type") == "fill" and _same_fill_target(prev_action, action):
                if prev_action.get("sensitive"):
                    action["sensitive"] = True
                prev["action"] = action
                prev["validation"] = step.get("validation", prev.get("validation"))
                prev["metadata"] = {**(prev.get("metadata") or {}), **(step.get("metadata") or {})}
                prev.setdefault("source", {}).setdefault("event_ids", [])
                step_event_ids = (step.get("source") or {}).get("event_ids", [])
                prev["source"]["event_ids"].extend(step_event_ids)
                merged_count += 1
                if step_event_ids:
                    last_merged_event_id = step_event_ids[-1]
                continue
        compacted.append(step)
    if merged_count:
        warnings.append({
            "event_id": last_merged_event_id,
            "reason": f"coalesced {merged_count} fragmented fill step(s) into prior fills",
        })
    for idx, step in enumerate(compacted, start=1):
        step["step_id"] = idx
    return compacted


def _antd_select_label(action: dict, metadata: dict | None = None) -> str:
    metadata = metadata or {}
    return _clean_text(
        action.get("nearby_label_text")
        or metadata.get("nearby_label_text")
        or action.get("role_name")
        or metadata.get("role_name")
        or action.get("element_name")
        or metadata.get("element_name")
    ).rstrip("*").strip()


def _looks_like_antd_select_fill(step: dict) -> bool:
    action = step.get("action") if isinstance(step.get("action"), dict) else {}
    metadata = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}
    if action.get("type") != "fill":
        return False
    value = str(action.get("text") or "")
    if not value.strip():
        return False
    role = str(action.get("role") or metadata.get("role") or action.get("element_role") or metadata.get("element_role") or "").lower()
    input_type = str(action.get("input_type") or metadata.get("input_type") or "").lower()
    selector = str(action.get("selector") or metadata.get("selector") or "")
    css_path = str(action.get("css_path") or metadata.get("css_path") or "")
    label = _antd_select_label(action, metadata)
    return bool(
        role == "combobox"
        or input_type == "search"
        or "ant-select" in selector
        or "ant-select" in css_path
        or selector in {"#basic_ttcnMaQt", "input[type=\"search\"]", "input[type='search']"}
        or label.casefold() in {"nationality", "sex", "occupation", "purpose of entry"}
    )


def _looks_like_same_antd_control(action: dict, label: str, selector: str, element_id: str) -> bool:
    if not isinstance(action, dict):
        return False
    if action.get("type") == "scroll":
        return True
    current_label = _antd_select_label(action)
    current_selector = str(action.get("selector") or "")
    current_id = str(action.get("id") or "")
    if label and current_label and current_label.casefold() == label.casefold():
        return True
    if selector and current_selector and current_selector == selector:
        return True
    if element_id and current_id and current_id == element_id:
        return True
    role = str(action.get("role") or action.get("element_role") or "").lower()
    if action.get("type") == "click" and role in {"combobox", "option"}:
        return True
    return False


def _looks_like_transient_antd_option(action: dict) -> bool:
    if not isinstance(action, dict) or action.get("type") != "click":
        return False
    role = str(action.get("role") or action.get("element_role") or "").lower()
    selector = str(action.get("selector") or action.get("css_path") or "")
    source = str(action.get("selector_source") or "")
    text = _clean_text(action.get("element_text") or action.get("visible_text") or action.get("role_name") or action.get("element_name"))
    if role in {"button", "link", "checkbox", "radio", "tab"}:
        return False
    if text.casefold() in {"next", "continue", "proceed", "no", "yes"}:
        return False
    return bool(
        role == "option"
        or "ant-select" in selector
        or (source == "css-path" and text and len(text) <= 80)
    )


def _compact_antd_select_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    compacted = 0
    while i < len(steps):
        step = steps[i]
        action = step.get("action") if isinstance(step.get("action"), dict) else {}
        metadata = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}
        if not _looks_like_antd_select_fill(step):
            out.append(step)
            i += 1
            continue

        selector = str(action.get("selector") or metadata.get("selector") or "")
        element_id = str(action.get("id") or metadata.get("id") or "")
        label = _antd_select_label(action, metadata)
        value = str(action.get("text") or "").strip()
        merged_events = list((step.get("source") or {}).get("event_ids") or [])

        if out:
            prev = out[-1]
            prev_action = prev.get("action") if isinstance(prev.get("action"), dict) else {}
            if prev_action.get("type") == "click" and _looks_like_same_antd_control(prev_action, label, selector, element_id):
                merged_events = list((prev.get("source") or {}).get("event_ids") or []) + merged_events
                out.pop()

        replacement_action = {
            "type": "antd_select",
            "selector": selector,
            "value": value,
            "text": value,
            "label_text": label,
            "element_name": action.get("element_name") or metadata.get("element_name") or label,
            "selector_source": action.get("selector_source") or metadata.get("selector_source"),
            "fallback_selectors": action.get("fallback_selectors") or metadata.get("fallback_selectors") or [],
            "semantic_selectors": action.get("semantic_selectors") or metadata.get("semantic_selectors") or [],
            "id": element_id,
            "role": action.get("role") or metadata.get("role") or "combobox",
            "role_name": action.get("role_name") or metadata.get("role_name") or label,
            "nearby_label_text": label,
        }
        out.append({
            **step,
            "action": replacement_action,
            "validation": {
                "type": "valueEquals",
                "selector": selector,
                "text": value,
                "normalization": "antd_select",
                "timeout_ms": 5000,
            },
            "description": f"Select {value} in {label or selector}",
            "goal": f"Select {value} in {label or selector}",
            "source": {"actor": "recorder", "event_ids": merged_events},
            "metadata": {**metadata, "antd_select_compacted": True},
        })
        compacted += 1

        i += 1
        skipped = 0
        while i < len(steps) and skipped < 20:
            next_step = steps[i]
            next_action = next_step.get("action") if isinstance(next_step.get("action"), dict) else {}
            if _looks_like_same_antd_control(next_action, label, selector, element_id):
                skipped += 1
                i += 1
                continue
            if _looks_like_transient_antd_option(next_action):
                skipped += 1
                i += 1
                continue
            break
        if skipped:
            warnings.append({
                "event_id": _step_event_id(step),
                "reason": f"compacted Ant Design select and skipped {skipped} transient dropdown step(s)",
                "label": label,
                "value": value,
            })

    if compacted:
        warnings.append({
            "event_id": None,
            "reason": f"compacted {compacted} Ant Design select fill(s) into deterministic select actions",
        })
    for idx, step in enumerate(out, start=1):
        step["step_id"] = idx
    return out


def _step_event_id(step: dict):
    return ((step.get("source") or {}).get("event_ids") or [None])[-1]


def _prefer_stable_field_selectors(steps: list[dict], warnings: list[dict]) -> list[dict]:
    for step in steps:
        action = step.get("action") if isinstance(step.get("action"), dict) else {}
        validation = step.get("validation") if isinstance(step.get("validation"), dict) else {}
        if action.get("type") == "fill" and validation.get("type") == "valueEquals":
            _promote_stable_field_selector(action, validation, warnings, _step_event_id(step), id_only=True)
        elif action.get("type") == "upload_file":
            _promote_stable_field_selector(action, validation, warnings, _step_event_id(step), id_only=True)
    return steps


_FILE_PICKER_CLICK_RE = rt.re.compile(
    r"\b(choose\s+file|select\s+file|browse|upload\s+from\s+device|upload\s+file|upload\s+image|add\s+file)\b",
    rt.re.I,
)


def _click_looks_like_file_picker(action: dict, metadata: dict) -> bool:
    haystack = " ".join(
        str(action.get(k) or metadata.get(k) or "")
        for k in (
            "selector", "element_name", "element_text", "visible_text",
            "role_name", "nearby_label_text", "aria_label",
        )
    )
    return bool(_FILE_PICKER_CLICK_RE.search(haystack))


def _upload_click_related_to_input(click_action: dict, upload_action: dict) -> bool:
    click_sel = str(click_action.get("selector") or "")
    upload_sel = str(upload_action.get("selector") or upload_action.get("file_selector") or "")
    click_xpath = str(click_action.get("xpath") or "").strip("/")
    upload_xpath = str(upload_action.get("xpath") or "").strip("/")
    return bool(
        (
            click_sel
            and upload_sel
            and (click_sel in upload_sel or upload_sel in click_sel)
        )
        or (
            click_xpath
            and upload_xpath
            and (click_xpath in upload_xpath or upload_xpath in click_xpath)
        )
    )


def _is_weak_upload_click_validation(validation: dict, action: dict) -> bool:
    vtype = (validation or {}).get("type")
    if vtype in {"none", "clickEffect", None}:
        return True
    return bool(vtype == "ifExists" and (validation.get("selector") or "") == (action.get("selector") or ""))


def _remove_redundant_upload_click_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(steps):
        step = steps[i]
        action = step.get("action") if isinstance(step.get("action"), dict) else {}
        if action.get("type") == "click" and i + 1 < len(steps):
            next_step = steps[i + 1]
            next_action = next_step.get("action") if isinstance(next_step.get("action"), dict) else {}
            validation = step.get("validation") if isinstance(step.get("validation"), dict) else {}
            same_page = _url_matches(
                (step.get("metadata") or {}).get("url_before") or "",
                (next_step.get("metadata") or {}).get("url_before") or "",
            )
            if (
                same_page
                and next_action.get("type") in {"upload", "upload_file"}
                and _is_weak_upload_click_validation(validation, action)
                and (
                    _upload_click_related_to_input(action, next_action)
                    or _click_looks_like_file_picker(action, step.get("metadata") or {})
                )
            ):
                next_step.setdefault("source", {}).setdefault("event_ids", [])
                next_step["source"]["event_ids"] = [
                    *((step.get("source") or {}).get("event_ids") or []),
                    *next_step["source"]["event_ids"],
                ]
                warnings.append({
                    "event_id": _step_event_id(step),
                    "reason": "removed redundant file-picker click before upload_file action",
                })
                out.append(next_step)
                i += 2
                continue
        out.append(step)
        i += 1
    for idx, step in enumerate(out, start=1):
        step["step_id"] = idx
    return out


_NEXT_CLICK_RE = rt.re.compile(r"\b(next|continue|proceed)\b", rt.re.I)


def _action_target_selector_for_validation(action: dict) -> str:
    stable = _stable_field_selector(action, id_only=True)
    if stable:
        return stable
    if action.get("type") in {"upload", "upload_file"}:
        return action.get("file_selector") or action.get("selector") or ""
    return action.get("selector") or ""


def _click_looks_like_next(action: dict, metadata: dict) -> bool:
    haystack = " ".join(
        str(action.get(k) or metadata.get(k) or "")
        for k in ("selector", "element_name", "element_text", "visible_text", "role_name", "nearby_label_text", "aria_label")
    )
    return bool(_NEXT_CLICK_RE.search(haystack))


def _is_image_upload_target(selector: str) -> bool:
    return any(token in str(selector or "") for token in ("basic_anhMat", "basic_anhHoChieu"))


def _strengthen_click_validations_with_following_targets(steps: list[dict], warnings: list[dict]) -> list[dict]:
    for idx, step in enumerate(steps[:-1]):
        action = step.get("action") if isinstance(step.get("action"), dict) else {}
        validation = step.get("validation") if isinstance(step.get("validation"), dict) else {}
        if action.get("type") != "click" or validation.get("type") not in {"clickEffect", "none", None}:
            continue
        metadata = step.get("metadata") or {}
        target_selector = ""
        target_step = None
        for future in steps[idx + 1: idx + 4]:
            future_action = future.get("action") if isinstance(future.get("action"), dict) else {}
            if future_action.get("type") in {"upload", "upload_file"}:
                candidate = _action_target_selector_for_validation(future_action)
                if candidate:
                    target_selector = candidate
                    target_step = future
                    break
        if not target_selector:
            continue
        if not (_is_image_upload_target(target_selector) or _click_looks_like_next(action, metadata)):
            continue
        step["validation"] = {
            "type": "ifExists",
            "selector": target_selector,
            "timeout_ms": 30000,
            "synthetic": True,
            "reason": "following_step_target_visible",
        }
        warnings.append({
            "event_id": _step_event_id(step),
            "reason": f"strengthened click validation to wait for following step target {target_selector}",
            "target_step_id": target_step.get("step_id") if target_step else None,
        })
    return steps


def _light_normalize_replay_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    steps = _prefer_stable_field_selectors(steps, warnings)
    steps = _compact_antd_select_steps(steps, warnings)
    steps = _compact_fill_steps(steps, warnings)
    steps = _remove_redundant_upload_click_steps(steps, warnings)
    steps = _strengthen_click_validations_with_following_targets(steps, warnings)
    for idx, step in enumerate(steps, start=1):
        step["step_id"] = idx
    return steps


def _compact_workflow_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    compacted: list[dict] = []
    i = 0
    while i < len(steps):
        step = steps[i]
        action = step.get("action") or {}
        atype = action.get("type")
        if atype == "click" and i + 1 < len(steps):
            next_step = steps[i + 1]
            next_action = next_step.get("action") or {}
            validation = step.get("validation") or {}
            same_page = _url_matches(
                (step.get("metadata") or {}).get("url_before") or "",
                (next_step.get("metadata") or {}).get("url_before") or "",
            )
            click_sel = str(action.get("selector") or "")
            upload_sel = str(next_action.get("selector") or next_action.get("file_selector") or "")
            click_xpath = str(action.get("xpath") or "").strip("/")
            upload_xpath = str(next_action.get("xpath") or "").strip("/")
            related_target = (
                click_sel
                and upload_sel
                and (click_sel in upload_sel or upload_sel in click_sel)
            ) or (
                click_xpath
                and upload_xpath
                and (click_xpath in upload_xpath or upload_xpath in click_xpath)
            )
            if (
                same_page
                and next_action.get("type") in {"upload", "upload_file"}
                and validation.get("type") in {"ifExists", "clickEffect", "none", None}
                and related_target
            ):
                next_step.setdefault("source", {}).setdefault("event_ids", [])
                next_step["source"]["event_ids"] = [
                    *((step.get("source") or {}).get("event_ids") or []),
                    *next_step["source"]["event_ids"],
                ]
                warnings.append({
                    "event_id": ((step.get("source") or {}).get("event_ids") or [None])[-1],
                    "reason": "removed redundant upload-target click before upload_file action",
                })
                step = next_step
                action = step.get("action") or {}
                atype = action.get("type")
                i += 1
        if atype == "fill" and compacted:
            prev = compacted[-1]
            prev_action = prev.get("action") or {}
            if prev_action.get("type") == "fill" and prev_action.get("selector") == action.get("selector"):
                prev["action"] = action
                prev["validation"] = step.get("validation", prev.get("validation"))
                prev["metadata"] = {**(prev.get("metadata") or {}), **(step.get("metadata") or {})}
                prev.setdefault("source", {}).setdefault("event_ids", [])
                prev["source"]["event_ids"].extend((step.get("source") or {}).get("event_ids", []))
                warnings.append({"event_id": (step.get("source") or {}).get("event_ids", [None])[-1], "reason": "compressed repeated fill retry"})
                i += 1
                continue
        if atype == "navigate" and compacted:
            prev_action = compacted[-1].get("action") or {}
            if prev_action.get("type") == "navigate" and prev_action.get("url") == action.get("url"):
                warnings.append({"event_id": (step.get("source") or {}).get("event_ids", [None])[-1], "reason": "removed repeated navigation diagnostic"})
                i += 1
                continue
        compacted.append(step)
        i += 1

    out: list[dict] = []
    i = 0
    while i < len(compacted):
        action = compacted[i].get("action") or {}
        if action.get("type") == "navigate":
            out.append(compacted[i])
            i += 1
            continue
        window = compacted[i:i + 8]
        next_click = None
        consumed = 0
        for next_idx, next_step in enumerate(window):
            next_action = next_step.get("action") or {}
            if next_action.get("type") != "click" or not rt.re.search(r"\b(next|continue|proceed)\b", rt.json.dumps(next_action, ensure_ascii=True), rt.re.I):
                continue
            prefix = window[:next_idx + 1]
            prefix_actions = [s.get("action") or {} for s in prefix]
            label_clicks = [
                s for s in prefix
                if (s.get("action") or {}).get("type") == "click"
                and ((s.get("metadata") or {}).get("tag") == "label" or (s.get("action") or {}).get("tag") == "label")
            ]
            opaque_clicks = [
                s for s in prefix
                if (s.get("action") or {}).get("type") == "click"
                and not (s.get("action") or {}).get("selector")
                and (s.get("action") or {}).get("selector_source") == "missing"
            ]
            scroll_count = sum(1 for a in prefix_actions if a.get("type") == "scroll")
            # Detect modal: the consent/scroll signal must occur before the
            # button we compile as the final Next, otherwise an early disabled
            # Next click becomes a phantom modal step.
            has_modal_signal = (label_clicks and (scroll_count or len(label_clicks) >= 1)) or (opaque_clicks and scroll_count >= 1)
            if has_modal_signal:
                next_click = next_step
                consumed = next_idx + 1
                break
        if next_click:
            consumed = window.index(next_click) + 1
            labels = []
            event_ids = []
            metadata = {"url_before": (compacted[i].get("metadata") or {}).get("url_before", "")}
            for modal_step in window[:consumed]:
                event_ids.extend((modal_step.get("source") or {}).get("event_ids", []))
                a = modal_step.get("action") or {}
                m = modal_step.get("metadata") or {}
                label = _clean_text(a.get("nearby_label_text") or a.get("visible_text") or a.get("element_text") or m.get("nearby_label_text") or m.get("visible_text") or m.get("element_text") or a.get("element_name") or m.get("element_name"))
                if modal_step in label_clicks and label and label not in labels:
                    labels.append(label)
            next_action = next_click.get("action") or {}
            modal_text = _clean_text(" ".join(labels + [next_action.get("role_name") or next_action.get("element_name") or next_action.get("visible_text") or "Next"]), 500)
            block = {
                "step_id": 0,
                "action": {
                    "type": "accept_declaration_modal",
                    "checkbox_labels": labels,
                    "next_button_name": next_action.get("role_name") or next_action.get("element_name") or next_action.get("visible_text") or "Next",
                    "modal_selector": '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]',
                    "modal_text": modal_text,
                },
                "validation": {"type": "modalGone", "selector": '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]', "text": modal_text, "timeout_ms": 5000},
                "description": "Accept declaration modal",
                "source": {"actor": "compiled", "event_ids": event_ids},
                "metadata": metadata,
            }
            out.append(block)
            warnings.append({"event_id": event_ids[-1] if event_ids else None, "reason": "compiled modal declaration actions into accept_declaration_modal"})
            i += consumed
            continue
        out.append(compacted[i])
        i += 1

    # Opaque clicks not consumed by modal detection have no actionable selector.
    # Before failing hard, check if the opaque click is a spurious date-picker
    # dismiss click that immediately follows a successful date fill — in that case
    # the workflow is still valid without it.
    cleaned = []
    for i, s in enumerate(out):
        a = s.get("action") or {}
        if a.get("type") == "click" and not a.get("selector") and a.get("selector_source") == "missing":
            prev_action = (out[i - 1].get("action") or {}) if i > 0 else {}
            if prev_action.get("type") == "fill" and (prev_action.get("selector") or ""):
                # Opaque click directly after a fill step — treat as calendar dismiss, skip.
                event_id = ((s.get("source") or {}).get("event_ids") or [None])[-1]
                warnings.append({"event_id": event_id, "reason": "skipped opaque click following fill (calendar dismiss)"})
                continue
            event_id = ((s.get("source") or {}).get("event_ids") or [None])[-1]
            warnings.append({"event_id": event_id, "reason": "unrecoverable opaque click"})
            raise rt.WorkflowGenerationError(f"opaque click event {event_id} has no recoverable selector")
        cleaned.append(s)
    return _remove_redundant_reentry_steps(cleaned, warnings)


def _strengthen_saved_validations(steps: list[dict], warnings: list[dict]) -> list[dict]:
    for step in steps:
        action = step.get("action") or {}
        validation = step.get("validation") or {"type": "none"}
        metadata = step.get("metadata") or {}
        if action.get("type") == "accept_declaration_modal":
            step["validation"] = {
                "type": "modalGone",
                "selector": action.get("modal_selector") or '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]',
                "text": action.get("modal_text") or " ".join(action.get("checkbox_labels") or []) or action.get("next_button_name") or "",
                "timeout_ms": 5000,
            }
            continue
        if action.get("type") == "click" and metadata.get("url_after") and (validation.get("type") == "none" or _is_weak_self_existence_validation(validation, action)):
            step["validation"] = {"type": "urlMatches", "pattern": _url_pattern(metadata["url_after"]), "synthetic": True}
            continue
        if validation.get("type") == "none" or _is_weak_self_existence_validation(validation, action):
            inferred = _state_validation_for_action(action, metadata)
            if inferred:
                inferred["synthetic"] = True
                if _is_weak_self_existence_validation(validation, action):
                    inferred["replaces_weak_selector_validation"] = True
                    warnings.append({"event_id": ((step.get("source") or {}).get("event_ids") or [None])[-1], "reason": "replaced weak click existence validation with state validation"})
                step["validation"] = inferred
    return steps


def _anchor_scroll_steps(steps: list[dict], warnings: list[dict]) -> list[dict]:
    for i, step in enumerate(steps):
        action = step.get("action") or {}
        if action.get("type") != "scroll":
            continue
        # Find the nearest subsequent step with a usable selector as the target anchor.
        target_sel = ""
        for future_step in steps[i + 1: i + 6]:
            fa = future_step.get("action") or {}
            if fa.get("type") in {"fill", "click", "upload_file"}:
                cand = fa.get("selector") or ""
                if cand and not cand.startswith("body") and len(cand) <= 200:
                    target_sel = cand
                    break
        if target_sel:
            step["action"] = {
                "type": "scrollIntoView",
                "target_selector": target_sel,
                "block": "center",
            }
            step["validation"] = {"type": "ifExists", "selector": target_sel}
            step["description"] = f"Scroll to {target_sel}"
            warnings.append({"event_id": ((step.get("source") or {}).get("event_ids") or [None])[-1], "reason": "converted scroll to scrollIntoView using next step selector"})
    return steps


def _prepend_scroll_before_clicks(steps: list[dict], warnings: list[dict]) -> list[dict]:
    out: list[dict] = []
    for step in steps:
        action = step.get("action") or {}
        if action.get("type") == "click":
            selector = action.get("selector") or ""
            if selector and not selector.startswith("body") and len(selector) <= 200:
                prev_action = (out[-1].get("action") or {}) if out else {}
                already_anchored = (
                    prev_action.get("type") == "scrollIntoView"
                    and prev_action.get("target_selector") == selector
                )
                if not already_anchored:
                    out.append({
                        "step_id": 0,
                        "action": {
                            "type": "scrollIntoView",
                            "target_selector": selector,
                            "block": "center",
                        },
                        "validation": {"type": "ifExists", "selector": selector, "timeout_ms": 3000},
                        "description": f"Scroll to {selector}",
                        "goal": f"Scroll to {selector}",
                        "source": {"actor": "recorder", "event_ids": []},
                        "metadata": {},
                    })
        out.append(step)
    return out


def _compact_dropdown_selection(steps: list[dict], warnings: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(steps):
        a = (steps[i].get("action") or {})
        na = (steps[i + 1].get("action") if i + 1 < len(steps) else {}) or {}
        # Detect arrow-icon click followed by option selection.
        is_arrow = a.get("role_name") == "down" or (a.get("element_role") or "").lower() == "combobox"
        is_option = (na.get("element_role") or "").lower() == "option"
        if is_arrow and is_option:
            label = a.get("nearby_label_text") or a.get("element_name") or ""
            input_sel = f'input:near(:text("{_css_attr_value(label)}"))' if label else None
            opt_text = _clean_text(na.get("element_text") or na.get("element_name") or na.get("role_name") or "")
            merged_source = {
                "actor": "recorder",
                "event_ids": (
                    ((steps[i].get("source") or {}).get("event_ids") or [])
                    + ((steps[i + 1].get("source") or {}).get("event_ids") or [])
                ),
            }
            out.append({
                "step_id": steps[i].get("step_id"),
                "action": {"type": "select_option", "selector": input_sel, "text": opt_text},
                "validation": {"type": "selected", "selector": input_sel},
                "description": f"Select {opt_text!r}",
                "source": merged_source,
                "metadata": steps[i].get("metadata") or {},
            })
            warnings.append({"event_id": ((steps[i].get("source") or {}).get("event_ids") or [None])[-1], "reason": "compacted arrow+option pair into select_option"})
            i += 2
            continue
        out.append(steps[i])
        i += 1
    return out


def _file_upload_has_context(action: dict, metadata: dict) -> bool:
    if action.get("selector") and action.get("selector") not in {'input[type="file"]', "input[type='file']", "input[type=file]"}:
        return True
    return any(action.get(k) or metadata.get(k) for k in ("id", "name", "aria_label", "nearby_label_text", "role_name", "visible_text", "element_name", "semantic_selectors"))


async def _capture_upload_widget_context(page, xpath: str, file_selector: str = "") -> dict:
    """Run JS to collect upload-widget metadata: nearest section heading, visible slot
    label, and the file input's accept attribute. Returns {} on failure. Used at record
    time to capture context replay can use to disambiguate between multiple file inputs."""
    if not xpath and not file_selector:
        return {}
    script = r"""
    ({xpath, fileSelector}) => {
      const clean = (s, lim=160) => String(s||"").replace(/\s+/g," ").trim().slice(0,lim);
      let target = null;
      if (xpath) {
        try {
          const r = document.evaluate(xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null);
          target = r && r.singleNodeValue;
        } catch (e) {}
      }
      if (!target && fileSelector) {
        try {
          const els = document.querySelectorAll(fileSelector);
          if (els.length === 1) target = els[0];
        } catch (e) {}
      }
      if (!target || target.nodeType !== 1) return null;
      let input = (target.tagName === "INPUT" && target.type === "file")
        ? target
        : (target.querySelector ? target.querySelector('input[type="file"]') : null);
      const accept = input ? clean(input.getAttribute("accept") || "", 80) : "";
      // Find the upload-widget wrapper (the element that visually represents this slot)
      let wrap = null;
      try {
        wrap = (target.closest && (
          target.closest("[class*='upload']") ||
          target.closest("[class*='dropzone']") ||
          target.closest("[class*='file-card']") ||
          target.closest("[class*='document']") ||
          target.closest("label")
        ));
      } catch (e) {}
      const slotLabel = wrap ? clean((wrap.innerText || "").split("\n").filter(Boolean)[0] || "", 80) : "";
      // Climb ancestors looking for a heading element (h1-h6 or role=heading).
      let heading = "";
      let p = wrap || target;
      let depth = 0;
      while (p && p !== document.body && !heading && depth < 8) {
        try {
          const hs = p.querySelectorAll ? p.querySelectorAll("h1, h2, h3, h4, h5, h6, [role='heading']") : [];
          for (const h of hs) {
            if (!p.contains(h)) continue;
            const ht = clean((h.innerText || h.textContent || ""), 120);
            if (ht && ht.length > 2 && ht.length < 80) {
              heading = ht;
              break;
            }
          }
        } catch (e) {}
        p = p.parentElement;
        depth++;
      }
      return {accept: accept, section_heading: heading, slot_label: slotLabel};
    }
    """
    try:
        result = await page.evaluate(script, {"xpath": xpath, "fileSelector": file_selector})
        return result or {}
    except Exception as e:
        rt.log.debug("upload widget context capture failed: %s", e)
        return {}


def _upload_context_from_recording(action: dict, metadata: dict, path: str) -> dict:
    context = {
        k: action.get(k) or metadata.get(k)
        for k in (
            "id", "name", "aria_label", "nearby_label_text", "role_name",
            "visible_text", "element_name", "semantic_selectors", "xpath",
            # Captured via _capture_upload_widget_context for slot disambiguation.
            "accept", "section_heading", "slot_label",
        )
        if action.get(k) or metadata.get(k)
    }
    filename = rt.Path(path or "").name
    if filename:
        context["filename"] = filename
        stem = rt.Path(filename).stem
        if stem:
            context["file_stem"] = stem
    lower = filename.lower()
    if any(token in lower for token in ("photo", "portrait", "image")):
        context["document_hint"] = "photo"
    elif "passport" in lower:
        context["document_hint"] = "passport"
    return context


async def _capture_selector_at(x: int, y: int) -> dict:
    script = r"""
    ({x, y}) => {
      const esc = (window.CSS && CSS.escape) ? CSS.escape : (s) => String(s).replace(/["\\#.;:[\]()>+~*^$|= ]/g, "\\$&");
      const badId = (id) => !id || /[0-9a-f]{8,}/i.test(id) || /-\d+$/.test(id) || /^(react|mui|radix)-/i.test(id) || /^:r/.test(id);
      const unique = (sel) => {
        try { return document.querySelectorAll(sel).length === 1; } catch { return false; }
      };
      const cssPath = (el) => {
        const parts = [];
        let node = el;
        while (node && node.nodeType === 1 && node !== document.body && parts.length < 5) {
          const tag = node.tagName.toLowerCase();
          let idx = 1;
          let sib = node.previousElementSibling;
          while (sib) {
            if (sib.tagName === node.tagName) idx++;
            sib = sib.previousElementSibling;
          }
          parts.unshift(`${tag}:nth-of-type(${idx})`);
          const sel = parts.join(" > ");
          if (unique(sel)) return sel;
          node = node.parentElement;
        }
        return parts.join(" > ");
      };
      const clean = (value, limit = 160) => String(value || "").replace(/\s+/g, " ").trim().slice(0, limit);
      const candidates = (el) => {
        const out = [];
        const tag = el.tagName.toLowerCase();
        const visibleText = clean(el.innerText || el.textContent);
        const label = labelText(el);
        const role = implicitRole(el);
        const aria = clean(el.getAttribute("aria-label"));
        const labelled = labelledByText(el);
        const roleName = aria || labelled || label || clean(el.getAttribute("title")) || clean(el.getAttribute("alt")) || clean(el.getAttribute("placeholder")) || clean(el.value) || visibleText;
        if (tag === "label" && visibleText) out.push({selector: `label:has-text("${String(visibleText).replace(/"/g, '\\"')}")`, source: "label-text", semantic: true});
        if (tag === "input" && (label || roleName)) {
          const type = el.getAttribute("type");
          const prefix = type ? `input[type="${String(type).replace(/"/g, '\\"')}"]` : "input";
          out.push({selector: `${prefix}:near(:text("${String(label || roleName).replace(/"/g, '\\"')}"))`, source: "near-label", semantic: true});
        }
        if (role && roleName) out.push({selector: `role=${role}:name=${roleName}`, source: "role-name", semantic: true});
        if (el.id && !badId(el.id)) out.push({selector: "#" + esc(el.id), source: "id"});
        for (const attr of ["data-testid", "aria-label", "name"]) {
          const val = el.getAttribute(attr);
          if (val) out.push({selector: `${tag}[${attr}="${String(val).replace(/"/g, '\\"')}"]`, source: attr === "data-testid" ? "data-testid" : (attr === "aria-label" ? "aria" : "tag-attr")});
        }
        const href = el.getAttribute("href");
        if (tag === "a" && href) {
          out.push({selector: `a[href="${String(href).replace(/"/g, '\\"')}"]`, source: "href"});
          try {
            const path = new URL(href, location.href).pathname;
            if (path && path !== "/") out.push({selector: `a[href*="${String(path).replace(/"/g, '\\"')}"]`, source: "href"});
          } catch {}
        }
        const type = el.getAttribute("type");
        if (type) out.push({selector: `${tag}[type="${String(type).replace(/"/g, '\\"')}"]`, source: "tag-attr"});
        const path = cssPath(el);
        if (path) out.push({selector: path, source: "css-path"});
        return out.filter(c => c.selector);
      };
      const implicitRole = (el) => {
        const explicit = clean(el.getAttribute("role"));
        if (explicit) return explicit;
        const tag = el.tagName ? el.tagName.toLowerCase() : "";
        if (tag === "a" && el.getAttribute("href")) return "link";
        if (tag === "button") return "button";
        if (tag === "select") return "combobox";
        if (tag === "textarea") return "textbox";
        if (tag === "input") {
          const type = (el.getAttribute("type") || "text").toLowerCase();
          if (["button", "submit", "reset"].includes(type)) return "button";
          if (type === "checkbox") return "checkbox";
          if (type === "radio") return "radio";
          if (type === "range") return "slider";
          return "textbox";
        }
        return "";
      };
      const labelledByText = (el) => {
        const ids = clean(el.getAttribute("aria-labelledby"), 500).split(/\s+/).filter(Boolean);
        return clean(ids.map(id => document.getElementById(id)?.innerText || document.getElementById(id)?.textContent || "").filter(Boolean).join(" "));
      };
      const labelText = (el) => {
        if (el.id) {
          const label = document.querySelector(`label[for="${esc(el.id)}"]`);
          if (label) return clean(label.innerText || label.textContent);
        }
        const label = el.closest ? el.closest("label") : null;
        return label ? clean(label.innerText || label.textContent) : "";
      };
      const ancestorRoles = (el) => {
        const result = [];
        const SKIP_TAGS = new Set(["div", "span", "p", "li", "ul", "ol"]);
        let node = el.parentElement;
        while (node && result.length < 5) {
          const r = clean(node.getAttribute("role")) || implicitRole(node);
          const tag = node.tagName ? node.tagName.toLowerCase() : "";
          const n = clean(node.getAttribute("aria-label")) || labelledByText(node) || clean(node.innerText || "", 60);
          if (r && r !== "generic") {
            result.push({role: r, name: n.slice(0, 60)});
          } else if (!SKIP_TAGS.has(tag) && tag) {
            result.push({role: tag, name: n.slice(0, 60)});
          }
          node = node.parentElement;
        }
        return result;
      };
      const parentSectionText = (el) => {
        const SECTION_ROLES = new Set(["region", "main", "dialog", "form", "table", "list", "grid", "treegrid", "complementary", "navigation"]);
        let node = el.parentElement;
        while (node) {
          const r = clean(node.getAttribute("role")) || implicitRole(node);
          const tag = node.tagName ? node.tagName.toLowerCase() : "";
          if (SECTION_ROLES.has(r) || SECTION_ROLES.has(tag)) {
            return clean(node.getAttribute("aria-label") || (node.caption && node.caption.innerText) || "", 80);
          }
          node = node.parentElement;
        }
        return "";
      };
      const tableContext = (el) => {
        const cell = el.closest ? el.closest("td,th") : null;
        if (!cell) return {row_label: "", column_label: "", nth_in_parent: 0};
        const row = cell.closest("tr");
        const table = cell.closest("table");
        const rowTh = row ? row.querySelector("th") : null;
        const row_label = clean(rowTh ? (rowTh.innerText || rowTh.textContent) : (row ? row.getAttribute("aria-label") || "" : ""), 80);
        let column_label = "";
        if (table && row) {
          const cellIndex = Array.from(row.cells || []).indexOf(cell);
          const thead = table.querySelector("thead");
          if (thead && cellIndex >= 0) {
            const headerRow = thead.querySelector("tr");
            if (headerRow) {
              const hCell = Array.from(headerRow.cells || [])[cellIndex];
              column_label = clean(hCell ? (hCell.innerText || hCell.textContent) : "", 80);
            }
          }
        }
        let nth_in_parent = 0;
        if (row && row.parentElement) {
          nth_in_parent = Array.from(row.parentElement.children).indexOf(row) + 1;
        }
        return {row_label, column_label, nth_in_parent};
      };
      // Pick the topmost truly-interactive element at (x, y). elementsFromPoint returns elements
      // ordered front-to-back by stacking context, so the first match wins — this correctly
      // picks a popup button over a background element at the same screen coordinates.
      const INTERACTIVE_SEL = "button,a,input,select,textarea,canvas,[role],[contenteditable='true']";
      const isInteractive = (el) => {
        if (!el || !el.matches) return false;
        return el.matches(INTERACTIVE_SEL);
      };
      const stack = document.elementsFromPoint ? document.elementsFromPoint(x, y) : [];
      const topInteractive = stack.find(isInteractive);
      let el = topInteractive || document.elementFromPoint(x, y);
      if (!el) return {selector: null, selector_source: "capture_failed", fallback_selectors: []};
      // If the hit element is not interactive itself, try closest() as fallback — but only within
      // the same stacking layer (stop at a fixed/absolute positioned ancestor to avoid crossing layers).
      if (!isInteractive(el) && el.closest) {
        const candidate = el.closest(INTERACTIVE_SEL);
        if (candidate) el = candidate;
      }
      let canvas = el.tagName && el.tagName.toLowerCase() === "canvas";
      const visibleText = clean(el.innerText || el.textContent || "");
      const elementName =
        clean(el.getAttribute("aria-label")) ||
        labelledByText(el) ||
        labelText(el) ||
        clean(el.getAttribute("title")) ||
        clean(el.getAttribute("alt")) ||
        clean(el.getAttribute("placeholder")) ||
        clean(el.value) ||
        visibleText;
      const all = candidates(el);
      const auditSelector = (c) => {
        const out = {selector: c.selector, source: c.source, semantic: !!c.semantic, count: null, visible_count: null, unique: false};
        if (!c.selector || c.selector.startsWith("role=") || c.selector.startsWith("xpath=") || c.selector.includes(":near(") || c.selector.includes(":has-text(")) {
          return out;
        }
        try {
          const matches = Array.from(document.querySelectorAll(c.selector));
          out.count = matches.length;
          out.visible_count = matches.filter(m => {
            const s = getComputedStyle(m);
            const r = m.getBoundingClientRect();
            return s.visibility !== "hidden" && s.display !== "none" && r.width > 0 && r.height > 0;
          }).length;
          out.unique = matches.length === 1;
        } catch (e) {}
        return out;
      };
      const selectorAudit = all.map(auditSelector);
      const isAuditedUnique = (c) => selectorAudit.some(a => a.selector === c.selector && a.unique);
      const primary =
        all.find(c => c.semantic && isAuditedUnique(c)) ||
        all.find(c => !c.semantic && isAuditedUnique(c)) ||
        all.find(c => c.semantic) ||
        all[0];
      const semantic = all.filter(c => c.semantic).map(c => c.selector);
      const cssFallbacks = all.filter(c => !c.semantic && c.source !== "xpath" && (!primary || c.selector !== primary.selector)).map(c => c.selector);
      const fallbacks = [...semantic, ...cssFallbacks].filter((s, i, a) => s && (!primary || s !== primary.selector) && a.indexOf(s) === i).slice(0, 8);
      const rect = el.getBoundingClientRect();
      const cssPathValue = (all.find(c => c.source === "css-path") || {}).selector || "";
      const tctx = tableContext(el);
      const ancRoles = ancestorRoles(el);
      const sectionText = parentSectionText(el);
      // Detect if this click is on a date-picker cell so replay can use text-based navigation
      const dpCtx = (() => {
        const cell = el.closest('td, [role="gridcell"], [class*="day"][class*="cell"], [class*="date-cell"]');
        if (!cell) return null;
        const root = cell.closest('[class*="calendar"], [class*="picker"], [class*="datepicker"], [role="dialog"][class*="date"], [role="grid"]');
        if (!root) return null;
        const dayText = clean(cell.innerText || cell.textContent || "").replace(/\D/g, "");
        if (!dayText || dayText.length > 2) return null;
        const header = clean((root.querySelector('[class*="header"], [class*="title"], [class*="caption"], thead') || {}).innerText || "", 80);
        // Parse year and month from header. Handle: "December 2026", "Dec 2026", "12/2026",
        // "2026-12", "Tháng 12 2026", "12 月 2026". Fall back to Date.parse for English.
        let parsedMonth = null, parsedYear = null;
        if (header) {
          const yearM = header.match(/\b(20\d{2}|19\d{2})\b/);
          if (yearM) parsedYear = parseInt(yearM[1], 10);
          const months = ["january","february","march","april","may","june","july","august","september","october","november","december"];
          const monthsShort = ["jan","feb","mar","apr","may","jun","jul","aug","sep","oct","nov","dec"];
          const lower = header.toLowerCase();
          for (let i = 0; i < months.length; i++) {
            if (lower.includes(months[i]) || lower.match(new RegExp("\\b" + monthsShort[i] + "\\b"))) {
              parsedMonth = i + 1;
              break;
            }
          }
          if (parsedMonth === null) {
            // Try numeric month: "12/2026", "2026-12", "Tháng 12", etc.
            const numM = header.match(/(?:^|[^\d])(\d{1,2})(?=[^\d]|$)/g) || [];
            for (const tok of numM) {
              const n = parseInt(tok.replace(/\D/g, ""), 10);
              if (n >= 1 && n <= 12) { parsedMonth = n; break; }
            }
          }
          if (parsedMonth === null || parsedYear === null) {
            const dp = Date.parse(header);
            if (!isNaN(dp)) {
              const d = new Date(dp);
              if (parsedMonth === null) parsedMonth = d.getMonth() + 1;
              if (parsedYear === null) parsedYear = d.getFullYear();
            }
          }
        }
        // Bind the date input to *this* picker, not just the first date-like input on the
        // page. On forms with multiple date fields a global query yields the wrong input.
        // Lookup order: (1) aria-controls/owns from picker root to input, (2) reverse
        // aria-controls/owns from input to picker/root id (common for popups), (3) walk up
        // ancestors and pick the first input contained in the same section as the picker,
        // (4) fallback to global query (only if scoped lookups all fail).
        const dateInputSelectors = 'input[type="date"], input[class*="date"], input[id*="date"], input[name*="date"], input[placeholder*="/"]';
        let nearInput = null;
        const owns = (root.getAttribute && (root.getAttribute("aria-controls") || root.getAttribute("aria-owns"))) || "";
        if (owns) {
          for (const id of owns.split(/\s+/)) {
            const candidate = id ? document.getElementById(id) : null;
            if (candidate && candidate.tagName === "INPUT") { nearInput = candidate; break; }
          }
        }
        if (!nearInput) {
          const pickerIds = new Set();
          let p = root;
          while (p && p !== document.body && pickerIds.size < 8) {
            if (p.id) pickerIds.add(p.id);
            p = p.parentElement;
          }
          if (pickerIds.size) {
            for (const inp of Array.from(document.querySelectorAll(dateInputSelectors))) {
              const refs = clean((inp.getAttribute("aria-controls") || "") + " " + (inp.getAttribute("aria-owns") || ""), 500)
                .split(/\s+/)
                .filter(Boolean);
              if (refs.some(id => pickerIds.has(id))) { nearInput = inp; break; }
            }
          }
        }
        if (!nearInput) {
          let p = root;
          while (p && p !== document.body) {
            const inp = p.querySelector ? p.querySelector(dateInputSelectors) : null;
            if (inp) { nearInput = inp; break; }
            p = p.parentElement;
          }
        }
        if (!nearInput) {
          nearInput = document.querySelector(dateInputSelectors);
        }
        const inputSel = nearInput ? (nearInput.id ? "#" + CSS.escape(nearInput.id) : (nearInput.name ? `input[name="${nearInput.name}"]` : null)) : null;
        const inputValueBefore = nearInput ? clean(nearInput.value || "", 80) : "";
        const inputPlaceholder = nearInput ? clean(nearInput.getAttribute("placeholder") || "", 80) : "";
        const inputType = nearInput ? clean(nearInput.getAttribute("type") || "", 40).toLowerCase() : "";
        return {
          is_date_picker_cell: true,
          date_picker_day: dayText,
          date_picker_month: parsedMonth,
          date_picker_year: parsedYear,
          date_picker_header: header,
          date_picker_input_selector: inputSel,
          date_picker_input_value_before: inputValueBefore,
          date_picker_input_placeholder: inputPlaceholder,
          date_picker_input_type: inputType,
        };
      })();
      // Build a stable element_signature for recovery when all semantic selectors fail.
      const sigParts = [];
      if (implicitRole(el)) sigParts.push("role=" + implicitRole(el));
      if (tctx.row_label) sigParts.push("row=" + tctx.row_label);
      if (tctx.column_label) sigParts.push("col=" + tctx.column_label);
      if (sectionText) sigParts.push("section=" + sectionText);
      if (elementName) sigParts.push("name=" + elementName.slice(0, 60));
      const element_signature = sigParts.join(";");
      return {
        selector: primary ? primary.selector : null,
        selector_source: primary ? primary.source : "capture_failed",
        selector_audit: selectorAudit,
        fallback_selectors: fallbacks,
        semantic_selectors: semantic,
        element_name: elementName,
        element_text: visibleText,
        visible_text: visibleText,
        element_role: implicitRole(el),
        role_name: elementName,
        aria_label: clean(el.getAttribute("aria-label")),
        id: clean(el.id),
        name: clean(el.getAttribute("name")),
        nearby_label_text: labelText(el),
        aria_expanded: clean(el.getAttribute("aria-expanded")),
        aria_haspopup: clean(el.getAttribute("aria-haspopup")),
        css_path: cssPathValue,
        xpath: "",
        href: clean(el.getAttribute("href"), 500),
        tag: el.tagName ? el.tagName.toLowerCase() : "",
        is_canvas: canvas,
        canvas_coords: canvas ? {x: Math.round(x - rect.left), y: Math.round(y - rect.top)} : null,
        ancestor_roles: ancRoles,
        row_label: tctx.row_label,
        column_label: tctx.column_label,
        nth_in_parent: tctx.nth_in_parent,
        parent_section_text: sectionText,
        element_signature: element_signature,
        is_date_picker_cell: dpCtx ? dpCtx.is_date_picker_cell : false,
        date_picker_day: dpCtx ? dpCtx.date_picker_day : null,
        date_picker_month: dpCtx ? dpCtx.date_picker_month : null,
        date_picker_year: dpCtx ? dpCtx.date_picker_year : null,
        date_picker_header: dpCtx ? dpCtx.date_picker_header : null,
        date_picker_input_selector: dpCtx ? dpCtx.date_picker_input_selector : null,
        date_picker_input_value_before: dpCtx ? dpCtx.date_picker_input_value_before : null,
        date_picker_input_placeholder: dpCtx ? dpCtx.date_picker_input_placeholder : null,
        date_picker_input_type: dpCtx ? dpCtx.date_picker_input_type : null,
      };
    }
    """
    try:
        return await rt._page.evaluate(script, {"x": x, "y": y})
    except Exception as e:
        rt.log.warning("Selector capture failed: %s", e)
        return {"selector": None, "selector_source": "capture_failed", "fallback_selectors": []}


async def _capture_cdp_coordinate_selector_at(x: int | float, y: int | float) -> dict:
    """Resolve a selector for a raw CDP coordinate click before dispatching it."""
    if not rt._page:
        return {"selector": None, "selector_source": "capture_failed", "fallback_selectors": []}
    script = r"""
    ({x, y}) => {
      const esc = s => String(s).replace(/(["\\])/g, '\\$1');
      const clean = (value, limit = 160) => String(value || "").replace(/\s+/g, " ").trim().slice(0, limit);

      // Pierce shadow DOM and iframes — purely structural, element-agnostic.
      function deepElementFromPoint(root, x, y) {
        let el = null;
        try {
          el = root.elementFromPoint?.(x, y);
        } catch (e) {
          return null;
        }
        if (!el) return null;
        try {
          if (el.shadowRoot) {
            const inner = deepElementFromPoint(el.shadowRoot, x, y);
            if (inner && inner !== el) return inner;
          }
        } catch (e) {}
        try {
          if (el.tagName === 'IFRAME' && el.contentDocument) {
            const r = el.getBoundingClientRect();
            const inner = deepElementFromPoint(el.contentDocument, x - r.left, y - r.top);
            if (inner) return inner;
          }
        } catch (e) {}
        return el;
      }

      const el = deepElementFromPoint(document, x, y);
      if (!el) return {selector: null, selector_source: "capture_failed", fallback_selectors: []};

      const root = el.getRootNode ? el.getRootNode() : document;
      const queryRoot = root && root.querySelectorAll ? root : document;
      const unique = sel => {
        try { return queryRoot.querySelectorAll(sel).length === 1; } catch { return false; }
      };
      const count = sel => {
        try { return queryRoot.querySelectorAll(sel).length; } catch { return null; }
      };

      const implicitRole = (() => {
        const t = el.tagName ? el.tagName.toLowerCase() : "";
        const map = { button:'button', select:'combobox', textarea:'textbox',
          nav:'navigation', main:'main', header:'banner', footer:'contentinfo',
          aside:'complementary', article:'article', dialog:'dialog', form:'form',
          ul:'list', ol:'list', li:'listitem',
          table:'table', tr:'row', td:'cell', th:'columnheader',
          img:'img', h1:'heading', h2:'heading', h3:'heading',
          h4:'heading', h5:'heading', h6:'heading' };
        if (map[t]) return map[t];
        if (t === 'a' && el.hasAttribute('href')) return 'link';
        if (t === 'input') return ({ checkbox:'checkbox', radio:'radio',
          submit:'button', button:'button', reset:'button',
          search:'searchbox', range:'slider', number:'spinbutton' })[el.type] || 'textbox';
        return null;
      })();
      const role = el.getAttribute('role') || implicitRole || "";

      const labelledByText = (node) => {
        const lb = node.getAttribute && node.getAttribute('aria-labelledby');
        if (!lb) return "";
        return clean(lb.split(/\s+/).map(id => {
          try {
            if (root.getElementById) return root.getElementById(id)?.textContent || "";
            return queryRoot.querySelector(`#${CSS.escape(id)}`)?.textContent || "";
          } catch (e) {
            return "";
          }
        }).filter(Boolean).join(' '));
      };
      const labelText = (node) => {
        try {
          if (node.labels?.length) return clean(node.labels[0].textContent);
          if (node.id) {
            const l = queryRoot.querySelector(`label[for="${esc(node.id)}"]`);
            if (l) return clean(l.textContent);
          }
          const wrap = node.closest?.('label');
          if (wrap) return clean(wrap.textContent);
        } catch (e) {}
        return "";
      };
      const accName = (() => {
        const labelled = labelledByText(el);
        if (labelled) return labelled;
        const aria = clean(el.getAttribute('aria-label'));
        if (aria) return aria;
        const label = labelText(el);
        if (label) return label;
        const t = clean(el.innerText || el.textContent);
        if (t && t.length > 0 && t.length < 80) return t;
        return clean(el.placeholder || el.alt || el.title) || "";
      })();

      const cssPath = () => {
        const path = [];
        for (let n = el; n && n.nodeType === 1; n = n.parentNode) {
          if (n === document.body || n === document.documentElement) break;
          if (n.id && /^[a-zA-Z][\w-]*$/.test(n.id)) { path.unshift(`#${n.id}`); break; }
          const parent = n.parentNode;
          if (!parent || !parent.children) break;
          const sibs = [...parent.children].filter(s => s.tagName === n.tagName);
          const idx = sibs.length > 1 ? `:nth-of-type(${sibs.indexOf(n)+1})` : '';
          path.unshift(n.tagName.toLowerCase() + idx);
        }
        return path.join(' > ');
      };

      const candidates = [];
      for (const a of ['data-testid','data-test-id','data-test','data-cy','data-qa']) {
        const v = el.getAttribute(a);
        if (v) candidates.push({
          kind: 'testid',
          selector: `[${a}="${esc(v)}"]`,
          selector_source: 'testid',
          playwright: `page.locator('[${a}="${esc(v)}"]')`,
          semantic: false,
        });
      }
      if (role && accName) {
        candidates.push({
          kind: 'role',
          selector: `role=${role}:name=${accName}`,
          selector_source: 'role-name',
          role,
          name: accName,
          playwright: `page.getByRole('${role}', { name: ${JSON.stringify(accName)}, exact: true })`,
          semantic: true,
        });
      }
      if (el.id && /^[a-zA-Z][\w-]*$/.test(el.id)) {
        candidates.push({
          kind: 'id',
          selector: `#${el.id}`,
          selector_source: 'id',
          playwright: `page.locator('#${el.id}')`,
          semantic: false,
        });
      }
      const text = clean(el.innerText || el.textContent);
      if (text && text.length < 80) {
        let textMatches = [];
        try {
          textMatches = [...queryRoot.querySelectorAll('*')].filter(
            n => clean(n.innerText || n.textContent) === text);
        } catch (e) {}
        if (textMatches.length === 1) {
          candidates.push({
            kind: 'text',
            selector: `text="${esc(text)}"`,
            selector_source: 'text',
            text,
            playwright: `page.getByText(${JSON.stringify(text)}, { exact: true })`,
            semantic: true,
          });
        }
      }
      for (const a of ['name','placeholder','aria-label','title','alt','href']) {
        const v = el.getAttribute(a);
        if (v) candidates.push({
          kind: 'attr',
          selector: `[${a}="${esc(v)}"]`,
          selector_source: a === 'aria-label' ? 'aria' : 'attr',
          playwright: `page.locator('[${a}="${esc(v)}"]')`,
          semantic: false,
        });
      }
      const path = cssPath();
      if (path) {
        candidates.push({
          kind: 'css',
          selector: path,
          selector_source: 'css-path',
          playwright: `page.locator(${JSON.stringify(path)})`,
          semantic: false,
        });
      }

      const audited = candidates.map(c => ({
        selector: c.selector,
        source: c.selector_source,
        semantic: !!c.semantic,
        count: c.selector && !c.selector.startsWith("role=") && !c.selector.startsWith("text=") ? count(c.selector) : null,
        unique: c.selector && !c.selector.startsWith("role=") && !c.selector.startsWith("text=") ? unique(c.selector) : false,
      }));
      const isUnique = c => audited.some(a => a.selector === c.selector && a.unique);
      const primary =
        candidates.find(c => c.kind === 'testid' && isUnique(c)) ||
        candidates.find(c => c.kind === 'role') ||
        candidates.find(c => c.kind === 'id' && isUnique(c)) ||
        candidates.find(c => c.kind === 'text') ||
        candidates.find(c => c.kind === 'attr' && isUnique(c)) ||
        candidates.find(c => c.kind === 'css') ||
        candidates[0];

      const rect = el.getBoundingClientRect();
      const visibleText = clean(el.innerText || el.textContent);
      const tag = el.tagName ? el.tagName.toLowerCase() : "";
      const fallback_selectors = candidates
        .map(c => c.selector)
        .filter((s, i, a) => s && (!primary || s !== primary.selector) && a.indexOf(s) === i)
        .slice(0, 8);
      const semantic_selectors = candidates.filter(c => c.semantic).map(c => c.selector);

      const ancestor_roles = [];
      let node = el.parentElement;
      while (node && ancestor_roles.length < 5) {
        const nodeTag = node.tagName ? node.tagName.toLowerCase() : "";
        const nodeRole = clean(node.getAttribute && node.getAttribute("role")) || (
          nodeTag === "a" && node.getAttribute("href") ? "link" :
          nodeTag === "button" ? "button" :
          nodeTag === "label" ? "label" :
          nodeTag
        );
        const nodeName = clean(node.getAttribute && node.getAttribute("aria-label") || node.innerText || "", 60);
        if (nodeRole && !["div", "span", "p", "li", "ul", "ol"].includes(nodeRole)) {
          ancestor_roles.push({role: nodeRole, name: nodeName});
        }
        node = node.parentElement;
      }

      const element_signature = [
        role ? "role=" + role : "",
        accName ? "name=" + accName.slice(0, 60) : "",
      ].filter(Boolean).join(";");

      return {
        selector: primary ? primary.selector : null,
        selector_source: primary ? primary.selector_source : "capture_failed",
        selector_kind: primary ? primary.kind : "",
        selector_playwright: primary ? primary.playwright : "",
        selector_audit: audited,
        fallback_selectors,
        semantic_selectors,
        element_name: accName || visibleText,
        element_text: visibleText,
        visible_text: visibleText,
        element_role: role,
        role_name: accName || visibleText,
        aria_label: clean(el.getAttribute("aria-label")),
        id: clean(el.id),
        name: clean(el.getAttribute("name")),
        nearby_label_text: labelText(el),
        css_path: path,
        xpath: "",
        href: clean(el.getAttribute("href"), 500),
        tag,
        is_canvas: tag === "canvas",
        canvas_coords: tag === "canvas" ? {x: Math.round(x - rect.left), y: Math.round(y - rect.top)} : null,
        ancestor_roles,
        element_signature,
      };
    }
    """
    try:
        return await rt._page.evaluate(script, {"x": x, "y": y})
    except Exception as e:
        rt.log.warning("CDP coordinate selector capture failed: %s", e)
        return {"selector": None, "selector_source": "capture_failed", "fallback_selectors": []}


async def _file_input_selector_for_object(object_id: str) -> str:
    if not object_id or not rt._cdp:
        return ""
    result = await rt._cdp.send(
        "Runtime.callFunctionOn",
        {
            "objectId": object_id,
            "functionDeclaration": r"""
            function () {
              const cssEscape = window.CSS && CSS.escape ? CSS.escape : (s) => String(s).replace(/"/g, '\\"');
              if (this.id) return `input[type="file"]#${cssEscape(this.id)}`;
              if (this.name) return `input[type="file"][name="${cssEscape(this.name)}"]`;
              const label = this.closest("label") || document.querySelector(`label[for="${cssEscape(this.id || "")}"]`);
              if (label && label.textContent.trim()) {
                return `label:has-text("${label.textContent.trim().replace(/"/g, '\\"')}") input[type="file"]`;
              }
              return "";
            }
            """,
            "returnByValue": True,
        },
    )
    return ((result.get("result") or {}).get("value") or "").strip()


async def _file_input_selector_for_node(node_id: int, use_backend_id: bool = False) -> str:
    if not rt._cdp:
        return ""
    resolve_key = "backendNodeId" if use_backend_id else "nodeId"
    resolved = await rt._cdp.send("DOM.resolveNode", {resolve_key: node_id})
    object_id = (resolved.get("object") or {}).get("objectId")
    if not object_id:
        return ""
    return await _file_input_selector_for_object(object_id)


async def _stash_file_input_selector(node_id: int, use_backend_id: bool = False) -> None:
    try:
        resolve_key = "backendNodeId" if use_backend_id else "nodeId"
        sel = await _file_input_selector_for_node(node_id, use_backend_id)
        if sel:
            rt._pending_file_input_selector = sel
            rt.log.debug("DOM.setFileInputFiles: stashed file input selector %r for %s %d", sel, resolve_key, node_id)
    except Exception as exc:
        rt.log.debug("DOM.setFileInputFiles: failed to resolve selector for %s %d: %s", resolve_key, node_id, exc)


async def _resolve_node_selector(node_id: int) -> tuple[str, str, str]:
    """Return (selector, element_name, element_role) for a CDP nodeId using the relay's own CDP session."""
    if not rt._cdp:
        return "", "", ""
    try:
        resolved = await rt._cdp.send("DOM.resolveNode", {"nodeId": node_id})
        object_id = (resolved.get("object") or {}).get("objectId")
        if not object_id:
            return "", "", ""
        result = await rt._cdp.send(
            "Runtime.callFunctionOn",
            {
                "objectId": object_id,
                "functionDeclaration": r"""
                function () {
                  const cssEsc = window.CSS && CSS.escape
                    ? s => CSS.escape(String(s))
                    : s => String(s).replace(/[^\w-]/g, c => `\\${c}`);
                  const el = this;
                  const tag = el.tagName ? el.tagName.toLowerCase() : '';
                  const role = el.getAttribute('role') || '';
                  const ariaLabel = el.getAttribute('aria-label') || '';
                  const title = el.getAttribute('title') || '';
                  const name = el.getAttribute('name') || '';
                  const testId = el.getAttribute('data-testid') || '';
                  const text = (el.textContent || '').trim().slice(0, 80);

                  let sel = '';
                  if (el.id) {
                    sel = `#${cssEsc(el.id)}`;
                  } else if (testId) {
                    sel = `[data-testid="${testId.replace(/"/g, '\\"')}"]`;
                  } else if (role && ariaLabel) {
                    sel = `[role="${role}"][aria-label="${ariaLabel.replace(/"/g, '\\"')}"]`;
                  } else if (role && title) {
                    sel = `[role="${role}"][title="${title.replace(/"/g, '\\"')}"]`;
                  } else if (tag && name) {
                    sel = `${tag}[name="${name.replace(/"/g, '\\"')}"]`;
                  } else if (ariaLabel) {
                    sel = `[aria-label="${ariaLabel.replace(/"/g, '\\"')}"]`;
                  } else if (text && text.length <= 40) {
                    // Last resort: scope by nearest stable ancestor + text content
                    const ancestor = el.closest('[role="radio"],[role="option"],[role="menuitem"],[role="tab"],[role="button"],button,a,label') || el;
                    const ancTag = ancestor.tagName ? ancestor.tagName.toLowerCase() : tag;
                    sel = `${ancTag}:has-text("${text.replace(/"/g, '\\"')}")`;
                  }
                  return JSON.stringify({sel, role, name: ariaLabel || name || text});
                }
                """,
                "returnByValue": True,
            },
        )
        raw = ((result.get("result") or {}).get("value") or "")
        import rt.json as _json
        try:
            obj = _json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return "", "", ""
        return (obj.get("sel") or "").strip(), (obj.get("name") or "").strip(), (obj.get("role") or "").strip()
    except Exception as exc:
        rt.log.debug("_resolve_node_selector failed for nodeId %d: %s", node_id, exc)
        return "", "", ""


async def _record_agent_cdp_scroll_into_view(params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    backend_node_id = params.get("backendNodeId")
    if not isinstance(backend_node_id, int):
        return
    selector = ""
    try:
        if rt._cdp:
            described = await rt._cdp.send("DOM.describeNode", {"backendNodeId": backend_node_id})
            node_id = (described.get("node") or {}).get("nodeId")
            if node_id:
                selector, _, _ = await _resolve_node_selector(node_id)
    except Exception as exc:
        rt.log.debug("DOM.scrollIntoViewIfNeeded: selector resolution failed for backendNodeId %d: %s", backend_node_id, exc)
    persistence._record_event(
        "cdp_scroll_into_view",
        "agent",
        {
            "backendNodeId": backend_node_id,
            "selector": selector,
            "url": rt._page.url if rt._page else "",
        },
        session_id=rt._recording_session_id,
        screencast_before=persistence._copy_latest_screencast(),
    )


async def _record_agent_coordinate_mouse_event(params: dict):
    if not rt._is_recording:
        return
    cdp_type = params.get("type")
    x = params.get("x", 0) or 0
    y = params.get("y", 0) or 0
    button = params.get("button") or "none"
    if cdp_type == "mousePressed" and button == "left":
        await _flush_key_buffer()
        captured = await _capture_cdp_coordinate_selector_at(x, y)
        if not (captured or {}).get("selector"):
            captured = await _capture_selector_at(x, y)
        captured.update({
            "x": x,
            "y": y,
            "ts": persistence._now(),
            "url_before": rt._page.url if rt._page else "",
            "button": button,
            "coordinate_click": {"x": x, "y": y, "source": "cdp"},
            "cdp_method": "Input.dispatchMouseEvent",
            "cdp_press_params": dict(params),
            "screencast_before": persistence._copy_latest_screencast(),
        })
        rt._agent_pending_click = captured
    elif cdp_type == "mouseReleased" and button == "left" and rt._agent_pending_click:
        selector = rt._agent_pending_click.get("selector")
        details = {
            "eventType": "click",
            "selector": selector,
            "selector_source": rt._agent_pending_click.get("selector_source"),
            "selector_kind": rt._agent_pending_click.get("selector_kind", ""),
            "selector_playwright": rt._agent_pending_click.get("selector_playwright", ""),
            "selector_audit": rt._agent_pending_click.get("selector_audit", []),
            "fallback_selectors": rt._agent_pending_click.get("fallback_selectors", []),
            "element_name": rt._agent_pending_click.get("element_name", ""),
            "element_text": rt._agent_pending_click.get("element_text", ""),
            "visible_text": rt._agent_pending_click.get("visible_text", ""),
            "element_role": rt._agent_pending_click.get("element_role", ""),
            "role_name": rt._agent_pending_click.get("role_name", ""),
            "aria_label": rt._agent_pending_click.get("aria_label", ""),
            "id": rt._agent_pending_click.get("id", ""),
            "name": rt._agent_pending_click.get("name", ""),
            "nearby_label_text": rt._agent_pending_click.get("nearby_label_text", ""),
            "css_path": rt._agent_pending_click.get("css_path", ""),
            "xpath": rt._agent_pending_click.get("xpath", ""),
            "semantic_selectors": rt._agent_pending_click.get("semantic_selectors", []),
            "href": rt._agent_pending_click.get("href", ""),
            "tag": rt._agent_pending_click.get("tag", ""),
            "button": button,
            "url": rt._agent_pending_click.get("url_before"),
            "is_canvas": bool(rt._agent_pending_click.get("is_canvas")),
            "canvas_coords": rt._agent_pending_click.get("canvas_coords"),
            "coordinate_click": rt._agent_pending_click.get("coordinate_click"),
            "cdp_method": rt._agent_pending_click.get("cdp_method"),
            "cdp_press_params": rt._agent_pending_click.get("cdp_press_params", {}),
            "cdp_release_params": dict(params),
            "is_date_picker_cell": bool(rt._agent_pending_click.get("is_date_picker_cell")),
            "date_picker_day": rt._agent_pending_click.get("date_picker_day"),
            "date_picker_month": rt._agent_pending_click.get("date_picker_month"),
            "date_picker_year": rt._agent_pending_click.get("date_picker_year"),
            "date_picker_header": rt._agent_pending_click.get("date_picker_header"),
            "date_picker_input_selector": rt._agent_pending_click.get("date_picker_input_selector"),
            "date_picker_input_value_before": rt._agent_pending_click.get("date_picker_input_value_before"),
            "x": rt._agent_pending_click.get("x"),
            "y": rt._agent_pending_click.get("y"),
            "ancestor_roles": rt._agent_pending_click.get("ancestor_roles", []),
            "element_signature": rt._agent_pending_click.get("element_signature", ""),
            "parent_section_text": rt._agent_pending_click.get("parent_section_text", ""),
            "row_label": rt._agent_pending_click.get("row_label", ""),
            "column_label": rt._agent_pending_click.get("column_label", ""),
        }
        persistence._record_event("mouse", "agent", details, session_id=rt._recording_session_id, screencast_before=rt._agent_pending_click.get("screencast_before"))
        rt._last_click_selector = selector
        rt._last_click_target = details
        rt._agent_pending_click = None


async def _record_agent_cdp_scroll_command(method: str, params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    dx = 0
    dy = 0
    if method == "Input.dispatchMouseEvent":
        if params.get("type") != "mouseWheel":
            return
        dx = params.get("deltaX") or 0
        dy = params.get("deltaY") or 0
    elif method == "Input.synthesizeScrollGesture":
        dx = -(params.get("xDistance") or 0)
        dy = -(params.get("yDistance") or 0)
    else:
        return
    if abs(dx) < 10 and abs(dy) < 10:
        return
    await _flush_key_buffer()

    x = params.get("x")
    y = params.get("y")
    details = {
        "method": method,
        "params": dict(params),
        "dx": dx,
        "dy": dy,
        "x": x,
        "y": y,
        "url": rt._page.url if rt._page else "",
    }
    if rt._page and isinstance(x, (int, float)) and isinstance(y, (int, float)):
        try:
            captured = await _capture_selector_at(int(x), int(y))
            for key in (
                "selector",
                "selector_source",
                "fallback_selectors",
                "semantic_selectors",
                "element_name",
                "element_text",
                "visible_text",
                "element_role",
                "role_name",
                "aria_label",
                "id",
                "name",
                "nearby_label_text",
                "css_path",
                "xpath",
                "href",
                "tag",
            ):
                if captured.get(key):
                    details[key] = captured.get(key)
        except Exception as exc:
            rt.log.debug("CDP scroll target capture failed: %s", exc)

    persistence._record_event(
        "cdp_scroll",
        "agent",
        details,
        session_id=rt._recording_session_id,
        screencast_before=persistence._copy_latest_screencast(),
    )


async def _record_agent_cdp_navigation_command(method: str, params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    url = params.get("url") or ""
    if method != "Page.navigate" or not url:
        return
    await _flush_key_buffer()
    persistence._record_event(
        "navigate",
        "agent",
        {
            "url": url,
            "cdp_method": method,
            "cdp_params": dict(params),
        },
        session_id=rt._recording_session_id,
        screencast_before=persistence._copy_latest_screencast(),
    )


async def _record_agent_cdp_key_event(params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    cdp_type = params.get("type")
    if cdp_type not in {"keyDown", "rawKeyDown", "char"}:
        return
    key = params.get("key") or ""
    text = params.get("text") or params.get("unmodifiedText") or ""
    mods = params.get("modifiers") or 0
    # CDP modifier bitmask: Alt=1, Ctrl=2, Meta=4, Shift=8. Shift alone is normal
    # capitalisation and must not flush the buffer mid-input; other modifiers are
    # keyboard shortcuts and remain a boundary.
    CDP_SHIFT = 8
    printable = bool(text) or (cdp_type == "char") or (len(key) == 1 and (mods & ~CDP_SHIFT) == 0)
    if printable:
        if not rt._key_buffer_active:
            rt._key_buffer_screencast_before = persistence._copy_latest_screencast()
            rt._key_buffer_started_at = rt.time.monotonic()
            rt._key_buffer_modifiers_seen = 0
        rt._key_buffer_modifiers_seen |= mods
        rt._key_buffer_actor = "agent"
        rt._key_buffer_active = True
        _schedule_key_flush()
        return
    await _flush_key_buffer()
    if key in {"Enter", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"}:
        persistence._record_event(
            "workflow_press",
            "agent",
            {
                "key": key,
                "cdp_method": "Input.dispatchKeyEvent",
                "cdp_params": dict(params),
            },
            session_id=rt._recording_session_id,
            screencast_before=persistence._copy_latest_screencast(),
        )


async def _record_agent_cdp_text_input_command(params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    if not params.get("text"):
        return
    if not rt._key_buffer_active:
        rt._key_buffer_screencast_before = persistence._copy_latest_screencast()
        rt._key_buffer_started_at = rt.time.monotonic()
    rt._key_buffer_actor = "agent"
    rt._key_buffer_active = True
    _schedule_key_flush()


async def _record_agent_cdp_file_input_command(params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    files = params.get("files") or []
    if isinstance(files, str):
        files = [files]
    files = [str(path) for path in files if path]
    if not files:
        return
    await _flush_key_buffer()
    selector = ""
    try:
        backend_nid = params.get("backendNodeId")
        node_id = params.get("nodeId")
        object_id = params.get("objectId")
        if isinstance(backend_nid, int):
            selector = await _file_input_selector_for_node(backend_nid, use_backend_id=True)
        elif isinstance(node_id, int):
            selector = await _file_input_selector_for_node(node_id)
        elif isinstance(object_id, str):
            selector = await _file_input_selector_for_object(object_id)
    except Exception as exc:
        rt.log.debug("DOM.setFileInputFiles: CDP workflow selector recovery failed: %s", exc)
    if selector:
        rt._pending_file_input_selector = selector
    persistence._record_event(
        "cdp_file_upload",
        "agent",
        {
            "method": "DOM.setFileInputFiles",
            "params": dict(params),
            "path": files[0],
            "files": files,
            "selector": selector,
            "selector_source": "dom_set_input_files" if selector else "missing",
            "url": rt._page.url if rt._page else "",
        },
        session_id=rt._recording_session_id,
        screencast_before=persistence._copy_latest_screencast(),
    )


async def _record_agent_cdp_evaluate_command(params: dict):
    if not rt._is_recording:
        return
    params = params or {}
    expression = params.get("expression") or ""
    if not isinstance(expression, str):
        return
    m = _SET_VALUE_RE.search(expression)
    if not m:
        return
    await _flush_key_buffer()
    selector = f'input[id="{_css_attr_value(m.group("id"))}"]'
    persistence._record_event(
        "cdp_evaluate",
        "agent",
        {
            "method": "Runtime.evaluate",
            "params": dict(params),
            "selector": selector,
            "text": m.group("value"),
            "selector_source": "runtime_evaluate_extract",
            "url": rt._page.url if rt._page else "",
        },
        session_id=rt._recording_session_id,
        screencast_before=persistence._copy_latest_screencast(),
    )


async def _focused_field_state() -> dict:
    script = r"""
    () => {
      const el = document.activeElement;
      if (!el || el === document.body) return {selector: null, value: "", sensitive: false};
      const esc = (window.CSS && CSS.escape) ? CSS.escape : (s) => String(s).replace(/["\\#.;:[\]()>+~*^$|= ]/g, "\\$&");
      const tag = el.tagName.toLowerCase();
      const clean = (value, limit = 160) => String(value || "").replace(/\s+/g, " ").trim().slice(0, limit);
      const cssPath = (node) => {
        const parts = [];
        while (node && node.nodeType === 1 && node !== document.body && parts.length < 5) {
          const nt = node.tagName.toLowerCase();
          let idx = 1, sib = node.previousElementSibling;
          while (sib) { if (sib.tagName === node.tagName) idx++; sib = sib.previousElementSibling; }
          parts.unshift(`${nt}:nth-of-type(${idx})`);
          node = node.parentElement;
        }
        return parts.join(" > ");
      };
      let selector = el.id ? "#" + esc(el.id) : "";
      const fallbacks = [];
      if (selector) fallbacks.push(selector);
      if (el.getAttribute("name")) fallbacks.push(`${tag}[name="${String(el.getAttribute("name")).replace(/"/g, '\\"')}"]`);
      if (el.getAttribute("aria-label")) fallbacks.push(`${tag}[aria-label="${String(el.getAttribute("aria-label")).replace(/"/g, '\\"')}"]`);
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (type) fallbacks.push(`${tag}[type="${String(type).replace(/"/g, '\\"')}"]`);
      const labelledBy = clean(el.getAttribute("aria-labelledby"), 500).split(/\s+/).filter(Boolean)
        .map(id => document.getElementById(id)?.innerText || document.getElementById(id)?.textContent || "")
        .filter(Boolean).join(" ");
      let labelText = "";
      if (el.id) {
        const label = document.querySelector(`label[for="${esc(el.id)}"]`);
        if (label) labelText = label.innerText || label.textContent || "";
      }
      if (!labelText && el.closest) {
        const label = el.closest("label");
        if (label) labelText = label.innerText || label.textContent || "";
      }
      if (labelText) fallbacks.unshift(`${tag}:near(:text("${String(clean(labelText)).replace(/"/g, '\\"')}"))`);
      const css = cssPath(el);
      if (css) fallbacks.push(css);
      selector = fallbacks[0] || tag;
      const attrs = [el.type, el.autocomplete, el.name, el.id, el.getAttribute("aria-label"), el.placeholder].join(" ").toLowerCase();
      const sensitive = el.type === "password" || ["current-password", "new-password", "cc-number", "cc-csc"].includes((el.autocomplete || "").toLowerCase()) || /(password|passwd|secret|pin|cvv|ssn|token)/.test(attrs);
      return {
        selector,
        value: "value" in el ? el.value : (el.textContent || ""),
        sensitive,
        tag,
        id: clean(el.id),
        name: clean(el.getAttribute("name")),
        nearby_label_text: clean(labelText),
        visible_text: clean(el.innerText || el.textContent || ""),
        selector_source: selector.includes(":near(") ? "near-label" : "field",
        fallback_selectors: [...new Set(fallbacks.filter(s => s && s !== selector))].slice(0, 8),
        semantic_selectors: fallbacks.filter(s => s.includes(":near(")).slice(0, 3),
        css_path: css,
        xpath: "",
        element_name: clean(el.getAttribute("aria-label")) || clean(labelledBy) || clean(labelText) || clean(el.getAttribute("title")) || clean(el.getAttribute("placeholder")),
        element_text: clean(el.innerText || el.textContent || ""),
        element_role: clean(el.getAttribute("role")),
        aria_label: clean(el.getAttribute("aria-label")),
        input_type: (tag === "select" ? "select" : (tag === "textarea" ? "textarea" : (type || "text"))),
        input_placeholder: clean(el.getAttribute("placeholder") || ""),
        // Many forms mark required fields with a trailing "*" in the visible label
        // rather than the HTML required attribute or aria-required. Treat any of those
        // signals as required.
        input_required: !!el.required || el.getAttribute("aria-required") === "true" || /\*\s*$/.test(labelText) || /\*\s*$/.test(el.getAttribute("aria-label") || ""),
        input_autocomplete: clean(el.getAttribute("autocomplete") || ""),
        input_min: clean(el.getAttribute("min") || ""),
        input_max: clean(el.getAttribute("max") || ""),
        input_maxlength: clean(el.getAttribute("maxlength") || ""),
        input_pattern: clean(el.getAttribute("pattern") || ""),
        input_options: (tag === "select"
          ? Array.from(el.options || []).slice(0, 200).map(o => ({value: o.value, label: clean(o.textContent || o.label || "")}))
          : []),
      };
    }
    """
    try:
        return await rt._page.evaluate(script)
    except Exception as e:
        rt.log.debug("Could not read focused field: %s", e)
        return {"selector": rt._last_click_selector, "value": "", "sensitive": False}


async def _flush_key_buffer():
    if not rt._key_buffer_active:
        return
    state = await _focused_field_state()
    selector = state.get("selector") or rt._last_click_selector
    if selector:
        sensitive = bool(state.get("sensitive"))
        text = "{{password}}" if sensitive else state.get("value", "")
        actor = rt._key_buffer_actor or "human"
        now = rt.time.monotonic()
        gap_ms = int((now - rt._last_flush_at) * 1000) if rt._last_flush_at else -1
        buffer_ms = int((now - rt._key_buffer_started_at) * 1000) if rt._key_buffer_started_at else -1
        rt.log.debug(
            "key_buffer flush: selector=%s text_len=%d buffer_active_ms=%d gap_since_prev_flush_ms=%d same_target_as_prev=%s modifiers_seen=0x%x actor=%s",
            selector[:80], len(text or ""), buffer_ms, gap_ms,
            (selector == rt._last_flush_selector), rt._key_buffer_modifiers_seen, actor,
        )
        rt._last_flush_selector = selector
        rt._last_flush_at = now
        persistence._record_event("workflow_fill", actor, {
            "selector": selector,
            "selector_source": state.get("selector_source"),
            "fallback_selectors": state.get("fallback_selectors", []),
            "semantic_selectors": state.get("semantic_selectors", []),
            "text": text,
            "sensitive": sensitive,
            "input_source": "cdp_keyboard" if actor == "agent" else "human_keyboard",
            "tag": state.get("tag"),
            "element_name": state.get("element_name", ""),
            "element_text": state.get("element_text", ""),
            "visible_text": state.get("visible_text", ""),
            "element_role": state.get("element_role", ""),
            "aria_label": state.get("aria_label", ""),
            "id": state.get("id", ""),
            "name": state.get("name", ""),
            "nearby_label_text": state.get("nearby_label_text", ""),
            "css_path": state.get("css_path", ""),
            "xpath": state.get("xpath", ""),
            "input_type": state.get("input_type", ""),
            "input_placeholder": state.get("input_placeholder", ""),
            "input_required": state.get("input_required", False),
            "input_autocomplete": state.get("input_autocomplete", ""),
            "input_min": state.get("input_min", ""),
            "input_max": state.get("input_max", ""),
            "input_maxlength": state.get("input_maxlength", ""),
            "input_pattern": state.get("input_pattern", ""),
            "input_options": state.get("input_options", []),
        }, screencast_before=rt._key_buffer_screencast_before)
    rt._key_buffer_active = False
    rt._key_buffer_actor = "human"
    rt._key_buffer_screencast_before = None
    rt._key_buffer_modifiers_seen = 0
    rt._key_buffer_started_at = 0.0
    rt._key_flush_task = None


def _schedule_key_flush():
    if rt._key_flush_task and not rt._key_flush_task.done():
        rt._key_flush_task.cancel()

    async def _later():
        try:
            await rt.asyncio.sleep(0.5)
            await _flush_key_buffer()
        except rt.asyncio.CancelledError:
            pass

    rt._key_flush_task = rt.asyncio.create_task(_later())
