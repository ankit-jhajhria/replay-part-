"""User-facing application endpoints.

Application lifecycle:
    draft -> uploaded -> extracting -> review -> submitted -> running -> done|failed
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .. import db, extractor, relay_client
from ..schemas import (
    ApplicationOut,
    CreateApplicationRequest,
    SubmitRequest,
    UpdateFieldsRequest,
)

router = APIRouter(prefix="/api/applications", tags=["applications"])


# Placeholders the passport can never supply — they must be collected from the
# user via the SPA's review form. Keyed by country so each template can declare
# its own user-only fields. Anything listed here is filtered out of the schema
# we hand to Gemini, so the model isn't tempted to hallucinate a value.
USER_ONLY_PLACEHOLDERS = {
    "vietnam": {
        # Emergency contact — passport has nothing about who to call in an emergency.
        "FULL_NAME",
        "RELATIONSHIP",
        "TELEPHONE_NUMBER_2",
        "CURRENT_RESIDENTIAL_ADDRESS",
    },
}


def _to_out(app: dict[str, Any], live: dict[str, Any] | None = None) -> ApplicationOut:
    return ApplicationOut(**{**app, "live_status": live})


def _require(app_id: str) -> dict[str, Any]:
    app = db.get_application(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail=f"application {app_id} not found")
    return app


@router.get("")
async def list_applications() -> dict[str, list[ApplicationOut]]:
    return {"applications": [_to_out(a) for a in db.list_applications()]}


@router.post("", status_code=201)
async def create_application(req: CreateApplicationRequest) -> ApplicationOut:
    app = db.create_application(req.country)
    return _to_out(app)


@router.get("/{app_id}")
async def get_application(app_id: str) -> ApplicationOut:
    app = _require(app_id)
    live = None
    if app["status"] in {"submitted", "running"}:
        try:
            live = await relay_client.get_status(app_id)
        except relay_client.RelayError:
            live = None
        if live and live.get("session") and not app.get("relay_session_id"):
            db.update_application(app_id, relay_session_id=live["session"]["session_id"])
            app = _require(app_id)
        if live and (live.get("status") or {}).get("state") == "complete":
            db.update_application(app_id, status="done")
            app = _require(app_id)
        elif live and (live.get("status") or {}).get("state") == "failed":
            err = (live.get("status") or {}).get("message") or "replay failed"
            db.update_application(app_id, status="failed", error_message=err)
            app = _require(app_id)
    return _to_out(app, live)


def _file_placeholder_for_kind(fields_schema: list[dict[str, Any]], kind: str) -> str | None:
    """Find the workflow placeholder that expects the uploaded file of `kind`.

    Heuristic match on placeholder name keywords. Returns the matched
    placeholder name, or None if nothing maps cleanly.
    """
    keywords = {
        "passport": ("passport", "hochieu", "hoChieu"),
        "photo": ("photo", "portrait", "anhmat", "anhMat"),
    }.get(kind, ())
    for f in fields_schema:
        if f.get("type") != "file":
            continue
        name = f.get("name", "")
        if any(kw.lower() in name.lower() for kw in keywords):
            return name
    return None


@router.post("/{app_id}/uploads")
async def upload_files(
    app_id: str,
    passport: UploadFile | None = File(default=None),
    photo: UploadFile | None = File(default=None),
) -> ApplicationOut:
    app = _require(app_id)
    if not passport and not photo:
        raise HTTPException(status_code=400, detail="provide at least one of passport, photo")
    app_dir = db.UPLOADS_DIR / app_id
    app_dir.mkdir(parents=True, exist_ok=True)
    updates: dict[str, Any] = {"status": "uploaded"}
    # Look up the deployed template so we can also seed the corresponding
    # file-type placeholders in the app's fields dict. This way submit can pass
    # the uploaded paths through to _apply_workflow_params without the SPA
    # having to know the placeholder names.
    file_placeholders: dict[str, str] = {}
    try:
        template = await relay_client.get_template(app["country"])
        fields_schema = template.get("fields_schema") or []
    except relay_client.RelayError:
        fields_schema = []
    new_fields = dict(app.get("fields") or {})
    for kind, file in (("passport", passport), ("photo", photo)):
        if file is None:
            continue
        suffix = Path(file.filename or kind).suffix or ""
        dest = app_dir / f"{kind}{suffix}"
        contents = await file.read()
        dest.write_bytes(contents)
        updates[f"{kind}_path"] = str(dest.resolve())
        ph_name = _file_placeholder_for_kind(fields_schema, kind)
        if ph_name:
            new_fields[ph_name] = str(dest.resolve())
            file_placeholders[kind] = ph_name
    if file_placeholders:
        updates["fields"] = new_fields
    app = db.update_application(app_id, **updates)
    return _to_out(app)


@router.post("/{app_id}/extract")
async def extract_passport(app_id: str) -> ApplicationOut:
    app = _require(app_id)
    if not app.get("passport_path"):
        raise HTTPException(status_code=400, detail="upload passport before extracting")
    try:
        template = await relay_client.get_template(app["country"])
    except relay_client.RelayError as e:
        raise HTTPException(status_code=e.status, detail=f"no deployed template for country {app['country']}: {e}")
    fields_schema = template.get("fields_schema") or []
    if not fields_schema:
        raise HTTPException(
            status_code=409,
            detail=f"template for {app['country']} has empty fields_schema; re-deploy with placeholders",
        )
    db.update_application(app_id, status="extracting")
    passport_path = Path(app["passport_path"])
    if not passport_path.exists():
        db.update_application(app_id, status="failed", error_message="passport file missing on disk")
        raise HTTPException(status_code=500, detail="passport file missing on disk")
    mime_type = "image/jpeg"
    suffix = passport_path.suffix.lower()
    if suffix == ".png":
        mime_type = "image/png"
    elif suffix == ".pdf":
        mime_type = "application/pdf"
    elif suffix == ".webp":
        mime_type = "image/webp"
    # Gemini doesn't extract file paths — strip file-type placeholders before
    # building the prompt so the model only sees fields it can actually fill.
    # Also strip user-only placeholders (emergency contact, etc.) so Gemini
    # doesn't hallucinate values for fields the passport can't supply.
    user_only = USER_ONLY_PLACEHOLDERS.get(app["country"], set())
    extractable_schema = [
        f for f in fields_schema
        if f.get("type") != "file" and f.get("name") not in user_only
    ]
    try:
        extracted = extractor.extract_passport(
            passport_path.read_bytes(),
            mime_type=mime_type,
            fields_schema=extractable_schema,
        )
    except RuntimeError as e:
        db.update_application(app_id, status="failed", error_message=str(e))
        raise HTTPException(status_code=503, detail=str(e))
    merged_fields = {**app.get("fields", {}), **{k: v for k, v in extracted.items() if not k.startswith("_") and v}}
    app = db.update_application(
        app_id,
        status="review",
        extracted=extracted,
        fields=merged_fields,
    )
    return _to_out(app)


@router.patch("/{app_id}/fields")
async def update_fields(app_id: str, req: UpdateFieldsRequest) -> ApplicationOut:
    app = _require(app_id)
    merged = {**app.get("fields", {}), **req.fields}
    app = db.update_application(app_id, fields=merged)
    return _to_out(app)


@router.post("/{app_id}/submit")
async def submit_application(app_id: str, req: SubmitRequest) -> ApplicationOut:
    app = _require(app_id)
    try:
        template = await relay_client.get_template(app["country"])
    except relay_client.RelayError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    fields_schema = template.get("fields_schema") or []
    parameters = {**app.get("fields", {}), **req.overrides}
    required_missing = [
        f["name"] for f in fields_schema
        if f.get("required") and not parameters.get(f["name"])
    ]
    if required_missing:
        raise HTTPException(
            status_code=400,
            detail={"missing_required_fields": required_missing},
        )
    db.update_application(app_id, status="submitted", fields=parameters)
    try:
        await relay_client.launch_replay(
            template["workflow_filename"],
            parameters,
            app_id,
        )
    except relay_client.RelayError as e:
        db.update_application(app_id, status="failed", error_message=str(e))
        raise HTTPException(status_code=e.status, detail=str(e))
    app = db.update_application(app_id, status="running")
    return _to_out(app)


@router.get("/{app_id}/files/{kind}")
async def get_uploaded_file(app_id: str, kind: str) -> FileResponse:
    app = _require(app_id)
    if kind not in ("passport", "photo"):
        raise HTTPException(status_code=400, detail="kind must be 'passport' or 'photo'")
    path_str = app.get(f"{kind}_path")
    if not path_str:
        raise HTTPException(status_code=404, detail=f"no {kind} uploaded for this application")
    path = Path(path_str)
    if not path.exists() or not path.resolve().is_relative_to(db.UPLOADS_DIR.resolve()):
        raise HTTPException(status_code=404, detail=f"{kind} file missing or out of bounds")
    return FileResponse(path)


@router.post("/{app_id}/cancel")
async def cancel_application(app_id: str) -> ApplicationOut:
    app = _require(app_id)
    if app["status"] != "running":
        raise HTTPException(status_code=400, detail=f"cannot cancel from status {app['status']}")
    try:
        await relay_client.cancel_replay(app_id)
    except relay_client.RelayError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    app = db.update_application(app_id, status="failed", error_message="cancelled by user")
    return _to_out(app)
