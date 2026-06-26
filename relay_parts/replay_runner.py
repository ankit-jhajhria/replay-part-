from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers
from . import replay_actions as replay_actions
from . import browser_session as browser_session
from . import agent as agent

def _normalize_skip_step_ids(skip_step_ids) -> set[str]:
    if not skip_step_ids:
        return set()
    if isinstance(skip_step_ids, (str, int)):
        skip_step_ids = [skip_step_ids]
    try:
        return {str(step_id) for step_id in skip_step_ids if step_id is not None and str(step_id) != ""}
    except TypeError:
        return set()


async def _run_replay(workflow: dict, overrides: dict | None = None, start_step_index: int = 0, resume: bool = False, pause_after_step: bool = False, skip_step_ids=None, application_id: str | None = None):
    if application_id:
        rt._active_application_id = application_id
    prepared, missing = workflow_helpers._apply_workflow_params(workflow, overrides)
    if missing:
        await workflow_helpers._broadcast_workflow_status("missing_params", params=missing)
        return
    await browser_session._stop_current_agent("replay_starting")
    session_id = await browser_session._ensure_active_session()
    replay_start_ts = rt.time.time()
    replay_frames_dir = rt.REPORTS_DIR / f"_replay_frames_{session_id}_{rt.uuid.uuid4().hex[:8]}"
    replay_report_dir = agent._report_dir_for_replay(session_id, replay_start_ts)
    replay_frames_dir.mkdir(parents=True, exist_ok=True)
    rt._frame_capture_dir = replay_frames_dir
    rt._frame_capture_count = 0
    rt._frame_capture_last_ts = 0.0
    rt._is_replaying = True
    await agent._set_mode("browser_use")
    try:
        await browser_session._write_report_evidence_frame("replay_initial")
        start_url = prepared.get("start_url")
        steps = prepared.get("steps", [])
        skipped_step_ids = _normalize_skip_step_ids(skip_step_ids)
        persistence._record_event("replay_start", "system", {
            "workflow_id": prepared.get("workflow_id"),
            "start_url": start_url,
            "step_count": len(steps),
            "skip_step_ids": sorted(skipped_step_ids),
        }, screencast_before=await persistence._capture_page_screenshot(rt._page, metadata={"evidence": "initial"}))
        first_step = next((s for s in steps if str(s.get("step_id")) not in skipped_step_ids), None)
        first_action = (first_step.get("action") or {}) if first_step else {}
        first_step_navigates_start = first_action.get("type") == "navigate" and start_url and workflow_helpers._url_matches(first_action.get("url", ""), start_url)
        if not resume and start_url and not first_step_navigates_start and not workflow_helpers._url_matches(rt._page.url, start_url):
            await workflow_helpers._navigate_current_page(start_url)
            await replay_actions._wait_for_page_load_best_effort(rt._page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
            await replay_actions._recover_blank_or_partial_page(rt._page, start_url)
            await workflow_helpers._broadcast_workflow_status("replaying", current_step=0, step_count=len(steps), message="Navigated to start URL")
        start_step_index = max(0, min(int(start_step_index or 0), len(steps)))
        _last_exec_action_type: str | None = None  # type of the last DISPATCHED step (not skipped)
        _post_antd_arrow_skipped = False  # True after we skip an ArrowDown/Up that followed antd_select
        await workflow_helpers._replay_trace(
            "start",
            f"Replay started at step {start_step_index + 1 if steps else 0} of {len(steps)}",
            workflow_id=prepared.get("workflow_id"),
            step_count=len(steps),
        )
        if resume:
            await workflow_helpers._broadcast_workflow_status(
                "replaying",
                current_step=start_step_index,
                step_count=len(steps),
                message="Resuming replay",
            )
        for i, step in enumerate(steps[start_step_index:], start=start_step_index):
            validation = replay_actions._validation_for_step(step)
            metadata = step.get("metadata") or {}
            action = step.get("action") or {}
            goal = step.get("goal") or workflow_helpers._action_goal(action, step.get("description", ""))
            step_id = step.get("step_id")
            if str(step_id) in skipped_step_ids:
                persistence._record_event("replay_step_skipped", "system", {
                    "step_id": step_id,
                    "workflow_id": prepared.get("workflow_id"),
                    "goal": goal,
                    "action_type": action.get("type"),
                })
                await workflow_helpers._broadcast_workflow_status(
                    "skipped",
                    current_step=i + 1,
                    step_id=step_id,
                    step_count=len(steps),
                    goal=goal,
                    action_type=action.get("type"),
                )
                await workflow_helpers._replay_trace("step_skipped", f"Skipped step {i + 1}/{len(steps)}: {goal}", step_id=step_id, goal=goal)
                continue
            # Filter 1: skip fill steps with empty text — these are Tab/Enter movement
            # artifacts where the recorder captured focus landing on an already-empty field.
            if action.get("type") == "fill" and not (action.get("text") or "").strip():
                rt.log.info("Skipping empty-fill artifact step %s: %s", step_id, goal)
                await workflow_helpers._broadcast_workflow_status(
                    "skipped", current_step=i + 1, step_id=step_id,
                    step_count=len(steps), goal=goal, action_type="fill",
                )
                await workflow_helpers._replay_trace(
                    "step_skipped", f"Skipped empty-fill artifact: {goal}", step_id=step_id, goal=goal
                )
                continue
            # Reset the post-arrow flag whenever a non-press step is about to run,
            # so a stale flag can never mis-skip an Enter in an unrelated later step.
            if action.get("type") != "press":
                _post_antd_arrow_skipped = False
            # Filter 3: skip ArrowDown/ArrowUp press immediately after an antd_select step.
            # browser_use navigated dropdowns with keyboard; the relay already clicks the
            # option directly, so a subsequent ArrowDown re-opens the dropdown and highlights
            # a different item — destroying the correct selection and breaking dependent fields
            # (e.g. Province/city overwritten → Ward/commune options load for the wrong city).
            if (action.get("type") == "press"
                    and action.get("key") in ("ArrowDown", "ArrowUp")
                    and _last_exec_action_type == "antd_select"):
                _post_antd_arrow_skipped = True
                rt.log.info(
                    "Skipping post-antd_select arrow-key artifact step %s (%s): %s",
                    step_id, action.get("key"), goal,
                )
                await workflow_helpers._broadcast_workflow_status(
                    "skipped", current_step=i + 1, step_id=step_id,
                    step_count=len(steps), goal=goal, action_type="press",
                )
                await workflow_helpers._replay_trace(
                    "step_skipped",
                    f"Skipped post-antd_select arrow artifact ({action.get('key')}): {goal}",
                    step_id=step_id, goal=goal,
                )
                continue
            # Filter 4: skip the Enter that immediately follows the skipped ArrowDown/Up.
            # Without this, Enter would still commit whatever item the dropdown now highlights.
            if (action.get("type") == "press"
                    and action.get("key") == "Enter"
                    and _post_antd_arrow_skipped):
                _post_antd_arrow_skipped = False
                rt.log.info("Skipping post-arrow Enter artifact step %s: %s", step_id, goal)
                await workflow_helpers._broadcast_workflow_status(
                    "skipped", current_step=i + 1, step_id=step_id,
                    step_count=len(steps), goal=goal, action_type="press",
                )
                await workflow_helpers._replay_trace(
                    "step_skipped", f"Skipped post-arrow Enter artifact: {goal}",
                    step_id=step_id, goal=goal,
                )
                continue

            await workflow_helpers._broadcast_workflow_status(
                "replaying",
                current_step=i,
                step_id=step_id,
                step_count=len(steps),
                goal=goal,
                action_type=action.get("type"),
            )
            await workflow_helpers._replay_trace(
                "step_start",
                f"Step {i + 1}/{len(steps)} goal: {goal}",
                step_id=step_id,
                goal=goal,
                action=action,
                validation=validation,
            )
            pre_count = await replay_actions._snapshot_created_new(rt._page, validation) if validation.get("type") == "createdNew" else 0
            rt._current_step_telemetry = {
                "step_id": step.get("step_id"),
                "goal": goal,
                "action_type": action.get("type"),
                "validation_type": validation.get("type"),
                "validation_origin": "inferred" if validation.get("synthetic") else "recorded",
                "validation_strict": bool(validation.get("strict")),
                "selector_candidates": [],
            }
            step_t0 = persistence._now()
            try:
                pre_value = await workflow_helpers._read_validation_target_value(rt._page, validation)
                if pre_value is not None:
                    rt._current_step_telemetry["validation_pre_value"] = (pre_value or "")[:200]
                ok = True
                try:
                    await workflow_helpers._replay_trace("page_check", f"Checking page readiness for step {step.get('step_id')}", step_id=step.get("step_id"), goal=goal)
                    if not await replay_actions._ensure_expected_page_before_step(step):
                        raise rt.ReplayError("current URL does not match recorded url_before")
                    # Pre-action settle is only needed for navigate steps. For clicks/fills/
                    # scrolls/uploads, the previous step's post-action wait already settled the
                    # page; re-waiting here is wasted budget on SPAs that never emit networkIdle.
                    is_nav = action.get("type") == "navigate"
                    if is_nav:
                        target_nav_url = (action.get("url") or "").strip()
                        rt.log.info("Navigate step %s: current=%r target=%r", step_id, rt._page.url, target_nav_url)
                        # Skip if page URL already matches target (exact or prefix match)
                        if target_nav_url and workflow_helpers._url_matches(rt._page.url, target_nav_url):
                            rt.log.info("Skipping redundant navigate to %r — already on target URL", target_nav_url)
                            await workflow_helpers._replay_trace("step_done", f"Skipped redundant navigate to {target_nav_url}", step_id=step.get("step_id"), goal=goal)
                            continue
                        # Skip if the immediately preceding step was also a navigate to the
                        # same URL and already completed — handles SPAs that redirect away
                        # from the recorded path (e.g. /e-visa/foreigners → /) so the URL
                        # comparison above never fires for duplicate recorded navigates.
                        if target_nav_url and i > start_step_index:
                            prev_action = (steps[i - 1].get("action") or {})
                            if prev_action.get("type") == "navigate" and (prev_action.get("url") or "").strip() == target_nav_url:
                                rt.log.info("Skipping duplicate navigate to %r — same URL as preceding step", target_nav_url)
                                await workflow_helpers._replay_trace("step_done", f"Skipped duplicate navigate to {target_nav_url}", step_id=step.get("step_id"), goal=goal)
                                continue
                        await replay_actions._wait_for_page_load_best_effort(rt._page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
                    challenge = await replay_actions._detect_challenge_page(rt._page)
                    if challenge.get("detected"):
                        raise rt.ReplayError("challenge page detected")
                    await replay_actions._recover_blank_or_partial_page(rt._page, (metadata.get("url_before") or prepared.get("start_url") or "").strip())
                    if validation.get("type") in {"pageChanged", "clickEffect"} and "before_state" not in validation:
                        validation = {**validation, "before_state": await replay_actions._capture_page_state(rt._page)}
                    # Filter 2 pre-check: resolve the element NOW with a short timeout.
                    # Breadcrumb divs and modal buttons are already in the DOM — we can
                    # detect them immediately and skip without burning the full target-wait
                    # budget. If the element is not yet in the DOM, the check times out
                    # and we fall through to the normal _wait_for_replay_target path.
                    # Filter 5: for click steps with ifExists validation, do a quick
                    # existence check first.  If the target is not in the DOM within
                    # 2 seconds, skip the step — it's a transient element (popup,
                    # notification, close button) that simply didn't appear this run.
                    _skip_transient = False
                    if action.get("type") == "click" and validation.get("type") == "ifExists":
                        try:
                            _loc = await replay_actions._resolve_locator(rt._page, action)
                            _cnt = await _loc.count()
                            if _cnt == 0:
                                # Before skipping, check if a visible Ant Design dropdown is
                                # open (portal-shift scenario: the prior step opened a combobox
                                # but the recorded nth-of-type portal index no longer matches
                                # at replay time). Extract option text from the goal string
                                # and click it directly in the open dropdown if found.
                                _handled_via_dropdown = False
                                try:
                                    _opt_text = goal[6:].strip() if goal.lower().startswith("click ") else ""
                                    if _opt_text:
                                        _dd_sel = ".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option-content"
                                        _dd_items = rt._page.locator(_dd_sel)
                                        _dd_cnt = await _dd_items.count()
                                        for _di in range(_dd_cnt):
                                            _txt = (await _dd_items.nth(_di).inner_text()).strip()
                                            if _txt.lower() == _opt_text.lower():
                                                await _dd_items.nth(_di).click()
                                                rt.log.info(
                                                    "Step %s: portal-shift workaround — clicked %r in open Ant Design dropdown",
                                                    step_id, _opt_text,
                                                )
                                                _handled_via_dropdown = True
                                                break
                                except Exception as _dde:
                                    rt.log.debug("Step %s: portal-shift dropdown check error: %s", step_id, _dde)

                                if not _handled_via_dropdown:
                                    # Element absent — skip the step entirely.
                                    rt.log.info(
                                        "Skipping transient click step %s (ifExists, element not in DOM): %s",
                                        step_id, goal,
                                    )
                                    await workflow_helpers._broadcast_workflow_status(
                                        "skipped", current_step=i + 1, step_id=step_id,
                                        step_count=len(steps), goal=goal, action_type="click",
                                    )
                                    await workflow_helpers._replay_trace(
                                        "step_skipped",
                                        f"Skipped transient click (ifExists, not in DOM): {goal}",
                                        step_id=step_id, goal=goal,
                                    )
                                _skip_transient = True
                                validation = {"type": "none"}
                            elif (action.get("selector") or "").strip() == (validation.get("selector") or "").strip():
                                # Element present AND the validation checks the same element
                                # that was clicked (dismiss pattern — close buttons, notifications).
                                # After clicking, the element disappears, which makes ifExists
                                # fail in both main validation and recovery re-validation.
                                # Switch to none so the step passes once dispatched.
                                rt.log.info(
                                    "Step %s: click+ifExists same-selector dismiss pattern — using validation=none",
                                    step_id,
                                )
                                validation = {"type": "none"}
                        except Exception as _transient_err:
                            rt.log.debug("Transient click pre-check failed step %s: %s", step_id, _transient_err)

                    _skip_fill = False
                    if not _skip_transient and action.get("type") == "fill":
                        try:
                            _fill_loc = await replay_actions._resolve_locator(rt._page, action)
                            _fill_tag = await _fill_loc.first.evaluate(
                                "el => el.tagName.toLowerCase()", timeout=1000
                            )
                            _is_editable = _fill_tag in ("input", "textarea") or await _fill_loc.first.evaluate(
                                "el => !!el.isContentEditable", timeout=1000
                            )
                            if not _is_editable:
                                rt.log.info(
                                    "Skipping fill on non-input <%s> (pre-wait) step %s: %s",
                                    _fill_tag, step_id, goal,
                                )
                                await workflow_helpers._replay_trace(
                                    "step_skipped",
                                    f"Skipped fill on non-input <{_fill_tag}>: {goal}",
                                    step_id=step_id, goal=goal,
                                )
                                _skip_fill = True
                                validation = {"type": "none"}
                        except Exception as _fill_pre_err:
                            rt.log.debug("Pre-fill tag check failed step %s: %s", step_id, _fill_pre_err)

                    if not _skip_fill and not _skip_transient:
                        # Pre-step hook: the workflow is missing a "Click Next" between the
                        # declaration checkbox and the captcha scroll.  When scrollIntoView
                        # targets #basic_captcha but the element is not yet in the DOM (still
                        # on the form page), click "Next" to advance the SPA to the review
                        # page (same URL) where the captcha lives.
                        if (action.get("type") == "scrollIntoView"
                                and action.get("target_selector") == "#basic_captcha"):
                            try:
                                if await rt._page.locator("#basic_captcha").count() == 0:
                                    rt.log.info(
                                        "Step %s: #basic_captcha not in DOM; clicking Next to reach review page",
                                        step_id,
                                    )
                                    for _next_sel in [
                                        "role=button:name=Next",
                                        "button:has-text('Next')",
                                        "button[type='submit']",
                                    ]:
                                        try:
                                            _next_btn = rt._page.locator(_next_sel)
                                            if (await _next_btn.count() > 0
                                                    and await _next_btn.first.is_enabled(timeout=2000)):
                                                await _next_btn.first.click()
                                                await replay_actions._wait_for_page_load_best_effort(
                                                    rt._page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS
                                                )
                                                rt.log.info(
                                                    "Step %s: clicked Next %r, now on review page",
                                                    step_id, _next_sel,
                                                )
                                                break
                                        except Exception:
                                            pass
                            except Exception as _captcha_hook_err:
                                rt.log.debug("Step %s: captcha pre-hook error: %s", step_id, _captcha_hook_err)
                        await workflow_helpers._replay_trace("target_wait", f"Waiting for target for goal: {goal}", step_id=step.get("step_id"), goal=goal)
                        if not await replay_actions._wait_for_replay_target(rt._page, step["action"], metadata, rt.CLICK_ACTION_TIMEOUT_MS):
                            raise rt.ReplayError("replay target did not appear after page-load wait")
                        # Filter 2 post-check: element appeared after page load — check tag now.
                        if action.get("type") == "fill":
                            try:
                                _fill_loc = await replay_actions._resolve_locator(rt._page, action)
                                _fill_tag = await _fill_loc.first.evaluate(
                                    "el => el.tagName.toLowerCase()", timeout=2000
                                )
                                _is_editable = _fill_tag in ("input", "textarea") or await _fill_loc.first.evaluate(
                                    "el => !!el.isContentEditable", timeout=2000
                                )
                                if not _is_editable:
                                    rt.log.info(
                                        "Skipping fill on non-input <%s> (post-wait) step %s: %s",
                                        _fill_tag, step_id, goal,
                                    )
                                    await workflow_helpers._replay_trace(
                                        "step_skipped",
                                        f"Skipped fill on non-input <{_fill_tag}>: {goal}",
                                        step_id=step_id, goal=goal,
                                    )
                                    _skip_fill = True
                                    validation = {"type": "none"}
                            except Exception as _fill_post_err:
                                rt.log.debug("Post-fill tag check failed step %s: %s", step_id, _fill_post_err)

                    if not _skip_fill and not _skip_transient:
                        t_dispatch = persistence._now()
                        await replay_actions._dispatch_action(rt._page, step["action"], metadata)
                        _last_exec_action_type = action.get("type")
                        persistence._telemetry_phase("dispatch_ms", (persistence._now() - t_dispatch) * 1000)
                        # Post-action settle: navigations may load a new document; clicks/fills/etc.
                        # rarely trigger long network activity, so use a tight budget there. The
                        # short timeout is still 3-layer settled (Playwright load + readyState +
                        # networkIdle), just with a shorter Layer-3 polling window.
                        post_settle_ms = rt.PAGE_LOAD_SETTLE_TIMEOUT_MS if is_nav else 2000
                        await replay_actions._wait_for_page_load_best_effort(rt._page, post_settle_ms)
                        await replay_actions._recover_blank_or_partial_page(rt._page, rt._page.url)
                        # For navigate actions, validate destination is not visually blank — retry up to 3 times.
                        if action.get("type") == "navigate":
                            target_url = action.get("url") or rt._page.url
                            if (target_url or "").strip().lower() not in ("about:blank", ""):
                                for _nav_retry in range(4):  # initial check + 3 retries
                                    nav_shot = await persistence._capture_page_screenshot(rt._page)
                                    nav_blank = bool(nav_shot and nav_shot.get("data") and replay_actions._screenshot_looks_blank(rt.base64.b64decode(nav_shot["data"])))
                                    if not nav_blank:
                                        break
                                    if _nav_retry == 3:
                                        raise rt.ReplayError(f"navigation to {target_url!r} still blank after 3 retries")
                                    rt.log.warning("Navigate to %r blank (retry %d/3) — re-navigating", target_url, _nav_retry + 1)
                                    await workflow_helpers._navigate_current_page(target_url)
                                    await replay_actions._wait_for_page_load_best_effort(rt._page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
                except Exception as e:
                    ok = False
                    rt.log.warning("Replay action failed at step %s: %s", step.get("step_id"), e)
                    challenge = await replay_actions._detect_challenge_page(rt._page)
                    if challenge.get("detected"):
                        persistence._record_event("replay_challenge_detected", "system", {
                            "step_id": step.get("step_id"),
                            "challenge": challenge,
                            "final_url": rt._page.url,
                        }, screencast_before=await persistence._capture_page_screenshot(rt._page, metadata={"evidence": "challenge"}))
                        rt._replay_resume_state = {
                            "next_step_index": i,
                            "workflow_id": prepared.get("workflow_id"),
                            "failed_step_id": step.get("step_id"),
                            "overrides": overrides or {},
                            "skip_step_ids": sorted(skipped_step_ids),
                            "application_id": application_id or rt._active_application_id,
                        }
                        await workflow_helpers._broadcast_workflow_status("waiting_for_user", step_id=step.get("step_id"))
                        await agent._set_mode("human")
                        break
                    await replay_actions._recover_blank_or_partial_page(rt._page, (metadata.get("url_before") or prepared.get("start_url") or "").strip())
                    if await replay_actions._dismiss_blocking_overlay(rt._page, step.get("action")):
                        try:
                            await replay_actions._dispatch_action(rt._page, step["action"], metadata)
                            ok = True
                        except Exception as retry_e:
                            rt.log.warning("Replay action still failed after overlay/page recovery at step %s: %s", step.get("step_id"), retry_e)
                if ok:
                    t_validate = persistence._now()
                    await workflow_helpers._replay_trace("validation", f"Validating goal: {goal}", step_id=step.get("step_id"), validation=validation)
                    ok = await replay_actions._check_validation(rt._page, validation, pre_count, step.get("action"), metadata)
                    if not ok and (step.get("action") or {}).get("type") == "click" and validation.get("type") == "clickEffect":
                        ok = await replay_actions._upcoming_step_target_visible(rt._page, steps, i)
                    # If a click step with ifExists validation fails because the element is now
                    # gone, the click successfully dismissed it (popup/notification close).
                    # Only applies when action selector == validation selector (same element),
                    # so steps where the validation checks a DIFFERENT element (e.g. step 6
                    # clicks Next but validates the next-page file input) are not affected.
                    if not ok and action.get("type") == "click" and validation.get("type") == "ifExists":
                        _act_sel = (action.get("selector") or "").strip()
                        _val_sel = (validation.get("selector") or "").strip()
                        if _act_sel and _val_sel and _act_sel == _val_sel:
                            try:
                                if await rt._page.locator(_val_sel).count() == 0:
                                    rt.log.info("Step %s: click dismissed ifExists element — treating as ok", step_id)
                                    ok = True
                            except Exception:
                                pass
                    persistence._telemetry_phase("validate_ms", (persistence._now() - t_validate) * 1000)
                if not ok:
                    persistence._record_event("replay_step_failure", "system", {
                        "step_id": step.get("step_id"),
                        "action": step.get("action"),
                        "validation": validation,
                        "final_url": rt._page.url,
                        "title": await rt._page.title() if rt._page else "",
                    }, screencast_before=await persistence._capture_page_screenshot(rt._page, metadata={"evidence": "failure"}))
                    if rt._GEMINI_API_KEY:
                        passed, waiting = await replay_actions._run_replay_recovery(step, validation)
                        persistence._record_event("replay_recovery_result", "system", {
                            "step_id": step.get("step_id"),
                            "passed": passed,
                            "waiting_for_user": waiting,
                            "validation": validation,
                            "final_url": rt._page.url,
                            "title": await rt._page.title() if rt._page else "",
                        }, screencast_before=await persistence._capture_page_screenshot(rt._page, metadata={"evidence": "recovery_or_handoff"}))
                        if passed:
                            ok = True
                        if waiting:
                            rt._replay_resume_state = {
                                "next_step_index": i + 1,
                                "workflow_id": prepared.get("workflow_id"),
                                "failed_step_id": step.get("step_id"),
                                "overrides": overrides or {},
                                "skip_step_ids": sorted(skipped_step_ids),
                            }
                            await workflow_helpers._broadcast_workflow_status("waiting_for_user", step_id=step.get("step_id"))
                            break
                        if not passed:
                            rt._replay_resume_state = {
                                "next_step_index": i,
                                "workflow_id": prepared.get("workflow_id"),
                                "failed_step_id": step.get("step_id"),
                                "overrides": overrides or {},
                                "skip_step_ids": sorted(skipped_step_ids),
                            }
                            await workflow_helpers._broadcast_workflow_status("failed", message=f"Step {step.get('step_id')} failed after recovery")
                            await agent._set_mode("human")
                            break
                    else:
                        rt._replay_resume_state = {
                            "next_step_index": i,
                            "workflow_id": prepared.get("workflow_id"),
                            "failed_step_id": step.get("step_id"),
                            "overrides": overrides or {},
                            "skip_step_ids": sorted(skipped_step_ids),
                            "application_id": application_id or rt._active_application_id,
                        }
                        await workflow_helpers._broadcast_workflow_status("failed", message=f"Step {step.get('step_id')} failed; no LLM for recovery")
                        await agent._set_mode("human")
                        break
                await workflow_helpers._broadcast_workflow_status("replaying", current_step=i + 1, step_count=len(steps), step_id=step.get("step_id"), goal=goal)
                await workflow_helpers._replay_trace("step_done", f"Step {i + 1}/{len(steps)} finished: {goal}", step_id=step.get("step_id"), goal=goal)
                if (rt._replay_pause_requested or pause_after_step) and (i + 1) < len(steps):
                    rt._replay_pause_requested = False
                    rt._replay_resume_state = {
                        "next_step_index": i + 1,
                        "workflow_id": prepared.get("workflow_id"),
                        "failed_step_id": step.get("step_id"),
                        "overrides": overrides or {},
                        "paused": True,
                        "skip_step_ids": sorted(skipped_step_ids),
                        "application_id": application_id or rt._active_application_id,
                    }
                    await workflow_helpers._broadcast_workflow_status(
                        "paused",
                        step_id=step.get("step_id"),
                        next_step_index=i + 1,
                        step_count=len(steps),
                        goal=goal,
                    )
                    await workflow_helpers._replay_trace("paused", f"Replay paused after stable step boundary: {goal}", step_id=step.get("step_id"), goal=goal)
                    await agent._set_mode("human")
                    break
            finally:
                try:
                    if rt._current_step_telemetry is not None:
                        try:
                            post_value = await workflow_helpers._read_validation_target_value(rt._page, validation)
                            if post_value is not None:
                                rt._current_step_telemetry["validation_post_value"] = (post_value or "")[:200]
                        except Exception:
                            pass
                        try:
                            rt._current_step_telemetry["validation_pass"] = bool(ok)
                        except (NameError, UnboundLocalError):
                            rt._current_step_telemetry["validation_pass"] = None
                        persistence._telemetry_phase("step_total_ms", (persistence._now() - step_t0) * 1000)
                        wb = rt._current_step_telemetry.get("resolved_selector_writeback")
                        if wb and rt._current_step_telemetry.get("validation_pass"):
                            try:
                                if workflow_helpers._apply_selector_writeback(step.get("step_id"), wb):
                                    p = workflow_helpers._write_proposed_workflow()
                                    if p:
                                        rt._current_step_telemetry["writeback_path"] = str(p)
                            except Exception as wb_err:
                                rt.log.debug("selector writeback failed for step %s: %s", step.get("step_id"), wb_err)
                        persistence._record_step_outcome(rt._current_step_telemetry)
                finally:
                    rt._current_step_telemetry = None
        else:
            persistence._record_event("replay_complete", "system", {
                "workflow_id": prepared.get("workflow_id"),
                "step_count": len(steps),
                "final_url": rt._page.url,
                "title": await rt._page.title() if rt._page else "",
            }, screencast_before=await persistence._capture_page_screenshot(rt._page, metadata={"evidence": "final"}))
            await workflow_helpers._broadcast_workflow_status("complete", step_count=len(steps))
            rt._replay_resume_state = None
    finally:
        rt._is_replaying = False
        rt._replay_pause_requested = False
        rt._replay_task = None
        try:
            await browser_session._write_report_evidence_frame("replay_final")
        except Exception as e:
            rt.log.debug("Could not write final replay evidence frame: %s", e)
        if rt._frame_capture_dir == replay_frames_dir:
            rt._frame_capture_dir = None
        try:
            frames = await agent._stitch_frames_to_video(replay_frames_dir, replay_report_dir / "replay_video.mp4")
            rt.log.info("Replay video saved to %s (%d frames)", replay_report_dir / "replay_video.mp4", frames)
            await workflow_helpers._broadcast_workflow_status(
                "replay_artifacts_saved",
                replay_video=str(replay_report_dir / "replay_video.mp4"),
                replay_video_frames=frames,
            )
        except Exception as e:
            rt.log.warning("Failed to save replay video: %s", e)
        finally:
            rt.shutil.rmtree(replay_frames_dir, ignore_errors=True)
        await agent._set_mode("human")


async def _stop_replay():
    rt._replay_pause_requested = False
    if rt._replay_task and not rt._replay_task.done():
        rt._replay_task.cancel()
        try:
            await rt._replay_task
        except rt.asyncio.CancelledError:
            pass
    rt._replay_task = None
    rt._replay_resume_state = None
    await workflow_helpers._broadcast_workflow_status("stopped")


async def _pause_replay():
    if rt._replay_task and not rt._replay_task.done():
        rt._replay_pause_requested = True
        await workflow_helpers._broadcast_workflow_status("pausing", message="Replay will pause after the current step reaches a stable boundary")
        return
    await workflow_helpers._broadcast_workflow_status("blocked", reason="no replay running")


async def _resume_replay(skip_step_ids=None):
    if not rt._loaded_workflow:
        await workflow_helpers._broadcast_workflow_status("failed", message="No workflow loaded")
        return
    if not rt._replay_resume_state:
        await workflow_helpers._broadcast_workflow_status("blocked", reason="no replay waiting to resume")
        return
    if rt._replay_task and not rt._replay_task.done():
        await workflow_helpers._broadcast_workflow_status("blocked", reason="replay in progress")
        return
    rt._replay_task = rt.asyncio.create_task(_run_replay(
        rt._loaded_workflow,
        rt._replay_resume_state.get("overrides") or {},
        start_step_index=rt._replay_resume_state.get("next_step_index", 0),
        resume=True,
        skip_step_ids=skip_step_ids if skip_step_ids is not None else rt._replay_resume_state.get("skip_step_ids"),
        application_id=rt._replay_resume_state.get("application_id"),
    ))


async def _step_replay(skip_step_ids=None):
    if not rt._loaded_workflow:
        await workflow_helpers._broadcast_workflow_status("failed", message="No workflow loaded")
        return
    if not rt._replay_resume_state:
        await workflow_helpers._broadcast_workflow_status("blocked", reason="no paused replay to step")
        return
    if rt._replay_task and not rt._replay_task.done():
        await workflow_helpers._broadcast_workflow_status("blocked", reason="replay in progress")
        return
    rt._replay_task = rt.asyncio.create_task(_run_replay(
        rt._loaded_workflow,
        rt._replay_resume_state.get("overrides") or {},
        start_step_index=rt._replay_resume_state.get("next_step_index", 0),
        resume=True,
        pause_after_step=True,
        skip_step_ids=skip_step_ids if skip_step_ids is not None else rt._replay_resume_state.get("skip_step_ids"),
        application_id=rt._replay_resume_state.get("application_id"),
    ))
