from . import runtime as rt
from . import workflow_helpers as workflow_helpers
from . import browser_session as browser_session

# ── Session persistence ───────────────────────────────────────────────────────
def _ensure_column(db, table: str, column: str, ddl: str) -> None:
    cols = {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_db():
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                title TEXT,
                url TEXT,
                target_hint TEXT
            )
        """)
        _ensure_column(db, "sessions", "application_id", "application_id TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sessions_application_id ON sessions(application_id)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                ts REAL NOT NULL,
                actor TEXT NOT NULL,
                type TEXT NOT NULL,
                url TEXT,
                details TEXT,
                FOREIGN KEY(session_id) REFERENCES sessions(id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS session_tabs (
                target_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                url TEXT,
                title TEXT,
                FOREIGN KEY(session_id) REFERENCES sessions(id)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS action_screencasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                session_id TEXT,
                ts REAL NOT NULL,
                role TEXT NOT NULL,
                url TEXT,
                media_type TEXT NOT NULL,
                data TEXT NOT NULL,
                metadata TEXT,
                FOREIGN KEY(event_id) REFERENCES events(id),
                FOREIGN KEY(session_id) REFERENCES sessions(id)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_action_screencasts_event_role
            ON action_screencasts(event_id, role)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS templates (
                country TEXT PRIMARY KEY,
                workflow_filename TEXT NOT NULL,
                fields_schema_json TEXT NOT NULL,
                deployed_at REAL NOT NULL,
                deployed_from_session TEXT
            )
        """)


def _now() -> float:
    return rt.time.time()


# Patterns the recovery agent has historically used to set file inputs by hand. We block
# only patterns that are structurally broken in browsers — `new FileList(...)` throws (no
# public constructor), and `Object.defineProperty(..., 'files', ...)` is a defineProperty
# bypass that won't fire input/change events. A correctly-wired DataTransfer flow
# (`const dt = new DataTransfer(); dt.items.add(file); input.files = dt.files;`) is the
# legitimate JS-side upload pattern and is **not** blocked — the recovery prompt steers
# agents toward the upload tool, but doesn't strictly forbid valid DataTransfer use.
_UNSAFE_UPLOAD_JS_PATTERNS = [
    rt.re.compile(r"\bnew\s+FileList\s*\("),
    rt.re.compile(r"\.files\s*=\s*[^;]*\bnew\s+FileList\b"),
    rt.re.compile(r"Object\.defineProperty\s*\([^,]+,\s*['\"]files['\"]"),
]


def _is_unsafe_upload_js(expr: str) -> bool:
    if not expr:
        return False
    for pattern in _UNSAFE_UPLOAD_JS_PATTERNS:
        if pattern.search(expr):
            return True
    return False


def _safe_json(value) -> str:
    return rt.json.dumps(value, ensure_ascii=True, default=str)


def _copy_latest_screencast() -> dict | None:
    if not rt._latest_screencast or not rt._latest_screencast.get("data"):
        return None
    return {
        "data": rt._latest_screencast.get("data", ""),
        "metadata": dict(rt._latest_screencast.get("metadata") or {}),
        "ts": rt._latest_screencast.get("ts") or _now(),
        "url": rt._latest_screencast.get("url", ""),
        "media_type": rt._latest_screencast.get("media_type", "image/jpeg"),
    }


async def _capture_page_screenshot(page=None, *, metadata: dict | None = None) -> dict | None:
    page = page or rt._page
    if not page:
        return _copy_latest_screencast()
    try:
        raw = await rt.asyncio.wait_for(
            page.screenshot(type="jpeg", quality=80, full_page=False, timeout=5000),
            timeout=8,
        )
        rt._screenshot_consecutive_timeouts = 0
        return {
            "data": rt.base64.b64encode(raw).decode("ascii"),
            "metadata": metadata or {},
            "ts": _now(),
            "url": page.url if page else "",
            "media_type": "image/jpeg",
        }
    except Exception as e:
        rt._screenshot_consecutive_timeouts += 1
        if rt._screenshot_consecutive_timeouts == 1:
            rt.log.warning("Screenshot capture failed (will suppress further until resolved): %s", e)
        else:
            rt.log.debug("Screenshot capture failed (%d consecutive): %s", rt._screenshot_consecutive_timeouts, e)
        if rt._screenshot_consecutive_timeouts >= 3:
            rt.log.warning("3 consecutive screenshot timeouts — triggering browser session restart")
            rt._screenshot_consecutive_timeouts = 0
            rt.asyncio.get_event_loop().create_task(browser_session._create_new_browser_session())
        shot = _copy_latest_screencast()
        if shot and metadata:
            shot["metadata"] = {**(shot.get("metadata") or {}), **metadata}
        return shot


def _store_action_screencast(db, event_id: int, session_id: str | None, role: str, screenshot: dict | None) -> int | None:
    if not screenshot or not screenshot.get("data"):
        return None
    cursor = db.execute(
        """
        INSERT INTO action_screencasts(event_id, session_id, ts, role, url, media_type, data, metadata)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            session_id,
            screenshot.get("ts") or _now(),
            role,
            screenshot.get("url") or "",
            screenshot.get("media_type") or "image/jpeg",
            screenshot["data"],
            _safe_json(screenshot.get("metadata") or {}),
        ),
    )
    return int(cursor.lastrowid)


def _event_screencast_id(event_id: int | None, role: str = "before") -> int | None:
    if not event_id:
        return None
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        row = db.execute(
            """
            SELECT id FROM action_screencasts
            WHERE event_id = ? AND role = ?
            ORDER BY id ASC
            LIMIT 1
            """,
            (event_id, role),
        ).fetchone()
    return int(row[0]) if row else None


def _read_action_screencast(screencast_id: int | None) -> dict | None:
    if not screencast_id:
        return None
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        row = db.execute(
            """
            SELECT id, ts, role, url, media_type, data, metadata
            FROM action_screencasts
            WHERE id = ?
            """,
            (screencast_id,),
        ).fetchone()
    if not row:
        return None
    sid, ts, role, url, media_type, data, metadata_json = row
    try:
        metadata = rt.json.loads(metadata_json or "{}")
    except rt.json.JSONDecodeError:
        metadata = {}
    return {
        "id": sid,
        "ts": ts,
        "role": role,
        "url": url,
        "media_type": media_type or "image/jpeg",
        "data": data,
        "metadata": metadata,
    }


def _record_event(event_type: str, actor: str = "system", details=None, session_id: str | None = None, screencast_before: dict | None = None) -> int:
    sid = session_id or rt._active_session_id
    url = ""
    try:
        url = rt._page.url if rt._page else ""
    except Exception:
        pass
    details = details or {}
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        cursor = db.execute(
            "INSERT INTO events(session_id, ts, actor, type, url, details) VALUES (?, ?, ?, ?, ?, ?)",
            (sid, _now(), actor, event_type, url, _safe_json(details)),
        )
        event_id = int(cursor.lastrowid)
        image_id = _store_action_screencast(db, event_id, sid, "before", screencast_before)
        if image_id:
            details = dict(details)
            details["screencast_before_id"] = image_id
            db.execute(
                "UPDATE events SET details = ? WHERE id = ?",
                (_safe_json(details), event_id),
            )
        if sid:
            db.execute(
                "UPDATE sessions SET updated_at = ?, url = COALESCE(?, url) WHERE id = ?",
                (_now(), url or None, sid),
            )
    if rt._is_recording and event_type not in {"workflow_record_start", "workflow_record_stop"}:
        try:
            workflow_helpers._schedule_workflow_snapshot(event_type)
        except Exception:
            pass
    return event_id


def _telemetry_active() -> bool:
    return rt._current_step_telemetry is not None


def _telemetry_set(field: str, value) -> None:
    if rt._current_step_telemetry is None:
        return
    rt._current_step_telemetry[field] = value


def _telemetry_append(field: str, value) -> None:
    if rt._current_step_telemetry is None:
        return
    rt._current_step_telemetry.setdefault(field, []).append(value)


def _telemetry_phase(name: str, ms: float) -> None:
    if rt._current_step_telemetry is None:
        return
    rt._current_step_telemetry.setdefault("latency_ms", {})[name] = round(ms, 1)


def _telemetry_add_tokens(usage: dict | None) -> None:
    if rt._current_step_telemetry is None or not usage:
        return
    accum = rt._current_step_telemetry.setdefault(
        "token_cost",
        {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0, "cost": 0.0},
    )
    accum["prompt_tokens"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    accum["completion_tokens"] += int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    accum["total_tokens"] += int(usage.get("total_tokens") or 0)
    accum["calls"] += int(usage.get("calls") or 1)
    cost = usage.get("cost") or usage.get("total_cost")
    if cost:
        accum["cost"] += float(cost)


def _record_step_outcome(payload: dict) -> int | None:
    try:
        return _record_event("replay_step_outcome", "system", payload)
    except Exception as e:
        rt.log.debug("Failed to record step outcome: %s", e)
        return None


def _read_events(session_id: str, start_ts: float | None = None, end_ts: float | None = None) -> list[dict]:
    clauses = ["session_id = ?"]
    params: list = [session_id]
    if start_ts is not None:
        clauses.append("ts >= ?")
        params.append(start_ts)
    if end_ts is not None:
        clauses.append("ts <= ?")
        params.append(end_ts)
    sql = f"""
        SELECT id, ts, actor, type, url, details
        FROM events
        WHERE {' AND '.join(clauses)}
        ORDER BY id ASC
    """
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        rows = db.execute(sql, params).fetchall()
    events = []
    for event_id, ts, actor, event_type, url, details_json in rows:
        try:
            details = rt.json.loads(details_json or "{}")
        except rt.json.JSONDecodeError:
            details = {}
        events.append({
            "id": event_id,
            "ts": ts,
            "actor": actor,
            "type": event_type,
            "url": url,
            "details": details,
        })
    return events


def _create_session_row(title: str = "", url: str = "about:blank", target_hint: str = "", application_id: str | None = None) -> str:
    session_id = rt.uuid.uuid4().hex[:12]
    ts = _now()
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        db.execute(
            "INSERT INTO sessions(id, created_at, updated_at, title, url, target_hint, application_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, ts, ts, title, url, target_hint, application_id),
        )
    return session_id


def _session_for_application(application_id: str) -> dict | None:
    if not application_id:
        return None
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        row = db.execute(
            "SELECT id, created_at, updated_at, title, url FROM sessions WHERE application_id = ? ORDER BY created_at DESC LIMIT 1",
            (application_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "session_id": row[0],
        "created_at": row[1],
        "updated_at": row[2],
        "title": row[3] or "",
        "url": row[4] or "",
    }


def _remember_session_target(session_id: str | None, target_id: str | None, url: str = "", title: str = ""):
    if not session_id or not target_id:
        return
    rt._session_target_ids.setdefault(session_id, set()).add(target_id)
    rt._target_session_ids[target_id] = session_id
    ts = _now()
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        db.execute(
            """
            INSERT INTO session_tabs(target_id, session_id, created_at, updated_at, url, title)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(target_id) DO UPDATE SET
                session_id = excluded.session_id,
                updated_at = excluded.updated_at,
                url = COALESCE(excluded.url, session_tabs.url),
                title = COALESCE(excluded.title, session_tabs.title)
            """,
            (target_id, session_id, ts, ts, url or None, title or None),
        )


def _forget_session_target(target_id: str | None):
    if not target_id:
        return
    session_id = rt._target_session_ids.pop(target_id, None)
    if session_id and session_id in rt._session_target_ids:
        rt._session_target_ids[session_id].discard(target_id)


async def _target_info_for_page(page) -> dict:
    cdp = None
    try:
        cdp = await page.context.new_cdp_session(page)
        info = await cdp.send("Target.getTargetInfo")
        return info.get("targetInfo", {})
    except Exception as e:
        rt.log.debug("Could not read target info for page: %s", e)
        return {}
    finally:
        if cdp:
            try:
                await cdp.detach()
            except Exception:
                pass


async def _register_session_page(page, session_id: str | None = None):
    sid = session_id or rt._active_session_id
    if not sid:
        return
    info = await _target_info_for_page(page)
    target_id = info.get("targetId")
    _remember_session_target(sid, target_id, getattr(page, "url", ""), info.get("title", ""))
    if target_id:
        rt.log.info("Session %s owns tab target %s (%s)", sid, target_id, getattr(page, "url", ""))


def _target_is_allowed(target_info: dict) -> bool:
    if not rt._active_session_id:
        return True
    target_id = target_info.get("targetId") or target_info.get("id")
    target_type = target_info.get("type")
    opener_id = target_info.get("openerId")

    if target_type and target_type not in {"page", "iframe"}:
        return True
    if target_id in rt._session_target_ids.get(rt._active_session_id, set()):
        return True
    if opener_id in rt._session_target_ids.get(rt._active_session_id, set()):
        if target_id:
            _remember_session_target(
                rt._active_session_id,
                target_id,
                target_info.get("url", ""),
                target_info.get("title", ""),
            )
        return True
    return False


def _filter_targets_for_active_session(targets: list[dict]) -> list[dict]:
    if not rt._active_session_id:
        return targets
    return [target for target in targets if _target_is_allowed(target)]


async def _page_for_target_id(target_id: str | None, timeout_ms: int = 2500):
    if not target_id or not rt._browser:
        return None

    deadline = rt.time.time() + (timeout_ms / 1000)
    while True:
        for ctx in rt._browser.contexts:
            for page in ctx.pages:
                info = await _target_info_for_page(page)
                if info.get("targetId") == target_id:
                    return page
        if rt.time.time() >= deadline:
            return None
        await rt.asyncio.sleep(0.1)


async def _focus_frontend_on_target(target_id: str | None, reason: str = "agent_focus"):
    try:
        if not target_id:
            return
        if target_id not in rt._session_target_ids.get(rt._active_session_id or "", set()):
            return

        page = await _page_for_target_id(target_id)
        if not page:
            rt.log.debug("Could not focus frontend on target %s: page not found", target_id)
            return

        try:
            current_info = await _target_info_for_page(rt._page) if rt._page else {}
            if current_info.get("targetId") == target_id:
                return
        except Exception:
            pass

        await browser_session._bind_active_page(page)
        await _register_session_page(page)
        try:
            title = await page.title()
        except Exception:
            title = ""
        await rt._broadcast(rt.json.dumps({
            "type": "info",
            "url": page.url,
            "title": title,
            "target_id": target_id,
            "reason": reason,
        }))
        rt.log.info("Frontend focus followed agent target %s (%s)", target_id, page.url)
    except Exception as e:
        rt.log.warning("Could not focus frontend on agent target %s: %s", target_id, e)


def _recent_human_summary(session_id: str | None, limit: int = 12) -> str:
    if not session_id:
        return "No active session has been recorded yet."
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        rows = db.execute(
            """
            SELECT type, url, details
            FROM events
            WHERE session_id = ? AND actor = 'human' AND type != 'user_instruction'
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
    if not rows:
        return "No human actions were recorded during the pause."

    lines = []
    for event_type, url, details_json in reversed(rows):
        try:
            details = rt.json.loads(details_json or "{}")
        except rt.json.JSONDecodeError:
            details = {}
        if event_type == "navigate":
            lines.append(f"- navigated to {details.get('url') or url}")
        elif event_type == "mouse":
            lines.append(f"- {details.get('eventType', 'mouse')} at ({details.get('x')}, {details.get('y')})")
        elif event_type == "key":
            key = details.get("key", "")
            lines.append(f"- pressed {key!r}")
        else:
            lines.append(f"- {event_type}: {details}")
    return "\n".join(lines)


async def _broadcast_session():
    await rt._broadcast(rt.json.dumps({"type": "session", "session_id": rt._active_session_id, "application_id": rt._active_application_id}))

