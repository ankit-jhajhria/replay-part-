from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers
from . import workflow_building as workflow_building
from . import replay_runner as replay_runner

# ── File staging ──────────────────────────────────────────────────────────────
async def _broadcast_staged_files():
    await rt._broadcast(rt.json.dumps({
        "type": "staged_files",
        "files": [{"path": p, "name": rt.Path(p).name} for p in rt._staged_file_paths],
    }))


async def handle_upload(request: rt.web.Request) -> rt.web.Response:
    reader = await request.multipart()
    async for field in reader:
        if not field.filename:
            continue
        filename = rt.Path(field.filename).name  # strip any directory component
        save_path = rt.UPLOAD_DIR / filename
        with open(save_path, "wb") as f:
            while True:
                chunk = await field.read_chunk(65536)
                if not chunk:
                    break
                f.write(chunk)
        path_str = str(save_path.resolve())
        if path_str not in rt._staged_file_paths:
            rt._staged_file_paths.append(path_str)
        rt.log.info("Staged file for upload: %s", path_str)
    await _broadcast_staged_files()
    return rt.web.json_response({"files": [{"path": p, "name": rt.Path(p).name} for p in rt._staged_file_paths]})


async def handle_workflow_current(request: rt.web.Request) -> rt.web.Response:
    if rt._loaded_workflow is None and rt._recording_session_id and rt._recording_started_at:
        rt._loaded_workflow = workflow_building._build_workflow_from_events(
            rt._recording_session_id,
            rt._recording_started_at,
            persistence._now(),
            rt._recording_workflow_id,
        )
    if rt._loaded_workflow is None:
        raise rt.web.HTTPConflict(reason="no workflow loaded")
    return rt.web.json_response(rt._loaded_workflow)


async def handle_workflow_save(request: rt.web.Request) -> rt.web.Response:
    if rt._loaded_workflow is None:
        raise rt.web.HTTPConflict(reason="no workflow loaded")
    name = rt._loaded_workflow.get("name") or rt._loaded_workflow.get("workflow_id") or "workflow"
    filename = workflow_helpers._safe_workflow_filename(name)
    path = rt.WORKFLOWS_DIR / filename
    if path.parent.resolve() != rt.WORKFLOWS_DIR.resolve():
        raise rt.web.HTTPForbidden(reason="invalid workflow path")
    path.write_text(rt.json.dumps(rt._loaded_workflow, indent=2, ensure_ascii=True), encoding="utf-8")
    return rt.web.json_response({"path": str(path.resolve()), "filename": filename, "workflow": rt._loaded_workflow})


async def handle_workflow_upload(request: rt.web.Request) -> rt.web.Response:
    reader = await request.multipart()
    field = await reader.next()
    if field is None or not field.filename:
        raise rt.web.HTTPBadRequest(reason="expected a file field")
    raw = await field.read(decode=True)
    try:
        data = rt.json.loads(raw)
    except rt.json.JSONDecodeError as e:
        raise rt.web.HTTPBadRequest(reason=f"invalid JSON: {e}")
    errors = workflow_helpers._validate_workflow_schema(data)
    if errors:
        return rt.web.json_response({"error": "validation_failed", "details": errors}, status=400)
    rt._loaded_workflow = workflow_helpers._prepare_workflow_for_runtime(data)
    rt._loaded_workflow["name"] = rt.Path(field.filename).stem
    safe = workflow_helpers._safe_workflow_filename(field.filename)
    (rt.WORKFLOWS_DIR / safe).write_text(rt.json.dumps(rt._loaded_workflow, indent=2, ensure_ascii=True), encoding="utf-8")
    await workflow_helpers._broadcast_workflow_status("loaded", step_count=len(rt._loaded_workflow.get("steps", [])), name=field.filename)
    return rt.web.json_response({"ok": True, "step_count": len(rt._loaded_workflow.get("steps", []))})


async def handle_workflow_download(request: rt.web.Request) -> rt.web.Response:
    safe = rt.Path(request.match_info["filename"]).name
    if not safe or safe.startswith("."):
        raise rt.web.HTTPForbidden(reason="invalid filename")
    path = rt.WORKFLOWS_DIR / safe
    if not path.resolve().is_relative_to(rt.WORKFLOWS_DIR.resolve()):
        raise rt.web.HTTPForbidden(reason="path traversal rejected")
    if not path.exists():
        raise rt.web.HTTPNotFound()
    return rt.web.FileResponse(path, headers={
        "Content-Type": "application/json",
        "Content-Disposition": f'attachment; filename="{safe}"',
    })


# ── REST API: replay control + template registry ─────────────────────────────
async def handle_replay_launch(request: rt.web.Request) -> rt.web.Response:
    """Launch a workflow by filename, optionally scoped to an application_id.

    Body: {"workflow_filename": str, "parameters": {...}, "application_id": str?}
    Returns the existing _run_replay() machinery — same broadcast events, same DB writes,
    just kicked off over REST instead of the admin WebSocket.
    """
    if rt._replay_task and not rt._replay_task.done():
        raise rt.web.HTTPConflict(reason="replay in progress")
    try:
        body = await request.json()
    except rt.json.JSONDecodeError as e:
        raise rt.web.HTTPBadRequest(reason=f"invalid JSON: {e}")
    filename = (body.get("workflow_filename") or "").strip()
    if not filename:
        raise rt.web.HTTPBadRequest(reason="workflow_filename required")
    safe = rt.Path(filename).name
    path = rt.WORKFLOWS_DIR / safe
    if not path.resolve().is_relative_to(rt.WORKFLOWS_DIR.resolve()):
        raise rt.web.HTTPForbidden(reason="path traversal rejected")
    if not path.exists():
        raise rt.web.HTTPNotFound(reason=f"workflow not found: {safe}")
    try:
        workflow = workflow_building._load_workflow_from_path(str(path))
    except (ValueError, FileNotFoundError) as e:
        raise rt.web.HTTPBadRequest(reason=str(e))
    overrides = body.get("parameters") or {}
    if not isinstance(overrides, dict):
        raise rt.web.HTTPBadRequest(reason="parameters must be an object")
    application_id = (body.get("application_id") or "").strip() or None
    rt._loaded_workflow = workflow
    rt._replay_resume_state = None
    rt._replay_task = rt.asyncio.create_task(replay_runner._run_replay(
        workflow,
        overrides,
        application_id=application_id,
    ))
    return rt.web.json_response({
        "ok": True,
        "workflow_filename": safe,
        "workflow_id": workflow.get("workflow_id"),
        "application_id": application_id,
        "step_count": len(workflow.get("steps", [])),
    })


async def handle_replay_status(request: rt.web.Request) -> rt.web.Response:
    application_id = request.match_info["application_id"]
    session = persistence._session_for_application(application_id)
    snapshot = rt._workflow_status_by_app.get(application_id)
    payload = {
        "application_id": application_id,
        "session_id": session["session_id"] if session else None,
        "session": session,
        "status": snapshot,
        "is_active": bool(snapshot) and application_id == rt._active_application_id and rt._is_replaying,
    }
    if not session and not snapshot:
        return rt.web.json_response(payload, status=404)
    return rt.web.json_response(payload)


async def handle_replay_cancel(request: rt.web.Request) -> rt.web.Response:
    application_id = request.match_info["application_id"]
    if application_id != rt._active_application_id:
        raise rt.web.HTTPNotFound(reason=f"no active replay for application_id {application_id}")
    await replay_runner._stop_replay()
    return rt.web.json_response({"ok": True, "application_id": application_id})


# ── Templates (per-country active workflow + fields schema) ──────────────────
def _template_row_to_dict(row) -> dict:
    country, workflow_filename, fields_schema_json, deployed_at, deployed_from_session = row
    try:
        fields_schema = rt.json.loads(fields_schema_json or "[]")
    except rt.json.JSONDecodeError:
        fields_schema = []
    return {
        "country": country,
        "workflow_filename": workflow_filename,
        "fields_schema": fields_schema,
        "deployed_at": deployed_at,
        "deployed_from_session": deployed_from_session,
    }


async def handle_template_deploy(request: rt.web.Request) -> rt.web.Response:
    """Mark a workflow file as the active template for a country.

    Body: {"country": str, "workflow_filename": str, "fields_schema": [...]?}
    If fields_schema is omitted, it is derived from the workflow with
    _extract_fields_schema (which reads input metadata captured at recording time).
    """
    try:
        body = await request.json()
    except rt.json.JSONDecodeError as e:
        raise rt.web.HTTPBadRequest(reason=f"invalid JSON: {e}")
    country = (body.get("country") or "").strip().lower()
    filename = (body.get("workflow_filename") or "").strip()
    if not country or not filename:
        raise rt.web.HTTPBadRequest(reason="country and workflow_filename required")
    safe = rt.Path(filename).name
    path = rt.WORKFLOWS_DIR / safe
    if not path.resolve().is_relative_to(rt.WORKFLOWS_DIR.resolve()):
        raise rt.web.HTTPForbidden(reason="path traversal rejected")
    if not path.exists():
        raise rt.web.HTTPNotFound(reason=f"workflow not found: {safe}")
    try:
        workflow = workflow_building._load_workflow_from_path(str(path))
    except (ValueError, FileNotFoundError) as e:
        raise rt.web.HTTPBadRequest(reason=str(e))
    fields_schema = body.get("fields_schema")
    if fields_schema is None:
        fields_schema = workflow_helpers._extract_fields_schema(workflow)
    elif not isinstance(fields_schema, list):
        raise rt.web.HTTPBadRequest(reason="fields_schema must be a list")
    deployed_from = workflow.get("source_session_id") or ""
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        db.execute(
            """
            INSERT INTO templates(country, workflow_filename, fields_schema_json, deployed_at, deployed_from_session)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(country) DO UPDATE SET
                workflow_filename = excluded.workflow_filename,
                fields_schema_json = excluded.fields_schema_json,
                deployed_at = excluded.deployed_at,
                deployed_from_session = excluded.deployed_from_session
            """,
            (country, safe, rt.json.dumps(fields_schema, ensure_ascii=True), persistence._now(), deployed_from),
        )
    return rt.web.json_response({
        "ok": True,
        "country": country,
        "workflow_filename": safe,
        "fields_schema": fields_schema,
    })


async def handle_template_get(request: rt.web.Request) -> rt.web.Response:
    country = request.match_info["country"].lower()
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        row = db.execute(
            "SELECT country, workflow_filename, fields_schema_json, deployed_at, deployed_from_session FROM templates WHERE country = ?",
            (country,),
        ).fetchone()
    if not row:
        raise rt.web.HTTPNotFound(reason=f"no template deployed for country {country}")
    return rt.web.json_response(_template_row_to_dict(row))


async def handle_template_list(request: rt.web.Request) -> rt.web.Response:
    with rt.sqlite3.connect(rt.DB_PATH) as db:
        rows = db.execute(
            "SELECT country, workflow_filename, fields_schema_json, deployed_at, deployed_from_session FROM templates ORDER BY country"
        ).fetchall()
    return rt.web.json_response({"templates": [_template_row_to_dict(r) for r in rows]})


async def handle_workflow_list(request: rt.web.Request) -> rt.web.Response:
    """List recorded workflows on disk; used by admin UI when picking a template to deploy."""
    files = []
    for p in sorted(rt.WORKFLOWS_DIR.glob("*.json")):
        if p.name.endswith(".proposed.json"):
            continue
        try:
            stat = p.stat()
        except OSError:
            continue
        files.append({"filename": p.name, "size": stat.st_size, "mtime": stat.st_mtime})
    files.sort(key=lambda f: f["mtime"], reverse=True)
    return rt.web.json_response({"workflows": files})


async def handle_workflow_parameterize(request: rt.web.Request) -> rt.web.Response:
    """Rewrite a workflow on disk so each touched site field becomes a `{{PLACEHOLDER}}`.

    No body required. Placeholder names are derived from the site labels captured
    during recording, so each unique DOM field gets its own key — same value in
    two fields no longer collapses to one placeholder.
    """
    safe = rt.Path(request.match_info["filename"]).name
    path = rt.WORKFLOWS_DIR / safe
    if not path.resolve().is_relative_to(rt.WORKFLOWS_DIR.resolve()):
        raise rt.web.HTTPForbidden(reason="path traversal rejected")
    if not path.exists():
        raise rt.web.HTTPNotFound()
    workflow = rt.json.loads(path.read_text(encoding="utf-8"))
    parameterized, replaced = workflow_helpers._parameterize_workflow(workflow)
    path.write_text(rt.json.dumps(parameterized, indent=2, ensure_ascii=True), encoding="utf-8")
    return rt.web.json_response({
        "workflow_filename": safe,
        "replaced_keys": replaced,
        "parameter_count": len(parameterized.get("parameters") or {}),
        "fields_schema": workflow_helpers._extract_fields_schema(parameterized),
    })


async def handle_workflow_schema(request: rt.web.Request) -> rt.web.Response:
    """Return the inferred fields schema for a workflow file (for admin preview)."""
    safe = rt.Path(request.match_info["filename"]).name
    path = rt.WORKFLOWS_DIR / safe
    if not path.resolve().is_relative_to(rt.WORKFLOWS_DIR.resolve()):
        raise rt.web.HTTPForbidden(reason="path traversal rejected")
    if not path.exists():
        raise rt.web.HTTPNotFound()
    try:
        workflow = workflow_building._load_workflow_from_path(str(path))
    except (ValueError, FileNotFoundError) as e:
        raise rt.web.HTTPBadRequest(reason=str(e))
    return rt.web.json_response({
        "workflow_filename": safe,
        "workflow_id": workflow.get("workflow_id"),
        "fields_schema": workflow_helpers._extract_fields_schema(workflow),
    })

