from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers
from . import browser_session as browser_session

# ── CDP proxy (for browser-use agent) ─────────────────────────────────────────
def _rewrite_ws_url(url: str) -> str:
    parsed = rt.urlparse(url)
    return rt.urlunparse(parsed._replace(netloc=f"{rt.RELAY_HOST}:{rt.RELAY_PORT}"))


def _rewrite_json(data):
    if isinstance(data, list):
        for item in data:
            _rewrite_json(item)
    elif isinstance(data, dict):
        for key in ("webSocketDebuggerUrl", "devtoolsFrontendUrl"):
            if key in data and data[key]:
                data[key] = _rewrite_ws_url(data[key])
        for v in data.values():
            if isinstance(v, (dict, list)):
                _rewrite_json(v)
    return data


async def handle_json(request: rt.web.Request) -> rt.web.Response:
    if request.path.startswith("/json/new"):
        try:
            ctx = rt._active_browser_context or (rt._browser.contexts[0] if rt._browser.contexts else await rt._browser.new_context())
            page = await ctx.new_page()
            await persistence._register_session_page(page)
            await browser_session._bind_active_page(page)
            info = await persistence._target_info_for_page(page)
            target_id = info.get("targetId")
            data = {
                "id": target_id,
                "type": "page",
                "title": info.get("title", ""),
                "url": page.url,
            }
            if target_id:
                data["webSocketDebuggerUrl"] = f"ws://{rt.RELAY_HOST}:{rt.RELAY_PORT}/devtools/page/{target_id}"
            return rt.web.json_response(data)
        except Exception as e:
            rt.log.error("Could not create session tab: %s", e, exc_info=True)
            return rt.web.Response(status=500, text=str(e))

    target_url = f"{rt.CHROMIUM_HTTP}{request.path}"
    if request.query_string:
        target_url += f"?{request.query_string}"
    async with rt.aiohttp.ClientSession() as s:
        try:
            async with s.get(target_url) as resp:
                try:
                    data = await resp.json(content_type=None)
                    if request.path.rstrip("/") in {"/json", "/json/list"} and isinstance(data, list):
                        data = persistence._filter_targets_for_active_session(data)
                    _rewrite_json(data)
                    return rt.web.json_response(data)
                except Exception:
                    return rt.web.Response(text=await resp.text(), content_type="application/json")
        except rt.aiohttp.ClientError as e:
            rt.log.error("Cannot reach Chromium: %s", e)
            return rt.web.Response(status=502, text=str(e))


async def handle_ws_proxy(request: rt.web.Request) -> rt.web.WebSocketResponse:
    pw_ws = rt.web.WebSocketResponse(max_msg_size=0)
    await pw_ws.prepare(request)
    path = request.path + (f"?{request.query_string}" if request.query_string else "")
    chrome_url = f"ws://{rt.CHROMIUM_WS_HOST}{path}"
    is_browser_ws = request.path.startswith("/devtools/browser/")
    rt.log.info("Relaying %s → %s", request.path, chrome_url)

    try:
        async with rt.aiohttp.ClientSession() as s:
            async with s.ws_connect(chrome_url, max_msg_size=0) as chrome_ws:
                request_methods: dict[int, str] = {}
                request_targets: dict[int, str] = {}
                boxmodel_nodes: dict[int, int] = {}   # req_id → nodeId, for DOM.getBoxModel correlation

                async def pw_to_chrome():
                    async for msg in pw_ws:
                        if msg.type == rt.WSMsgType.TEXT:
                            # HOOK: inspect/modify Playwright→Chromium messages here
                            if rt._mode == "human" and rt._agent_cdp_allowed:
                                rt.log.debug("Browser-use CDP command held while human control is active.")
                                await rt._agent_cdp_allowed.wait()
                            data = msg.data
                            try:
                                payload = rt.json.loads(data)
                                req_id = payload.get("id")
                                method = payload.get("method")
                                if isinstance(req_id, int) and method:
                                    request_methods[req_id] = method

                                if method == "Input.dispatchMouseEvent":
                                    _mouse_params = payload.get("params", {}) or {}
                                    if (
                                        _mouse_params.get("type") == "mousePressed"
                                        and (_mouse_params.get("button") or "none") == "left"
                                    ):
                                        rt.log.debug("Resolving CDP coordinate click before dispatch: x=%s y=%s", _mouse_params.get("x"), _mouse_params.get("y"))
                                    await workflow_helpers._record_agent_coordinate_mouse_event(_mouse_params)
                                    await workflow_helpers._record_agent_cdp_scroll_command(method, _mouse_params)

                                if method == "Input.dispatchKeyEvent":
                                    await workflow_helpers._record_agent_cdp_key_event(payload.get("params", {}))

                                if method == "Input.insertText":
                                    await workflow_helpers._record_agent_cdp_text_input_command(payload.get("params", {}))

                                if method == "Input.synthesizeScrollGesture":
                                    await workflow_helpers._record_agent_cdp_scroll_command(method, payload.get("params", {}))

                                if method == "Page.navigate":
                                    await workflow_helpers._record_agent_cdp_navigation_command(method, payload.get("params", {}))

                                if method == "DOM.getBoxModel":
                                    bm_nid = (payload.get("params") or {}).get("nodeId")
                                    if isinstance(bm_nid, int) and isinstance(req_id, int):
                                        boxmodel_nodes[req_id] = bm_nid

                                if method == "DOM.setFileInputFiles":
                                    _fif_params = payload.get("params") or {}
                                    await workflow_helpers._record_agent_cdp_file_input_command(_fif_params)
                                    _backend_nid = _fif_params.get("backendNodeId")
                                    _node_id = _fif_params.get("nodeId")
                                    if isinstance(_backend_nid, int):
                                        rt.asyncio.ensure_future(workflow_helpers._stash_file_input_selector(_backend_nid, use_backend_id=True))
                                    elif isinstance(_node_id, int):
                                        rt.asyncio.ensure_future(workflow_helpers._stash_file_input_selector(_node_id))

                                if method == "DOM.scrollIntoViewIfNeeded":
                                    rt.asyncio.ensure_future(workflow_helpers._record_agent_cdp_scroll_into_view(payload.get("params") or {}))

                                # Block raw JS upload patterns that are structurally broken:
                                # `new FileList(...)` has no public browser constructor, and
                                # defineProperty on `files` bypasses framework input/change
                                # handling. A correctly wired DataTransfer assignment is not
                                # blocked here, though the upload tool remains preferred.
                                if method == "Runtime.evaluate":
                                    await workflow_helpers._record_agent_cdp_evaluate_command(payload.get("params", {}))
                                    expr = (payload.get("params") or {}).get("expression") or ""
                                    if isinstance(expr, str) and persistence._is_unsafe_upload_js(expr):
                                        rt.log.warning(
                                            "Blocked CDP Runtime.evaluate with unsafe upload JS pattern: %s",
                                            expr[:200],
                                        )
                                        await pw_ws.send_str(rt.json.dumps({
                                            "id": req_id,
                                            "error": {
                                                "code": -32000,
                                                "message": (
                                                    "Refused: `new FileList(...)` and "
                                                    "`Object.defineProperty(input, 'files', ...)` "
                                                    "are blocked. FileList has no public constructor "
                                                    "and the defineProperty path bypasses framework "
                                                    "input/change events. Prefer the upload tool "
                                                    "(Playwright's set_input_files); a properly "
                                                    "wired DataTransfer flow is also acceptable."
                                                ),
                                            },
                                        }))
                                        continue

                                if is_browser_ws and method == "Page.enable":
                                    await pw_ws.send_str(rt.json.dumps({"id": req_id, "result": {}}))
                                    continue

                                if method == "Target.createTarget":
                                    params = payload.setdefault("params", {})
                                    data = rt.json.dumps(payload)

                                if method in {"Target.attachToTarget", "Target.activateTarget", "Target.closeTarget"}:
                                    target_id = payload.get("params", {}).get("targetId")
                                    if isinstance(req_id, int) and method == "Target.activateTarget" and target_id:
                                        request_targets[req_id] = target_id
                                    allowed = target_id in rt._session_target_ids.get(rt._active_session_id or "", set())
                                    if target_id and not allowed:
                                        await pw_ws.send_str(rt.json.dumps({
                                            "id": req_id,
                                            "error": {
                                                "code": -32001,
                                                "message": "Target belongs to another Autowser session",
                                            },
                                        }))
                                        rt.log.warning("Blocked browser-use access to non-session target %s", target_id)
                                        continue
                            except Exception as e:
                                rt.log.debug("Could not inspect CDP request: %s", e)

                            rt.log.debug("→ Chromium: %s", data)
                            await chrome_ws.send_str(data)
                        elif msg.type == rt.WSMsgType.BINARY:
                            rt.log.debug("→ Chromium: <binary %d bytes>", len(msg.data))
                            await chrome_ws.send_bytes(msg.data)
                        elif msg.type in (rt.WSMsgType.CLOSE, rt.WSMsgType.ERROR):
                            break
                    await chrome_ws.close()

                async def chrome_to_pw():
                    async for msg in chrome_ws:
                        if msg.type == rt.WSMsgType.TEXT:
                            # HOOK: inspect/modify Chromium→Playwright messages here
                            data = msg.data
                            try:
                                payload = rt.json.loads(data)
                                method = payload.get("method")
                                req_id = payload.get("id")

                                if isinstance(req_id, int) and req_id in boxmodel_nodes:
                                    bm_nid = boxmodel_nodes.pop(req_id)
                                    model = ((payload.get("result") or {}).get("model") or {})
                                    content = model.get("content") or []
                                    if len(content) >= 8:
                                        cx_f = (content[0] + content[2] + content[4] + content[6]) / 4
                                        cy_f = (content[1] + content[3] + content[5] + content[7]) / 4
                                        rt._click_coord_to_node[(int(cx_f), int(cy_f))] = bm_nid
                                        rt._click_coord_to_node[(round(cx_f), round(cy_f))] = bm_nid
                                        if len(rt._click_coord_to_node) > 200:
                                            rt._click_coord_to_node.pop(next(iter(rt._click_coord_to_node)), None)

                                if isinstance(req_id, int) and request_methods.get(req_id) == "Target.getTargets":
                                    infos = payload.get("result", {}).get("targetInfos")
                                    if isinstance(infos, list):
                                        payload["result"]["targetInfos"] = persistence._filter_targets_for_active_session(infos)
                                        data = rt.json.dumps(payload)

                                if isinstance(req_id, int) and request_methods.get(req_id) == "Target.createTarget":
                                    target_id = payload.get("result", {}).get("targetId")
                                    if target_id:
                                        persistence._remember_session_target(rt._active_session_id, target_id)
                                        data = rt.json.dumps(payload)

                                if isinstance(req_id, int) and request_methods.get(req_id) == "Target.activateTarget":
                                    target_id = request_targets.pop(req_id, None)
                                    if target_id and "error" not in payload:
                                        rt.asyncio.create_task(persistence._focus_frontend_on_target(target_id))

                                if method in {"Target.targetCreated", "Target.targetInfoChanged"}:
                                    info = payload.get("params", {}).get("targetInfo", {})
                                    if not persistence._target_is_allowed(info):
                                        rt.log.debug("Hiding non-session target from browser-use: %s", info.get("targetId"))
                                        continue
                                    data = rt.json.dumps(payload)

                                if method == "Target.targetDestroyed":
                                    target_id = payload.get("params", {}).get("targetId")
                                    allowed = target_id in rt._session_target_ids.get(rt._active_session_id or "", set())
                                    if not allowed:
                                        continue
                                    persistence._forget_session_target(target_id)
                                    data = rt.json.dumps(payload)
                            except Exception as e:
                                rt.log.debug("Could not inspect CDP response: %s", e)

                            rt.log.debug("← Chromium: %s", data)
                            await pw_ws.send_str(data)
                        elif msg.type == rt.WSMsgType.BINARY:
                            rt.log.debug("← Chromium: <binary %d bytes>", len(msg.data))
                            await pw_ws.send_bytes(msg.data)
                        elif msg.type in (rt.WSMsgType.CLOSE, rt.WSMsgType.ERROR):
                            break
                    await pw_ws.close()

                await rt.asyncio.gather(pw_to_chrome(), chrome_to_pw())

    except rt.aiohttp.ClientError as e:
        rt.log.error("Cannot connect to Chromium WS %s: %s", chrome_url, e)
        if not pw_ws.closed:
            await pw_ws.close(code=1011, message=b"Chromium unreachable")

    return pw_ws
