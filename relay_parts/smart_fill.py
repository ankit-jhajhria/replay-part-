"""
Smart Fill pipeline orchestrator.

States:
  idle            — waiting for user to start
  exploring       — form explorer agent running
  waiting_for_data — explorer done; asking user for required values
  collecting      — processing user reply (text + files)
  generating      — writing the .md prompt
  running         — browser-use agent filling the form
  done            — form filled
  failed          — unrecoverable error

Frontend message flow:
  User → { type: "smart_fill_start", url, task }
       → backend: exploring
       → backend: waiting_for_data  (broadcasts required_inputs)
  User → { type: "smart_fill_data", text, files: [staged_paths] }
       → backend: collecting → generating → running → done
"""
import asyncio

from . import runtime as rt
from . import form_explorer as form_explorer
from . import data_collector as data_collector
from . import prompt_generator as prompt_generator


# ── Status broadcast ──────────────────────────────────────────────────────────

async def _broadcast_status(state: str, **kwargs):
    import json
    payload = {"type": "smart_fill_status", "state": state, **kwargs}
    await rt._broadcast(json.dumps(payload))
    rt._smart_fill_state = state
    rt.log.info("Smart Fill: %s", state)


# ── Pipeline steps ────────────────────────────────────────────────────────────

async def _step_explore(url: str, task: str):
    """Run form explorer; on success advance to waiting_for_data."""
    from . import agent as ag
    # Allow CDP through the relay so the browser-use agent can connect
    await ag._allow_agent_cdp_for_replay_recovery()
    await _broadcast_status("exploring", message=f"Exploring form at {url}…")
    try:
        schema = await form_explorer._run_form_explorer(url, task)
    except Exception as exc:
        rt.log.error("Smart Fill explore error: %s", exc, exc_info=True)
        await ag._set_mode("human")
        await _broadcast_status("failed", message=f"Form exploration failed: {exc}")
        return

    await ag._set_mode("human")  # hand control back while waiting for user data

    if not schema:
        await _broadcast_status(
            "failed",
            message="Could not extract form schema. Check the URL and try again."
        )
        return

    rt._smart_fill_schema = schema
    required_inputs = schema.get("required_inputs", [])

    # Build a lookup: value_key → options list from detailed field definitions
    options_lookup: dict = {}
    for field in schema.get("fields", []):
        vk = field.get("value_key", "")
        opts = (field.get("metadata") or {}).get("options", [])
        if vk and opts:
            options_lookup[vk] = opts

    # Build a human-readable summary of what the user must provide
    lines = ["I've analysed the form. Please provide the following information:"]
    for inp in required_inputs:
        src = inp.get("source", "typed_only")
        note = " (can attach a photo/document to auto-extract)" if src == "document_or_typed" else ""
        fmt = inp.get("format", "")
        fmt_note = f"  — format: {fmt}" if fmt and fmt.lower() != "dropdown" else ""
        # Show available options for dropdown fields (parse "value|text" format)
        opts = options_lookup.get(inp["key"], [])
        if opts and fmt and fmt.lower() == "dropdown":
            def _opt_label(o):
                if isinstance(o, str):
                    return o.split("|", 1)[1].strip() if "|" in o else o
                return o.get("text", o.get("t", o.get("v", "")))
            opt_strs = [_opt_label(o) for o in opts[:8]]
            opts_note = f"  — options: {', '.join(opt_strs)}{', ...' if len(opts) > 8 else ''}"
        else:
            opts_note = ""
        lines.append(f"  • {inp['label']}: {inp.get('description', '')}{fmt_note}{opts_note}{note}")

    docs = schema.get("uploadable_documents", [])
    if docs:
        lines.append("")
        lines.append("You can attach:")
        for doc in docs:
            lines.append(f"  📎 {doc['description']} → auto-fills: {', '.join(doc.get('extracts', [])[:5])}")

    await _broadcast_status(
        "waiting_for_data",
        message="\n".join(lines),
        required_inputs=required_inputs,
        uploadable_documents=docs,
    )


async def _step_collect_and_run(text: str, file_paths: list[str]):
    """Collect user data, generate prompt, run browser-use agent."""
    schema = rt._smart_fill_schema
    if not schema:
        await _broadcast_status("failed", message="No schema loaded. Start over with Smart Fill.")
        return

    required_inputs = schema.get("required_inputs", [])

    # ── Collect ───────────────────────────────────────────────────────────────
    await _broadcast_status("collecting", message="Extracting values from your input…")
    try:
        values, _ = await data_collector.collect(text, file_paths, required_inputs, already_have=rt._smart_fill_values)
    except Exception as exc:
        rt.log.error("Smart Fill collect error: %s", exc, exc_info=True)
        await _broadcast_status("failed", message=f"Data collection failed: {exc}")
        return

    # Merge with accumulated values from previous rounds (new values take priority)
    merged = dict(rt._smart_fill_values)
    merged.update({k: v for k, v in values.items() if v})
    rt._smart_fill_values = merged
    values = merged

    # Recompute missing after merge
    missing = [
        inp["key"]
        for inp in required_inputs
        if not values.get(inp["key"])
    ]
    rt.log.info("Smart Fill: after merge — %d values, %d missing: %s", len(values), len(missing), missing)

    if missing:
        missing_labels = []
        for key in missing:
            inp = next((i for i in required_inputs if i["key"] == key), None)
            lbl = inp["label"] if inp else key
            missing_labels.append(lbl)
        await _broadcast_status(
            "waiting_for_data",
            message=(
                "I still need the following:\n"
                + "\n".join(f"  • {lbl}" for lbl in missing_labels)
                + "\n\nPlease provide them and send again (you can also attach a document)."
            ),
            required_inputs=required_inputs,
            missing=missing,
        )
        return

    # ── Generate prompt ───────────────────────────────────────────────────────
    await _broadcast_status("generating", message="Generating form-filling prompt…")
    try:
        prompt_path = prompt_generator.generate(schema, values)
    except Exception as exc:
        rt.log.error("Smart Fill prompt generation error: %s", exc, exc_info=True)
        await _broadcast_status("failed", message=f"Prompt generation failed: {exc}")
        return

    await _broadcast_status(
        "running",
        message=f"Starting browser-use agent with generated prompt: {prompt_path.name}",
        prompt_path=str(prompt_path),
    )

    # ── Run browser-use (with auto-recording) ────────────────────────────────
    try:
        from . import agent as ag
        from . import browser_session as browser_session
        from . import replay_actions as replay_actions

        # Start recording before browser-use begins so every form action is captured
        await replay_actions._start_recording()
        rt.log.info("Smart Fill: recording started (workflow_id=%s)", rt._recording_workflow_id)

        await ag._allow_agent_cdp_for_replay_recovery()

        task_text = prompt_path.read_text(encoding="utf-8")
        session_id = await browser_session._ensure_active_session()
        result = await ag._run_agent(task_text, session_id)

        status = getattr(result, "status", "unknown")
        final = getattr(result, "final_result", "") or ""
        await ag._set_mode("human")

        # Stop recording — builds replayable workflow from captured CDP events
        await replay_actions._stop_recording()
        step_count = len(rt._loaded_workflow.get("steps", [])) if rt._loaded_workflow else 0
        rt.log.info("Smart Fill: recording saved — %d steps", step_count)

        # Auto-repair: if a field value appears unchanged in the final result
        if prompt_path and final:
            import re as _re
            stuck = _re.findall(r'(\w+)=([^\s,]+)', final)
            for field_id, stuck_val in stuck:
                if stuck_val and len(stuck_val) <= 6:
                    rt.log.info("Smart Fill: auto-repair candidate field='%s' stuck_val='%s'", field_id, stuck_val)
                    repaired = await prompt_generator.repair_prompt(
                        prompt_path, field_id,
                        f"Field stuck at '{stuck_val}' after all attempts"
                    )
                    if repaired:
                        rt.log.info("Smart Fill: prompt repaired for field '%s'", field_id)

        done_status = "done" if status in ("completed_success", "completed_unknown") else "failed"
        replay_note = f"\n\nRecording saved ({step_count} steps) — click Replay to reuse." if step_count else ""
        await _broadcast_status(
            done_status,
            message=f"Agent finished ({status}): {final[:200]}{replay_note}",
        )
    except Exception as exc:
        rt.log.error("Smart Fill agent error: %s", exc, exc_info=True)
        from . import agent as ag
        from . import replay_actions as replay_actions
        await ag._set_mode("human")
        try:
            await replay_actions._stop_recording()
        except Exception:
            pass
        await _broadcast_status("failed", message=f"Agent error: {exc}")


# ── Public API (called from frontend_ws.py) ───────────────────────────────────

async def handle_start(url: str, task: str):
    """Called when user sends { type: 'smart_fill_start', url, task }."""
    # Cancel any in-progress pipeline
    if rt._smart_fill_task and not rt._smart_fill_task.done():
        rt._smart_fill_task.cancel()
        try:
            await rt._smart_fill_task
        except asyncio.CancelledError:
            pass

    rt._smart_fill_schema = None
    rt._smart_fill_values = {}
    rt._smart_fill_task = asyncio.create_task(_step_explore(url, task))


async def handle_data(text: str, file_paths: list[str]):
    """Called when user sends { type: 'smart_fill_data', text, files }."""
    if rt._smart_fill_state not in ("waiting_for_data",):
        await _broadcast_status(
            "failed",
            message="No active Smart Fill session waiting for data. Use Smart Fill to start."
        )
        return

    rt._smart_fill_task = asyncio.create_task(
        _step_collect_and_run(text, file_paths)
    )


async def handle_cancel():
    """Cancel any running Smart Fill pipeline."""
    if rt._smart_fill_task and not rt._smart_fill_task.done():
        rt._smart_fill_task.cancel()
        try:
            await rt._smart_fill_task
        except asyncio.CancelledError:
            pass
    rt._smart_fill_schema = None
    rt._smart_fill_values = {}
    from . import agent as ag
    await ag._set_mode("human")
    await _broadcast_status("idle", message="Smart Fill cancelled.")
