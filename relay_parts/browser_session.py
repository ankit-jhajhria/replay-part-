from . import runtime as rt
from . import persistence as persistence
from . import agent as agent

# ── Playwright / screencast ────────────────────────────────────────────────────
async def start_playwright():
    rt._playwright_inst = await rt.async_playwright().start()

    rt.log.info("Connecting to Chromium directly for screencast …")
    for attempt in range(1, 11):
        try:
            rt._browser = await rt._playwright_inst.chromium.connect_over_cdp(
                rt.CHROMIUM_HTTP, timeout=5000
            )
            break
        except Exception as e:
            if attempt == 10:
                raise RuntimeError(f"Cannot connect to Chromium at {rt.CHROMIUM_HTTP}") from e
            rt.log.warning("Attempt %d/10 failed (%s), retrying in 2s …", attempt, e)
            await rt.asyncio.sleep(2)

    rt.log.info("Connected to Chromium.")
    try:
        ctx = rt._browser.contexts[0]
        rt._page = ctx.pages[0] if ctx.pages else await rt._browser.new_page()
    except (IndexError, Exception):
        rt._page = await rt._browser.new_page()

    await _bind_active_page(rt._page)
    await _ensure_active_session("Initial session")
    rt.log.info("Screencast started.")


async def _bind_active_page(page):
    if rt._cdp:
        try:
            await rt._cdp.send("Page.stopScreencast")
        except Exception:
            pass
        try:
            await rt._cdp.detach()
        except Exception:
            pass
    rt._page = page
    try:
        await rt._page.bring_to_front()
    except Exception:
        pass
    rt._cdp = await rt._page.context.new_cdp_session(rt._page)
    target_info = await persistence._target_info_for_page(rt._page)
    rt._active_browser_context = rt._page.context
    if rt._active_session_id:
        persistence._remember_session_target(
            rt._active_session_id,
            target_info.get("targetId"),
            rt._page.url,
            target_info.get("title", ""),
        )
    context_id = id(rt._page.context)
    if context_id not in rt._context_page_listener_ids:
        rt._page.context.on("page", _on_context_page)
        rt._context_page_listener_ids.add(context_id)
    rt._cdp.on("Page.screencastFrame", _on_screencast_frame)
    rt._cdp.on("Page.lifecycleEvent", _on_page_lifecycle_event)
    page_id = id(rt._page)
    if page_id not in rt._page_navigation_listener_ids:
        rt._page.on("framenavigated", _on_frame_navigated)
        rt._page_navigation_listener_ids.add(page_id)

    try:
        await rt._cdp.send("Page.setLifecycleEventsEnabled", {"enabled": True})
    except Exception as e:
        rt.log.debug("Page.setLifecycleEventsEnabled failed: %s", e)

    await rt._cdp.send("Page.startScreencast", {
        "format": "jpeg", "quality": 80, "everyNthFrame": 1
    })


async def _ensure_active_session(title: str = "Session") -> str:
    if rt._active_session_id:
        return rt._active_session_id
    try:
        page_title = await rt._page.title()
    except Exception:
        page_title = title
    rt._active_session_id = persistence._create_session_row(
        page_title or title,
        rt._page.url if rt._page else "about:blank",
        application_id=rt._active_application_id,
    )
    await persistence._register_session_page(rt._page, rt._active_session_id)
    persistence._record_event("session_created", "system", {"title": page_title or title, "url": rt._page.url if rt._page else ""})
    await persistence._broadcast_session()
    return rt._active_session_id


async def _create_new_browser_session():
    ctx = rt._active_browser_context or (rt._browser.contexts[0] if rt._browser.contexts else await rt._browser.new_context())
    page = await ctx.new_page()
    rt._active_session_id = None
    await _bind_active_page(page)
    rt._active_session_id = persistence._create_session_row("New session", page.url)
    await persistence._register_session_page(page, rt._active_session_id)
    rt._current_agent = None
    rt._current_agent_session_id = None
    persistence._record_event("session_created", "system", {"title": "New session", "url": page.url})
    await persistence._broadcast_session()
    await rt._broadcast(rt.json.dumps({"type": "info", "url": page.url, "title": "New session"}))
    await agent._agent_msg("system", f"New session {rt._active_session_id} opened in a fresh tab.")
    rt.log.info("New Autowser session %s opened in a fresh tab", rt._active_session_id)


async def _on_context_page(page):
    if page.context != rt._active_browser_context:
        return
    await persistence._register_session_page(page)
    persistence._record_event("tab_opened", "browser", {"url": page.url})


async def _stop_current_agent(reason: str):
    if rt._current_agent:
        try:
            rt._current_agent.stop()
        except Exception:
            pass
    if rt._agent_task and not rt._agent_task.done():
        rt._agent_task.cancel()
        try:
            await rt._agent_task
        except rt.asyncio.CancelledError:
            pass
    persistence._record_event("agent_stopped", "system", {"reason": reason})
    rt._current_agent = None
    rt._current_agent_session_id = None
    rt._agent_task = None


async def _on_screencast_frame(params: dict):
    try:
        await rt._cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
    except Exception:
        return
    meta = params.get("metadata", {})
    if meta.get("deviceWidth"):
        rt._chrome_viewport["width"]  = meta["deviceWidth"]
        rt._chrome_viewport["height"] = meta["deviceHeight"]
    rt._latest_screencast = {
        "data": params.get("data", ""),
        "metadata": meta,
        "ts": persistence._now(),
        "url": rt._page.url if rt._page else "",
        "media_type": "image/jpeg",
    }
    await rt._broadcast(rt.json.dumps({"type": "frame", "data": params["data"], "metadata": meta}))
    raw = params.get("data", "")
    if rt._frame_capture_dir is not None and raw:
        now = persistence._now()
        if now - rt._frame_capture_last_ts >= rt._FRAME_INTERVAL:
            rt._frame_capture_last_ts = now
            try:
                rt._frame_capture_dir.mkdir(parents=True, exist_ok=True)
                (rt._frame_capture_dir / f"{rt._frame_capture_count:05d}.jpg").write_bytes(rt.base64.b64decode(raw))
                rt._frame_capture_count += 1
            except Exception as e:
                rt.log.debug("Could not write screencast frame: %s", e)


async def _write_report_evidence_frame(label: str = "evidence"):
    if rt._frame_capture_dir is None:
        return
    shot = await persistence._capture_page_screenshot(rt._page, metadata={"label": label})
    raw = (shot or {}).get("data") or ""
    if not raw:
        return
    try:
        rt._frame_capture_dir.mkdir(parents=True, exist_ok=True)
        (rt._frame_capture_dir / f"{rt._frame_capture_count:05d}.jpg").write_bytes(rt.base64.b64decode(raw))
        rt._frame_capture_count += 1
        rt._frame_capture_last_ts = persistence._now()
    except Exception as e:
        rt.log.debug("Could not write evidence frame: %s", e)


async def _on_frame_navigated(frame):
    if frame == rt._page.main_frame:
        try:
            title = await rt._page.title()
        except Exception:
            title = ""
        persistence._record_event("url_change", "browser", {"url": rt._page.url, "title": title})
        await rt._broadcast(rt.json.dumps({"type": "info", "url": rt._page.url, "title": title}))


def _on_page_lifecycle_event(params: dict):
    name = params.get("name", "")
    if name in ("networkIdle", "networkAlmostIdle"):
        rt._last_network_idle_ts = persistence._now()
        rt.log.debug("Page lifecycle: %s (url=%s)", name, params.get("url", ""))


