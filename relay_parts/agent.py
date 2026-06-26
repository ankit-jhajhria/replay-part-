from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers
from . import workflow_building as workflow_building
from . import replay_actions as replay_actions
from . import browser_session as browser_session

# ── Browser-use agent ─────────────────────────────────────────────────────────
async def _agent_msg(role: str, content: str):
    await rt._broadcast(rt.json.dumps({"type": "agent_msg", "role": role, "content": content}))


# Maps an agent action to a coarse form-component class so per-run telemetry can
# answer "which kinds of small components are failing." Classification looks at
# the action verb first, then the target element's role / input-type / aria for
# tiebreakers. Result is one of:
#   dropdown | date | file_upload | checkbox | radio | text | navigation | key | scroll | click | wait | other
def _classify_action_component(action_name: str, params: dict, details: dict | None = None) -> str:
    details = details or {}
    name = (action_name or "").lower()
    role = (details.get("element_role") or "").lower()
    aria_haspopup = (details.get("aria_haspopup") or "").lower()
    aria_expanded = (details.get("aria_expanded") or "").lower()
    input_type = (details.get("input_type") or "").lower()
    el_name = (details.get("element_name") or "").lower()
    tag = (details.get("tag") or "").lower()

    if name in {"upload_file"}:
        return "file_upload"
    if name in {"navigate", "go_to_url", "open_tab"}:
        return "navigation"
    if name in {"search", "search_google"}:
        return "navigation"
    if name in {"scroll", "scroll_down", "scroll_up"}:
        return "scroll"
    if name in {"press", "send_keys", "key"} or "keys" in params:
        return "key"
    if name in {"wait", "done", "go_back", "find_elements"}:
        return "wait"

    is_dropdownish = (
        role in {"combobox", "listbox", "option", "menu", "menuitem"}
        or aria_haspopup in {"listbox", "menu", "true"}
        or aria_expanded in {"true", "false"}
        or input_type == "search"
        or tag == "select"
    )
    is_dateish = (
        input_type in {"date", "datetime", "datetime-local", "time", "month", "week"}
        or any(tok in el_name for tok in ("date of", "expiry", "expir", "/aaaa", "dd/mm", "mm/dd"))
    )
    is_checkboxish = role == "checkbox" or input_type == "checkbox"
    is_radioish = role == "radio" or input_type == "radio"

    if name in {"input", "input_text", "type", "fill", "evaluate"}:
        if is_dateish:
            return "date"
        if is_dropdownish:
            return "dropdown"
        return "text"
    if name in {"click", "click_element_by_index", "tap"}:
        if is_checkboxish:
            return "checkbox"
        if is_radioish:
            return "radio"
        if is_dropdownish:
            return "dropdown"
        if is_dateish:
            return "date"
        return "click"
    return "other"


async def _record_browser_use_history(history, session_id: str):
    if not rt._is_recording or not history:
        return
    recorded = 0
    all_items = list(getattr(history, "history", []) or [])
    items = all_items[rt._recording_agent_history_start:]
    for item_index, item in enumerate(items):
        state = getattr(item, "state", None)
        url_before = getattr(state, "url", "") if state else ""
        screenshot_before = None
        if state and hasattr(state, "get_screenshot"):
            image_data = state.get_screenshot()
            if image_data:
                screenshot_before = {
                    "data": image_data,
                    "metadata": {},
                    "ts": persistence._now(),
                    "url": url_before,
                    "media_type": "image/png",
                }
        next_state = getattr(items[item_index + 1], "state", None) if item_index + 1 < len(items) else None
        next_url = getattr(next_state, "url", "") if next_state else ""
        elements = list(getattr(state, "interacted_element", []) or [])
        actions = list(getattr(getattr(item, "model_output", None), "action", []) or [])
        results = list(getattr(item, "result", []) or [])
        for idx, action_obj in enumerate(actions):
            action_name, params = workflow_helpers._agent_action_payload(action_obj)
            if not action_name:
                continue
            element = elements[idx] if idx < len(elements) else None
            result = results[idx] if idx < len(results) else None
            selector, fallback_selectors, selector_source = workflow_helpers._selector_from_agent_element(element)
            attrs = workflow_helpers._element_attrs(element)
            visible_text = workflow_helpers._clean_text(attrs.get("innerText") or attrs.get("text") or attrs.get("value") or "")
            element_name = workflow_helpers._element_name(element)
            semantic_selectors = [s for s in [selector, *fallback_selectors] if s.startswith(("label:has-text", "role=", "input")) and (":near(" in s or s.startswith(("label:has-text", "role=")))]
            bounds = None
            if element:
                bounds = element.get("bounds") if isinstance(element, dict) else getattr(element, "bounds", None)
                if hasattr(bounds, "to_dict"):
                    bounds = bounds.to_dict()
            metadata = getattr(result, "metadata", None) or {}
            result_error = getattr(result, "error", None) or getattr(result, "exception", None) or ""
            result_success = getattr(result, "success", None)
            details = {
                "action": action_name,
                "params": params,
                "intent": workflow_helpers._clean_text(rt.json.dumps({action_name: params}, ensure_ascii=True), 500),
                "result_error": str(result_error or ""),
                "result_success": result_success,
                "selector": selector,
                "selector_source": selector_source,
                "fallback_selectors": fallback_selectors,
                "semantic_selectors": semantic_selectors,
                "element_name": element_name,
                "element_text": visible_text,
                "visible_text": visible_text,
                "element_role": str(attrs.get("role") or ""),
                "role_name": element_name,
                "aria_label": str(attrs.get("aria-label") or ""),
                "aria_expanded": str(attrs.get("aria-expanded") or ""),
                "aria_haspopup": str(attrs.get("aria-haspopup") or ""),
                "id": str(attrs.get("id") or ""),
                "name": str(attrs.get("name") or ""),
                # Capture option `value` / `data-value` so `_scoped_option_selector` can
                # prefer the stable attribute-based selector over visible text, which is
                # fragile when the UI is i18n'd or reordered.
                "value": str(attrs.get("value") or ""),
                "data_value": str(attrs.get("data-value") or ""),
                "nearby_label_text": str(attrs.get("label") or attrs.get("aria-label") or element_name or ""),
                "css_path": "",
                "xpath": "",
                "href": str(attrs.get("href") or ""),
                "element_class": str(attrs.get("class") or ""),
                "ax_name": workflow_helpers._clean_text(
                    (element.get("ax_name") if isinstance(element, dict) else getattr(element, "ax_name", None))
                    or "", 120
                ),
                "tag": workflow_helpers._element_tag(element),
                "url": url_before,
                "url_after": metadata.get("url") or metadata.get("new_url") or next_url or "",
                "bounds": bounds,
                # File-input attribute exposed for upload widget binding (thread 5).
                "accept": str(attrs.get("accept") or ""),
                # Input field metadata captured at recording time so deployed templates can
                # advertise an accurate schema (type, placeholder, required, options) without
                # guessing from placeholder names downstream.
                "input_type": str(attrs.get("type") or "").lower(),
                "input_placeholder": str(attrs.get("placeholder") or ""),
                # Required when HTML attribute is set OR the visible label ends with "*"
                # (a common convention forms use in lieu of the HTML required attribute).
                "input_required": (
                    bool(attrs.get("required") or attrs.get("aria-required"))
                    or bool(rt.re.search(r"\*\s*$", str(attrs.get("label") or attrs.get("aria-label") or element_name or "")))
                ),
                "input_autocomplete": str(attrs.get("autocomplete") or ""),
                "input_min": str(attrs.get("min") or ""),
                "input_max": str(attrs.get("max") or ""),
                "input_maxlength": str(attrs.get("maxlength") or ""),
                "input_pattern": str(attrs.get("pattern") or ""),
            }
            # For upload actions, capture the surrounding widget context (section heading +
            # visible slot label + accept) so replay can bind to the right file input when
            # multiple are present on the page.
            if action_name == "upload_file" and selector:
                widget_ctx = await workflow_helpers._capture_upload_widget_context(rt._page, "", selector or "")
                if widget_ctx:
                    details.update({
                        "accept": widget_ctx.get("accept") or details["accept"],
                        "section_heading": widget_ctx.get("section_heading") or "",
                        "slot_label": widget_ctx.get("slot_label") or "",
                    })
            # Capture the field value *after* input actions on date-like fields so the
            # workflow builder can decide whether typed injection succeeded (fill) or
            # the site rejected it and we need a calendar opener click instead.
            if action_name in {"input", "input_text", "type"} and selector and rt._page:
                if workflow_helpers._looks_like_date_picker_context(details, params):
                    try:
                        after_val = await rt._page.locator(selector).first.evaluate("el => el.value || el.textContent || ''")
                        details["date_picker_input_value_after"] = str(after_val or "").strip()
                    except Exception:
                        pass
            # For click actions with no selector, recover via CDP nodeId map first
            # (populated by DOM.getBoxModel interception — reliable even after DOM changes)
            # then fall back to a live elementFromPoint lookup.
            if action_name == "click" and not selector and bounds:
                bx = bounds if isinstance(bounds, dict) else {}
                cx = int((bx.get("x", 0) or bx.get("left", 0)) + (bx.get("width", 0) or 0) / 2)
                cy = int((bx.get("y", 0) or bx.get("top", 0)) + (bx.get("height", 0) or 0) / 2)
                if cx > 0 and cy > 0:
                    node_id = rt._click_coord_to_node.get((cx, cy)) or rt._click_coord_to_node.get((cx - 1, cy)) or rt._click_coord_to_node.get((cx + 1, cy)) or rt._click_coord_to_node.get((cx, cy - 1)) or rt._click_coord_to_node.get((cx, cy + 1))
                    if node_id and rt._cdp:
                        try:
                            recovered_sel, recovered_name, recovered_role = await workflow_helpers._resolve_node_selector(node_id)
                            if recovered_sel:
                                details["selector"] = recovered_sel
                                details["selector_source"] = "cdp_node_recovery"
                                if recovered_name:
                                    details["element_name"] = details["element_name"] or recovered_name
                                if recovered_role:
                                    details["element_role"] = details["element_role"] or recovered_role
                                rt.log.debug("Recovered click selector via CDP nodeId %d (%d,%d): %r", node_id, cx, cy, recovered_sel)
                        except Exception as exc:
                            rt.log.debug("CDP node selector recovery failed for nodeId %d: %s", node_id, exc)
                    if not details.get("selector") and rt._page:
                        try:
                            captured = await workflow_helpers._capture_selector_at(cx, cy)
                            recovered_sel = captured.get("selector") or ""
                            if recovered_sel:
                                details["selector"] = recovered_sel
                                details["selector_source"] = captured.get("selector_source") or "bounds_recovery"
                                details["fallback_selectors"] = captured.get("fallback_selectors") or []
                                if captured.get("element_name"):
                                    details["element_name"] = details["element_name"] or captured["element_name"]
                                if captured.get("element_role"):
                                    details["element_role"] = details["element_role"] or captured["element_role"]
                                rt.log.debug("Recovered click selector from live DOM (%d,%d): %r", cx, cy, recovered_sel)
                        except Exception as exc:
                            rt.log.debug("Click selector live-DOM recovery failed: %s", exc)
            persistence._record_event("browser_use_action", "agent", details, session_id=session_id, screencast_before=screenshot_before)
            recorded += 1
            # Per-step component classification for end-of-run telemetry. The agent's
            # `result.success` is the ground truth for whether this action achieved its
            # immediate goal; `result.error` carries the error string when set.
            component = _classify_action_component(action_name, params or {}, details)
            outcome = "ok" if result_success is True else ("error" if (result_success is False or result_error) else "unknown")
            target = ""
            for field in ("selector", "index", "text", "keys", "key", "url", "query", "path"):
                val = (params or {}).get(field)
                if val:
                    target = str(val)[:80]
                    break
            rt._session_step_outcomes.setdefault(session_id, []).append({
                "step": rt._recording_agent_history_start + item_index + 1,
                "action": action_name,
                "component": component,
                "outcome": outcome,
                "error": str(result_error or "")[:240] if outcome == "error" else "",
                "target": target,
                "element_name": str(details.get("element_name") or "")[:120],
                "ts": persistence._now(),
            })
    if recorded:
        rt.log.info("Recorded %d browser-use actions for workflow capture", recorded)
        workflow_helpers._schedule_workflow_snapshot("browser_use_history")
        rt._recording_agent_history_start = len(all_items)
    rt._recording_agent_history_start = len(all_items)


_DATE_FIELD_HINT = (
    "Date fields: always type the date directly into the input field using input_text — "
    "do NOT open the calendar picker or click any calendar day cells. "
    "If the field does not accept typing, use evaluate to inject: "
    "document.getElementById('<id>').value = '<date>'; "
    "document.getElementById('<id>').dispatchEvent(new Event('input', {bubbles:true})); "
    "document.getElementById('<id>').dispatchEvent(new Event('change', {bubbles:true}))."
)

_INPUT_ATOMICITY_HINT = (
    "Text input: issue a single input_text call with the complete final value for each field. "
    "Do not split one logical value (name, email, address, identifier) across multiple input_text "
    "calls — type the full string in one action, even if you want to append a suffix."
)

def _compose_agent_task(task: str, session_id: str, include_handoff: bool = False) -> str:
    pieces = [
        f"Autowser session id: {session_id}. Stay in this session's active tab only.",
        _DATE_FIELD_HINT,
        _INPUT_ATOMICITY_HINT,
        task,
    ]
    if rt._staged_file_paths:
        file_lines = "\n".join(
            f"  - {rt.Path(p).name}  →  {p}" for p in rt._staged_file_paths
        )
        pieces.append(f"Files available for upload (use the exact path when uploading):\n{file_lines}")
        lower_names = {rt.Path(p).name.lower(): p for p in rt._staged_file_paths}
        upload_hints = []
        photo_path = next((p for name, p in lower_names.items() if "photo" in name), None)
        passport_path = next((p for name, p in lower_names.items() if "passport" in name), None)
        if photo_path:
            upload_hints.append(f"- For a Photo document, select the in-page Photo document row/tab/card only if needed to reveal its file input; do not click a native file-picker button. Then upload {photo_path} to the revealed file input.")
        if passport_path:
            upload_hints.append(f"- For a Passport document, select the in-page Passport document row/tab/card only if needed to reveal its file input; do not click a native file-picker button. Then upload {passport_path} to the revealed file input. If front and back are requested and separate inputs appear, use this same file for each requested side.")
        if upload_hints:
            pieces.append("Document upload hints:\n" + "\n".join(upload_hints))
    if include_handoff:
        pieces.append("Human handoff since/around the interruption:\n" + persistence._recent_human_summary(session_id))
        try:
            pieces.append(f"Current active page: {rt._page.url}")
        except Exception:
            pass
    return "\n\n".join(pieces)


async def _set_mode(mode: str):
    if mode not in {"human", "browser_use"}:
        return
    changed = rt._mode != mode
    rt._mode = mode
    if changed:
        rt.log.info("Mode switched to: %s", rt._mode)
        persistence._record_event("mode_switch", "system", {"mode": rt._mode})

    if mode == "human":
        if rt._current_agent:
            try:
                rt._current_agent.pause()
                await _agent_msg("system", "Agent paused. Human control is active.")
            except Exception as e:
                rt.log.warning("Could not pause agent cleanly: %s", e)
        if rt._agent_cdp_allowed:
            rt._agent_cdp_allowed.clear()
    else:
        if rt._agent_cdp_allowed:
            rt._agent_cdp_allowed.set()
        if rt._current_agent and getattr(rt._current_agent, "state", None) and rt._current_agent.state.paused:
            try:
                rt._current_agent.resume()
                await _agent_msg("system", "Agent resumed with the current browser state.")
            except Exception as e:
                rt.log.warning("Could not resume agent cleanly: %s", e)

    await rt._broadcast(rt.json.dumps({"type": "mode", "mode": rt._mode}))


async def _allow_agent_cdp_for_replay_recovery():
    """Open browser-use CDP access for replay recovery without resuming a paused agent."""
    changed = rt._mode != "browser_use"
    rt._mode = "browser_use"
    if rt._agent_cdp_allowed:
        rt._agent_cdp_allowed.set()
    if changed:
        rt.log.info("Mode switched to: %s", rt._mode)
        persistence._record_event("mode_switch", "system", {"mode": rt._mode, "scope": "replay_recovery"})
    await rt._broadcast(rt.json.dumps({"type": "mode", "mode": rt._mode}))


def _session_report_dir(session_id: str, start_ts: float) -> rt.Path:
    dt_str = rt.datetime.fromtimestamp(start_ts).strftime("%Y-%m-%d_%H-%M-%S")
    return rt.REPORTS_DIR / f"{session_id}_{dt_str}"


def _report_dir_for_replay(session_id: str, start_ts: float) -> rt.Path:
    report_dir = rt._session_report_dirs.get(session_id)
    if report_dir:
        return report_dir
    existing = sorted(
        (p for p in rt.REPORTS_DIR.glob(f"{session_id}_*") if p.is_dir()),
        key=lambda p: p.name,
        reverse=True,
    )
    if existing:
        rt._session_report_dirs[session_id] = existing[0]
        return existing[0]
    report_dir = _session_report_dir(session_id, start_ts)
    rt._session_report_dirs[session_id] = report_dir
    return report_dir


async def _stitch_frames_to_video(frames_dir: rt.Path, video_path: rt.Path) -> int:
    frame_count = len(list(frames_dir.glob("*.jpg"))) if frames_dir.exists() else 0
    if frame_count <= 0:
        return 0
    video_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-framerate", "2",
        "-i", str(frames_dir / "%05d.jpg"),
        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(video_path),
    ]
    proc = await rt.asyncio.create_subprocess_exec(
        *cmd,
        stdout=rt.asyncio.subprocess.DEVNULL,
        stderr=rt.asyncio.subprocess.DEVNULL,
    )
    await proc.communicate()
    return frame_count


async def _generate_session_report(
    session_id: str,
    task: str,
    history,
    status: str,
    frames_dir: rt.Path,
    start_ts: float,
    end_ts: float,
    model_name: str = "",
):
    def _browser_use_llm_usage(history_obj) -> dict | None:
        usage = getattr(history_obj, "usage", None) if history_obj else None
        if usage is None:
            return None

        by_model = {}
        for model, stats in (getattr(usage, "by_model", None) or {}).items():
            by_model[model] = {
                "input_tokens": getattr(stats, "prompt_tokens", 0),
                "output_tokens": getattr(stats, "completion_tokens", 0),
                "total_tokens": getattr(stats, "total_tokens", 0),
                "cost": getattr(stats, "cost", 0.0),
                "invocations": getattr(stats, "invocations", 0),
                "average_tokens_per_invocation": getattr(stats, "average_tokens_per_invocation", 0.0),
            }

        return {
            "input_tokens": getattr(usage, "total_prompt_tokens", None),
            "output_tokens": getattr(usage, "total_completion_tokens", None),
            "total_tokens": getattr(usage, "total_tokens", None),
            "cached_input_tokens": getattr(usage, "total_prompt_cached_tokens", None),
            "input_cost": getattr(usage, "total_prompt_cost", None),
            "output_cost": getattr(usage, "total_completion_cost", None),
            "cached_input_cost": getattr(usage, "total_prompt_cached_cost", None),
            "total_cost": getattr(usage, "total_cost", None),
            "calls": getattr(usage, "entry_count", None),
            "by_model": by_model,
        }

    report_dir = _session_report_dir(session_id, start_ts)
    rt._session_report_dirs[session_id] = report_dir
    report_dir.mkdir(parents=True, exist_ok=True)

    # Video — stitch JPEG frames with ffmpeg
    frame_count = await _stitch_frames_to_video(frames_dir, report_dir / "video.mp4")
    rt.shutil.rmtree(frames_dir, ignore_errors=True)

    # report.json
    llm_usage = _browser_use_llm_usage(history)
    try:
        final_url = rt._page.url if rt._page else ""
        final_title = await rt._page.title() if rt._page else ""
    except Exception:
        final_url = ""
        final_title = ""
    step_outcomes = list(rt._session_step_outcomes.get(session_id) or [])
    component_failures: dict[str, int] = {}
    component_attempts: dict[str, int] = {}
    for entry in step_outcomes:
        comp = entry.get("component") or "other"
        component_attempts[comp] = component_attempts.get(comp, 0) + 1
        if entry.get("outcome") == "error":
            component_failures[comp] = component_failures.get(comp, 0) + 1
    report = {
        "session_id": session_id,
        "task": task,
        "model": model_name or (rt._active_agent_model_names()[0] if rt._active_agent_model_names() else ""),
        "llm_provider": rt.AGENT_LLM_PROVIDER,
        "started_at": rt.datetime.fromtimestamp(start_ts).isoformat(),
        "ended_at": rt.datetime.fromtimestamp(end_ts).isoformat(),
        "duration_seconds": round(end_ts - start_ts, 2),
        "status": status,
        "steps": rt._history_step_count(history),
        "total_input_tokens": llm_usage["input_tokens"] if llm_usage else None,
        "total_output_tokens": llm_usage["output_tokens"] if llm_usage else None,
        "total_tokens": llm_usage["total_tokens"] if llm_usage else None,
        "prompt_cached_tokens": llm_usage["cached_input_tokens"] if llm_usage else None,
        "token_usage_per_step": getattr(history, "input_token_usage", lambda: [])() if history else [],
        "llm_usage": llm_usage,
        "success": rt._history_success(history),
        "final_result": history.final_result() if history and hasattr(history, "final_result") else None,
        "final_url": final_url,
        "final_title": final_title,
        "validation_result": rt._history_success(history),
        "frame_count": frame_count,
        # Per-step component-classified telemetry. step_outcomes is the full per-action
        # log; component_failures/attempts are the per-class aggregates that make
        # "which small components are still hot" answerable across runs.
        "step_outcomes": step_outcomes,
        "component_attempts": component_attempts,
        "component_failures": component_failures,
    }
    (report_dir / "report.json").write_text(rt.json.dumps(report, indent=2), encoding="utf-8")

    # workflow.json — always auto-save from session events
    try:
        workflow = workflow_building._build_workflow_from_events(session_id, start_ts, end_ts)
        (report_dir / "workflow.json").write_text(
            rt.json.dumps(workflow, indent=2, ensure_ascii=True), encoding="utf-8"
        )
    except Exception as e:
        rt.log.warning("Failed to build workflow for report: %s", e)

    rt.log.info("Session report saved to %s", report_dir)


async def _run_agent(task: str, session_id: str, existing_agent=None, sample_images: list | None = None, directly_open_url: bool = True) -> rt.AgentRunResult:
    if not rt._GEMINI_API_KEY:
        await _agent_msg("system", "No GEMINI_API_KEY found — cannot run agent.")
        return rt.AgentRunResult(status="no_llm")

    # Never auto-navigate when a workflow is loaded/replaying — caller must opt in explicitly.
    if directly_open_url and (rt._loaded_workflow is not None or rt._replay_resume_state is not None):
        directly_open_url = False

    # Guard against running two agents on the same BrowserSession for different sessions.
    if rt._current_agent is not None and rt._current_agent_session_id != session_id:
        rt.log.warning("Replacing in-flight agent for session %s with new agent for session %s", rt._current_agent_session_id, session_id)
        await browser_session._stop_current_agent("agent_session_collision")

    await _agent_msg("system", f"Starting agent for: {task}")

    _report_frames_dir: rt.Path | None = None
    _report_start_ts: float | None = None
    _report_history = None
    _report_status = "error"
    _report_model = ""

    try:
        try:
            from browser_use import Agent
            from browser_use.browser.session import BrowserSession
            from browser_use.tools.service import Tools
            from browser_use.agent.views import ActionResult
        except ImportError as e:
            await _agent_msg("system", f"browser-use import failed: {e}")
            return rt.AgentRunResult(status="no_llm", error=str(e))

        # Relay-side action ledger for loop detection — browser-use's built-in loop_detection_window
        # only emits informational nudges; this actually blocks and re-prompts the agent.
        _recent_action_sigs: list[str] = []
        _loop_block_count: int = 0
        _last_fingerprint: dict | None = None
        _LOOP_WINDOW = 6
        _LOOP_THRESHOLD = 3
        _LOOP_MAX_BLOCKS = 4

        async def _on_step(state, output, step_n):
            nonlocal _loop_block_count, _last_fingerprint
            thought = getattr(output, "current_state", None)
            if thought and hasattr(thought, "thought"):
                await _agent_msg("agent", f"[step {step_n}] {thought.thought}")
            if rt._is_recording:
                workflow_helpers._queue_agent_coordinate_clicks(output)
                try:
                    await _record_browser_use_history(agent.history, session_id)
                except Exception as e:
                    rt.log.debug("Incremental browser-use history capture skipped: %s", e)
            persistence._record_event("agent_step", "agent", {
                "step": step_n,
                "thought": getattr(thought, "thought", "") if thought else "",
            }, session_id=session_id)

            # Build action signature for loop detection
            try:
                actions = getattr(output, "action", None) or []
                if not isinstance(actions, list):
                    actions = [actions]

                # Capture page state to distinguish "stuck" from "making progress"
                new_fp = await replay_actions._capture_page_state(rt._page)
                state_changed = replay_actions._page_state_changed(_last_fingerprint, new_fp)
                _last_fingerprint = new_fp

                for act in actions:
                    if act is None:
                        continue
                    name, params = workflow_helpers._agent_action_payload(act)
                    if not name or name in {"wait", "done", "go_back", "find_elements"}:
                        continue
                    target = ""
                    for field in ("selector", "index", "text", "keys", "key", "url", "query", "path", "code"):
                        val = params.get(field)
                        if val:
                            target = str(val)[:200]
                            break
                    sig = f"{name}:{target}"

                    if state_changed:
                        # Progress was made — reset the ledger and don't penalise this step
                        _recent_action_sigs.clear()
                        break

                    _recent_action_sigs.append(sig)
                    if len(_recent_action_sigs) > _LOOP_WINDOW:
                        _recent_action_sigs.pop(0)

                    # Check for loop — scroll actions get a higher threshold because scrolling
                    # moves viewport position but doesn't change text_len, so it looks stuck
                    # even when it's making real progress through a long modal or page section.
                    effective_threshold = _LOOP_THRESHOLD + 2 if name == "scroll" else _LOOP_THRESHOLD
                    repeat_count = _recent_action_sigs.count(sig)
                    if repeat_count >= effective_threshold and agent is not None:
                        _loop_block_count += 1
                        persistence._record_event("agent_loop_block", "system", {
                            "action": sig, "repeat_count": repeat_count, "block_count": _loop_block_count,
                        }, session_id=session_id)
                        _recent_action_sigs.clear()
                        if _loop_block_count >= _LOOP_MAX_BLOCKS:
                            rt.log.warning("Agent loop: %d blocks reached for '%s', cancelling agent", _loop_block_count, sig)
                            await browser_session._stop_current_agent("loop_escalation")
                            return
                        else:
                            rt.log.warning("Agent loop detected (%d/%d): '%s' — injecting redirect", repeat_count, _LOOP_THRESHOLD, sig)
                            try:
                                agent.add_new_task(
                                    f"You have attempted '{sig}' {repeat_count} times with no observable change. "
                                    "STOP this approach entirely. Consider exactly one of: "
                                    "(a) the element is disabled — investigate why before retrying; "
                                    "(b) the page is still loading — use a wait action first; "
                                    "(c) a different element achieves the same goal. "
                                    "Pick an alternative now."
                                )
                            except Exception:
                                pass
            except Exception as e:
                rt.log.debug("Loop detection error: %s", e)

        if existing_agent is None:
            model_names = rt._active_agent_model_names()
        else:
            model_names = [getattr(getattr(existing_agent, "llm", None), "model", "") or "existing-agent"]
            agent = existing_agent
            _report_model = model_names[0]

        # Start frame capture
        _report_start_ts = rt.time.time()
        _report_frames_dir = rt.REPORTS_DIR / f"_frames_{session_id}_{rt.uuid.uuid4().hex[:8]}"
        _report_frames_dir.mkdir(parents=True, exist_ok=True)
        rt._frame_capture_dir = _report_frames_dir
        rt._frame_capture_count = 0
        rt._frame_capture_last_ts = 0.0
        await browser_session._write_report_evidence_frame("initial")

        last_error: Exception | None = None
        history = None
        for model_idx, model_name in enumerate(model_names):
            _report_model = model_name
            if existing_agent is None:
                llm = rt._make_agent_llm(model_name)
                browser = BrowserSession(
                    cdp_url=f"http://localhost:{rt.RELAY_PORT}",
                    timeout=rt.BROWSER_SESSION_TIMEOUT_SECONDS,
                    minimum_wait_page_load_time=1.0,
                    wait_for_network_idle_page_load_time=3.0,
                )
                # Custom action: focus a select via Playwright's locator (proper CDP
                # focus), then send ArrowDown as a real trusted keyboard event.
                # This bypasses React's reversion because:
                #  - page.locator().focus() sets CDP-level keyboard focus (not just DOM)
                #  - page.keyboard.press() sends isTrusted=true CDP key events
                #  - ArrowDown on a focused <select> fires a native browser change event
                #    that React's event delegation captures, calling setState correctly.
                _custom_tools = Tools()

                @_custom_tools.registry.action(
                    "Focus a <select> element using Playwright's proper CDP-level focus then press "
                    "ArrowDown to select the next option. Use ONLY for React-controlled selects "
                    "that revert programmatic changes (widget=reverted_select). "
                    "selector must be a CSS selector like '#RequestedVisaDays'. presses=1 normally."
                )
                async def playwright_focus_and_arrowdown(
                    selector: str,
                    presses: int,
                    browser_session: BrowserSession,
                ) -> ActionResult:
                    """
                    Uses rt._page (real Playwright Page) not the actor wrapper.
                    Uses locator.press() which is atomic focus+keypress in one CDP call,
                    eliminating the focus-stolen gap between separate focus() and keyboard.press().
                    """
                    try:
                        page = rt._page  # real Playwright page, has locator() + keyboard
                        if page is None:
                            return ActionResult(error="No active Playwright page in relay (rt._page is None)")

                        # Diagnostic: check options, active element, and values before acting
                        diag = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el) return {{found:false}};"
                            f"var ae=document.activeElement;"
                            f"return {{found:true, optCount:el.options.length,"
                            f"opts:Array.from(el.options).map(function(o){{return o.value+'|'+o.text.trim();}}),ci:el.selectedIndex,"
                            f"disabled:el.disabled, activeEl:ae?ae.id+':'+ae.tagName:'none'}};"
                            f"}})()"
                        )
                        rt.log.info("pfaa diagnostic: %s", diag)

                        if not diag.get("found"):
                            return ActionResult(error=f"Element not found: {selector}")

                        if diag.get("disabled"):
                            return ActionResult(error=f"Element is disabled: {selector} — cannot select")

                        locator = page.locator(selector)

                        # Deep diagnostic: React component type, Redux, keydown spy
                        deep_diag = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el) return {{found:false}};"
                            f"var fk=Object.keys(el).find(function(k){{return k.startsWith('__reactFiber');}});"
                            f"var compType='none',stateKeys=[];"
                            f"if(fk){{"
                            f"var n=el[fk];"
                            f"while(n){{"
                            f"if(n.stateNode&&n.stateNode.setState){{compType='class';stateKeys=Object.keys(n.stateNode.state||{{}});break;}}"
                            f"if(n.memoizedState&&n.memoizedState.queue){{compType='function';break;}}"
                            f"n=n.return;}}"
                            f"}}"
                            f"var redux=!!(window.__REDUX_DEVTOOLS_EXTENSION__||window.__store||window.store);"
                            # Install keydown spy to detect preventDefault calls
                            f"if(!el.__kdSpy){{"
                            f"el.__kdSpy={{}};"
                            f"document.addEventListener('keydown',function(e){{"
                            f"if(e.target===el){{var orig=e.preventDefault.bind(e);"
                            f"e.preventDefault=function(){{el.__kdSpy.cancelled=true;orig();}};"
                            f"el.__kdSpy={{key:e.key,dp:e.defaultPrevented,cancelled:false}};}}}},{{capture:true}});}}"
                            f"return {{compType:compType,stateKeys:stateKeys,redux:redux,disabled:el.disabled}};"
                            f"}})()"
                        )
                        rt.log.info("pfaa deep_diag: %s", deep_diag)

                        # Patch el.selectedIndex setter to block React resetting to 0
                        # This intercepts the JS selectedIndex property, not just option.selected
                        patch2 = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el||el.__idxPatched) return 'already_patched';"
                            f"var orig=Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'selectedIndex');"
                            f"Object.defineProperty(el,'selectedIndex',{{"
                            f"get:function(){{return orig.get.call(el);}},"
                            f"set:function(v){{"
                            f"if(v===0&&el.__blockIdx0){{el.__blockedCount=(el.__blockedCount||0)+1;return;}}"
                            f"orig.set.call(el,v);}},"
                            f"configurable:true}});"
                            f"el.__idxPatched=true;el.__blockIdx0=false;el.__blockedCount=0;"
                            f"return 'idx_setter_patched';"
                            f"}})()"
                        )
                        rt.log.info("pfaa idx_patch: %s", patch2)

                        # Enable the block then press
                        await page.evaluate(
                            f"var el=document.querySelector('{selector}');if(el)el.__blockIdx0=true;"
                        )
                        for _ in range(max(1, presses)):
                            await locator.press("ArrowDown")

                        # Read IMMEDIATELY (before any async React task)
                        immediate = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el) return 'not_found';"
                            f"var s=el.options[el.selectedIndex];"
                            f"var ks=el.__kdSpy||{{}};"
                            f"var blocked=el.__blockedCount||0;"
                            f"return 'idx='+el.selectedIndex+' val='+el.value"
                            f"+'('+(s?s.text:'none')+')'+"
                            f"' key='+ks.key+' dp='+ks.dp+' cancelled='+ks.cancelled+"
                            f"' blockedResets='+blocked;"
                            f"}})()"
                        )
                        rt.log.info("pfaa immediate: %s", immediate)

                        # Also try to update React state so form's submit handler sees "30"
                        # (DOM patch keeps el.selectedIndex=1 but React state may still be "0X")
                        # Walk further up the fiber tree (up to 50 levels) to find the state owner
                        state_update = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el) return 'no_el';"
                            f"var fk=Object.keys(el).find(function(k){{return k.startsWith('__reactFiber');}});"
                            f"if(!fk) return 'no_fiber';"
                            f"var opt=Array.from(el.options).find(function(o){{return o.value==='30'||o.text==='30';}});"
                            f"var targetVal=opt?opt.value:'30';"
                            f"var n=el[fk]; var depth=0; var dispatched=0;"
                            f"while(n&&depth<50){{"
                            # Class component
                            f"if(n.stateNode&&n.stateNode.setState){{"
                            f"  var st=n.stateNode.state||{{}};"
                            f"  var keys=Object.keys(st);"
                            f"  keys.forEach(function(k){{"
                            f"    var v=st[k];"
                            f"    if(v==='0X'||v===''||v===null||v===undefined){{"
                            f"      var upd={{}};upd[k]=targetVal;"
                            f"      try{{n.stateNode.setState(upd);dispatched++;}}catch(e){{}}"
                            f"    }}"
                            f"  }});"
                            f"}}"
                            # Function component hooks
                            f"var hook=n.memoizedState;"
                            f"while(hook){{"
                            f"  if(hook.queue&&hook.queue.dispatch){{"
                            f"    var mv=hook.memoizedState;"
                            f"    if(mv==='0X'||mv===''||mv===null){{"
                            f"      try{{hook.queue.dispatch(targetVal);dispatched++;}}catch(e){{}}"
                            f"    }}"
                            f"  }}"
                            f"  hook=hook.next;"
                            f"}}"
                            f"n=n.return;depth++;"
                            f"}}"
                            f"return 'state_update dispatched='+dispatched+' depth='+depth;"
                            f"}})()"
                        )
                        rt.log.info("pfaa state_update: %s", state_update)
                        await rt.asyncio.sleep(0.1)

                        await rt.asyncio.sleep(0.3)
                        after = await page.evaluate(
                            f"(function(){{"
                            f"var el=document.querySelector('{selector}');"
                            f"if(!el) return 'not_found';"
                            f"var s=el.options[el.selectedIndex];"
                            f"return 'after_react idx='+el.selectedIndex"
                            f"+'('+(s?s.text+'='+s.value:'none')+')'+"
                            f"' optCount='+el.options.length;"
                            f"}})()"
                        )
                        rt.log.info("pfaa after React: %s → %s", selector, after)

                        # Install a fetch/XHR interceptor so any AJAX form submission
                        # that reads React state gets the correct value injected.
                        # This covers React Hook Form / Formik / custom refs that don't
                        # show up in fiber memoizedState walking.
                        intercept = await page.evaluate(
                            f"(function(){{"
                            f"if(window.__pfaaIntercepted) return 'already_intercepted';"
                            f"window.__pfaaIntercepted=true;"
                            f"var fieldId='{selector}'.replace(/^#/,'');"
                            f"var targetVal=document.querySelector('{selector}')?.value||'30';"
                            # Helper: patch a value in either JSON or URL-encoded body
                            f"function patchBody(bodyStr,tv){{"
                            f"  var replaced=false;"
                            # Try JSON
                            f"  try{{"
                            f"    var obj=JSON.parse(bodyStr);"
                            f"    function walkJ(o){{"
                            f"      if(typeof o!=='object'||!o)return;"
                            f"      Object.keys(o).forEach(function(k){{"
                            f"        if(typeof o[k]==='object'){{walkJ(o[k]);}}"
                            f"        else if((k.toLowerCase().includes('visaday')||k.toLowerCase().includes('requestedvisa')||k==='RequestedVisaDays')&&(o[k]==='0X'||o[k]===''||o[k]===null)){{o[k]=tv;replaced=true;}}"
                            f"      }});}}"
                            f"    walkJ(obj);"
                            f"    if(replaced){{console.log('pfaa_intercept: patched JSON');return JSON.stringify(obj);}}"
                            f"    return bodyStr;"
                            f"  }}catch(e){{}}"
                            # Try URL-encoded
                            f"  try{{"
                            f"    var params=new URLSearchParams(bodyStr);"
                            f"    var pReplaced=false;"
                            f"    params.forEach(function(v,k){{"
                            f"      if((k.toLowerCase().includes('visaday')||k.toLowerCase().includes('requestedvisa')||k==='RequestedVisaDays')&&(v==='0X'||v==='')){{"
                            f"        params.set(k,tv);pReplaced=true;}}"
                            f"    }});"
                            f"    if(pReplaced){{console.log('pfaa_intercept: patched URLEncoded');return params.toString();}}"
                            f"  }}catch(e){{}}"
                            f"  return bodyStr;"
                            f"}}"
                            # Intercept fetch (JSON + URL-encoded + FormData)
                            f"var origFetch=window.fetch;"
                            f"window.fetch=function(url,opts){{"
                            f"  if(opts&&opts.body){{"
                            f"    if(typeof opts.body==='string'){{"
                            f"      var patched=patchBody(opts.body,targetVal);"
                            f"      if(patched!==opts.body)opts=Object.assign({{}},opts,{{body:patched}});"
                            f"    }}else if(opts.body instanceof FormData){{"
                            f"      var fd=opts.body;"
                            f"      fd.forEach(function(v,k){{"
                            f"        if((k.toLowerCase().includes('visaday')||k.toLowerCase().includes('requestedvisa')||k==='RequestedVisaDays')&&(v==='0X'||v==='')){{"
                            f"          fd.set(k,targetVal);console.log('pfaa_intercept: patched FormData key='+k);}}"
                            f"      }});"
                            f"    }}"
                            f"  }}"
                            f"  return origFetch.apply(this,arguments);"
                            f"}};"
                            # Intercept XHR
                            f"var origXHRSend=XMLHttpRequest.prototype.send;"
                            f"XMLHttpRequest.prototype.send=function(body){{"
                            f"  if(body&&typeof body==='string'){{"
                            f"    var patched=patchBody(body,targetVal);"
                            f"    if(patched!==body)body=patched;"
                            f"  }}"
                            f"  return origXHRSend.call(this,body);"
                            f"}};"
                            # Also intercept traditional form submit
                            f"var formEl=document.querySelector('form');"
                            f"if(formEl&&!formEl.__pfaaPatched){{"
                            f"  formEl.__pfaaPatched=true;"
                            f"  formEl.addEventListener('submit',function(e){{"
                            f"    var sel=document.querySelector('{selector}');"
                            f"    if(sel&&(sel.value==='0X'||sel.value==='')){{sel.selectedIndex=1;console.log('pfaa_intercept: form submit patch');}}"
                            f"  }},true);}}"
                            f"return 'interceptor_installed targetVal='+targetVal;"
                            f"}})()"
                        )
                        rt.log.info("pfaa intercept: %s", intercept)

                        return ActionResult(
                            extracted_content=f"playwright_focus_and_arrowdown: {selector} | {immediate} | {after}",
                            include_in_memory=True,
                            long_term_memory=f"pfaa {selector}: {immediate} → {after}",
                        )
                    except Exception as exc:
                        rt.log.error("playwright_focus_and_arrowdown error: %s", exc, exc_info=True)
                        return ActionResult(error=f"playwright_focus_and_arrowdown failed: {exc}")

                agent = Agent(
                    task=task,
                    llm=llm,
                    browser_session=browser,
                    tools=_custom_tools,
                    available_file_paths=list(rt._staged_file_paths),
                    use_vision=True,
                    sample_images=sample_images,
                    llm_timeout=300,
                    max_failures=3,
                    max_actions_per_step=1 if rt._is_recording else 3,
                    planning_replan_on_stall=2,
                    loop_detection_window=8,
                    extend_system_message=rt._current_system_prompt(),
                    register_new_step_callback=_on_step,
                    directly_open_url=directly_open_url,
                )
                rt._current_agent = agent
                rt._current_agent_session_id = session_id
            try:
                if model_idx > 0:
                    await _agent_msg("system", f"Retrying agent with fallback model: {model_name}")
                # Phase 5: CDP ax_tree / frame-not-found errors bubble up from browser-use as
                # RuntimeError or similar. Retry up to 2 times after settling the page, then
                # fall through to model fallback via _is_transient_llm_error treatment.
                _ax_retries = 0
                while True:
                    try:
                        history = await agent.run(max_steps=rt.AGENT_MAX_STEPS)
                        break
                    except Exception as inner_e:
                        inner_msg = str(inner_e).lower()
                        is_cdp_error = any(p in inner_msg for p in (
                            "frame with the given frameid", "target closed",
                            "accessibility.getfullaxtree", "ax_tree", "cdp requests failed",
                        ))
                        if is_cdp_error and _ax_retries < 2:
                            _ax_retries += 1
                            rt.log.warning("CDP/ax_tree error (retry %d/2): %s", _ax_retries, inner_e)
                            if rt._page:
                                await replay_actions._wait_for_dom_network_quiet(rt._page, 5000)
                            try:
                                agent.resume()
                            except Exception:
                                pass
                        else:
                            raise inner_e
                break
            except Exception as e:
                last_error = e
                if existing_agent is None and model_idx + 1 < len(model_names) and rt._is_transient_llm_error(e):
                    rt.log.warning("Agent model %s failed transiently; trying fallback: %s", model_name, e)
                    persistence._record_event("agent_model_fallback", "system", {"from_model": model_name, "error": str(e)}, session_id=session_id)
                    continue
                raise
        if history is None and last_error:
            raise last_error
        _report_history = history
        await _record_browser_use_history(history, session_id)
        result = history.final_result() if hasattr(history, "final_result") else str(history)
        usage = rt._extract_llm_usage(history)
        persistence._record_event("agent_result", "agent", {"result": result or "Task completed."}, session_id=session_id)
        await _agent_msg("agent", result or "Task completed.")
        if result and result.strip().upper().startswith("WAITING_FOR_USER:"):
            persistence._record_event("agent_waiting_for_user", "agent", {"question": result}, session_id=session_id)
            await _set_mode("human")
            _report_status = "waiting_for_user"
            return rt.AgentRunResult(status="waiting_for_user", waiting_for_user=True, final_result=result, usage=usage)
        success = rt._history_success(history)
        steps = rt._history_step_count(history)
        if success is True:
            _report_status = "completed_success"
            return rt.AgentRunResult(status="completed_success", final_result=result, usage=usage)
        if steps >= rt.AGENT_MAX_STEPS and success is not True:
            _report_status = "max_steps_exceeded"
            return rt.AgentRunResult(status="max_steps_exceeded", final_result=result, usage=usage)
        _report_status = "completed_failed" if success is False else "completed_unknown"
        return rt.AgentRunResult(status=_report_status, final_result=result, usage=usage)
    except rt.asyncio.CancelledError:
        _report_status = "cancelled"
        await _agent_msg("system", "Agent task cancelled.")
        raise
    except InterruptedError:
        _report_status = "interrupted"
        await _agent_msg("system", "Agent interrupted and waiting for user control/resume.")
        return rt.AgentRunResult(status="interrupted")
    except Exception as e:
        _report_status = "error"
        rt.log.error("Agent error: %s", e, exc_info=True)
        await _agent_msg("system", f"Agent error: {e}")
        persistence._record_event("agent_error", "agent", {"error": str(e)}, session_id=session_id)
        return rt.AgentRunResult(status="error", error=str(e))
    finally:
        await browser_session._write_report_evidence_frame("final")
        rt._agent_task = None
        if _report_frames_dir is None or rt._frame_capture_dir == _report_frames_dir:
            rt._frame_capture_dir = None
        if _report_frames_dir is not None and _report_start_ts is not None:
            rt._session_report_dirs[session_id] = _session_report_dir(session_id, _report_start_ts)
            rt.asyncio.create_task(_generate_session_report(
                session_id, task, _report_history, _report_status,
                _report_frames_dir, _report_start_ts, rt.time.time(), _report_model,
            ))


async def _handle_agent_task(task: str):
    session_id = await browser_session._ensure_active_session()
    persistence._record_event("user_instruction", "human", {"task": task}, session_id=session_id)

    agent_is_running = (
        rt._current_agent
        and rt._current_agent_session_id == session_id
        and rt._agent_task is not None
        and not rt._agent_task.done()
    )

    if agent_is_running:
        handoff_task = _compose_agent_task(task, session_id, include_handoff=True)
        rt._current_agent.add_new_task(handoff_task)
        try:
            rt._current_agent.resume()
        except Exception:
            pass
        await _agent_msg("system", "Instruction added to the current agent session.")
    else:
        # No live agent — always start fresh so the old agent's internal history
        # does not override the new instruction.
        agent_task = _compose_agent_task(task, session_id, include_handoff=True)
        rt._agent_task = rt.asyncio.create_task(_run_agent(agent_task, session_id))

    await _set_mode("browser_use")
