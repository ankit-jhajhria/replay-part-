from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers

# ── Input dispatch (human mode only) ──────────────────────────────────────────
async def _dispatch_input(msg: dict):
    t = msg.get("type")
    if   t == "mouseEvent": await _handle_mouse(msg)
    elif t == "keyEvent":   await _handle_key(msg)
    elif t == "navigate":   await _handle_navigate(msg)


async def _handle_mouse(msg: dict):
    event_type = msg.get("eventType", "")
    cdp_type   = rt.MOUSE_TYPE_MAP.get(event_type)
    if not cdp_type:
        return
    dom_button = msg.get("button", 0)
    button_str = rt.BUTTON_MAP.get(dom_button, "none")
    if event_type == "mousemove" and not msg.get("buttons", 0):
        button_str = "none"
    params = {
        "type":       cdp_type,
        "x":          msg.get("x", 0),
        "y":          msg.get("y", 0),
        "button":     button_str,
        "buttons":    msg.get("buttons", 0),
        "clickCount": msg.get("clickCount", 0 if event_type == "mousemove" else 1),
        "modifiers":  msg.get("modifiers", 0),
    }
    if event_type == "wheel":
        params["deltaX"] = msg.get("deltaX", 0)
        params["deltaY"] = msg.get("deltaY", 0)
    if rt._is_recording and event_type == "mousedown" and button_str == "left":
        await workflow_helpers._flush_key_buffer()
        captured = await workflow_helpers._capture_selector_at(params["x"], params["y"])
        captured.update({
            "x": params["x"],
            "y": params["y"],
            "ts": persistence._now(),
            "url_before": rt._page.url if rt._page else "",
            "button": button_str,
            "screencast_before": persistence._copy_latest_screencast(),
        })
        rt._pending_click = captured
    screencast_before = persistence._copy_latest_screencast() if event_type == "wheel" else None
    await rt._cdp.send("Input.dispatchMouseEvent", params)
    if rt._is_recording:
        if event_type == "mouseup" and button_str == "left" and rt._pending_click:
            dx = params["x"] - rt._pending_click.get("x", params["x"])
            dy = params["y"] - rt._pending_click.get("y", params["y"])
            dist = (dx * dx + dy * dy) ** 0.5
            duration_ms = (persistence._now() - rt._pending_click.get("ts", persistence._now())) * 1000
            if dist <= rt.CLICK_DRAG_THRESHOLD_PX or duration_ms < rt.CLICK_FAST_MS:
                selector = rt._pending_click.get("selector")
                details = {
                    "eventType": "click",
                    "selector": selector,
                    "selector_source": rt._pending_click.get("selector_source"),
                    "selector_audit": rt._pending_click.get("selector_audit", []),
                    "fallback_selectors": rt._pending_click.get("fallback_selectors", []),
                    "semantic_selectors": rt._pending_click.get("semantic_selectors", []),
                    "element_name": rt._pending_click.get("element_name", ""),
                    "element_text": rt._pending_click.get("element_text", ""),
                    "visible_text": rt._pending_click.get("visible_text", ""),
                    "element_role": rt._pending_click.get("element_role", ""),
                    "role_name": rt._pending_click.get("role_name", ""),
                    "aria_label": rt._pending_click.get("aria_label", ""),
                    "id": rt._pending_click.get("id", ""),
                    "name": rt._pending_click.get("name", ""),
                    "nearby_label_text": rt._pending_click.get("nearby_label_text", ""),
                    "css_path": rt._pending_click.get("css_path", ""),
                    "xpath": rt._pending_click.get("xpath", ""),
                    "href": rt._pending_click.get("href", ""),
                    "tag": rt._pending_click.get("tag", ""),
                    "button": button_str,
                    "url": rt._pending_click.get("url_before"),
                    "is_canvas": bool(rt._pending_click.get("is_canvas")),
                    "canvas_coords": rt._pending_click.get("canvas_coords"),
                    "is_date_picker_cell": bool(rt._pending_click.get("is_date_picker_cell")),
                    "date_picker_day": rt._pending_click.get("date_picker_day"),
                    "date_picker_month": rt._pending_click.get("date_picker_month"),
                    "date_picker_year": rt._pending_click.get("date_picker_year"),
                    "date_picker_header": rt._pending_click.get("date_picker_header"),
                    "date_picker_input_selector": rt._pending_click.get("date_picker_input_selector"),
                    "date_picker_input_value_before": rt._pending_click.get("date_picker_input_value_before"),
                    "date_picker_input_placeholder": rt._pending_click.get("date_picker_input_placeholder"),
                    "date_picker_input_type": rt._pending_click.get("date_picker_input_type"),
                    "x": rt._pending_click.get("x"),
                    "y": rt._pending_click.get("y"),
                    "ancestor_roles": rt._pending_click.get("ancestor_roles", []),
                    "element_signature": rt._pending_click.get("element_signature", ""),
                    "parent_section_text": rt._pending_click.get("parent_section_text", ""),
                    "row_label": rt._pending_click.get("row_label", ""),
                    "column_label": rt._pending_click.get("column_label", ""),
                }
                persistence._record_event("mouse", "human", details, screencast_before=rt._pending_click.get("screencast_before"))
                rt._last_click_selector = selector
                rt._last_click_target = details
            rt._pending_click = None
        elif event_type == "wheel":
            persistence._record_event("mouse", "human", {
                "eventType": "wheel",
                "deltaX": params.get("deltaX", 0),
                "deltaY": params.get("deltaY", 0),
            }, screencast_before=screencast_before)
    elif event_type in {"mousedown", "mouseup", "wheel"}:
        persistence._record_event("mouse", "human", {
            "eventType": event_type,
            "x": params["x"],
            "y": params["y"],
            "button": button_str,
            "deltaX": params.get("deltaX"),
            "deltaY": params.get("deltaY"),
        })


async def _handle_key(msg: dict):
    event_type = msg.get("eventType", "")
    if event_type == "keydown":   cdp_type = "keyDown"
    elif event_type == "keyup":   cdp_type = "keyUp"
    else:                         return
    key = msg.get("key", "")
    printable = bool(msg.get("isPrintable"))
    if rt._is_recording and event_type == "keydown" and not printable:
        await workflow_helpers._flush_key_buffer()
    screencast_before = persistence._copy_latest_screencast() if rt._is_recording and event_type == "keydown" and not printable else None
    await rt._cdp.send("Input.dispatchKeyEvent", {
        "type":                  cdp_type,
        "key":                   key,
        "code":                  msg.get("code", ""),
        "windowsVirtualKeyCode": msg.get("keyCode", 0),
        "nativeVirtualKeyCode":  msg.get("keyCode", 0),
        "modifiers":             msg.get("modifiers", 0),
        "autoRepeat":            msg.get("repeat", False),
        "isKeypad":              msg.get("location", 0) == 3,
        "text":                  key if msg.get("isPrintable") else "",
        "unmodifiedText":        key if msg.get("isPrintable") else "",
    })
    if event_type == "keydown":
        if rt._is_recording:
            if printable:
                if not rt._key_buffer_active:
                    rt._key_buffer_screencast_before = persistence._copy_latest_screencast()
                rt._key_buffer_actor = "human"
                rt._key_buffer_active = True
                workflow_helpers._schedule_key_flush()
            else:
                if key in {"Enter", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"}:
                    persistence._record_event("workflow_press", "human", {"key": key}, screencast_before=screencast_before)
        else:
            persistence._record_event("key", "human", {
                "key": key,
                "code": msg.get("code", ""),
                "printable": printable,
            })


async def _handle_navigate(msg: dict):
    url = msg.get("url", "").strip()
    if not url:
        return
    if not url.startswith(("http://", "https://", "file://", "chrome://", "edge://", "about:")):
        url = "https://" + url
    try:
        if rt._is_recording:
            await workflow_helpers._flush_key_buffer()
        screencast_before = persistence._copy_latest_screencast()
        await rt._page.goto(url, wait_until="domcontentloaded", timeout=15000)
        persistence._record_event("navigate", "human", {"url": url}, screencast_before=screencast_before)
    except Exception as e:
        rt.log.warning("Navigation to %s failed: %s", url, e)

