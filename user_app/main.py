"""User-facing FastAPI service.

Run with: ./venv/bin/uvicorn user_app.main:app --host 0.0.0.0 --port 9122
or via launch.sh which starts it alongside the relay.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import db
from .routes import applications

app = FastAPI(title="Autowser user app", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(applications.router)


@app.on_event("startup")
async def _startup() -> None:
    db.init_db()


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok"}


_PUBLIC_DIR = Path(__file__).parent / "public"
if _PUBLIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_PUBLIC_DIR), html=True), name="public")
