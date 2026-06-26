"""
CDP bridge + aiohttp frontend server.
Connects to Chromium via the relay on :9221 (Playwright → relay → Chromium).
Serves the frontend on :3000 and bridges user input/screencast over WebSocket.
"""

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web, WSMsgType
from playwright.async_api import async_playwright

RELAY_URL = "http://localhost:9121"
HTTP_PORT = 8080
STATIC_DIR = Path(__file__).parent / "public"

BUTTON_MAP = {0: "left", 1: "middle", 2: "right"}
MOUSE_TYPE_MAP = {
    "mousedown": "mousePressed",
    "mouseup": "mouseReleased",
    "mousemove": "mouseMoved",
    "wheel": "mouseWheel",
}

log = logging.getLogger("server")


class RemoteDesktopServer:
    def __init__(self):
        self._playwright = None
        self._browser = None
        self._page = None
        self._cdp = None
        self._ws_clients: set[web.WebSocketResponse] = set()
        self._chrome_viewport = {"width": 1280, "height": 720}

    # ------------------------------------------------------------------ startup

    async def start(self):
        self._playwright = await async_playwright().start()

        log.info("Connecting to Chromium via relay at %s ...", RELAY_URL)
        for attempt in range(1, 11):
            try:
                self._browser = await self._playwright.chromium.connect_over_cdp(
                    RELAY_URL, timeout=5000
                )
                break
            except Exception as e:
                if attempt == 10:
                    raise RuntimeError(
                        f"Cannot connect to Chromium relay at {RELAY_URL} after 10 attempts. "
                        "Make sure relay.py and Chromium are running."
                    ) from e
                log.warning("Attempt %d/10 failed (%s), retrying in 2s...", attempt, e)
                await asyncio.sleep(2)

        log.info("Connected to Chromium.")
        self._page = await self._get_or_create_page()

        self._cdp = await self._page.context.new_cdp_session(self._page)
        self._cdp.on("Page.screencastFrame", self._on_screencast_frame)

        self._page.on("framenavigated", self._on_frame_navigated)

        await self._cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 80, "everyNthFrame": 1},
        )
        log.info("Screencast started.")

    async def _get_or_create_page(self):
        try:
            ctx = self._browser.contexts[0]
            pages = ctx.pages
            if pages:
                return pages[0]
        except (IndexError, Exception):
            pass
        log.info("No existing page found — creating a new one.")
        return await self._browser.new_page()

    # ---------------------------------------------------------------- CDP events

    async def _on_screencast_frame(self, params: dict):
        session_id = params["sessionId"]
        # Ack immediately so Chromium keeps streaming
        await self._cdp.send("Page.screencastFrameAck", {"sessionId": session_id})

        meta = params.get("metadata", {})
        if meta.get("deviceWidth"):
            self._chrome_viewport = {
                "width": meta["deviceWidth"],
                "height": meta["deviceHeight"],
            }

        msg = json.dumps({"type": "frame", "data": params["data"], "metadata": meta})
        await self._broadcast(msg)

    async def _on_frame_navigated(self, frame):
        if frame == self._page.main_frame:
            try:
                title = await self._page.title()
            except Exception:
                title = ""
            await self._broadcast(
                json.dumps({"type": "info", "url": self._page.url, "title": title})
            )

    # --------------------------------------------------------------- WebSocket

    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        self._ws_clients.add(ws)
        log.info("Client connected (%d total)", len(self._ws_clients))

        try:
            title = await self._page.title()
        except Exception:
            title = ""
        await ws.send_str(
            json.dumps({"type": "info", "url": self._page.url, "title": title})
        )

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        await self._handle_client_msg(data)
                    except Exception as e:
                        log.warning("Bad client message: %s", e)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            self._ws_clients.discard(ws)
            log.info("Client disconnected (%d remaining)", len(self._ws_clients))

        return ws

    async def _broadcast(self, msg: str):
        dead = set()
        results = await asyncio.gather(
            *[ws.send_str(msg) for ws in list(self._ws_clients)],
            return_exceptions=True,
        )
        for ws, result in zip(list(self._ws_clients), results):
            if isinstance(result, Exception):
                dead.add(ws)
        self._ws_clients -= dead

    # ---------------------------------------------------------- input dispatch

    async def _handle_client_msg(self, msg: dict):
        t = msg.get("type")
        if t == "mouseEvent":
            await self._handle_mouse(msg)
        elif t == "keyEvent":
            await self._handle_key(msg)
        elif t == "navigate":
            await self._handle_navigate(msg)

    async def _handle_mouse(self, msg: dict):
        event_type = msg.get("eventType", "")
        cdp_type = MOUSE_TYPE_MAP.get(event_type)
        if not cdp_type:
            return

        # DOM button: 0=left, 1=middle, 2=right; "none" for moves with nothing held
        dom_button = msg.get("button", 0)
        button_str = BUTTON_MAP.get(dom_button, "none")
        if event_type == "mousemove" and not msg.get("buttons", 0):
            button_str = "none"

        params = {
            "type": cdp_type,
            "x": msg.get("x", 0),
            "y": msg.get("y", 0),
            "button": button_str,
            "buttons": msg.get("buttons", 0),
            "clickCount": msg.get("clickCount", 0 if event_type == "mousemove" else 1),
            "modifiers": msg.get("modifiers", 0),
        }

        if event_type == "wheel":
            params["deltaX"] = msg.get("deltaX", 0)
            params["deltaY"] = msg.get("deltaY", 0)

        await self._cdp.send("Input.dispatchMouseEvent", params)

    async def _handle_key(self, msg: dict):
        event_type = msg.get("eventType", "")
        if event_type == "keydown":
            cdp_type = "keyDown"
        elif event_type == "keyup":
            cdp_type = "keyUp"
        else:
            return

        key = msg.get("key", "")
        params = {
            "type": cdp_type,
            "key": key,
            "code": msg.get("code", ""),
            "windowsVirtualKeyCode": msg.get("keyCode", 0),
            "nativeVirtualKeyCode": msg.get("keyCode", 0),
            "modifiers": msg.get("modifiers", 0),
            "autoRepeat": msg.get("repeat", False),
            "isKeypad": msg.get("location", 0) == 3,
            "text": key if msg.get("isPrintable") else "",
            "unmodifiedText": key if msg.get("isPrintable") else "",
        }

        await self._cdp.send("Input.dispatchKeyEvent", params)

    async def _handle_navigate(self, msg: dict):
        url = msg.get("url", "").strip()
        if not url:
            return
        if not url.startswith(("http://", "https://", "file://")):
            url = "https://" + url
        try:
            await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)
        except Exception as e:
            log.warning("Navigation to %s failed: %s", url, e)


# ------------------------------------------------------------------ app setup

def build_app(server: RemoteDesktopServer) -> web.Application:
    app = web.Application()
    app.router.add_get("/ws", server.ws_handler)
    app.router.add_static("/", STATIC_DIR, show_index=True)
    return app


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [server] %(levelname)s %(message)s",
    )

    server = RemoteDesktopServer()
    await server.start()

    app = build_app(server)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", HTTP_PORT)
    await site.start()

    log.info("Frontend server listening on http://localhost:%d", HTTP_PORT)

    try:
        await asyncio.Event().wait()
    finally:
        if server._playwright:
            await server._playwright.stop()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
