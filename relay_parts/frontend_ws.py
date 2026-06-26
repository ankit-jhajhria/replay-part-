from . import runtime as rt
from . import workflow_helpers as workflow_helpers
from . import workflow_building as workflow_building
from . import replay_actions as replay_actions
from . import replay_runner as replay_runner
from . import browser_session as browser_session
from . import human_input as human_input
from . import agent as agent
from . import file_staging as file_staging
from . import smart_fill as smart_fill

# ── Frontend WebSocket ─────────────────────────────────────────────────────────
async def handle_frontend_ws(request: rt.web.Request) -> rt.web.WebSocketResponse:
    ws = rt.web.WebSocketResponse(max_msg_size=0)
    await ws.prepare(request)
    rt._frontend_clients.add(ws)
    rt.log.info("Frontend client connected (%d total)", len(rt._frontend_clients))

    try:
        title = await rt._page.title()
    except Exception:
        title = ""
    await ws.send_str(rt.json.dumps({"type": "info", "url": rt._page.url, "title": title}))
    await ws.send_str(rt.json.dumps({"type": "mode", "mode": rt._mode}))
    await ws.send_str(rt.json.dumps({"type": "session", "session_id": rt._active_session_id, "application_id": rt._active_application_id}))
    await ws.send_str(rt.json.dumps({"type": "runtime_settings", "settings": rt._runtime_settings(), "highlight_selectors": rt._debug_highlight_selectors}))
    await ws.send_str(rt.json.dumps({"type": "system_prompt", "prompt": rt._current_system_prompt()}))
    await ws.send_str(rt.json.dumps({"type": "staged_files", "files": [{"path": p, "name": rt.Path(p).name} for p in rt._staged_file_paths]}))
    await ws.send_str(rt.json.dumps({"type": "smart_fill_status", "state": rt._smart_fill_state}))
    if rt._is_recording:
        await ws.send_str(rt.json.dumps({"type": "workflow_status", "state": "recording", "step_count": 0}))
    elif rt._is_replaying and rt._loaded_workflow:
        await ws.send_str(rt.json.dumps({"type": "workflow_status", "state": "replaying", "step_count": len(rt._loaded_workflow.get("steps", []))}))
    elif rt._replay_resume_state and rt._loaded_workflow:
        await ws.send_str(rt.json.dumps({
            "type": "workflow_status",
            "state": "paused" if rt._replay_resume_state.get("paused") else "waiting_for_user",
            "step_id": rt._replay_resume_state.get("failed_step_id"),
            "next_step_index": rt._replay_resume_state.get("next_step_index"),
        }))
    elif rt._loaded_workflow:
        await ws.send_str(rt.json.dumps({"type": "workflow_status", "state": "loaded", "step_count": len(rt._loaded_workflow.get("steps", [])), "name": rt._loaded_workflow.get("name", "workflow")}))

    try:
        async for msg in ws:
            if msg.type == rt.WSMsgType.TEXT:
                try:
                    data = rt.json.loads(msg.data)
                    msg_type = data.get("type")
                    if rt._is_replaying and msg_type in {"mode_switch", "new_session", "agent_task", "workflow_replay", "workflow_replay_resume", "workflow_replay_step", "workflow_record_start"}:
                        await workflow_helpers._broadcast_workflow_status("blocked", reason="replay in progress")
                        continue
                    if data.get("type") == "mode_switch":
                        await agent._set_mode(data["mode"])
                    elif data.get("type") == "new_session":
                        await agent._set_mode("human")
                        await browser_session._stop_current_agent("new_session")
                        await browser_session._create_new_browser_session()
                    elif data.get("type") == "agent_task":
                        task = data.get("task", "").strip()
                        if task:
                            rt.log.info("Agent task received: %s", task)
                            await agent._handle_agent_task(task)
                    elif data.get("type") == "workflow_record_start":
                        await replay_actions._start_recording()
                    elif data.get("type") == "workflow_record_stop":
                        await replay_actions._stop_recording()
                    elif data.get("type") == "workflow_preview":
                        if rt._loaded_workflow:
                            await ws.send_str(rt.json.dumps(workflow_building._workflow_preview(rt._loaded_workflow)))
                        else:
                            await ws.send_str(rt.json.dumps({"type": "workflow_status", "state": "failed", "message": "No workflow loaded"}))
                    elif data.get("type") == "workflow_replay":
                        if not rt._loaded_workflow:
                            await workflow_helpers._broadcast_workflow_status("failed", message="No workflow loaded")
                        elif rt._replay_task and not rt._replay_task.done():
                            await workflow_helpers._broadcast_workflow_status("blocked", reason="replay in progress")
                        else:
                            rt._replay_resume_state = None
                            rt._replay_task = rt.asyncio.create_task(replay_runner._run_replay(
                                rt._loaded_workflow,
                                data.get("overrides") or {},
                                skip_step_ids=data.get("skip_step_ids"),
                            ))
                    elif data.get("type") == "workflow_replay_resume":
                        await replay_runner._resume_replay(data.get("skip_step_ids"))
                    elif data.get("type") == "workflow_replay_step":
                        await replay_runner._step_replay(data.get("skip_step_ids"))
                    elif data.get("type") == "workflow_replay_pause":
                        await replay_runner._pause_replay()
                    elif data.get("type") == "workflow_replay_stop":
                        await replay_runner._stop_replay()
                    elif data.get("type") == "agent_pause":
                        await agent._set_mode("human")
                    elif data.get("type") == "agent_resume":
                        await agent._set_mode("browser_use")
                    elif data.get("type") == "debug_settings":
                        rt._debug_highlight_selectors = bool(data.get("highlight_selectors"))
                        await rt._broadcast(rt.json.dumps({"type": "runtime_settings", "settings": rt._runtime_settings(), "highlight_selectors": rt._debug_highlight_selectors}))
                    elif data.get("type") == "llm_settings_save":
                        settings = data.get("settings") or {}
                        rt.AGENT_LLM_PROVIDER = rt._normalize_agent_llm_provider(settings.get("provider", rt.AGENT_LLM_PROVIDER))
                        models = settings.get("models", "")
                        parsed = [rt._normalize_agent_model_name(m) for m in str(models).split(",") if rt._normalize_agent_model_name(m)]
                        if parsed:
                            rt.AGENT_MODELS = parsed
                        try:
                            rt.AGENT_MAX_STEPS = max(1, min(500, int(settings.get("max_steps", rt.AGENT_MAX_STEPS))))
                        except Exception:
                            pass
                        try:
                            rt.PAGE_LOAD_SETTLE_TIMEOUT_MS = max(1000, min(120000, int(settings.get("page_load_settle_timeout_ms", rt.PAGE_LOAD_SETTLE_TIMEOUT_MS))))
                        except Exception:
                            pass
                        try:
                            rt.BROWSER_SESSION_TIMEOUT_MS = max(1000, min(240000, int(settings.get("browser_session_timeout_ms", rt.BROWSER_SESSION_TIMEOUT_MS))))
                            rt.BROWSER_SESSION_TIMEOUT_SECONDS = max(1, min(240, rt.BROWSER_SESSION_TIMEOUT_MS // 1000))
                        except Exception:
                            pass
                        try:
                            rt.CLICK_ACTION_TIMEOUT_MS = max(500, min(30000, int(settings.get("click_action_timeout_ms", rt.CLICK_ACTION_TIMEOUT_MS))))
                        except Exception:
                            pass
                        rt._save_runtime_settings()
                        await rt._broadcast(rt.json.dumps({"type": "runtime_settings", "settings": rt._runtime_settings(), "highlight_selectors": rt._debug_highlight_selectors}))
                        await agent._agent_msg("system", f"{data.get('label') or 'LLM settings'} saved.")
                    elif data.get("type") == "system_prompt_save":
                        prompt = str(data.get("prompt") or "").strip()
                        if prompt:
                            rt._system_prompt_override = prompt
                            rt._save_runtime_settings()
                            await rt._broadcast(rt.json.dumps({"type": "system_prompt", "prompt": rt._current_system_prompt()}))
                            await agent._agent_msg("system", "System prompt saved.")
                    elif data.get("type") == "smart_fill_start":
                        url = (data.get("url") or "").strip()
                        task = (data.get("task") or "").strip()
                        if url and task:
                            await smart_fill.handle_start(url, task)
                        else:
                            await agent._agent_msg("system", "Smart Fill requires both a URL and a task description.")
                    elif data.get("type") == "smart_fill_data":
                        text = (data.get("text") or "").strip()
                        files = data.get("files") or rt._staged_file_paths[:]
                        await smart_fill.handle_data(text, files)
                    elif data.get("type") == "smart_fill_cancel":
                        await smart_fill.handle_cancel()
                    elif data.get("type") == "remove_file":
                        path = data.get("path", "")
                        if path in rt._staged_file_paths:
                            rt._staged_file_paths.remove(path)
                        await file_staging._broadcast_staged_files()
                    elif data.get("type") == "clear_files":
                        rt._staged_file_paths.clear()
                        await file_staging._broadcast_staged_files()
                    elif rt._mode == "human":
                        await human_input._dispatch_input(data)
                except Exception as e:
                    rt.log.warning("Client message error: %s", e)
            elif msg.type in (rt.WSMsgType.CLOSE, rt.WSMsgType.ERROR):
                break
    finally:
        rt._frontend_clients.discard(ws)
        rt.log.info("Frontend client disconnected (%d remaining)", len(rt._frontend_clients))

    return ws
