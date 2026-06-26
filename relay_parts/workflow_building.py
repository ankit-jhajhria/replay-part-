from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers

def _build_workflow_from_events(session_id: str, start_ts: float | None, end_ts: float | None, workflow_id: str | None = None) -> dict:
    raw_events = persistence._read_events(session_id, start_ts, end_ts)
    events = workflow_helpers._collapse_wheel_events(raw_events) if rt.WORKFLOW_NORMALIZATION_ENABLED else raw_events
    warnings = []
    steps = []
    start_url = ""
    step_id = 1
    consumed_cdp_scroll_ids: set[int] = set()
    skipped_browser_use_semantics = False

    # Filter navigates to known search-engine result URLs. Form-filling workflows should
    # never legitimately navigate to a search engine, so a URL-pattern check is sufficient
    # and architecturally clean — one filter, one responsibility. (Previously we also kept
    # a 5-second time window around `search()` browser_use_action events to catch the
    # paired navigate, but that window was too wide and could swallow unrelated navigates.)
    _SEARCH_ENGINE_URL_RE = rt.re.compile(
        r"^https?://(?:[^/]+\.)?(?:duckduckgo\.com|google\.[^/]+/search|bing\.com/search|"
        r"search\.brave\.com|startpage\.com/sp/search|ecosia\.org/search|"
        r"search\.yahoo\.com|yandex\.[^/]+/search|baidu\.com/s)",
        rt.re.IGNORECASE,
    )

    def _is_search_engine_url(url: str) -> bool:
        return bool(url) and bool(_SEARCH_ENGINE_URL_RE.match(url))

    def _same_scroll_direction(expected_dy: int, cdp_dy: int | float) -> bool:
        if expected_dy and cdp_dy and (expected_dy > 0) != (cdp_dy > 0):
            return False
        return True

    def matching_cdp_scroll_near(index: int, expected_dy: int) -> dict | None:
        # Browser-use history is recorded after the action completes, while the
        # CDP proxy sees the scroll command as it is executed. In practice the
        # CDP scroll often appears immediately before the browser_use_action.
        for previous in reversed(events[max(0, index - 12): index]):
            if previous["type"] == "browser_use_action":
                break
            if previous["type"] != "cdp_scroll" or previous["id"] in consumed_cdp_scroll_ids:
                continue
            cdp_details = previous.get("details") or {}
            cdp_dy = cdp_details.get("dy") or 0
            if not _same_scroll_direction(expected_dy, cdp_dy):
                continue
            consumed_cdp_scroll_ids.add(previous["id"])
            return previous

        for future in events[index + 1: index + 12]:
            if future["type"] == "browser_use_action":
                break
            if future["type"] != "cdp_scroll" or future["id"] in consumed_cdp_scroll_ids:
                continue
            cdp_details = future.get("details") or {}
            cdp_dy = cdp_details.get("dy") or 0
            if not _same_scroll_direction(expected_dy, cdp_dy):
                continue
            consumed_cdp_scroll_ids.add(future["id"])
            return future
        return None

    def cdp_scroll_action(cdp_event: dict) -> dict:
        cdp_details = cdp_event.get("details") or {}
        action = {
            "type": "scroll",
            "dx": cdp_details.get("dx") or 0,
            "dy": cdp_details.get("dy") or 0,
            "scroll_source": "cdp",
            "cdp_method": cdp_details.get("method") or "",
            "cdp_params": cdp_details.get("params") or {},
        }
        scroll_sel = cdp_details.get("selector") or ""
        if scroll_sel and not workflow_helpers._is_xpath_selector(scroll_sel):
            action["scroll_target_selector"] = scroll_sel
        return action

    def maybe_promote_field_selector(action: dict, validation: dict, event_id: int) -> tuple[dict, dict]:
        if rt.WORKFLOW_NORMALIZATION_ENABLED:
            return workflow_helpers._promote_stable_field_selector(action, validation, warnings, event_id)
        if validation.get("type") in {"valueEquals", "fileSelected"} and action.get("id"):
            return workflow_helpers._promote_stable_field_selector(action, validation, warnings, event_id, id_only=True)
        return action, validation

    def raw_microstep_validation(action: dict, validation: dict) -> dict:
        if rt.WORKFLOW_NORMALIZATION_ENABLED:
            return validation
        targeted_validations = {"ifExists", "notExist", "createdNew", "textExists", "checked", "enabled", "selected", "expanded", "valueEquals", "fileSelected"}
        if (validation or {}).get("type") not in targeted_validations:
            return validation
        if validation.get("selector") or validation.get("role") or validation.get("name") or validation.get("label_text"):
            return validation
        if action.get("selector") or action.get("role") or action.get("name") or action.get("label_text") or action.get("nearby_label_text"):
            return validation
        return {"type": "none"}

    def failed_workflow(reason: str) -> dict:
        return {
            "schema_version": 1,
            "workflow_id": workflow_id or workflow_helpers._workflow_id(),
            "source_session_id": session_id,
            "created_at": rt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "name": f"session-{session_id}",
            "start_url": start_url,
            "parameters": {},
            "steps": [],
            "failed": True,
            "metadata": {"generation_warnings": warnings, "generation_error": reason},
        }

    for idx, event in enumerate(events):
        etype = event["type"]
        details = event["details"]
        source_event_ids = details.get("_event_ids", [event["id"]])
        if etype == "workflow_record_start":
            start_url = details.get("start_url") or event.get("url") or start_url
            continue
        if etype in {"workflow_record_stop", "mode_switch", "session_created"}:
            continue
        if etype == "browser_use_action" and rt.WORKFLOW_FROM_CDP_COMMANDS:
            # Semantic close: when browser-use reports a successful input action,
            # use its `params.text` as the authoritative value for the preceding
            # fill cluster on the same field. This eliminates keystroke-stream
            # ambiguity (partial DOM reads, IME, paste) without needing to merge
            # at the event level.
            bu_action = str(details.get("action") or "")
            bu_params = details.get("params") or {}
            bu_text = bu_params.get("text")
            if (
                bu_action in {"input", "input_text", "type"}
                and isinstance(bu_text, str)
                and not details.get("result_error")
                and details.get("result_success") is not False
                and steps
            ):
                prev_step = steps[-1]
                prev_action = prev_step.get("action") or {}
                if prev_action.get("type") == "fill":
                    target_match = (
                        (details.get("selector") and details["selector"] == prev_action.get("selector"))
                        or (details.get("id") and details["id"] == (prev_action.get("id") or ""))
                        or (details.get("element_name") and details["element_name"] == prev_action.get("element_name"))
                        or (details.get("nearby_label_text") and details["nearby_label_text"] == prev_action.get("element_name"))
                    )
                    if target_match:
                        if prev_action.get("text") != bu_text:
                            prev_action["text"] = bu_text
                            prev_validation = prev_step.get("validation") or {}
                            if prev_validation.get("type") == "valueEquals":
                                prev_validation["text"] = bu_text
                            warnings.append({"event_id": event["id"], "reason": f"replaced fill text with browser-use semantic value ({len(bu_text)} chars)"})
                        else:
                            warnings.append({"event_id": event["id"], "reason": "semantic close confirmed fill text matches browser-use"})
                        # Propagate the BU side's label/required signals. BU often sees the
                        # visible "<label> *" form while workflow_fill (focused-element JS)
                        # sees just "<label>" via aria-label fallback — preserve the asterisk
                        # so required-field detection works downstream. But ONLY overwrite the
                        # label when BU's label is literally CDP's label plus a trailing "*";
                        # otherwise the two sources are describing the label differently and
                        # silently replacing one with the other risks losing the better label.
                        bu_name = str(details.get("element_name") or "")
                        prev_name = str(prev_action.get("element_name") or "")
                        if (
                            bu_name.rstrip().endswith("*")
                            and not prev_name.rstrip().endswith("*")
                            and bu_name.rstrip().rstrip("*").rstrip() == prev_name.rstrip()
                        ):
                            prev_action["element_name"] = bu_name
                        prev_meta = prev_step.setdefault("metadata", {})
                        bu_nlt = str(details.get("nearby_label_text") or "")
                        prev_nlt = str(prev_meta.get("nearby_label_text") or "")
                        if (
                            bu_nlt.rstrip().endswith("*")
                            and not prev_nlt.rstrip().endswith("*")
                            and bu_nlt.rstrip().rstrip("*").rstrip() == prev_nlt.rstrip()
                        ):
                            prev_meta["nearby_label_text"] = bu_nlt
                        if details.get("input_required") is True:
                            prev_meta["input_required"] = True
                        prev_step.setdefault("source", {}).setdefault("event_ids", []).append(event["id"])
                        continue
            if not skipped_browser_use_semantics:
                warnings.append({"event_id": event["id"], "reason": "ignored browser-use semantic history; workflow generation is using recorded CDP commands"})
                skipped_browser_use_semantics = True
            continue
        action = None
        validation = {"type": "none"}
        description = ""
        metadata = {"url_before": details.get("url") or event.get("url", "")}
        new_tab_url = ""
        if etype == "navigate":
            url = details.get("url") or event.get("url")
            if not url:
                continue
            if _is_search_engine_url(url):
                warnings.append({"event_id": event["id"], "reason": f"filtered navigate to {url[:80]!r}: search-engine destination is never part of a form-fill workflow"})
                continue
            # Skip browser-internal navigates (about:blank, chrome://newtab/, etc).
            # These show up because the browser starts at about:blank before the agent
            # navigates anywhere; on replay they waste up to PAGE_LOAD_SETTLE_TIMEOUT_MS
            # waiting for nothing to settle. The real first navigate is the next event.
            if workflow_helpers._is_browser_internal_url(url):
                warnings.append({"event_id": event["id"], "reason": f"filtered browser-internal navigate to {url[:80]!r}: not load-bearing on replay"})
                continue
            if not start_url or workflow_helpers._is_browser_internal_url(start_url):
                start_url = url
            action = {"type": "navigate", "url": url}
            if details.get("cdp_method"):
                action["cdp_method"] = details.get("cdp_method")
                action["cdp_params"] = details.get("cdp_params") or {}
            validation = {"type": "ifExists", "selector": "body", "timeout_ms": 5000}
            description = f"Navigate to {url}"
        elif etype == "mouse" and details.get("eventType") == "click":
            selector = workflow_helpers._primary_workflow_selector(details)
            if not selector:
                reason = "click selector capture failed"
                if workflow_helpers._is_xpath_selector(details.get("selector")):
                    reason = "click only had xpath selector; refusing partial workflow"
                warnings.append({"event_id": event["id"], "reason": reason})
                if workflow_helpers._is_xpath_selector(details.get("selector")):
                    return failed_workflow(f"cannot generate replayable workflow: event {event['id']} only has xpath selector")
                continue
            if selector in {"body", "html", "document"}:
                continue
            if details.get("is_canvas") and details.get("canvas_coords"):
                action = {
                    "type": "canvas_click",
                    "selector": selector,
                    "x": details["canvas_coords"]["x"],
                    "y": details["canvas_coords"]["y"],
                }
                description = "Click canvas coordinates"
            else:
                action = {
                    "type": "click",
                    "selector": selector,
                    "button": details.get("button", "left"),
                    "element_name": details.get("element_name", ""),
                    "element_text": details.get("element_text", ""),
                }
                if details.get("cdp_method"):
                    action["cdp_method"] = details.get("cdp_method")
                    action["cdp_params"] = {
                        "press": details.get("cdp_press_params") or {},
                        "release": details.get("cdp_release_params") or {},
                    }
                if details.get("is_date_picker_cell") and details.get("date_picker_day"):
                    stable_cell_sel = workflow_helpers._date_cell_selector(details)
                    if stable_cell_sel:
                        action["selector"] = stable_cell_sel
                        action["selector_source"] = "date_cell_aria_or_title"
                    action["date_picker_day"] = details["date_picker_day"]
                    action["date_picker_header"] = details.get("date_picker_header") or ""
                    if details.get("date_picker_input_selector"):
                        action["date_picker_input_selector"] = details["date_picker_input_selector"]
                    if details.get("date_picker_month") is not None:
                        action["date_picker_month"] = details["date_picker_month"]
                    if details.get("date_picker_year") is not None:
                        action["date_picker_year"] = details["date_picker_year"]
                    if details.get("date_picker_input_value_before"):
                        action["date_picker_input_value_before"] = details["date_picker_input_value_before"]
                    if details.get("date_picker_input_placeholder"):
                        action["date_picker_input_placeholder"] = details["date_picker_input_placeholder"]
                    if details.get("date_picker_input_type"):
                        action["date_picker_input_type"] = details["date_picker_input_type"]
                    order_hint = workflow_helpers._date_order_hint(
                        details.get("date_picker_input_value_before"),
                        details.get("date_picker_input_placeholder"),
                    )
                    if not order_hint and str(details.get("date_picker_input_type") or "").lower() == "date":
                        order_hint = "YMD"
                    if order_hint:
                        action["date_order"] = order_hint
                workflow_helpers._apply_selector_fingerprint(action, details)
                description = f"Click {details.get('element_name') or details.get('element_text') or selector}"
            workflow_helpers._apply_selector_fingerprint(metadata, details)
            metadata.update({"href": details.get("href", ""), "tag": details.get("tag", "")})
            new_tab_url: str = ""
            for future in events[idx + 1:]:
                if future["ts"] - event["ts"] > 2:
                    break
                if future["type"] == "tab_opened":
                    tab_url = future["details"].get("url") or ""
                    if tab_url and tab_url != event.get("url"):
                        new_tab_url = tab_url
                        break
                if future["type"] == "url_change":
                    new_url = future["details"].get("url") or future.get("url")
                    if new_url and new_url != event.get("url"):
                        validation = {"type": "urlMatches", "pattern": workflow_helpers._url_pattern(new_url)}
                        metadata["url_after"] = new_url
                    break
            if validation.get("type") == "none":
                validation = workflow_helpers._state_validation_for_action(action, metadata) or {"type": "ifExists", "selector": selector, "timeout_ms": 5000}
        elif etype == "workflow_fill":
            selector = workflow_helpers._primary_workflow_selector(details)
            if not selector:
                reason = "fill selector missing"
                if workflow_helpers._is_xpath_selector(details.get("selector")):
                    reason = "fill only had xpath selector; refusing partial workflow"
                warnings.append({"event_id": event["id"], "reason": reason})
                if workflow_helpers._is_xpath_selector(details.get("selector")):
                    return failed_workflow(f"cannot generate replayable workflow: event {event['id']} only has xpath selector")
                continue
            action = {
                "type": "fill",
                "selector": selector,
                "text": details.get("text", ""),
                "element_name": details.get("element_name", ""),
                "element_text": details.get("element_text", ""),
            }
            if details.get("input_source"):
                action["input_source"] = details.get("input_source")
            workflow_helpers._apply_selector_fingerprint(action, details)
            if details.get("sensitive"):
                action["sensitive"] = True
            validation = workflow_helpers._state_validation_for_action(action, metadata) or {"type": "ifExists", "selector": selector, "timeout_ms": 5000}
            action, validation = maybe_promote_field_selector(action, validation, event["id"])
            description = f"Fill {details.get('element_name') or details.get('element_text') or selector}"
            workflow_helpers._apply_selector_fingerprint(metadata, details)
            metadata.update({"tag": details.get("tag", "")})
            workflow_helpers._carry_input_metadata(metadata, details)
        elif etype == "workflow_press":
            key = details.get("key")
            if not key:
                continue
            action = {"type": "press", "key": key}
            if details.get("cdp_method"):
                action["cdp_method"] = details.get("cdp_method")
                action["cdp_params"] = details.get("cdp_params") or {}
            description = f"Press {key}"
        elif etype == "cdp_file_upload":
            path = details.get("path", "")
            if not path:
                warnings.append({"event_id": event["id"], "reason": "CDP upload command missing file path"})
                continue
            selector = details.get("selector") or ""
            if not selector:
                warnings.append({"event_id": event["id"], "reason": "CDP upload selector recovery failed"})
                return failed_workflow(f"cannot generate replayable workflow: CDP upload event {event['id']} has no file input selector")
            action = {
                "type": "upload_file",
                "path": path,
                "file_selector": selector,
                "selector_source": details.get("selector_source") or "dom_set_input_files",
                "cdp_method": details.get("method") or "DOM.setFileInputFiles",
                "cdp_params": details.get("params") or {},
            }
            if len(details.get("files") or []) > 1:
                action["files"] = details.get("files")
            validation = {"type": "fileSelected", "selector": selector, "timeout_ms": 5000}
            description = f"Upload {rt.Path(path).name}"
            metadata["input_type"] = "file"
        elif etype == "cdp_evaluate":
            selector = details.get("selector") or ""
            text = details.get("text", "")
            if not selector:
                warnings.append({"event_id": event["id"], "reason": "CDP evaluate fill selector missing"})
                continue
            action = {
                "type": "fill",
                "selector": selector,
                "text": text,
                "selector_source": details.get("selector_source") or "runtime_evaluate_extract",
                "cdp_method": details.get("method") or "Runtime.evaluate",
                "cdp_params": details.get("params") or {},
            }
            validation = {"type": "valueEquals", "selector": selector, "text": text, "timeout_ms": 5000}
            description = f"Fill {selector} from CDP evaluate"
        elif etype == "browser_use_action":
            kind = str(details.get("action") or "")
            if details.get("result_error") or details.get("result_success") is False:
                warnings.append({"event_id": event["id"], "reason": "filtered failed browser-use diagnostic action"})
                continue
            # Filter transient popup/notification dismissal clicks. These are clicks
            # on tiny "close"/"dismiss"/"×" icons (role=img/button, element_name says
            # "close" or "dismiss") that the agent triggers to clear ephemeral popups
            # (e.g. an "email saved" toast). On replay the popup typically isn't there,
            # so the click can't find its target and falls into expensive recovery.
            # Treat these as non-load-bearing: skip them in the workflow.
            if kind in {"click", "click_element_by_index", "tap"}:
                _ename = str(details.get("element_name") or "").strip().lower()
                _erole = str(details.get("element_role") or "").strip().lower()
                _dismissal_words = ("close", "dismiss", "cancel", "×", " x ")
                _looks_dismissal = (
                    _erole in {"img", "button"}
                    and any(w in _ename for w in _dismissal_words)
                    and len(_ename) <= 30
                )
                if _looks_dismissal:
                    warnings.append({"event_id": event["id"], "reason": f"filtered transient dismissal click on {_erole!r}:{_ename!r} (non-load-bearing on replay)"})
                    continue
            params = details.get("params") or {}
            selector = workflow_helpers._primary_workflow_selector(details)
            workflow_helpers._apply_selector_fingerprint(metadata, details)
            metadata.update({"href": details.get("href", ""), "tag": details.get("tag", "")})
            if kind in {"navigate", "go_to_url", "open_url", "navigate_to_url", "go_to"}:
                url = params.get("url") or details.get("url_after") or details.get("url")
                if not url:
                    continue
                if not start_url or workflow_helpers._is_browser_internal_url(start_url):
                    start_url = url
                action = {"type": "navigate", "url": url}
                validation = {"type": "ifExists", "selector": "body", "timeout_ms": 5000}
                description = f"Navigate to {url}"
            elif kind == "search":
                warnings.append({"event_id": event["id"], "reason": "filtered browser-use search action from workflow; replay should stay on recorded/direct URLs"})
                # The companion Page.navigate to the search engine is filtered up in the
                # `etype == "navigate"` branch by the search-engine URL pattern.
                continue
            elif kind == "click":
                if params.get("coordinate_x") is not None and params.get("coordinate_y") is not None:
                    warnings.append({"event_id": event["id"], "reason": "browser-use coordinate click had no captured element at that coordinate"})
                    continue
                elif selector:
                    action = {
                        "type": "click",
                        "selector": selector,
                        "button": "left",
                        "element_name": details.get("element_name", ""),
                        "element_text": details.get("element_text", ""),
                    }
                    workflow_helpers._apply_selector_fingerprint(action, details)
                else:
                    ename = workflow_helpers._clean_text(details.get("element_name") or details.get("element_text") or "")
                    if ename and len(ename) <= 60:
                        erole = (details.get("element_role") or "").lower()
                        if erole == "option":
                            synth = workflow_helpers._scoped_option_selector(details) or f'[role="listbox"]:visible >> text="{workflow_helpers._css_attr_value(ename)}"'
                            selector_source = "scoped_option"
                        else:
                            synth = f'button:has-text("{workflow_helpers._css_attr_value(ename)}")'
                            selector_source = "synthesized_text"
                        action = {
                            "type": "click",
                            "selector": synth,
                            "button": "left",
                            "element_name": ename,
                            "element_text": ename,
                            "selector_source": selector_source,
                        }
                        warnings.append({"event_id": event["id"], "reason": f"synthesized text selector for named click missing element selector"})
                    else:
                        # Completely unlabelled click — keep as opaque for modal-pattern detection.
                        action = {
                            "type": "click",
                            "selector": "",
                            "button": "left",
                            "element_name": "",
                            "element_text": "",
                            "selector_source": "missing",
                        }
                        warnings.append({"event_id": event["id"], "reason": "browser-use click selector missing (kept as opaque for modal detection)"})
                if action:
                    workflow_helpers._apply_selector_fingerprint(action, details)
                description = f"Click {details.get('element_name') or selector}"
                if details.get("url_after") and details.get("url_after") != metadata.get("url_before"):
                    validation = {"type": "urlMatches", "pattern": workflow_helpers._url_pattern(details["url_after"])}
                    metadata["url_after"] = details["url_after"]
                else:
                    validation = workflow_helpers._state_validation_for_action(action, metadata) or {"type": "ifExists", "selector": selector or "body", "timeout_ms": 5000}
            elif kind in {"input", "input_text", "type"}:
                if not selector:
                    reason = "browser-use input selector missing"
                    if workflow_helpers._is_xpath_selector(details.get("selector")):
                        reason = "browser-use input only had xpath selector; refusing partial workflow"
                    warnings.append({"event_id": event["id"], "reason": reason})
                    if workflow_helpers._is_xpath_selector(details.get("selector")):
                        return failed_workflow(f"cannot generate replayable workflow: event {event['id']} only has xpath selector")
                    continue
                if rt.WORKFLOW_NORMALIZATION_ENABLED and workflow_helpers._looks_like_date_picker_context(details, params):
                    typed = params.get("text", params.get("value", ""))
                    after_val = details.get("date_picker_input_value_after") or ""
                    if after_val and workflow_helpers._same_date_value(after_val, typed):
                        # Typed injection succeeded — record as a fill step.
                        action = {
                            "type": "fill",
                            "selector": selector,
                            "text": typed,
                            "element_name": details.get("element_name", ""),
                            "element_text": details.get("element_text", ""),
                        }
                        workflow_helpers._apply_selector_fingerprint(action, details)
                        validation = {"type": "valueEquals", "selector": selector, "text": typed, "normalization": "date", "timeout_ms": 5000}
                        action, validation = maybe_promote_field_selector(action, validation, event["id"])
                        description = f"Fill date field {details.get('element_name') or selector}"
                        workflow_helpers._carry_input_metadata(metadata, details)
                    else:
                        # Injection didn't stick — record as calendar opener click.
                        action = {
                            "type": "click",
                            "selector": selector,
                            "button": "left",
                            "element_name": details.get("element_name", ""),
                            "element_text": details.get("element_text", ""),
                        }
                        workflow_helpers._apply_selector_fingerprint(action, details)
                        stable = workflow_helpers._stable_field_selector({**action, "type": "fill"})
                        if stable:
                            action.setdefault("fallback_selectors", [])
                            if action.get("selector") not in action["fallback_selectors"]:
                                action["fallback_selectors"].insert(0, action.get("selector"))
                            action["selector"] = stable
                        validation = {"type": "clickEffect", "selector": action.get("selector"), "timeout_ms": 5000}
                        description = f"Open date picker for {details.get('element_name') or selector}"
                        warnings.append({"event_id": event["id"], "reason": "converted date-like input recording into date-picker opener click"})
                else:
                    action = {
                        "type": "fill",
                        "selector": selector,
                        "text": params.get("text", params.get("value", "")),
                        "element_name": details.get("element_name", ""),
                        "element_text": details.get("element_text", ""),
                    }
                    workflow_helpers._apply_selector_fingerprint(action, details)
                    validation = workflow_helpers._state_validation_for_action(action, metadata) or {"type": "ifExists", "selector": selector, "timeout_ms": 5000}
                    action, validation = maybe_promote_field_selector(action, validation, event["id"])
                    description = f"Fill {details.get('element_name') or selector}"
                    workflow_helpers._carry_input_metadata(metadata, details)
            elif kind == "upload_file":
                path = params.get("path", "")
                if not selector:
                    # Fall back to selector recovered from DOM.setInputFiles CDP interception.
                    stashed = rt._pending_file_input_selector
                    if stashed:
                        selector = stashed
                        details["selector"] = selector
                        details["selector_source"] = "dom_set_input_files"
                        warnings.append({"event_id": event["id"], "reason": "upload selector recovered from DOM.setInputFiles CDP intercept"})
                    else:
                        reason = "browser-use upload selector missing"
                        if workflow_helpers._is_xpath_selector(details.get("selector")):
                            reason = "browser-use upload only had xpath selector; refusing partial workflow"
                        warnings.append({"event_id": event["id"], "reason": reason})
                        if workflow_helpers._is_xpath_selector(details.get("selector")):
                            return failed_workflow(f"cannot generate replayable workflow: event {event['id']} only has xpath selector")
                        continue
                if not path:
                    warnings.append({"event_id": event["id"], "reason": "browser-use upload path missing"})
                    continue
                generic_file_selector = selector in {'input[type="file"]', "input[type='file']", "input[type=file]"}
                action = {
                    "type": "upload_file",
                    "path": path,
                    "element_name": details.get("element_name", ""),
                    "element_text": details.get("element_text", ""),
                }
                if generic_file_selector:
                    action["file_selector"] = selector
                else:
                    action["selector"] = selector
                    action["file_selector"] = 'input[type="file"]'
                workflow_helpers._apply_selector_fingerprint(action, details)
                upload_context = workflow_helpers._upload_context_from_recording(action, metadata, path)
                if upload_context:
                    action["upload_context"] = upload_context
                    warnings.append({"event_id": event["id"], "reason": "upload selector augmented with recorded slot context"})
                elif generic_file_selector:
                    action.pop("file_selector", None)
                    warnings.append({"event_id": event["id"], "reason": "dropped unscoped generic upload selector; replay requires a unique file input or recorded context"})
                validation = {"type": "fileSelected", "selector": action.get("file_selector") or 'input[type="file"]', "timeout_ms": 5000}
                action, validation = maybe_promote_field_selector(action, validation, event["id"])
                description = f"Upload {rt.Path(path).name}"
                metadata["input_type"] = "file"
            elif kind == "scroll":
                pages = float(params.get("pages") or 1)
                amount = int(700 * max(pages, 0.25))
                dy = amount if params.get("down", True) else -amount
                cdp_scroll = matching_cdp_scroll_near(idx, dy)
                if cdp_scroll:
                    action = cdp_scroll_action(cdp_scroll)
                    source_event_ids = list(dict.fromkeys(source_event_ids + [cdp_scroll["id"]]))
                    warnings.append({"event_id": event["id"], "reason": f"used CDP scroll command from event {cdp_scroll['id']} instead of 700px/page estimate"})
                else:
                    action = {"type": "scroll", "dx": 0, "dy": dy}
                # Preserve the scroll target so replay applies the scroll to the correct
                # container (e.g. a modal body) rather than the background page.
                scroll_sel = details.get("selector") or ""
                if scroll_sel and not workflow_helpers._is_xpath_selector(scroll_sel) and "scroll_target_selector" not in action:
                    action["scroll_target_selector"] = scroll_sel
                description = f"Scroll {action.get('dx', 0)}, {action.get('dy', dy)}"
            elif kind in {"send_keys", "press"}:
                key = params.get("keys") or params.get("key")
                if not key:
                    continue
                action = {"type": "press", "key": key}
                description = f"Press {key}"
            elif kind == "wait":
                if rt.WORKFLOW_NORMALIZATION_ENABLED:
                    continue
                seconds = params.get("seconds", params.get("duration", params.get("time", 1)))
                try:
                    ms = int(float(seconds) * 1000)
                except Exception:
                    ms = 1000
                action = {"type": "wait", "ms": max(ms, 0)}
                validation = {"type": "none"}
                description = f"Wait {round(action['ms'] / 1000, 2)}s"
            elif kind == "done":
                continue
            elif kind == "evaluate":
                code = params.get("code") or params.get("expression") or ""
                m = workflow_helpers._SET_VALUE_RE.search(code)
                if not m:
                    warnings.append({"event_id": event["id"], "reason": f"browser-use action evaluate not implemented"})
                    continue
                field_id = m.group("id")
                action = {
                    "type": "fill",
                    "selector": f'input[id="{workflow_helpers._css_attr_value(field_id)}"]',
                    "text": m.group("value"),
                    "selector_source": "evaluate_extract",
                }
                validation = {"type": "valueEquals", "selector": action["selector"], "text": action["text"], "timeout_ms": 5000}
                description = f"Fill {action['selector']} from evaluate"
            else:
                warnings.append({"event_id": event["id"], "reason": f"browser-use action {kind} not implemented"})
                continue
        elif etype == "mouse" and details.get("eventType") == "wheel":
            dx = details.get("deltaX") or 0
            dy = details.get("deltaY") or 0
            if abs(dx) < 10 and abs(dy) < 10:
                continue
            action = {"type": "scroll", "dx": dx, "dy": dy}
            description = f"Scroll {dx}, {dy}"
        elif etype == "cdp_scroll":
            if not rt.WORKFLOW_FROM_CDP_COMMANDS:
                continue
            action = cdp_scroll_action(event)
            consumed_cdp_scroll_ids.add(event["id"])
            description = f"Scroll {action.get('dx', 0)}, {action.get('dy', 0)}"
        elif etype == "cdp_scroll_into_view":
            if not rt.WORKFLOW_FROM_CDP_COMMANDS:
                continue
            selector = details.get("selector") or ""
            if not selector:
                warnings.append({"event_id": event["id"], "reason": "cdp_scroll_into_view selector resolution failed; step skipped"})
                continue
            action = {
                "type": "scrollIntoView",
                "target_selector": selector,
                "block": "center",
            }
            validation = {"type": "ifExists", "selector": selector, "timeout_ms": 3000}
            description = f"Scroll to {selector}"
        elif etype == "agent_step":
            continue
        if not action:
            continue
        validation = raw_microstep_validation(action, validation)
        screencast_before_id = None
        for event_id in source_event_ids:
            screencast_before_id = persistence._event_screencast_id(event_id, "before")
            if screencast_before_id:
                break
        if screencast_before_id:
            metadata["screencast_before_id"] = screencast_before_id
        steps.append({
            "step_id": step_id,
            "action": action,
            "validation": validation,
            "description": description,
            "goal": workflow_helpers._action_goal(action, description),
            "source": {"actor": event["actor"], "event_ids": source_event_ids},
            "metadata": metadata,
        })
        step_id += 1
        # If this click opened a new tab, insert a switchToNewTab step immediately after.
        if new_tab_url and (action.get("type") == "click"):
            tab_pattern = workflow_helpers._url_pattern(new_tab_url)
            steps.append({
                "step_id": step_id,
                "action": {"type": "switchToNewTab", "match_url": tab_pattern},
                "validation": {"type": "urlMatches", "pattern": tab_pattern},
                "description": f"Switch to new tab: {new_tab_url}",
                "goal": f"Switch to new tab: {new_tab_url}",
                "source": {"actor": "recorder", "event_ids": []},
                "metadata": {},
            })
            step_id += 1
            new_tab_url = ""
    # Always-on: keep replay-critical normalization even when broad normalization is off.
    # Fragmented fills, file-picker label clicks, and unstable field selectors are recording
    # artefacts, not authored workflow intent.
    steps = workflow_helpers._light_normalize_replay_steps(steps, warnings)
    if rt.WORKFLOW_NORMALIZATION_ENABLED:
        try:
            steps = workflow_helpers._demote_xpath_selectors_in_steps(steps, warnings)
            steps = workflow_helpers._strengthen_saved_validations(workflow_helpers._anchor_scroll_steps(workflow_helpers._compact_dropdown_selection(workflow_helpers._compact_workflow_steps(steps, warnings), warnings), warnings), warnings)
        except rt.WorkflowGenerationError as exc:
            return {
                "schema_version": 1,
                "workflow_id": workflow_id or workflow_helpers._workflow_id(),
                "source_session_id": session_id,
                "created_at": rt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "name": f"session-{session_id}",
                "start_url": start_url,
                "parameters": {},
                "steps": [],
                "failed": True,
                "metadata": {"generation_warnings": warnings, "generation_error": str(exc)},
            }
    else:
        if not rt.WORKFLOW_FROM_CDP_COMMANDS:
            warnings.append({"event_id": None, "reason": "workflow normalization disabled; keeping raw agent microsteps"})
        else:
            steps = workflow_helpers._anchor_scroll_steps(steps, warnings)
        for idx, step in enumerate(steps, start=1):
            step["step_id"] = idx
    for idx, step in enumerate(steps[:-1]):
        after_id = (steps[idx + 1].get("metadata") or {}).get("screencast_before_id")
        if after_id:
            step.setdefault("metadata", {})["screencast_after_id"] = after_id
    initial_step_url = workflow_helpers._workflow_initial_url_from_steps(steps)
    if not start_url or (workflow_helpers._is_browser_internal_url(start_url) and initial_step_url):
        if start_url and workflow_helpers._is_browser_internal_url(start_url) and initial_step_url:
            warnings.append({"event_id": None, "reason": "replaced internal browser start URL with first recorded page URL"})
        start_url = initial_step_url
    workflow = {
        "schema_version": 1,
        "workflow_id": workflow_id or workflow_helpers._workflow_id(),
        "source_session_id": session_id,
        "created_at": rt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "name": f"session-{session_id}",
        "start_url": start_url,
        "parameters": {},
        "steps": steps,
        "metadata": {
            "generation_warnings": warnings,
            "workflow_normalization_enabled": rt.WORKFLOW_NORMALIZATION_ENABLED,
            "workflow_generation_mode": "cdp_commands" if rt.WORKFLOW_FROM_CDP_COMMANDS else ("normalized" if rt.WORKFLOW_NORMALIZATION_ENABLED else "raw_microsteps"),
            "workflow_from_cdp_commands": rt.WORKFLOW_FROM_CDP_COMMANDS,
        },
    }
    if not steps and any(e["type"].startswith("agent_") for e in events):
        workflow["limited"] = True
        workflow["limitations"] = ["Agent actions were present but concrete action instrumentation is not yet implemented."]
    return workflow


def _load_workflow_from_path(path_value: str) -> dict:
    path = rt.Path(path_value).expanduser()
    if not path.is_absolute():
        path = rt.Path.cwd() / path
    if not path.exists():
        raise FileNotFoundError(f"workflow not found: {path}")
    try:
        data = rt.json.loads(path.read_text(encoding="utf-8"))
    except rt.json.JSONDecodeError as e:
        raise ValueError(f"invalid workflow JSON in {path}: {e}") from e
    errors = workflow_helpers._validate_workflow_schema(data)
    if errors:
        raise ValueError(f"workflow validation failed for {path}: {rt.json.dumps(errors, ensure_ascii=True)}")
    workflow = workflow_helpers._prepare_workflow_for_runtime(data)
    initial_url = workflow_helpers._workflow_initial_url_from_steps(workflow.get("steps", []))
    if initial_url and workflow_helpers._is_browser_internal_url(workflow.get("start_url", "")):
        workflow["start_url"] = initial_url
        workflow.setdefault("metadata", {})["start_url_rewritten_from_internal"] = True
    workflow.setdefault("name", path.stem)
    workflow.setdefault("metadata", {})
    workflow["metadata"]["loaded_from_cli"] = str(path)
    return workflow


def _stage_cli_upload_file(path_value: str) -> str:
    path = rt.Path(path_value).expanduser()
    if not path.is_absolute():
        path = rt.Path.cwd() / path
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"upload file not found: {path}")
    path_str = str(path.resolve())
    if path_str not in rt._staged_file_paths:
        rt._staged_file_paths.append(path_str)
    return path_str


def _rewrite_workflow_upload_paths_from_staged(workflow: dict) -> int:
    if not rt._staged_file_paths:
        return 0
    by_name = {rt.Path(path).name.lower(): path for path in rt._staged_file_paths}
    rewritten = 0
    for step in workflow.get("steps", []):
        action = step.get("action") or {}
        if action.get("type") != "upload_file":
            continue
        current_path = str(action.get("path") or "")
        current_name = rt.Path(current_path).name.lower()
        replacement = by_name.get(current_name)
        if not replacement and current_name:
            for staged_name, staged_path in by_name.items():
                current_stem = rt.Path(current_name).stem
                staged_stem = rt.Path(staged_name).stem
                if current_stem and (current_stem in staged_stem or staged_stem in current_stem):
                    replacement = staged_path
                    break
        if replacement and replacement != current_path:
            action["path"] = replacement
            step.setdefault("metadata", {})["upload_path_rewritten_from"] = current_path
            rewritten += 1
    if rewritten:
        workflow.setdefault("metadata", {})["cli_upload_rewrites"] = rewritten
    return rewritten


def _parse_cli_args():
    parser = rt.argparse.ArgumentParser(description="Autowser relay")
    parser.add_argument(
        "workflow_path",
        nargs="?",
        help="Optional workflow JSON file to load on startup.",
    )
    parser.add_argument(
        "-w",
        "--workflow",
        dest="workflow",
        help="Workflow JSON file to load on startup.",
    )
    parser.add_argument(
        "-f",
        "--file",
        "--upload-file",
        dest="upload_files",
        action="append",
        default=[],
        help="File to stage for upload. May be provided more than once.",
    )
    return parser.parse_args()


def _workflow_preview(workflow: dict) -> dict:
    domains = []
    risky = []
    for step in workflow.get("steps", []):
        action = step.get("action", {})
        text = rt.json.dumps(action).lower()
        if action.get("type") == "navigate":
            domain = rt.urlparse(action.get("url", "")).netloc
            if domain and domain not in domains:
                domains.append(domain)
        for word in ("submit", "delete", "purchase", "confirm", "payment"):
            if word in text:
                risky.append({"step_id": step.get("step_id"), "reason": f"contains {word!r}"})
                break
    start_url = workflow.get("start_url", "")
    current_url = rt._page.url if rt._page else ""
    missing = sorted(workflow_helpers._extract_placeholders(workflow) - set(workflow.get("parameters", {}).keys()))
    return {
        "type": "workflow_preview",
        "step_count": len(workflow.get("steps", [])),
        "domains": domains,
        "has_external_domain": len(domains) > 1,
        "risky_steps": risky,
        "missing_params": missing,
        "start_url": start_url,
        "current_url_matches": workflow_helpers._url_matches(current_url, start_url),
    }
