"""SQLite store for user-facing application state.

Lives in its own file (user_app.db) so user state can be wiped without losing
relay session/event history, and vice-versa.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).parent / "user_app.db"
UPLOADS_DIR = Path(__file__).parent / "uploads"


def init_db() -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id TEXT PRIMARY KEY,
                country TEXT NOT NULL,
                status TEXT NOT NULL,
                fields_json TEXT NOT NULL DEFAULT '{}',
                extracted_json TEXT NOT NULL DEFAULT '{}',
                passport_path TEXT,
                photo_path TEXT,
                relay_session_id TEXT,
                error_message TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_applications_country ON applications(country)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status)")


def _now() -> float:
    return time.time()


def new_application_id() -> str:
    return "app_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]


def _row_to_dict(row: sqlite3.Row | tuple) -> dict[str, Any]:
    keys = ["id", "country", "status", "fields_json", "extracted_json",
            "passport_path", "photo_path", "relay_session_id", "error_message",
            "created_at", "updated_at"]
    data = dict(zip(keys, row))
    for jkey in ("fields_json", "extracted_json"):
        try:
            data[jkey.removesuffix("_json")] = json.loads(data.pop(jkey) or "{}")
        except json.JSONDecodeError:
            data[jkey.removesuffix("_json")] = {}
    return data


def create_application(country: str) -> dict[str, Any]:
    app_id = new_application_id()
    ts = _now()
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            """
            INSERT INTO applications(id, country, status, fields_json, extracted_json,
                                     created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (app_id, country.lower(), "draft", "{}", "{}", ts, ts),
        )
    return get_application(app_id)


def get_application(app_id: str) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as db:
        row = db.execute(
            """
            SELECT id, country, status, fields_json, extracted_json,
                   passport_path, photo_path, relay_session_id, error_message,
                   created_at, updated_at
            FROM applications WHERE id = ?
            """,
            (app_id,),
        ).fetchone()
    return _row_to_dict(row) if row else None


def list_applications(limit: int = 100) -> list[dict[str, Any]]:
    with sqlite3.connect(DB_PATH) as db:
        rows = db.execute(
            """
            SELECT id, country, status, fields_json, extracted_json,
                   passport_path, photo_path, relay_session_id, error_message,
                   created_at, updated_at
            FROM applications ORDER BY created_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def update_application(app_id: str, **updates: Any) -> dict[str, Any] | None:
    if not updates:
        return get_application(app_id)
    columns = []
    params: list[Any] = []
    for col, val in updates.items():
        if col in {"fields", "extracted"}:
            col = col + "_json"
            val = json.dumps(val, ensure_ascii=False)
        columns.append(f"{col} = ?")
        params.append(val)
    columns.append("updated_at = ?")
    params.append(_now())
    params.append(app_id)
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            f"UPDATE applications SET {', '.join(columns)} WHERE id = ?",
            params,
        )
    return get_application(app_id)
