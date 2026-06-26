# Chrome CDP Remote Desktop — Plan

## Architecture

```
Frontend (:3000) <──WS──> server.py <──Playwright──> relay.py (:9221) <──WS──> Chromium (:9222)
                                                           ↑
                                              intercept/modify CDP here (future)
```

**Startup order**: Chromium → relay.py → server.py → open localhost:3000

## File Structure

```
/home/user/autowser_2/
  relay.py           # CDP WebSocket relay (transparent proxy between Playwright and Chromium)
  server.py          # CDP bridge + aiohttp frontend server
  requirements.txt
  public/
    index.html       # Frontend SPA
```

---

## relay.py — CDP WebSocket Relay

Listens on port 9221, pretends to be Chromium, forwards everything to the real Chromium at 9222.

### HTTP proxy (bootstrap requests from Playwright)

Playwright calls `GET /json/version` and `GET /json` before connecting WebSocket. The relay proxies these to Chromium and **rewrites all `webSocketDebuggerUrl` fields** so Playwright connects back to the relay.

**URL rewriting**: Parse the URL and replace the port component, not raw string replacement — Chromium may return `127.0.0.1`, `localhost`, or IPv6 depending on context:
```python
from urllib.parse import urlparse, urlunparse

def rewrite_ws_url(url: str) -> str:
    parsed = urlparse(url)
    new_netloc = parsed.hostname + ":9221"
    return urlunparse(parsed._replace(netloc=new_netloc))
```
Apply to every `webSocketDebuggerUrl` and `devtoolsFrontendUrl` field in `/json` responses.

Routes: `GET /json`, `/json/version`, `/json/list`, `/json/{tail:.*}`

### WebSocket relay handler

When Playwright connects to `ws://localhost:9221/<path>`:
1. Open `ws://localhost:9222/<path>` to the real Chromium
2. Run two concurrent tasks: `playwright→chromium` and `chromium→playwright`
3. Each reads from one side and writes to the other
4. **Hook points** for future inspection/modification are clearly marked in both directions

### Broadcast behavior

All broadcasts use `asyncio.gather(..., return_exceptions=True)` — a stalled or dead client never blocks delivery to healthy ones. Dead clients (those that raise on send) are removed from the client set immediately.

### Running

```bash
python relay.py
```

---

## server.py — CDP Bridge + Frontend Server

### Class `RemoteDesktopServer`

State: `playwright`, `browser`, `page`, `cdp_session`, `ws_clients: set`, `chrome_viewport: dict`

### Startup

1. `playwright = await async_playwright().start()`
2. `browser = await playwright.chromium.connect_over_cdp("http://localhost:9221")` — connects to **relay**; retry 10× with 2s delay
3. **Page selection**: try `browser.contexts[0].pages[0]`; if no contexts or no pages, create a new page via `browser.new_page()`. Handle `IndexError` gracefully.
4. `cdp_session = await page.context.new_cdp_session(page)`
5. `cdp_session.on("Page.screencastFrame", on_screencast_frame)`
6. `await cdp_session.send("Page.startScreencast", { "format": "jpeg", "quality": 80, "everyNthFrame": 1 })`
7. Register `page.on("framenavigated", on_frame_navigated)` to catch all navigation (clicks, redirects, JS routing)

### Screencast frame handler

- Immediately send `Page.screencastFrameAck` with `sessionId` — must happen before processing to keep stream flowing
- Update `chrome_viewport` from `metadata["deviceWidth/Height"]`
- Broadcast `{ "type": "frame", "data": <base64 JPEG>, "metadata": {...} }` to all `ws_clients`; remove dead clients on send failure

### Navigation handler (`on_frame_navigated`)

Fires on any navigation — clicks, redirects, history changes, JS `pushState`. Broadcasts updated info:
```python
async def on_frame_navigated(frame):
    if frame == page.main_frame:
        await broadcast({ "type": "info", "url": page.url, "title": await page.title() })
```

### Frontend WebSocket handler

Register client, send initial `info`, then route incoming JSON messages:

| `type` | `eventType` | CDP method | key params |
|--------|-------------|------------|------------|
| `mouseEvent` | `mousedown` | `Input.dispatchMouseEvent` | `type:"mousePressed"`, x, y, button, clickCount, modifiers |
| `mouseEvent` | `mouseup` | `Input.dispatchMouseEvent` | `type:"mouseReleased"` |
| `mouseEvent` | `mousemove` | `Input.dispatchMouseEvent` | `type:"mouseMoved"`, buttons bitmask |
| `mouseEvent` | `wheel` | `Input.dispatchMouseEvent` | `type:"mouseWheel"`, deltaX, deltaY |
| `keyEvent` | `keydown` | `Input.dispatchKeyEvent` | see keyboard section below |
| `keyEvent` | `keyup` | `Input.dispatchKeyEvent` | `type:"keyUp"`, key, code, modifiers |
| `navigate` | — | `page.goto(url)` | prepend `https://` if no scheme |

**Mouse button mapping** (DOM → CDP):
- DOM `event.button`: `0=left`, `1=middle`, `2=right`
- CDP `button` string: `"left"`, `"middle"`, `"right"`, `"none"` (for moves with no button held)
- Map: `{ 0: "left", 1: "middle", 2: "right" }`; mousemove with no button → `"none"`

**CDP modifier bitmask**: `Alt=1, Ctrl=2, Meta=4, Shift=8`

### Keyboard event dispatch

CDP needs `key`, `code`, `windowsVirtualKeyCode`, `text`, and `unmodifiedText` for reliable behavior. The frontend sends all of these; the server passes them through unchanged.

For `keyDown` on a printable character, also send a `char` event:
```python
await cdp_session.send("Input.dispatchKeyEvent", { "type": "keyDown", **key_params })
if is_printable:
    await cdp_session.send("Input.dispatchKeyEvent", { "type": "char", "text": key_params["key"], **key_params })
```

Special keys with no `text` (Enter, Backspace, Tab, Escape, arrows, F-keys) send only `keyDown`/`keyUp` — no `char` event.

### aiohttp app

- `GET /ws` → frontend WebSocket handler
- Static files → serve `public/`
- Listen on `0.0.0.0:3000`

---

## public/index.html — Frontend SPA

### Layout

```
┌─────────────────────────────────┐
│  [URL bar input]    [status]    │  ← #toolbar (~40px)
├─────────────────────────────────┤
│                                 │
│   <canvas id="screen">         │  ← aspect-ratio-fitted, centered
│   <div id="inputOverlay">      │  ← transparent, on top, tabindex=0
│                                 │
└─────────────────────────────────┘
```

### Canvas sizing

- Canvas internal resolution = Chromium viewport (`deviceWidth × deviceHeight` from frame metadata)
- CSS display size = largest box fitting the wrapper that preserves Chromium's aspect ratio
- `#inputOverlay` absolutely positioned to exactly match canvas CSS bounds
- Recalculate on `window.resize` and when viewport dimensions first arrive

### Coordinate mapping (client → Chromium)

```js
chromeX = (clientX - rect.left) * (chromeWidth  / rect.width)
chromeY = (clientY - rect.top)  * (chromeHeight / rect.height)
```

### Frame rendering

- `img.src = "data:image/jpeg;base64," + data` → `img.onload` → `requestAnimationFrame(() => ctx.drawImage(...))`
- `frameQueued` boolean prevents stacking rAF callbacks

### Input events (on `#inputOverlay`)

- `mousedown/up/move/wheel` → scale coords → send `mouseEvent`
- Button: DOM `event.button` sent as-is (`0=left, 1=middle, 2=right`); server does the mapping
- `mouseButtonsHeld` bitmask for drag (tracks which buttons are pressed)
- `contextmenu` → `preventDefault()`
- `wheel` → `preventDefault()`, send `deltaX`/`deltaY`

### Keyboard events

Send the full set of fields needed by CDP:
```js
{
  type: "keyEvent",
  eventType: "keydown" | "keyup",
  key:    e.key,          // "a", "Enter", "ArrowUp", etc.
  code:   e.code,         // "KeyA", "Enter", "ArrowUp"
  keyCode: e.keyCode,     // windowsVirtualKeyCode
  modifiers,              // bitmask
  repeat: e.repeat,
  isPrintable: e.key.length === 1 && !e.ctrlKey && !e.metaKey
}
```

Modifier bitmask (computed frontend): `(alt?1:0)|(ctrl?2:0)|(meta?4:0)|(shift?8:0)`

All key events call `e.preventDefault()` on the overlay. URL bar keystrokes call `e.stopPropagation()` to avoid reaching the overlay.

### WebSocket

- Connect to `ws://${location.host}/ws`
- `type:"info"` → update URL bar + `document.title` (receives on any navigation, not just explicit URL-bar nav)
- Auto-reconnect after 3s on close

---

## requirements.txt

```
playwright>=1.40.0
aiohttp>=3.9.0
websockets>=12.0
```

---

## Setup & Startup

```bash
# 1. Install
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
playwright install chromium

# 2. Start Chromium (separate terminal)
chromium-browser --remote-debugging-port=9222 --no-sandbox

# 3. Start relay (separate terminal)
python relay.py

# 4. Start main server (separate terminal)
python server.py

# 5. Open browser
xdg-open http://localhost:3000
```

---

## Verification Checklist

- Chromium screen renders live in the canvas
- Clicking links navigates Chromium (left mouse button works, not "none")
- Typing works in Chromium text fields (printable keys, Enter, Backspace, arrows all function)
- URL bar in the webpage updates on click-driven navigation and redirects (not just explicit nav)
- Mouse wheel scrolls the Chromium page
- Drag to select text works
- URL bar sends Chromium to a new page
- Canvas re-fits correctly on browser window resize
- Frontend auto-reconnects when server restarts
- Relay logs confirm CDP traffic is passing through it (not bypassing)
- One slow/stalled client does not delay frame delivery to other clients
