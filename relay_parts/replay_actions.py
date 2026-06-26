import unicodedata

from . import runtime as rt
from . import persistence as persistence
from . import workflow_helpers as workflow_helpers
from . import workflow_building as workflow_building
from . import browser_session as browser_session
from . import agent as agent

async def _start_recording():
    if rt._is_replaying:
        await workflow_helpers._broadcast_workflow_status("blocked", reason="replay in progress")
        return
    await agent._set_mode("human")
    session_id = await browser_session._ensure_active_session()
    rt._recording_workflow_id = workflow_helpers._workflow_id()
    rt._recording_session_id = session_id
    rt._recording_started_at = persistence._now()
    rt._recording_agent_history_start = 0
    if rt._current_agent and getattr(rt._current_agent, "history", None):
        rt._recording_agent_history_start = len(getattr(rt._current_agent.history, "history", []) or [])
    rt._loaded_workflow = None
    rt._is_recording = True
    # Start fresh per-session component telemetry. If a previous run reused this
    # session_id (e.g. reconnect), drop the old log so the next report only
    # contains the current run's outcomes.
    rt._session_step_outcomes.pop(session_id, None)
    persistence._record_event(
        "workflow_record_start",
        "system",
        {"workflow_id": rt._recording_workflow_id, "start_url": rt._page.url if rt._page else ""},
        session_id=session_id,
    )
    await workflow_helpers._broadcast_workflow_status("recording", step_count=0)
    rt.log.info("Workflow recording started: %s", rt._recording_workflow_id)


async def _stop_recording():
    if not rt._is_recording:
        return
    await workflow_helpers._flush_key_buffer()
    if rt._current_agent and getattr(rt._current_agent, "history", None):
        await agent._record_browser_use_history(rt._current_agent.history, rt._recording_session_id or await browser_session._ensure_active_session())
    session_id = rt._recording_session_id or await browser_session._ensure_active_session()
    workflow_id = rt._recording_workflow_id or workflow_helpers._workflow_id()
    stop_ts = persistence._now()
    persistence._record_event("workflow_record_stop", "system", {"workflow_id": workflow_id}, session_id=session_id)
    rt._is_recording = False
    rt._loaded_workflow = workflow_building._build_workflow_from_events(session_id, rt._recording_started_at, stop_ts, workflow_id)
    await workflow_helpers._broadcast_workflow_status("loaded", step_count=len(rt._loaded_workflow.get("steps", [])), name=rt._loaded_workflow.get("name", "recorded workflow"))
    rt.log.info("Workflow recording stopped: %s (%d steps)", workflow_id, len(rt._loaded_workflow.get("steps", [])))


async def _resolve_locator(page, action):
    selector = action.get("selector", "")
    if workflow_helpers._is_xpath_selector(selector) and not str(selector).strip().startswith("xpath="):
        selector = "xpath=" + str(selector).strip()
    if isinstance(selector, str) and selector.startswith("role="):
        m = rt.re.match(r"role=([^:]+):name=(.*)", selector)
        if m:
            return page.get_by_role(m.group(1), name=m.group(2), exact=True)
    if "frame_selector" in action:
        frame = page.frame_locator(action["frame_selector"])
        if "selector_chain" in action:
            loc = frame.locator(action["selector_chain"][0])
            for part in action["selector_chain"][1:]:
                loc = loc.locator(part)
            return loc
        return frame.locator(selector)
    if "selector_chain" in action:
        loc = page.locator(action["selector_chain"][0])
        for part in action["selector_chain"][1:]:
            loc = loc.locator(part)
        return loc
    return page.locator(selector)


def _locator_from_selector_value(page, selector: str):
    selector = str(selector or "")
    if workflow_helpers._is_xpath_selector(selector) and not selector.strip().startswith("xpath="):
        selector = "xpath=" + selector.strip()
    if selector.startswith("role="):
        m = rt.re.match(r"role=([^:]+):name=(.*)", selector)
        if m:
            return page.get_by_role(m.group(1), name=m.group(2), exact=True)
    if selector.startswith("text="):
        return page.get_by_text(selector[len("text="):], exact=True)
    return page.locator(selector)


def _semantic_locator_candidates(page, action: dict, metadata: dict | None = None) -> list[tuple[str, object]]:
    metadata = metadata or {}
    role = (metadata.get("role") or metadata.get("element_role") or action.get("role") or action.get("element_role") or "").strip()
    tag = (metadata.get("tag") or action.get("tag") or "").strip().lower()
    name = (metadata.get("role_name") or metadata.get("element_name") or action.get("role_name") or action.get("element_name") or "").strip()
    text = (metadata.get("visible_text") or metadata.get("element_text") or action.get("visible_text") or action.get("element_text") or "").strip()
    aria_label = (metadata.get("aria_label") or action.get("aria_label") or "").strip()
    label_text = (metadata.get("nearby_label_text") or action.get("nearby_label_text") or action.get("label_text") or "").strip()
    element_id = (metadata.get("id") or action.get("id") or "").strip()
    element_name_attr = (metadata.get("name") or action.get("name") or "").strip()
    href = (metadata.get("href") or "").strip()
    candidates: list[tuple[str, object]] = []

    # ID is the most reliable selector — try it first so a unique ID match wins
    # before any ambiguous near-label or semantic selector gets a chance.
    if element_id:
        candidates.append(("id", page.locator(f'[id="{workflow_helpers._css_attr_value(element_id)}"]')))

    for selector in (action.get("semantic_selectors") or []) + (metadata.get("semantic_selectors") or []):
        if not selector:
            continue
        if selector.startswith("role="):
            m = rt.re.match(r"role=([^:]+):name=(.*)", selector)
            if m:
                candidates.append(("semantic-role", page.get_by_role(m.group(1), name=m.group(2), exact=True)))
        else:
            candidates.append(("semantic-selector", page.locator(selector)))
    if element_name_attr and tag:
        candidates.append(("name", page.locator(f'{tag}[name="{workflow_helpers._css_attr_value(element_name_attr)}"]')))
    if aria_label:
        candidates.append(("aria-label", page.locator(f'[aria-label="{workflow_helpers._css_attr_value(aria_label)}"]')))
    if not role:
        if tag == "a":
            role = "link"
        elif tag == "button":
            role = "button"
        elif tag in {"input", "textarea"}:
            role = "textbox"
        elif tag == "select":
            role = "combobox"
    if role and name:
        candidates.append((f"role:{role}", page.get_by_role(role, name=name, exact=True)))
        candidates.append((f"role:{role}-partial", page.get_by_role(role, name=name, exact=False)))
    if label_text and tag == "input":
        candidates.append(("label", page.get_by_label(label_text, exact=True)))
        candidates.append(("label-partial", page.get_by_label(label_text, exact=False)))
    if label_text:
        candidates.append(("near-label", page.locator(f':text("{workflow_helpers._css_attr_value(label_text)}")').locator("..").locator("input, button, label")))
    if tag == "a" and href:
        candidates.append(("href", page.locator(f'a[href="{workflow_helpers._css_attr_value(href)}"]')))
        parsed_href = rt.urlparse(href)
        if parsed_href.path:
            candidates.append(("href-path", page.locator(f'a[href*="{workflow_helpers._css_attr_value(parsed_href.path)}"]')))
    _text_target = name or text or label_text
    # Short-text div/span: first try in any currently-open antd dropdown (unambiguous),
    # then fall back to general text matching.  Long text (checkbox labels etc.) is
    # intentionally excluded from div/span text matching — clicking the label div does
    # not toggle the underlying input.
    if _text_target and tag in {"div", "span"} and len(_text_target) <= 30:
        candidates.append((
            "antd-option",
            page.locator(
                ".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option"
            ).filter(has_text=_text_target),
        ))
    if _text_target and (
        tag in {"a", "button", "label"}
        or (tag in {"div", "span"} and len(_text_target) <= 30)
    ):
        candidates.append(("text", page.get_by_text(_text_target, exact=True)))
        candidates.append(("text-partial", page.get_by_text(_text_target, exact=False)))

    # Context-aware candidates from capture-time enrichment (row/column/section).
    row_label = (metadata.get("row_label") or action.get("row_label") or "").strip()
    column_label = (metadata.get("column_label") or action.get("column_label") or "").strip()
    nth_in_parent = int(metadata.get("nth_in_parent") or action.get("nth_in_parent") or 0)
    section_text = (metadata.get("parent_section_text") or action.get("parent_section_text") or "").strip()

    if row_label and column_label:
        # Strongest: element in a row containing the row header text, inside a column with that header
        row_loc = page.locator(f'tr:has(:text("{workflow_helpers._css_attr_value(row_label)}"))')
        candidates.append(("table-row-col", row_loc.locator(f':text("{workflow_helpers._css_attr_value(column_label)}")')))
        candidates.append(("table-row-child", row_loc.locator(f'{tag or "td"}, td').first))
    elif row_label:
        row_loc = page.locator(f'tr:has(:text("{workflow_helpers._css_attr_value(row_label)}"))')
        candidates.append(("table-row", row_loc.locator(f'{tag or "td"}, td').first))
    if nth_in_parent > 0 and section_text:
        sec_loc = page.locator(f'table:near(:text("{workflow_helpers._css_attr_value(section_text)}"))')
        candidates.append(("section-nth-row", sec_loc.locator(f'tbody > tr:nth-child({nth_in_parent})')))

    return candidates


async def _llm_self_heal_selector(page, action: dict, metadata: dict | None = None) -> str | None:
    """Ask the LLM to locate an element using a page snapshot when all deterministic selectors fail.

    Inspired by stagehand's takeDeterministicAction self-heal: capture fresh DOM state,
    ask the LLM to identify the element, return a single selector to retry with.
    """
    if rt.AGENT_LLM_PROVIDER == "gemini" and not rt._GEMINI_API_KEY:
        return None
    metadata = metadata or {}
    signature = (metadata.get("element_signature") or action.get("element_signature") or "").strip()
    element_name = (metadata.get("element_name") or action.get("element_name") or "").strip()
    row_label = (metadata.get("row_label") or action.get("row_label") or "").strip()
    column_label = (metadata.get("column_label") or action.get("column_label") or "").strip()
    section_text = (metadata.get("parent_section_text") or action.get("parent_section_text") or "").strip()
    description = signature or element_name or f"row={row_label}, col={column_label}" or action.get("selector", "")

    try:
        from browser_use.llm.messages import UserMessage, SystemMessage

        # Build a concise page snapshot: visible text grouped by interactive elements
        snapshot_text = await page.evaluate(r"""
            () => {
              const items = [];
              const els = document.querySelectorAll('button,a,input,select,textarea,[role],[data-testid],td,th');
              for (const el of els) {
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                const text = (el.innerText || el.textContent || el.getAttribute('aria-label') || '').replace(/\s+/g,' ').trim().slice(0,80);
                const role = el.getAttribute('role') || el.tagName.toLowerCase();
                const id = el.id ? '#'+el.id : '';
                if (text) items.push(`[${role}${id}] "${text}"`);
              }
              return items.slice(0, 200).join('\n');
            }
        """)
        prompt = (
            f"Page snapshot (interactive elements):\n{snapshot_text}\n\n"
            f"Find a Playwright selector (CSS or role= or text=) for the element matching: {description}\n"
            f"Return ONLY the selector string, nothing else."
        )
        model_names = rt._active_agent_model_names()
        for model_name in model_names:
            try:
                llm = rt._make_agent_llm(model_name)
                t0 = persistence._now()
                response = await llm.ainvoke([SystemMessage(content="You are a browser automation assistant. Respond with a single Playwright selector."), UserMessage(content=prompt)])
                persistence._telemetry_phase("self_heal_ms", (persistence._now() - t0) * 1000)
                usage = getattr(response, "usage", None)
                if usage is not None:
                    persistence._telemetry_add_tokens({
                        "prompt_tokens": getattr(usage, "prompt_tokens", None),
                        "completion_tokens": getattr(usage, "completion_tokens", None),
                        "total_tokens": getattr(usage, "total_tokens", None),
                        "calls": 1,
                    })
                else:
                    persistence._telemetry_add_tokens({"calls": 1})
                selector = (response.completion or "").strip().strip("`").strip()
                if selector and len(selector) < 500:
                    rt.log.info("LLM self-heal proposed selector: %s", selector)
                    return selector
            except Exception as e:
                if rt._is_transient_llm_error(e) and model_name != model_names[-1]:
                    continue
                rt.log.debug("LLM self-heal failed with model %s: %s", model_name, e)
                break
    except Exception as e:
        rt.log.debug("LLM self-heal setup error: %s", e)
    return None


_FINGERPRINT_JS = r"""
(el) => {
  if (!el) return null;
  const clean = (s, lim=160) => String(s||"").replace(/\s+/g," ").trim().slice(0,lim);
  // Mirror the capture-time ancestorRoles format: [{role, name}, ...]. The capture skips
  // generic wrapper tags (div/span/p/li/ul/ol) when no explicit role is set.
  const SKIP_TAGS = new Set(["div", "span", "p", "li", "ul", "ol"]);
  const ancRoles = [];
  let p = el.parentElement;
  while (p && ancRoles.length < 5) {
    const explicit = p.getAttribute && p.getAttribute("role");
    const tag = p.tagName ? p.tagName.toLowerCase() : "";
    let r = "";
    if (explicit && explicit !== "generic") {
      r = explicit;
    } else if (!SKIP_TAGS.has(tag) && tag) {
      r = tag;
    }
    if (r) {
      const ariaLabel = clean(p.getAttribute && p.getAttribute("aria-label") || "");
      const name = ariaLabel || clean((p.innerText || ""), 60);
      ancRoles.push({role: r, name: name.slice(0, 60)});
    }
    p = p.parentElement;
    if (!p || p === document.body) break;
  }
  let label = "";
  try {
    if (el.id) {
      const lab = document.querySelector('label[for="' + (CSS.escape ? CSS.escape(el.id) : el.id) + '"]');
      if (lab) label = lab.innerText || "";
    }
    if (!label) {
      const wrap = el.closest && el.closest("label");
      if (wrap) label = wrap.innerText || "";
    }
  } catch (e) {}
  const tag = el.tagName ? el.tagName.toLowerCase() : "";
  return {
    role: el.getAttribute("role") || tag,
    tag: tag,
    name: clean(el.getAttribute("aria-label") || (el.innerText || "") || (el.value || "")),
    id: el.id || "",
    label: clean(label),
    ancestor_roles: ancRoles,
  };
}
"""


def _ancestor_role_string(entry) -> str:
    """Normalise an ancestor entry to a `role` string. Capture stores objects
    ({role, name}), older code paths may have plain strings."""
    if isinstance(entry, dict):
        return str(entry.get("role") or "").lower()
    return str(entry or "").lower()


async def _fingerprint_match(loc, action: dict, metadata: dict | None = None, *, threshold: int = rt.MULTI_MATCH_FINGERPRINT_THRESHOLD) -> bool:
    """Compare a locator's first matched element against the recorded fingerprint.

    Scoring: id=2 (highly discriminating), role=1, tag=1, name=1, label=1, ancestor-prefix=1.
    A match is accepted iff total score >= threshold AND at least one **discriminating**
    signal (id / name / label / ancestor-prefix) agrees. Without a discriminating signal,
    role+tag alone (which two siblings of the same kind both satisfy) is rejected.
    Returns False on any error or when no recorded signals exist to compare.
    """
    metadata = metadata or {}
    rec_role = (action.get("element_role") or metadata.get("element_role") or "").lower()
    rec_tag = (action.get("tag") or metadata.get("tag") or "").lower()
    rec_name = workflow_helpers._clean_text(
        action.get("role_name") or action.get("element_name")
        or metadata.get("role_name") or metadata.get("element_name")
    ).lower()
    rec_id = (action.get("id") or metadata.get("id") or "").strip()
    rec_label = workflow_helpers._clean_text(action.get("nearby_label_text") or metadata.get("nearby_label_text")).lower()
    rec_ancestors_raw = (action.get("ancestor_roles") or metadata.get("ancestor_roles") or [])[:3]
    rec_ancestors = [_ancestor_role_string(a) for a in rec_ancestors_raw]
    rec_ancestors = [a for a in rec_ancestors if a]
    if not any([rec_role, rec_id, rec_name, rec_label, rec_ancestors]):
        return False
    try:
        actual = await loc.first.evaluate(_FINGERPRINT_JS)
    except Exception as e:
        rt.log.debug("Fingerprint evaluation failed: %s", e)
        return False
    if not actual:
        return False
    score = 0
    has_discriminating = False
    if rec_id and actual.get("id") == rec_id:
        score += 2
        has_discriminating = True
    if rec_role and (actual.get("role") or "").lower() == rec_role:
        score += 1
    if rec_tag and (actual.get("tag") or "").lower() == rec_tag:
        score += 1
    actual_name = (actual.get("name") or "").lower()
    if rec_name and actual_name and (rec_name in actual_name or actual_name in rec_name):
        score += 1
        has_discriminating = True
    actual_label = (actual.get("label") or "").lower()
    if rec_label and actual_label and (rec_label in actual_label or actual_label in rec_label):
        score += 1
        has_discriminating = True
    if rec_ancestors:
        actual_anc_raw = (actual.get("ancestor_roles") or [])[:3]
        actual_anc = [_ancestor_role_string(a) for a in actual_anc_raw]
        actual_anc = [a for a in actual_anc if a]
        if actual_anc and actual_anc[: len(rec_ancestors)] == rec_ancestors:
            score += 1
            has_discriminating = True
    return score >= threshold and has_discriminating


async def _coordinate_replay_resolve(page, action: dict, metadata: dict | None = None):
    """Cheap, guarded fallback tier: if the action carries recorded click coordinates,
    re-run the selector capture at that coordinate on the live page, and only return a
    locator when the resulting selector is unique AND the matched element fingerprints
    against the recorded element. Returns ``(locator, captured_selector)`` or ``None``."""
    metadata = metadata or {}
    x = action.get("x")
    if x is None:
        x = metadata.get("x")
    y = action.get("y")
    if y is None:
        y = metadata.get("y")
    if x is None or y is None:
        return None
    try:
        captured = await workflow_helpers._capture_selector_at(int(x), int(y))
    except Exception as e:
        rt.log.debug("coordinate-replay capture failed at (%s, %s): %s", x, y, e)
        return None
    sel = (captured or {}).get("selector")
    if not sel:
        return None
    try:
        loc = page.locator(sel)
        count = await loc.count()
    except Exception as e:
        rt.log.debug("coordinate-replay locator build failed for %r: %s", sel, e)
        return None
    if count != 1:
        return None
    if not await _fingerprint_match(loc, action, metadata):
        return None
    return loc, sel


async def _resolve_replay_locator(page, action: dict, metadata: dict | None = None, *, allow_llm_heal: bool = True):
    t_resolve = persistence._now()
    candidates: list[tuple[str, object]] = []
    await workflow_helpers._replay_trace(
        "selector_search",
        f"Searching for element for goal: {workflow_helpers._action_goal(action)}",
        selector=action.get("selector", ""),
        action_type=action.get("type"),
        step_id=(rt._current_step_telemetry or {}).get("step_id"),
    )
    candidates.extend(_semantic_locator_candidates(page, action, metadata))
    if action.get("selector") and (not workflow_helpers._is_xpath_selector(action.get("selector")) or not rt.WORKFLOW_NORMALIZATION_ENABLED):
        candidates.append(("primary", await _resolve_locator(page, action)))
    for selector in (action.get("fallback_selectors") or []) + ((metadata or {}).get("fallback_selectors", []) or []):
        if selector and selector != action.get("selector"):
            if rt.WORKFLOW_NORMALIZATION_ENABLED and workflow_helpers._is_xpath_selector(selector):
                continue
            fallback_action = dict(action)
            fallback_action.pop("selector_chain", None)
            fallback_action["selector"] = selector
            candidates.append(("fallback", await _resolve_locator(page, fallback_action)))

    errors = []
    for source, loc in candidates:
        try:
            count = await loc.count()
        except Exception as e:
            errors.append(f"{source}: {e}")
            persistence._telemetry_append("selector_candidates", {"source": source, "error": str(e)[:200]})
            continue
        persistence._telemetry_append("selector_candidates", {"source": source, "count": count})
        if count == 1:
            rt.log.info("Replay locator resolved via %s", source)
            persistence._telemetry_set("selector_chosen", {"source": source, "count": 1})
            persistence._telemetry_set("chosen_via", "unique")
            persistence._telemetry_phase("resolve_ms", (persistence._now() - t_resolve) * 1000)
            await workflow_helpers._replay_trace("selector_matched", f"Matched selector via {source}", source=source, count=count)
            await workflow_helpers._broadcast_selector_highlight(loc, workflow_helpers._action_goal(action), source)
            return loc
        if count > 1 and count <= rt.MULTI_MATCH_FIRST_CAP and source.startswith(("semantic", "role", "label", "text", "aria", "id", "name", "table")):
            if await _fingerprint_match(loc, action, metadata):
                rt.log.info("Replay locator resolved via %s first match with fingerprint (%d matches)", source, count)
                persistence._telemetry_set("selector_chosen", {"source": source, "count": count})
                persistence._telemetry_set("chosen_via", "first_with_fingerprint")
                persistence._telemetry_phase("resolve_ms", (persistence._now() - t_resolve) * 1000)
                await workflow_helpers._replay_trace("selector_matched", f"Matched {count} candidates via {source}; using fingerprinted first match", source=source, count=count)
                await workflow_helpers._broadcast_selector_highlight(loc.first, workflow_helpers._action_goal(action), source)
                return loc.first
            errors.append(f"{source}: matched {count} elements (fingerprint mismatch)")
            continue
        errors.append(f"{source}: matched {count} elements")

    # All deterministic strategies failed — try the coordinate tier before the LLM.
    # Coordinate replay re-runs the recording-time selector capture at the recorded
    # (x, y), then accepts only when the freshly captured selector is unique AND the
    # matched element fingerprints against the recorded one. No LLM call, no token cost.
    coord_result = await _coordinate_replay_resolve(page, action, metadata)
    if coord_result is not None:
        coord_loc, coord_sel = coord_result
        rt.log.info("Replay locator resolved via coordinate tier: %s", coord_sel)
        persistence._telemetry_append("selector_candidates", {"source": "coordinate", "selector": coord_sel[:200], "count": 1})
        persistence._telemetry_set("selector_chosen", {"source": "coordinate", "selector": coord_sel[:500], "count": 1})
        persistence._telemetry_set("chosen_via", "coordinate")
        persistence._telemetry_set("resolved_selector_writeback", coord_sel)
        persistence._telemetry_phase("resolve_ms", (persistence._now() - t_resolve) * 1000)
        await workflow_helpers._replay_trace("selector_matched", "Matched selector from recorded coordinates", source="coordinate", selector=coord_sel, count=1)
        await workflow_helpers._broadcast_selector_highlight(coord_loc, workflow_helpers._action_goal(action), "coordinate")
        return coord_loc

    # Coordinate tier did not resolve — try LLM self-heal (stagehand pattern).
    if not allow_llm_heal:
        if errors:
            raise rt.ReplayError("; ".join(errors))
        raise rt.ReplayError("no locator candidates available")
    heal_selector = await _llm_self_heal_selector(page, action, metadata)
    if heal_selector:
        try:
            heal_loc = page.locator(heal_selector)
            count = await heal_loc.count()
            persistence._telemetry_append("selector_candidates", {"source": "self_heal", "selector": heal_selector[:200], "count": count})
            # Self-heal proposals are LLM-generated, so the cap is critical here: the worst
            # incident we've seen was a self-heal proposal of `td` matching 137 cells.
            # Unique match: accept (no fingerprint required — a 1-match LLM selector is the
            # equivalent of a deterministic unique candidate).
            # 2..CAP matches: accept .first only if a strong fingerprint check (threshold 3,
            # so id alone or role+label alone is not enough) confirms the match.
            # Beyond CAP: reject outright.
            if count == 1:
                rt.log.info("Replay locator resolved via LLM self-heal (unique match)")
                persistence._telemetry_set("selector_chosen", {"source": "self_heal", "selector": heal_selector[:500], "count": 1})
                persistence._telemetry_set("chosen_via", "self_heal")
                persistence._telemetry_set("resolved_selector_writeback", heal_selector)
                persistence._telemetry_phase("resolve_ms", (persistence._now() - t_resolve) * 1000)
                await workflow_helpers._replay_trace("selector_matched", "Matched selector from LLM self-heal", source="self_heal", selector=heal_selector, count=count)
                await workflow_helpers._broadcast_selector_highlight(heal_loc, workflow_helpers._action_goal(action), "self_heal")
                return heal_loc
            if 1 < count <= rt.MULTI_MATCH_FIRST_CAP and await _fingerprint_match(heal_loc, action, metadata, threshold=3):
                rt.log.info("Replay locator resolved via LLM self-heal first match with strong fingerprint (%d matches)", count)
                persistence._telemetry_set("selector_chosen", {"source": "self_heal", "selector": heal_selector[:500], "count": count})
                persistence._telemetry_set("chosen_via", "self_heal_with_fingerprint")
                persistence._telemetry_set("resolved_selector_writeback", heal_selector)
                persistence._telemetry_phase("resolve_ms", (persistence._now() - t_resolve) * 1000)
                await workflow_helpers._replay_trace("selector_matched", f"Matched {count} LLM self-heal candidates; using fingerprinted first match", source="self_heal", selector=heal_selector, count=count)
                await workflow_helpers._broadcast_selector_highlight(heal_loc.first, workflow_helpers._action_goal(action), "self_heal")
                return heal_loc.first
            errors.append(f"llm-self-heal: matched {count} elements (rejected: ambiguous or weak fingerprint)")
        except Exception as e:
            errors.append(f"llm-self-heal: {e}")
            persistence._telemetry_append("selector_candidates", {"source": "self_heal", "error": str(e)[:200]})

    if errors:
        raise rt.ReplayError("; ".join(errors))
    raise rt.ReplayError("no locator candidates available")


def _resolve_upload_path(path: str) -> str:
    if not path:
        raise rt.ReplayError("upload_file missing path")
    candidate = rt.Path(path)
    if candidate.exists():
        return str(candidate)
    basename = candidate.name
    for staged in rt._staged_file_paths:
        staged_path = rt.Path(staged)
        if staged_path.name == basename and staged_path.exists():
            return str(staged_path)
    raise rt.ReplayError(f"upload file not found: {path}")


async def _first_usable_locator(candidates: list[tuple[str, object]]):
    errors = []
    for source, loc in candidates:
        try:
            count = await loc.count()
        except Exception as e:
            errors.append(f"{source}: {e}")
            continue
        if count > 0:
            rt.log.info("Locator resolved via %s (%d matches)", source, count)
            return loc.first
        errors.append(f"{source}: matched 0 elements")
    raise rt.ReplayError("; ".join(errors) if errors else "no locator candidates available")


async def _capture_page_state(page) -> dict:
    try:
        return await page.evaluate(
            r"""
            () => {
              const visible = (el) => {
                const s = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return s.visibility !== "hidden" && s.display !== "none" && r.width > 0 && r.height > 0;
              };
              const text = (document.body && document.body.innerText || "").replace(/\s+/g, " ").trim();
              const active = document.activeElement;
              const activeTag = active ? (active.tagName || "").toUpperCase() : "";
              const activeText = active ? [
                activeTag,
                active.id ? `#${active.id}` : "",
                active.getAttribute("name") ? `[name=${active.getAttribute("name")}]` : "",
                active.getAttribute("aria-label") || "",
                active.getAttribute("placeholder") || "",
                active.getAttribute("role") || "",
                active.type || "",
                activeTag === "BODY" || activeTag === "HTML" ? "" : (active.innerText || active.textContent || "").replace(/\s+/g, " ").trim().slice(0, 120),
              ].filter(Boolean).join("|") : "";
              return {
                url: location.href,
                title: document.title || "",
                body_text: text.slice(0, 4000),
                text_len: text.length,
                element_count: document.querySelectorAll("*").length,
                input_count: document.querySelectorAll("input, textarea, select").length,
                dialog_count: Array.from(document.querySelectorAll('[role="dialog"], dialog, .modal, [class*="modal"]')).filter(visible).length,
                popup_count: Array.from(document.querySelectorAll('[role="menu"], [role="listbox"], [role="dialog"], [popover], .dropdown-menu, [class*="dropdown"][class*="open"], .ant-picker-dropdown, [class*="picker-dropdown"]')).filter(visible).length,
                selected_text: Array.from(document.querySelectorAll('[aria-selected="true"], [aria-current], .active, [class*="selected"]')).filter(visible).map(el => (el.innerText || el.textContent || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim()).filter(Boolean).slice(0, 10).join(" | "),
                active_element: activeText,
              };
            }
            """,
        )
    except Exception:
        pass
    try:
        body_text = ""
        try:
            body_text = await page.locator("body").inner_text(timeout=1000)
        except Exception:
            body_text = ""
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {
            "url": getattr(page, "url", ""),
            "title": title,
            "body_text": workflow_helpers._clean_text(body_text, 4000),
            "text_len": len(rt.re.sub(r"\s+", " ", body_text or "").strip()),
            "element_count": await page.locator("*").count(),
            "input_count": await page.locator("input, textarea, select").count(),
            "dialog_count": await page.locator('[role="dialog"], dialog, .modal, [class*="modal"]').count(),
            "popup_count": await page.locator('[role="menu"], [role="listbox"], [role="dialog"], [popover], .dropdown-menu, [class*="dropdown"][class*="open"], .ant-picker-dropdown, [class*="picker-dropdown"]').count(),
            "selected_text": "",
            "active_element": "",
        }
    except Exception:
        return {"url": getattr(page, "url", ""), "title": "", "body_text": "", "text_len": 0, "element_count": 0, "input_count": 0, "dialog_count": 0, "popup_count": 0, "selected_text": "", "active_element": ""}


def _page_state_changed(before: dict | None, after: dict | None) -> bool:
    if not before or not after:
        return False
    if before.get("url") != after.get("url"):
        return True
    if before.get("title") != after.get("title"):
        return True
    if before.get("dialog_count") != after.get("dialog_count"):
        return True
    if before.get("popup_count") != after.get("popup_count"):
        return True
    if before.get("selected_text") != after.get("selected_text"):
        return True
    # active_element is captured in the snapshot for debugging/logging but is NOT used
    # as a state-change signal. Focus drift between before/after is normal (Tab navigation
    # timing, autofocus after dialog close, async settle) and was causing false positives
    # that chewed through recovery budget on otherwise-successful steps.
    return abs(int(after.get("text_len") or 0) - int(before.get("text_len") or 0)) > 20


async def _click_effect_observed(page, validation: dict, action: dict | None = None, metadata: dict | None = None) -> bool:
    before = validation.get("before_state") or {}
    after = await _capture_page_state(page)
    action = action or {}
    metadata = metadata or {}
    role = (action.get("role") or action.get("element_role") or metadata.get("role") or metadata.get("element_role") or "").lower()
    tag = (action.get("tag") or metadata.get("tag") or "").lower()
    text = workflow_helpers._clean_text(
        action.get("role_name") or action.get("element_name") or action.get("element_text")
        or metadata.get("role_name") or metadata.get("element_name") or metadata.get("element_text")
    ).lower()
    has_popup_hint = bool(
        action.get("aria_haspopup")
        or metadata.get("aria_haspopup")
        or action.get("aria_expanded")
        or metadata.get("aria_expanded")
    )
    can_change_dialog = has_popup_hint or role in {"button", "link", "menuitem"} or tag in {"button", "a"} or bool(
        rt.re.search(r"\b(open|apply|next|continue|details|view|edit|add|new|create)\b", text)
    )
    can_change_selection = role in {"tab", "radio", "menuitemradio", "menuitemcheckbox", "option"} or tag == "option"
    if before and (before.get("url") != after.get("url") or before.get("title") != after.get("title")):
        return True
    try:
        loc = await _validation_locator(page, validation, action, metadata)
        if await loc.count() == 0:
            return before.get("element_count") != after.get("element_count")
        first = loc.first
        focused = await first.evaluate("el => el === document.activeElement || el.contains(document.activeElement)", timeout=1000)
        tag = await first.evaluate("el => (el.tagName || '').toLowerCase()", timeout=1000)
        editable = await first.evaluate("el => el.isContentEditable || el.getAttribute('contenteditable') === 'true'", timeout=1000)
        if focused and (tag in {"input", "textarea", "select"} or editable):
            return True
        expanded = await first.get_attribute("aria-expanded", timeout=1000)
        if str(expanded).lower() == "true":
            return True
        controls = await first.get_attribute("aria-controls", timeout=1000)
        if controls:
            controlled = page.locator(f'[id="{workflow_helpers._css_attr_value(controls)}"]')
            if await controlled.count() > 0 and await controlled.first.is_visible(timeout=1000):
                return True
    except Exception as e:
        rt.log.debug("clickEffect target check failed: %s", e)
    if before and can_change_dialog and before.get("dialog_count") != after.get("dialog_count"):
        return True
    if before and can_change_selection and before.get("selected_text") != after.get("selected_text"):
        return True
    try:
        return has_popup_hint and int(after.get("popup_count") or 0) > int(before.get("popup_count") or 0)
    except Exception:
        return False


async def _visible_modal_count(page) -> int | None:
    try:
        return await page.evaluate(
            r"""
            (selector) => {
              const visible = (el) => {
                const s = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return s.visibility !== "hidden" && s.display !== "none" && r.width > 0 && r.height > 0;
              };
              return Array.from(document.querySelectorAll(selector)).filter(visible).length;
            }
            """,
            workflow_helpers._MODAL_CONTAINER_SELECTOR,
        )
    except Exception as e:
        rt.log.debug("Could not count visible modals: %s", e)
        return None


async def _replay_action_target_state(page, action: dict, metadata: dict | None = None) -> tuple[bool, bool]:
    try:
        loc = await _resolve_replay_locator(page, action, metadata, allow_llm_heal=False)
        count = await loc.count()
        if count == 0:
            return False, False
        for idx in range(min(count, 5)):
            if await loc.nth(idx).is_visible(timeout=250):
                return True, True
    except Exception:
        return False, False
    return True, False


async def _modal_dismiss_already_satisfied(page, action: dict | None, metadata: dict | None = None) -> bool:
    if not workflow_helpers._looks_like_modal_dismiss_action(action, metadata):
        return False
    visible_modals = await _visible_modal_count(page)
    if visible_modals is None or visible_modals > 0:
        return False
    target_attached, target_visible = await _replay_action_target_state(page, action or {}, metadata)
    if target_visible:
        return False
    if not target_attached and not workflow_helpers._has_modal_context(action, metadata):
        return False
    persistence._telemetry_set("modal_dismiss_already_satisfied", True)
    persistence._telemetry_set("modal_dismiss_label", workflow_helpers._action_label_text(action, metadata))
    return True


async def _page_health(page) -> dict:
    state = await _capture_page_state(page)
    try:
        ready = await page.evaluate("() => document.readyState")
    except Exception:
        ready = "unknown"
    text = (state.get("body_text") or "").casefold()
    # Browser-chrome error pages have these distinctive strings. "not found" alone is
    # too broad — it matches legitimate form error messages ("city not found", etc.)
    # and triggers unwarranted reload-recovery. Require the full HTTP-error context.
    browser_error = bool(rt.re.search(
        r"this site can.t be reached"
        r"|400 bad request"
        r"|plain http request was sent"
        r"|err_(?:connection_refused|name_not_resolved|tunnel_connection_failed|ssl_protocol_error|cert_authority_invalid|cert_common_name_invalid)"
        r"|404 not found|page not found|http error 404"
        r"|site can.t provide a secure connection",
        text,
    ))
    text_len = int(state.get("text_len") or 0)
    elements = int(state.get("element_count") or 0)
    inputs = int(state.get("input_count") or 0)
    # Blank only when there's no visible content AND no interactive shell (avoids false positives on
    # legitimately text-light pages or apps mid-render with inputs already in the DOM).
    # Also exclude pages with many DOM elements: an SPA that has loaded its shell (20+ nodes)
    # but hasn't hydrated text yet is not blank — it just needs more time.
    blank = ((text_len < 10 and inputs == 0 and elements < 20) or elements < 5)
    return {**state, "ready_state": ready, "blank": blank, "browser_error": browser_error}


def _screenshot_looks_blank(jpeg_bytes: bytes) -> bool:
    """Return True if screenshot appears visually blank (bright, uniform pixels)."""
    try:
        from PIL import Image
        import io, statistics
        img = Image.open(io.BytesIO(jpeg_bytes)).convert("L")
        thumb = img.resize((20, 20), Image.LANCZOS)
        pixels = list(thumb.getdata())
        return (sum(pixels) / len(pixels)) > 230 and statistics.variance(pixels) < 100
    except Exception:
        return True


async def _wait_for_dom_network_quiet(page, timeout_ms: int = rt.PAGE_LOAD_SETTLE_TIMEOUT_MS) -> None:
    """Wait until the page network is quiet (500ms with no in-flight requests).

    Ported from stagehand's waitForDomNetworkQuiet. Uses CDP Network events so it catches
    XHR/fetch activity that Playwright's waitForLoadState misses on SPA navigations.
    """
    done = rt.asyncio.Event()
    inflight: set[str] = set()
    meta: dict[str, float] = {}
    quiet_handle: rt.asyncio.TimerHandle | None = None
    cdp = None

    def _schedule_quiet() -> None:
        nonlocal quiet_handle
        if inflight:
            return
        loop = rt.asyncio.get_event_loop()
        if quiet_handle:
            quiet_handle.cancel()
        quiet_handle = loop.call_later(0.5, done.set)

    def _finish(req_id: str) -> None:
        inflight.discard(req_id)
        meta.pop(req_id, None)
        _schedule_quiet()

    async def _run():
        nonlocal cdp
        try:
            cdp = await page.context.new_cdp_session(page)
            await _replay_cdp_send(cdp, "Network.enable")

            def on_request(params):
                rtype = params.get("type", "")
                if rtype in {"WebSocket", "EventSource"}:
                    return
                rid = params["requestId"]
                inflight.add(rid)
                meta[rid] = persistence._now()
                nonlocal quiet_handle
                if quiet_handle:
                    quiet_handle.cancel()
                    quiet_handle = None

            def on_finish(params):
                _finish(params["requestId"])

            cdp.on("Network.requestWillBeSent", on_request)
            cdp.on("Network.loadingFinished", on_finish)
            cdp.on("Network.loadingFailed", on_finish)
            cdp.on("Network.requestServedFromCache", lambda p: _finish(p["requestId"]))

            _schedule_quiet()

            async def _stalled_sweep():
                while not done.is_set():
                    await rt.asyncio.sleep(0.5)
                    now = persistence._now()
                    stalled = [rid for rid, ts in list(meta.items()) if now - ts > 2.0]
                    for rid in stalled:
                        rt.log.debug("Network quiet: forcing stalled request %s", rid)
                        _finish(rid)

            sweep_task = rt.asyncio.create_task(_stalled_sweep())
            try:
                await rt.asyncio.wait_for(done.wait(), timeout=timeout_ms / 1000)
            except rt.asyncio.TimeoutError:
                rt.log.debug("_wait_for_dom_network_quiet: timeout after %sms (%d requests still in-flight)", timeout_ms, len(inflight))
            finally:
                sweep_task.cancel()
        except Exception as e:
            rt.log.debug("_wait_for_dom_network_quiet setup error: %s", e)
        finally:
            if cdp:
                try:
                    await cdp.detach()
                except Exception:
                    pass

    await _run()


async def _recover_blank_or_partial_page(page, expected_url: str | None = None) -> bool:
    if (page.url or "").strip().lower() in ("about:blank", ""):
        return False
    health = await _page_health(page)
    if not (health.get("blank") or health.get("browser_error") or health.get("ready_state") == "loading"):
        return False
    rt.log.warning("Replay page health issue before recovery: %s", {k: health.get(k) for k in ("url", "ready_state", "blank", "browser_error", "element_count", "text_len")})

    # Upgrade http→https if browser_error
    if health.get("browser_error"):
        candidate = expected_url or health.get("url") or ""
        parsed = rt.urlparse(candidate)
        if parsed.scheme == "http":
            expected_url = rt.urlunparse(parsed._replace(scheme="https"))

    # Step 1: let network settle — fixes SPA pages where HTML loaded but JS framework is still running
    await _wait_for_dom_network_quiet(page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
    try:
        new_health = await _page_health(page)
        if not (new_health.get("blank") or new_health.get("browser_error")):
            return True
    except Exception:
        pass

    # Step 2: for blank-but-200 (JS failed to render), try a page reload — but only when safe
    safe_to_reload = True
    if rt._pending_click or rt._agent_pending_click:
        safe_to_reload = False
    if safe_to_reload:
        try:
            editable = await page.evaluate(
                "() => { const el = document.activeElement; return el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable); }",
            )
            if editable:
                safe_to_reload = False
        except Exception:
            pass

    if safe_to_reload:
        shot = await persistence._capture_page_screenshot(page)
        if shot and shot.get("data"):
            import rt.base64 as _b64
            visually_blank = _screenshot_looks_blank(_b64.b64decode(shot["data"]))
            rt.log.warning("Blank page screenshot check: visually_blank=%s url=%s", visually_blank, page.url)
            if not visually_blank:
                rt.log.warning("DOM flagged blank but screenshot shows content — skipping reload")
                return True

        try:
            rt.log.warning("Blank page with DOM elements present — reloading to re-trigger JS rendering")
            await page.reload(wait_until="domcontentloaded", timeout=rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
            await _wait_for_dom_network_quiet(page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
            new_health = await _page_health(page)
            if not (new_health.get("blank") or new_health.get("browser_error")):
                return True
        except Exception as e:
            rt.log.debug("Page reload during blank recovery failed: %s", e)

    # Step 3: hard navigation as last resort (existing behaviour)
    if expected_url:
        try:
            await workflow_helpers._navigate_current_page(expected_url)
            await _wait_for_page_load_best_effort(page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
            new_health = await _page_health(page)
            return not (new_health.get("blank") or new_health.get("browser_error"))
        except Exception as e:
            rt.log.debug("Hard navigation recovery failed: %s", e)
    return False


async def _wait_for_page_load_best_effort(page, timeout_ms: int = rt.PAGE_LOAD_SETTLE_TIMEOUT_MS):
    """Wait for the page to be fully loaded and network-idle.

    Detection layered from fastest to most reliable:
    1. Playwright wait_for_load_state("load") — waits for the browser load event
       (all synchronous resources fetched).  Fast but misses SPA re-renders.
    2. document.readyState check — catches the navigation-race window where
       wait_for_load_state returned the OLD page's loaded status before Playwright
       registered the new navigation.  If still loading, waits again.
    3. Page.lifecycleEvent networkIdle from the global CDP session — Chromium fires
       this when no network requests have been in-flight for 500 ms.  This is the
       most reliable signal for SPA frameworks that continue fetching after load.
    """
    call_ts = persistence._now()

    # Layer 1 — Playwright load event
    try:
        await page.wait_for_load_state("load", timeout=timeout_ms)
    except Exception as e:
        rt.log.debug("Page did not reach full load within %sms; continuing: %s", timeout_ms, e)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=1000)
        except Exception:
            pass

    # Layer 2 — readyState race check
    try:
        ready = await page.evaluate("() => document.readyState")
        if ready in ("loading", "interactive"):
            rt.log.debug("readyState=%s after load wait — navigation race; waiting again", ready)
            await page.wait_for_load_state("load", timeout=timeout_ms)
    except Exception:
        pass

    # Layer 3 — CDP Page.lifecycleEvent networkIdle
    # Wait until a networkIdle event has been received AFTER this call started.
    # Chromium emits this when no in-flight requests for 500 ms.
    # Short-circuit: if networkIdle was observed within RECENT_IDLE_WINDOW seconds
    # before call_ts, the page was already settled — Layers 1+2 just confirmed the
    # current load completed, so re-waiting for another idle is wasted budget on
    # SPAs that never re-emit (continuous polling).
    RECENT_IDLE_WINDOW = 1.5
    if rt._last_network_idle_ts >= call_ts - RECENT_IDLE_WINDOW:
        rt.log.debug("CDP networkIdle recent (age=%.2fs ≤ %.1fs) — skipping Layer 3 poll",
                  persistence._now() - rt._last_network_idle_ts, RECENT_IDLE_WINDOW)
    else:
        remaining_ms = timeout_ms - int((persistence._now() - call_ts) * 1000)
        if remaining_ms > 0:
            deadline = persistence._now() + remaining_ms / 1000
            while persistence._now() < deadline:
                if rt._last_network_idle_ts >= call_ts:
                    rt.log.debug("CDP networkIdle received (age=%.2fs)", persistence._now() - rt._last_network_idle_ts)
                    break
                await rt.asyncio.sleep(0.15)
            else:
                rt.log.debug("CDP networkIdle not received within %dms; continuing", remaining_ms)


async def _scroll_active_context(page, dx: int, dy: int) -> None:
    """Scroll within the most contextually correct container.

    Priority:
    1. The most prominent visible modal/alert/overlay — scrolls its inner
       scrollable body so the background page is not scrolled while it is active.
    2. Nearest scrollable ancestor of document.activeElement — respects whichever
       element the user/agent last interacted with.
    3. window.scrollBy fallback.
    """
    await page.evaluate(
        """([dx, dy]) => {
            const viewportArea = Math.max(1, window.innerWidth * window.innerHeight);

            function isVisible(el) {
                if (!el || !(el instanceof Element)) return false;
                const s = window.getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity || 1) === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0 &&
                       r.bottom > 0 && r.right > 0 &&
                       r.top < window.innerHeight && r.left < window.innerWidth;
            }

            function isScrollable(el) {
                if (!el || !(el instanceof Element) || !isVisible(el)) return false;
                const s = window.getComputedStyle(el);
                const overflowAllowsScroll = ['auto', 'scroll', 'overlay'].includes(s.overflowY) ||
                                             ['auto', 'scroll', 'overlay'].includes(s.overflow);
                return overflowAllowsScroll && el.scrollHeight > el.clientHeight + 1;
            }

            function intersectionArea(el) {
                const r = el.getBoundingClientRect();
                const width = Math.max(0, Math.min(r.right, window.innerWidth) - Math.max(r.left, 0));
                const height = Math.max(0, Math.min(r.bottom, window.innerHeight) - Math.max(r.top, 0));
                return width * height;
            }

            function zIndexOf(el) {
                const z = Number.parseInt(window.getComputedStyle(el).zIndex, 10);
                return Number.isFinite(z) ? z : 0;
            }

            function overlayScore(el) {
                const area = intersectionArea(el);
                const z = zIndexOf(el);
                const s = window.getComputedStyle(el);
                const fixedBonus = s.position === 'fixed' || s.position === 'sticky' ? viewportArea : 0;
                const modalBonus =
                    el.getAttribute('role') === 'dialog' ||
                    el.getAttribute('role') === 'alertdialog' ||
                    el.getAttribute('aria-modal') === 'true'
                        ? viewportArea * 2
                        : 0;
                return (z * viewportArea * 4) + fixedBonus + modalBonus + area;
            }

            function findBestScrollable(root) {
                if (isScrollable(root)) return root;
                const candidates = Array.from(root.querySelectorAll('*')).filter(isScrollable);
                candidates.sort((a, b) => {
                    const aArea = intersectionArea(a);
                    const bArea = intersectionArea(b);
                    if (bArea !== aArea) return bArea - aArea;
                    return zIndexOf(b) - zIndexOf(a);
                });
                return candidates[0] || null;
            }

            // 1. Open modal / alert / disclaimer / overlay. Pick the most prominent
            // visible candidate so auto-open landing disclaimers win over the page.
            const overlaySelector = [
                '[role="dialog"]:not([hidden])',
                '[role="alertdialog"]:not([hidden])',
                '[aria-modal="true"]:not([hidden])',
                'dialog[open]',
                '.modal.show',
                '.modal[style*="display: block"]',
                '.modal-dialog',
                '.ant-modal-wrap:not([style*="display: none"])',
                '.ant-modal',
                '.swal2-popup',
                '.MuiDialog-root',
                '.MuiDialog-paper',
                '.v-dialog',
                '.el-dialog',
                '[class*="popup"]',
                '[class*="Popup"]',
                '[class*="alert"]',
                '[class*="Alert"]',
                '[class*="disclaimer"]',
                '[class*="Disclaimer"]',
                '[class*="overlay"]',
                '[class*="Overlay"]'
            ].join(',');
            const overlays = Array.from(document.querySelectorAll(overlaySelector))
                .filter(isVisible)
                .map(el => ({ el, score: overlayScore(el) }))
                .sort((a, b) => b.score - a.score);

            for (const item of overlays) {
                const scroller = findBestScrollable(item.el);
                if (scroller) {
                    scroller.scrollBy(dx, dy);
                    return;
                }
            }

            // Some sites render the backdrop as the highest layer and put the
            // scrollable disclaimer under the pointer. Try the viewport center as
            // a final overlay-aware target before falling back to focus/window.
            const centerEl = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
            let pointerAncestor = centerEl;
            while (pointerAncestor && pointerAncestor !== document.documentElement) {
                if (isScrollable(pointerAncestor)) {
                    pointerAncestor.scrollBy(dx, dy);
                    return;
                }
                pointerAncestor = pointerAncestor.parentElement;
            }

            for (const item of overlays) {
                if (item.el.scrollHeight > item.el.clientHeight + 1) {
                    item.el.scrollTop += dy;
                    return;
                }
            }

            if (overlays.length && overlays[0].el !== document.body && overlays[0].el !== document.documentElement) {
                overlays[0].el.scrollTop += dy;
                return;
            }

            // 2. Nearest scrollable ancestor of the focused element
            let el = document.activeElement;
            while (el && el !== document.documentElement) {
                if (isScrollable(el)) { el.scrollBy(dx, dy); return; }
                el = el.parentElement;
            }
            // 3. Window fallback
            window.scrollBy(dx, dy);
        }""",
        [dx, dy],
    )


async def _detect_challenge_page(page) -> dict:
    url = getattr(page, "url", "") or ""
    state = await _capture_page_state(page)
    text = (state.get("body_text") or "").casefold()
    url_hit = bool(rt.re.search(r"/(sorry|challenge|captcha)(?:/|$)|/cdn-cgi/challenge-platform", url, rt.re.I))
    text_hit = bool(rt.re.search(r"verify you are human|unusual traffic|checking your browser|captcha|hcaptcha|turnstile|cloudflare|are you a robot", text))
    try:
        iframe_hit = await page.locator('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="challenges.cloudflare"]').count() > 0
    except Exception:
        iframe_hit = False
    detected = url_hit or text_hit or iframe_hit
    return {"detected": detected, "url": url, "url_hit": url_hit, "text_hit": text_hit, "iframe_hit": iframe_hit}


async def _dismiss_blocking_overlay(page, current_action: dict | None = None) -> bool:
    # If the current step is trying to interact with something inside the overlay
    # (e.g. clicking a checkbox in a declaration modal), do NOT dismiss it.
    target_text = ""
    if current_action:
        target_text = (
            current_action.get("element_text") or
            current_action.get("visible_text") or
            current_action.get("text") or ""
        ).strip().lower()

    script = r"""
    () => {
      const visible = (el) => {
        const s = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return s.visibility !== "hidden" && s.display !== "none" && r.width > 80 && r.height > 40;
      };
      const vw = innerWidth, vh = innerHeight;
      const overlays = Array.from(document.querySelectorAll('[role="dialog"], dialog, .modal, [class*="modal"], [class*="overlay"], [class*="cookie"], [class*="consent"], [class*="backdrop"]'))
        .filter(visible)
        .map(el => {
          const r = el.getBoundingClientRect();
          const z = Number(getComputedStyle(el).zIndex) || 0;
          const pos = getComputedStyle(el).position;
          return {el, area: r.width * r.height, z, pos, text: (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 500)};
        })
        .filter(x => x.z >= 10 || x.pos === "fixed" || x.area > vw * vh * 0.2)
        .sort((a, b) => (b.z - a.z) || (b.area - a.area));
      const overlay = overlays[0];
      if (!overlay) return {found: false};
      const buttons = Array.from(overlay.el.querySelectorAll('button, [role="button"], input[type="button"], input[type="submit"], a')).filter(visible);
      const label = (b) => (b.innerText || b.textContent || b.value || b.getAttribute("aria-label") || "").trim();
      const find = (re) => buttons.find(b => re.test(label(b)));
      const button =
        find(/\b(reject|decline|deny|necessary only|essential only|close|dismiss|not now|no thanks|skip)\b/i) ||
        find(/\b(ok|okay|got it|continue|next|i understand)\b/i) ||
        find(/\b(accept|agree|allow all)\b/i);
      if (!button) return {found: true, clicked: false, text: overlay.text};
      if (button.disabled || button.getAttribute("aria-disabled") === "true") {
        return {found: true, clicked: false, disabled: true, button: label(button), text: overlay.text};
      }
      if (/\b(accept|agree|allow all|continue|next|i understand)\b/i.test(label(button))) {
        const boxes = Array.from(overlay.el.querySelectorAll('input[type="checkbox"][required], [aria-required="true"][type="checkbox"]')).filter(visible);
        for (const box of boxes) {
          if (!box.checked && !box.disabled) box.click();
        }
      }
      button.click();
      return {found: true, clicked: true, button: label(button), text: overlay.text};
    }
    """
    try:
        result = await rt.asyncio.wait_for(page.evaluate(script), timeout=3.0)
        if result and result.get("clicked"):
            # If the step's target text appears inside the overlay we just clicked,
            # that means we dismissed a modal the step was supposed to interact with.
            # Undo by returning False so the caller can handle it differently.
            if target_text and target_text in (result.get("text") or "").lower():
                rt.log.info(
                    "Skipping overlay dismissal — target %r is inside the overlay", target_text[:60]
                )
                return False
            await page.wait_for_timeout(700)
            if not await _has_blocking_overlay(page):
                rt.log.info("Dismissed blocking overlay via %s", result.get("button"))
                return True
            rt.log.debug("Overlay click via %s did not dismiss blocker", result.get("button"))
    except Exception as e:
        rt.log.debug("Overlay dismissal failed: %s", e)
    return False


async def _has_blocking_overlay(page) -> bool:
    script = r"""
            () => {
              const visible = (el) => {
                const s = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return s.visibility !== "hidden" && s.display !== "none" && r.width > 80 && r.height > 40;
              };
              const vw = innerWidth, vh = innerHeight;
              return Array.from(document.querySelectorAll('[role="dialog"], dialog, .modal, [class*="modal"], [class*="overlay"], [class*="cookie"], [class*="consent"], [class*="backdrop"]'))
                .filter(visible)
                .some(el => {
                  const r = el.getBoundingClientRect();
                  const s = getComputedStyle(el);
                  const z = Number(s.zIndex) || 0;
                  return z >= 10 || s.position === "fixed" || (r.width * r.height) > vw * vh * 0.2;
                });
            }
            """
    try:
        return bool(await rt.asyncio.wait_for(page.evaluate(script), timeout=1.5))
    except Exception:
        return False


async def _xpath_context_matches(page, selector: str, action: dict, metadata: dict | None = None) -> bool:
    if not selector.startswith("xpath="):
        return True
    metadata = metadata or {}
    expected = {
        "tag": (metadata.get("tag") or action.get("tag") or "").lower(),
        "role": (metadata.get("role") or metadata.get("element_role") or action.get("role") or "").lower(),
        "name": workflow_helpers._clean_text(metadata.get("role_name") or metadata.get("element_name") or action.get("role_name") or action.get("element_name")),
        "text": workflow_helpers._clean_text(metadata.get("visible_text") or metadata.get("element_text") or action.get("visible_text") or action.get("element_text")),
        "label": workflow_helpers._clean_text(metadata.get("nearby_label_text") or action.get("nearby_label_text") or action.get("label_text")),
    }
    try:
        loc = page.locator(selector)
        if await loc.count() != 1:
            return False
        actual = await loc.first.evaluate(
            r"""el => ({
                tag: (el.tagName || '').toLowerCase(),
                role: (el.getAttribute('role') || '').toLowerCase(),
                name: (el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('placeholder') || el.value || '').replace(/\s+/g, ' ').trim(),
                text: (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 160),
                label: ((el.closest('label') || {}).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 160),
            })""",
            timeout=1000,
        )
    except Exception:
        return False
    checks = 0
    matches = 0
    for key in ("tag", "role", "name", "text", "label"):
        if expected.get(key):
            checks += 1
            if workflow_helpers._values_equivalent(actual.get(key, ""), expected[key], "case"):
                matches += 1
    return checks == 0 or matches / checks >= 0.6


async def _locator_from_text_or_selector(page, value: str, *, prefer_button: bool = False):
    value = (value or "").strip()
    if not value:
        raise rt.ReplayError("empty locator hint")
    candidates: list[tuple[str, object]] = []
    if value.startswith("text="):
        text = value.split("=", 1)[1]
        if prefer_button:
            candidates.append(("role:button-text", page.get_by_role("button", name=text, exact=True)))
        candidates.append(("text", page.get_by_text(text, exact=True)))
        candidates.append(("text-partial", page.get_by_text(text, exact=False)))
    elif value.startswith("role=button:"):
        text = value.split(":", 1)[1]
        candidates.append(("role:button", page.get_by_role("button", name=text, exact=True)))
        candidates.append(("text", page.get_by_text(text, exact=True)))
    else:
        try:
            candidates.append(("selector", page.locator(value)))
        except Exception:
            pass
        if prefer_button:
            candidates.append(("role:button", page.get_by_role("button", name=value, exact=True)))
            candidates.append(("role:button-partial", page.get_by_role("button", name=value, exact=False)))
        candidates.append(("text", page.get_by_text(value, exact=True)))
        candidates.append(("text-partial", page.get_by_text(value, exact=False)))
    return await _first_usable_locator(candidates)


async def _open_upload_target(page, action: dict):
    hint = action.get("open_selector") or action.get("open_text") or ""
    if not hint:
        return
    loc = await _locator_from_text_or_selector(page, hint, prefer_button=True)
    await loc.click(timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    await page.wait_for_timeout(int(action.get("open_wait_ms", 500)))
    url_part = action.get("wait_for_url_contains")
    if url_part:
        try:
            await page.wait_for_url(lambda url: url_part in str(url), timeout=int(action.get("wait_for_url_timeout_ms", 5000)))
        except Exception as e:
            rt.log.debug("upload_file URL wait did not match %r: %s", url_part, e)


def _norm_select_text(value: str) -> str:
    s = rt.re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    # Strip diacritics so ASCII search keys (e.g. "tan s") match accented display text (e.g. "Tân Sơn Nhất")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


async def _read_antd_selected_text_from_locator(loc) -> str:
    script = r"""
    el => {
      const clean = s => String(s || "").replace(/\s+/g, " ").trim();
      const root = el && (el.closest(".ant-select") || el.closest(".ant-select-selector") || el.parentElement);
      if (!root) return "";
      const selected = root.querySelector(".ant-select-selection-item, .ant-select-selection-overflow-item .ant-select-selection-item");
      if (selected) return clean(selected.getAttribute("title") || selected.innerText || selected.textContent || "");
      const selector = root.querySelector(".ant-select-selector");
      return clean((selector && (selector.innerText || selector.textContent)) || root.innerText || root.textContent || "");
    }
    """
    try:
        return await loc.first.evaluate(script, timeout=1000) or ""
    except Exception:
        return ""


async def _open_antd_select(page, loc) -> None:
    script = r"""
    el => {
      const root = el && (el.closest(".ant-select") || el.closest(".ant-select-selector") || el.parentElement);
      const target = root && (root.querySelector(".ant-select-selector") || root);
      if (target && target.scrollIntoView) target.scrollIntoView({block: "center", inline: "nearest"});
      if (target && target.click) target.click();
      if (el && el.focus) el.focus();
    }
    """
    try:
        await loc.first.evaluate(script, timeout=1500)
    except Exception:
        try:
            await loc.first.click(timeout=3000, force=True)
        except Exception:
            await loc.first.click(timeout=3000)
    await page.wait_for_timeout(200)


async def _type_antd_search_value(page, loc, value: str) -> None:
    try:
        await loc.first.fill("", timeout=2000)
        await loc.first.fill(value, timeout=3000)
        return
    except Exception:
        pass
    try:
        await loc.first.focus(timeout=1000)
    except Exception:
        pass
    await page.keyboard.press("Control+A")
    await page.keyboard.type(value, delay=20)


async def _find_antd_option_locator(page, value: str, timeout_ms: int = 5000):
    expected = _norm_select_text(value)
    selector = (
        ".ant-select-dropdown:not(.ant-select-dropdown-hidden) [role='option'], "
        ".ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option, "
        "[role='listbox'] [role='option']"
    )
    option_text_script = r"""
    el => {
      const clean = s => String(s || "").replace(/\s+/g, " ").trim();
      const box = el.closest(".ant-select-dropdown") || el.closest("[role='listbox']");
      const style = box ? window.getComputedStyle(box) : null;
      const boxRect = box ? box.getBoundingClientRect() : null;
      const rect = el.getBoundingClientRect();
      const hidden = box && (
        box.classList.contains("ant-select-dropdown-hidden") ||
        style.display === "none" ||
        style.visibility === "hidden" ||
        !boxRect || boxRect.width <= 0 || boxRect.height <= 0
      );
      if (hidden || rect.width <= 0 || rect.height <= 0) return null;
      return clean(el.getAttribute("title") || el.innerText || el.textContent || el.getAttribute("aria-label") || "");
    }
    """
    deadline = persistence._now() + timeout_ms / 1000
    last_count = 0
    while persistence._now() < deadline:
        options = page.locator(selector)
        try:
            count = await options.count()
            last_count = count
            exact: list[int] = []
            partial: list[int] = []
            for idx in range(min(count, 80)):
                text = await options.nth(idx).evaluate(option_text_script, timeout=500)
                if not text:
                    continue
                norm = _norm_select_text(text)
                if norm == expected:
                    exact.append(idx)
                elif expected and expected in norm:
                    partial.append(idx)
            if exact:
                return options.nth(exact[0])
            if len(partial) == 1:
                return options.nth(partial[0])
        except Exception:
            pass
        await page.wait_for_timeout(250)
    raise rt.ReplayError(f"Ant Design select option {value!r} did not appear in DOM (last option count={last_count})")


async def _resolve_antd_select_locator(page, action: dict, metadata: dict | None = None):
    metadata = metadata or {}
    preferred: list[str] = []
    for selector in (
        action.get("selector"),
        f'#{action.get("id")}' if action.get("id") else "",
        f'#{metadata.get("id")}' if metadata.get("id") else "",
        metadata.get("selector"),
    ):
        selector = str(selector or "").strip()
        if not selector or selector in preferred:
            continue
        if selector.startswith("input:near("):
            continue
        preferred.append(selector)
    for selector in preferred:
        try:
            loc = _locator_from_selector_value(page, selector)
            count = await loc.count()
            if count >= 1:
                rt.log.info("Replay Ant select locator resolved via preferred selector %r (%d matches)", selector, count)
                return loc.first
        except Exception as exc:
            rt.log.debug("Ant select preferred selector %r failed: %s", selector, exc)
    return await _resolve_replay_locator(page, action, metadata)


async def _wait_for_antd_selection(page, loc, value: str, timeout_ms: int = 5000) -> bool:
    expected = _norm_select_text(value)
    selected_script = r"""
    value => {
      const norm = s => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
      const expected = norm(value);
      const options = Array.from(document.querySelectorAll(".ant-select-dropdown [role='option'], .ant-select-dropdown .ant-select-item-option, [role='listbox'] [role='option']"));
      return options.some(el => {
        const txt = norm(el.getAttribute("title") || el.innerText || el.textContent || el.getAttribute("aria-label") || "");
        return txt === expected && String(el.getAttribute("aria-selected")).toLowerCase() === "true";
      });
    }
    """
    deadline = persistence._now() + timeout_ms / 1000
    saw_visible_value = False
    while persistence._now() < deadline:
        try:
            if await page.evaluate(selected_script, value):
                return True
        except Exception:
            pass
        text = await _read_antd_selected_text_from_locator(loc)
        if expected and expected in _norm_select_text(text):
            saw_visible_value = True
        await page.wait_for_timeout(250)
    return saw_visible_value


async def _replay_antd_select(page, action: dict, metadata: dict | None = None) -> None:
    value = str(action.get("value") or action.get("text") or "").strip()
    if not value:
        raise rt.ReplayError("antd_select missing value")
    loc = await _resolve_antd_select_locator(page, action, metadata)
    try:
        await loc.first.scroll_into_view_if_needed(timeout=3000)
    except Exception:
        pass
    await _open_antd_select(page, loc)
    await _type_antd_search_value(page, loc, value)
    option = await _find_antd_option_locator(page, value, timeout_ms=int(action.get("option_timeout_ms", 5000)))
    try:
        await option.scroll_into_view_if_needed(timeout=1000)
    except Exception:
        pass
    try:
        await option.click(timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    except Exception:
        await option.evaluate("el => el.click()", timeout=1000)
    if not await _wait_for_antd_selection(page, loc, value, timeout_ms=int(action.get("selection_timeout_ms", 5000))):
        selected_text = await _read_antd_selected_text_from_locator(loc)
        raise rt.ReplayError(f"Ant Design select did not commit {value!r}; visible value={selected_text!r}")


async def _file_input_from_widget_context(page, upload_context: dict):
    """Disambiguate between multiple file inputs using recorded widget context: prefer the
    input whose ancestor chain contains the recorded section heading or whose nearest
    upload-widget label matches the recorded slot label. Falls through to None if neither
    signal disambiguates."""
    if not upload_context:
        return None
    section_heading = (upload_context.get("section_heading") or "").strip()
    slot_label = (upload_context.get("slot_label") or "").strip()
    accept = (upload_context.get("accept") or "").strip()
    if not (section_heading or slot_label or accept):
        return None
    script = r"""
    ({heading, slot, accept}) => {
      const norm = s => String(s||"").replace(/\s+/g," ").trim().toLowerCase();
      const inputs = Array.from(document.querySelectorAll('input[type="file"]'));
      if (inputs.length === 0) return -1;
      const targetHeading = norm(heading);
      const targetSlot = norm(slot);
      const targetAccept = norm(accept);
      // Score each input. accept-match=1, slot-match=2 (specific), heading-match=1
      // (broad — many inputs may share a section heading).
      const scores = inputs.map(inp => {
        let s = 0;
        if (targetAccept) {
          const a = norm(inp.getAttribute("accept") || "");
          if (a && (a === targetAccept || a.includes(targetAccept) || targetAccept.includes(a))) s += 1;
        }
        let sawSlot = false, sawHeading = false;
        if (targetSlot || targetHeading) {
          let p = inp;
          let depth = 0;
          while (p && p !== document.body && depth < 10) {
            const text = norm((p.innerText || p.textContent || "").slice(0, 400));
            if (targetSlot && !sawSlot && text.includes(targetSlot)) { sawSlot = true; }
            if (targetHeading && !sawHeading && text.includes(targetHeading)) { sawHeading = true; }
            if (sawSlot && (sawHeading || !targetHeading)) break;
            p = p.parentElement;
            depth++;
          }
        }
        if (sawSlot) s += 2;
        if (sawHeading) s += 1;
        return s;
      });
      // Find best score AND require it be strictly greater than second-best, so a heading
      // shared across multiple slots (e.g. "Documents" containing photo + passport) does
      // not silently pick the first input — fall through and let the caller try other
      // disambiguators (path hint, document order).
      let bestScore = 0;
      let bestIdx = -1;
      let secondBest = 0;
      scores.forEach((s, i) => {
        if (s > bestScore) { secondBest = bestScore; bestScore = s; bestIdx = i; }
        else if (s > secondBest) { secondBest = s; }
      });
      // Require: meaningful score (>=2) AND a clear winner (best - second >= 2 so a
      // single accept+heading match doesn't tie with another input that has heading alone).
      if (bestScore >= 2 && (bestScore - secondBest) >= 2) return bestIdx;
      return -1;
    }
    """
    try:
        idx = await page.evaluate(script, {
            "heading": section_heading,
            "slot": slot_label,
            "accept": accept,
        })
    except Exception as e:
        rt.log.debug("upload widget-context disambiguation failed: %s", e)
        return None
    if not isinstance(idx, int) or idx < 0:
        return None
    inputs = page.locator('input[type="file"]')
    try:
        if await inputs.count() > idx:
            rt.log.info("Upload file input resolved via widget context (heading=%r, slot=%r, idx=%d)",
                     section_heading, slot_label, idx)
            return inputs.nth(idx)
    except Exception:
        return None
    return None


async def _file_input_from_path_hint(page, path: str):
    name = rt.Path(path or "").name.lower()
    if "photo" in name or "portrait" in name or "image" in name:
        hints = ["photo", "photograph", "portrait", "image", "face"]
    elif "passport" in name:
        hints = ["passport", "travel document", "identity", "personal information page"]
    else:
        hints = []
    for hint in hints:
        candidates = [
            page.locator(f'input[type="file"]:near(:text("{workflow_helpers._css_attr_value(hint)}"))'),
            page.locator(f'label:has-text("{workflow_helpers._css_attr_value(hint)}")').locator('input[type="file"]'),
            page.locator(f':text("{workflow_helpers._css_attr_value(hint)}")').locator("..").locator('input[type="file"]'),
        ]
        for loc in candidates:
            try:
                if await loc.count() == 1:
                    rt.log.info("Upload file input resolved via path hint %r", hint)
                    return loc.first
            except Exception:
                continue
    try:
        inputs = page.locator('input[type="file"]')
        count = await inputs.count()
        if count == 1:
            rt.log.info("Upload file input resolved as the only file input for %s", rt.Path(path or "").name)
            return inputs.first
        if count > 1:
            if ("photo" in name or "portrait" in name or "image" in name) and count >= 1:
                rt.log.info("Upload file input resolved by document order for photo-like file %s", rt.Path(path or "").name)
                return inputs.nth(0)
            if "passport" in name and count >= 2:
                rt.log.info("Upload file input resolved by document order for passport-like file %s", rt.Path(path or "").name)
                return inputs.nth(1)
    except Exception:
        pass
    return None


def _expected_upload_id_from_action(action: dict) -> str:
    haystack = " ".join(str(action.get(k) or "") for k in ("file_selector", "selector", "id", "name"))
    m = rt.re.search(r"#([A-Za-z_][\w:-]*)", haystack)
    if m:
        return m.group(1)
    m = rt.re.search(r'\[id=["\']([^"\']+)["\']\]', haystack)
    if m:
        return m.group(1)
    return str(action.get("id") or "")


async def _file_input_from_live_dom_score(page, action: dict, metadata: dict | None = None):
    metadata = metadata or {}
    context = {**metadata, **(action.get("upload_context") or {})}
    filename = rt.Path(action.get("path") or context.get("filename") or "").name.lower()
    expected_id = _expected_upload_id_from_action(action)
    accept = str(context.get("accept") or action.get("accept") or "").strip()
    slot_label = str(context.get("slot_label") or action.get("slot_label") or "").strip()
    section_heading = str(context.get("section_heading") or action.get("section_heading") or "").strip()
    nearby_label = str(
        context.get("nearby_label_text")
        or action.get("nearby_label_text")
        or action.get("element_name")
        or metadata.get("element_name")
        or ""
    ).strip()
    script = r"""
    ({filename, expectedId, accept, slotLabel, sectionHeading, nearbyLabel}) => {
      const norm = s => String(s || "").replace(/\s+/g, " ").trim().toLowerCase();
      const inputs = Array.from(document.querySelectorAll('input[type="file"]'));
      const file = norm(filename);
      const expected = norm(expectedId);
      const wantedAccept = norm(accept);
      const wantedSlot = norm(slotLabel);
      const wantedSection = norm(sectionHeading);
      const wantedNearby = norm(nearbyLabel);
      const photoTokens = ["photo", "portrait", "anhmat", "anh mat", "image"];
      const passportTokens = ["passport", "hochieu", "ho chieu", "travel document"];
      const wantsPhoto = photoTokens.some(t => file.includes(t) || expected.includes(t) || wantedNearby.includes(t) || wantedSlot.includes(t));
      const wantsPassport = passportTokens.some(t => file.includes(t) || expected.includes(t) || wantedNearby.includes(t) || wantedSlot.includes(t));

      const ancestorText = inp => {
        const parts = [];
        let p = inp;
        let depth = 0;
        while (p && p !== document.body && depth < 10) {
          parts.push(p.id || "", p.getAttribute("name") || "", p.className || "", p.getAttribute("aria-label") || "");
          const text = (p.innerText || p.textContent || "").slice(0, 600);
          if (text) parts.push(text);
          p = p.parentElement;
          depth++;
        }
        return norm(parts.join(" "));
      };

      const rows = inputs.map((inp, idx) => {
        const id = norm(inp.id);
        const name = norm(inp.getAttribute("name") || "");
        const attrAccept = norm(inp.getAttribute("accept") || "");
        const text = ancestorText(inp);
        let score = 0;
        const reasons = [];
        if (expected && (id === expected || name === expected)) { score += 100; reasons.push("exact-id"); }
        if (expected && (id.includes(expected) || expected.includes(id) || name.includes(expected))) { score += 30; reasons.push("id-token"); }
        if (wantedAccept && attrAccept && (attrAccept === wantedAccept || attrAccept.includes(wantedAccept) || wantedAccept.includes(attrAccept))) { score += 8; reasons.push("accept"); }
        if (wantedSlot && text.includes(wantedSlot)) { score += 20; reasons.push("slot"); }
        if (wantedNearby && text.includes(wantedNearby)) { score += 12; reasons.push("nearby"); }
        if (wantedSection && text.includes(wantedSection)) { score += 5; reasons.push("section"); }
        if (wantsPhoto && (photoTokens.some(t => id.includes(t) || name.includes(t) || text.includes(t)))) { score += 25; reasons.push("photo"); }
        if (wantsPassport && (passportTokens.some(t => id.includes(t) || name.includes(t) || text.includes(t)))) { score += 25; reasons.push("passport"); }
        if (wantsPhoto && idx === 0) { score += 2; reasons.push("photo-order"); }
        if (wantsPassport && idx === 1) { score += 2; reasons.push("passport-order"); }
        return {idx, score, id, name, accept: attrAccept, reasons};
      }).sort((a, b) => b.score - a.score);
      if (!rows.length) return {idx: -1, rows};
      const best = rows[0];
      const second = rows[1] || {score: 0};
      if (best.score >= 20 && best.score - second.score >= 5) return {idx: best.idx, rows};
      if (best.score >= 100) return {idx: best.idx, rows};
      return {idx: -1, rows};
    }
    """
    try:
        result = await page.evaluate(script, {
            "filename": filename,
            "expectedId": expected_id,
            "accept": accept,
            "slotLabel": slot_label,
            "sectionHeading": section_heading,
            "nearbyLabel": nearby_label,
        })
    except Exception as e:
        rt.log.debug("upload live-DOM scoring failed: %s", e)
        return None
    rows = (result or {}).get("rows") or []
    idx = (result or {}).get("idx", -1)
    rt.log.info("Upload live-DOM scoring for %s expected_id=%r: %s", filename, expected_id, rows[:5])
    if not isinstance(idx, int) or idx < 0:
        return None
    inputs = page.locator('input[type="file"]')
    try:
        if await inputs.count() > idx:
            rt.log.info("Upload file input resolved via live DOM scoring (idx=%d, file=%s)", idx, filename)
            return inputs.nth(idx)
    except Exception:
        return None
    return None


async def _resolve_file_input_locator(page, action: dict, metadata: dict | None = None):
    await _open_upload_target(page, action)
    metadata = {**(metadata or {}), **(action.get("upload_context") or {})}

    file_selector = action.get("file_selector")
    if file_selector:
        if file_selector.strip() in {'input[type="file"]', "input[type='file']", "input[type=file]"}:
            inputs = page.locator('input[type="file"]')
            count = await inputs.count()
            if count == 1:
                return inputs.first
            # Prefer recorded widget context (section heading + slot label + accept) over
            # the filename-based path hint, since context is recorded directly from the
            # original click target instead of guessed from filename.
            ctx_match = await _file_input_from_widget_context(page, action.get("upload_context") or {})
            if ctx_match:
                return ctx_match
            hinted = await _file_input_from_path_hint(page, action.get("path", ""))
            if hinted:
                return hinted
            raise rt.ReplayError(f"generic upload selector matched {count} file inputs")
        try:
            loc = await _locator_from_text_or_selector(page, file_selector)
        except Exception as e:
            live = await _file_input_from_live_dom_score(page, action, metadata)
            if live:
                return live
            ctx_match = await _file_input_from_widget_context(page, action.get("upload_context") or {})
            if ctx_match:
                return ctx_match
            hinted = await _file_input_from_path_hint(page, action.get("path", ""))
            if hinted:
                return hinted
            raise e
        try:
            count = await loc.count()
            if count == 0:
                live = await _file_input_from_live_dom_score(page, action, metadata)
                if live:
                    return live
            elif count == 1:
                try:
                    tag_name = await loc.first.evaluate("el => el.tagName.toLowerCase()", timeout=1000)
                    input_type = await loc.first.evaluate("el => (el.getAttribute('type') || '').toLowerCase()", timeout=1000)
                    if tag_name == "input" and input_type == "file":
                        return loc.first
                except Exception:
                    pass
        except Exception:
            live = await _file_input_from_live_dom_score(page, action, metadata)
            if live:
                return live
        try:
            nested = loc.locator('input[type="file"]')
            if await nested.count() > 0:
                return nested.first
        except Exception:
            pass
        return loc

    if not (action.get("selector") or action.get("selector_chain") or action.get("frame_selector")):
        inputs = page.locator('input[type="file"]')
        count = await inputs.count()
        if count == 1:
            return inputs.first
        if count > 1:
            ctx_match = await _file_input_from_widget_context(page, action.get("upload_context") or {})
            if ctx_match:
                return ctx_match
            raise rt.ReplayError(f"upload_file found {count} file inputs and no specific target")
        raise rt.ReplayError("upload_file found no file input on page")

    try:
        target = await _resolve_replay_locator(page, action, metadata)
    except Exception as e:
        ctx_match = await _file_input_from_widget_context(page, action.get("upload_context") or {})
        if ctx_match:
            return ctx_match
        live = await _file_input_from_live_dom_score(page, action, metadata)
        if live:
            return live
        hinted = await _file_input_from_path_hint(page, action.get("path", ""))
        if hinted:
            return hinted
        inputs = page.locator('input[type="file"]')
        count = await inputs.count()
        if count == 1:
            rt.log.info("Upload file input resolved as only file input after target miss: %s", e)
            return inputs.first
        raise
    try:
        tag_name = await target.evaluate("el => el.tagName.toLowerCase()", timeout=1000)
        input_type = await target.evaluate("el => (el.getAttribute('type') || '').toLowerCase()", timeout=1000)
        if tag_name == "input" and input_type == "file":
            return target
    except Exception:
        pass

    try:
        nested = target.locator('input[type="file"]')
        if await nested.count() == 1:
            return nested
    except Exception:
        pass

    ctx_match = await _file_input_from_widget_context(page, action.get("upload_context") or {})
    if ctx_match:
        return ctx_match

    live = await _file_input_from_live_dom_score(page, action, metadata)
    if live:
        return live

    hinted = await _file_input_from_path_hint(page, action.get("path", ""))
    if hinted:
        return hinted

    inputs = page.locator('input[type="file"]')
    count = await inputs.count()
    if count == 1:
        return inputs
    if count == 0:
        raise rt.ReplayError("upload_file found no file input on page")
    raise rt.ReplayError(f"upload_file found {count} file inputs and target did not resolve to one")


async def _declaration_modal_locator(page, action: dict | None = None, validation: dict | None = None):
    action = action or {}
    validation = validation or {}
    selector = validation.get("selector") or action.get("modal_selector") or '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]'
    modal = page.locator(selector)
    text_hint = workflow_helpers._clean_text(validation.get("text") or action.get("modal_text") or " ".join(action.get("checkbox_labels") or []) or action.get("next_button_name") or "")
    if text_hint:
        try:
            narrowed = modal.filter(has_text=rt.re.compile(rt.re.escape(text_hint), rt.re.I))
            if await narrowed.count() > 0:
                modal = narrowed
        except Exception:
            pass
    try:
        count = await modal.count()
        for idx in range(count - 1, -1, -1):
            item = modal.nth(idx)
            if await item.is_visible(timeout=500):
                return item
    except Exception:
        pass
    return modal.last


async def _check_modal_checkboxes(modal):
    candidates = modal.locator(
        'input[type="checkbox"], [role="checkbox"], label:has(input[type="checkbox"]), '
        '[class*="checkbox"], [class*="Checkbox"], [class*="check-box"], [class*="CheckBox"]'
    )
    count = await candidates.count()
    clicked = 0
    for idx in range(min(count, 20)):
        candidate = candidates.nth(idx)
        try:
            if not await candidate.is_visible(timeout=500):
                continue
            tag = await candidate.evaluate("el => (el.tagName || '').toLowerCase()", timeout=500)
            typ = await candidate.evaluate("el => (el.getAttribute('type') || '').toLowerCase()", timeout=500)
            if tag == "input" and typ == "checkbox":
                if await candidate.is_checked(timeout=500):
                    continue
                await candidate.check(force=True, timeout=3000)
            else:
                checked = await candidate.get_attribute("aria-checked", timeout=500)
                cls = await candidate.get_attribute("class", timeout=500)
                if str(checked).lower() == "true" or rt.re.search(r"\b(checked|selected|active)\b", cls or "", rt.re.I):
                    continue
                await candidate.click(force=True, timeout=3000)
            clicked += 1
        except Exception as e:
            rt.log.debug("Could not toggle modal checkbox candidate %d: %s", idx, e)
    if clicked:
        return clicked
    text_candidates = modal.get_by_text(rt.re.compile(r"agree|understand|confirm|read|declaration|responsib", rt.re.I))
    count = await text_candidates.count()
    for idx in range(min(count, 5)):
        try:
            item = text_candidates.nth(idx)
            if await item.is_visible(timeout=500):
                await item.click(force=True, timeout=3000)
                clicked += 1
        except Exception as e:
            rt.log.debug("Could not click modal declaration text candidate %d: %s", idx, e)
    return clicked


async def _accept_declaration_modal(page, action: dict):
    labels = [label for label in action.get("checkbox_labels", []) if workflow_helpers._clean_text(label)]
    modal = await _declaration_modal_locator(page, action)
    try:
        await modal.evaluate("(el) => { const scroller = el.querySelector('.ant-modal-body, [class*=body], [style*=overflow], div') || el; scroller.scrollTop = scroller.scrollHeight; }", timeout=1000)
    except Exception:
        await page.mouse.wheel(0, 1200)
    if not labels:
        boxes = modal.locator('input[type="checkbox"]')
        count = await boxes.count()
        for idx in range(count):
            box = boxes.nth(idx)
            try:
                if not await box.is_checked(timeout=1000):
                    await box.check(force=True, timeout=5000)
            except Exception:
                await box.click(force=True, timeout=5000)
        if count == 0:
            await _check_modal_checkboxes(modal)
    else:
        for label in labels:
            candidates = [
                ("modal-label", modal.get_by_label(label, exact=False)),
                ("modal-label-text", modal.locator(f'label:has-text("{workflow_helpers._css_attr_value(label)}")')),
                ("modal-near-label-input", modal.locator(f'input[type="checkbox"]:near(:text("{workflow_helpers._css_attr_value(label)}"))')),
                ("modal-text", modal.get_by_text(label, exact=False)),
            ]
            loc = await _first_usable_locator(candidates)
            try:
                tag = await loc.evaluate("el => el.tagName.toLowerCase()", timeout=1000)
                typ = await loc.evaluate("el => (el.getAttribute('type') || '').toLowerCase()", timeout=1000)
                if tag == "input" and typ == "checkbox":
                    await loc.check(force=True, timeout=5000)
                else:
                    await loc.click(timeout=5000)
            except Exception:
                await loc.click(force=True, timeout=5000)
    button_name = action.get("next_button_name") or "Next"
    next_button = await _first_usable_locator([
        ("modal-role-button", modal.get_by_role("button", name=button_name, exact=False)),
        ("modal-text-button", modal.get_by_text(button_name, exact=False)),
    ])
    try:
        for _ in range(20):
            if await next_button.is_enabled(timeout=500):
                break
            await page.wait_for_timeout(250)
        if not await next_button.is_enabled(timeout=500):
            await _check_modal_checkboxes(modal)
    except Exception:
        pass
    try:
        await next_button.click(timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    except Exception:
        await modal.get_by_role("button", name=rt.re.compile(r"next|continue|proceed", rt.re.I)).click(timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    await page.wait_for_timeout(int(action.get("post_click_wait_ms", 500)))


_MONTHS_FULL = ("january", "february", "march", "april", "may", "june",
                "july", "august", "september", "october", "november", "december")
_MONTHS_SHORT = ("jan", "feb", "mar", "apr", "may", "jun",
                 "jul", "aug", "sep", "oct", "nov", "dec")


def _parse_calendar_header(header: str) -> tuple[int | None, int | None]:
    """Extract (month, year) from a calendar header. Mirrors the JS parser used at
    record time. Returns (None, None) on failure so callers can skip the strategy."""
    if not header:
        return None, None
    year_match = rt.re.search(r"\b(20\d{2}|19\d{2})\b", header)
    year = int(year_match.group(1)) if year_match else None
    lower = header.lower()
    month: int | None = None
    for i, name in enumerate(_MONTHS_FULL):
        if name in lower:
            month = i + 1
            break
    if month is None:
        for i, name in enumerate(_MONTHS_SHORT):
            if rt.re.search(rf"\b{name}\b", lower):
                month = i + 1
                break
    if month is None:
        for tok in rt.re.findall(r"\d+", header):
            try:
                n = int(tok)
            except ValueError:
                continue
            if 1 <= n <= 12:
                month = n
                break
    return month, year


def _format_date_candidates(day: int, month: int, year: int, separator: str) -> list[tuple[str, str]]:
    """Generate the most common date string formats for the given components."""
    return [
        (f"{day:02d}{separator}{month:02d}{separator}{year}", "DMY"),
        (f"{month:02d}{separator}{day:02d}{separator}{year}", "MDY"),
        (f"{year}{separator}{month:02d}{separator}{day:02d}", "YMD"),
    ]


def _detect_date_separator(sample: str | None) -> str:
    if not sample:
        return "/"
    for s in ("-", ".", "/"):
        if s in sample:
            return s
    return "/"


async def _set_date_via_fill(page, action: dict) -> bool:
    """Try filling the date input directly. Returns True iff the input's value ends up
    matching the recorded day/month/year under a known or inferable date order."""
    input_sel = action.get("date_picker_input_selector")
    day = action.get("date_picker_day")
    month = action.get("date_picker_month")
    year = action.get("date_picker_year")
    if not input_sel or not (day and month and year):
        return False
    try:
        loc = page.locator(input_sel)
        if not await loc.count():
            return False
        first = loc.first
        await _focus_action_target_via_cdp(
            page,
            {**action, "selector": input_sel},
            {"fallback_selectors": []},
            reason="date candidate fill probe",
        )
        readonly = await first.get_attribute("readonly")
        disabled = await first.get_attribute("disabled")
        input_type = (await first.get_attribute("type") or action.get("date_picker_input_type") or "").lower()
        placeholder = await first.get_attribute("placeholder") or action.get("date_picker_input_placeholder") or ""
        if readonly is not None or disabled is not None:
            return False
    except Exception as e:
        rt.log.debug("set_date fill: locator probe failed: %s", e)
        return False
    order_hint = (action.get("date_order") or "").upper() or workflow_helpers._date_order_hint(
        action.get("date_picker_input_value_before"),
        placeholder,
    )
    if input_type == "date":
        order_hint = "YMD"
    if not order_hint and workflow_helpers._date_is_ambiguous(day, month):
        rt.log.info("set_date: skipping direct fill for ambiguous date without format hint")
        return False
    sep = "-" if input_type == "date" else _detect_date_separator(action.get("date_picker_input_value_before") or placeholder)
    candidates = _format_date_candidates(int(day), int(month), int(year), sep)
    if order_hint:
        candidates = [item for item in candidates if item[1] == order_hint]
    for candidate, order in candidates:
        try:
            await _focus_action_target_via_cdp(
                page,
                {**action, "selector": input_sel},
                {"fallback_selectors": []},
                reason="date candidate fill",
            )
            await first.fill(candidate, timeout=2000)
        except Exception as e:
            rt.log.debug("set_date fill candidate %r failed: %s", candidate, e)
            continue
        # Some frameworks need an explicit blur to commit the value.
        try:
            await first.evaluate("el => el.blur && el.blur()")
        except Exception:
            pass
        deadline = persistence._now() + 0.8
        while persistence._now() < deadline:
            try:
                value = await first.input_value(timeout=500)
            except Exception:
                value = ""
            if workflow_helpers._date_tuple_matches(value, day, month, year, order):
                rt.log.info("set_date: filled %r directly (value=%r)", candidate, value)
                action["date_order"] = order
                persistence._telemetry_set("set_date_filled_candidate", candidate)
                persistence._telemetry_set("set_date_order", order)
                return True
            await rt.asyncio.sleep(0.1)
    return False


def _runtime_fill_selectors(action: dict, metadata: dict | None = None) -> list[str]:
    selectors: list[str] = []
    metadata = metadata or {}
    for candidate in [
        action.get("selector"),
        *(action.get("fallback_selectors") or []),
        *(metadata.get("fallback_selectors") or []),
    ]:
        if not isinstance(candidate, str):
            continue
        candidate = candidate.strip()
        if not candidate or candidate in selectors:
            continue
        selectors.append(candidate)
    return selectors


async def _replay_cdp_send(cdp, method: str, params: dict | None = None):
    params = params or {}
    try:
        rt.log.debug(
            "Replay CDP → Chromium: %s",
            rt.json.dumps({"method": method, "params": params}, ensure_ascii=False, default=str),
        )
    except Exception:
        rt.log.debug("Replay CDP → Chromium: %s", method)
    try:
        result = await cdp.send(method, params)
    except Exception as e:
        rt.log.debug("Replay CDP ← Chromium error for %s: %s", method, e)
        raise
    try:
        rt.log.debug(
            "Replay CDP ← Chromium: %s",
            rt.json.dumps({"method": method, "result": result}, ensure_ascii=False, default=str),
        )
    except Exception:
        rt.log.debug("Replay CDP ← Chromium: %s", method)
    return result


def _runtime_cdp_result(send_result: dict) -> dict:
    if not isinstance(send_result, dict):
        return {}
    result = send_result.get("result")
    if isinstance(result, dict) and "result" in result and isinstance(result.get("result"), dict):
        return result["result"]
    if isinstance(result, dict):
        return result
    return {}


async def _focus_action_target_via_cdp(page, action: dict, metadata: dict | None = None, *, reason: str = "fill") -> bool:
    """Best-effort DOM.focus on the recorded target before fill-like actions.

    Some component inputs, notably Ant Design date pickers, keep the raw input
    readonly until focus. Using CDP DOM.focus mirrors browser-use's successful
    path and lets the page's own focus handler transition the field to editable.
    """
    element_id = str(action.get("id") or "").strip()
    selectors = _runtime_fill_selectors(action, metadata)
    if not element_id and not selectors:
        return False

    expression = f"""
(function() {{
  const elementId = {rt.json.dumps(element_id)};
  const selectors = {rt.json.dumps(selectors)};
  let el = null;

  if (elementId) {{
    el = document.getElementById(elementId);
  }}
  if (!el) {{
    for (const selector of selectors) {{
      try {{
        el = document.querySelector(selector);
      }} catch (e) {{
        el = null;
      }}
      if (el) break;
    }}
  }}
  return el || null;
}})()
""".strip()

    cdp = None
    target_label = f"#{element_id}" if element_id else (selectors[0] if selectors else "")
    try:
        cdp = await page.context.new_cdp_session(page)
        result = await _replay_cdp_send(
            cdp,
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": False,
                "awaitPromise": True,
            },
        )
        object_id = ((result.get("result") or {}).get("objectId") or "").strip()
        if not object_id:
            rt.log.debug("Replay fill focus skipped: no objectId for %r", target_label)
            return False
        await _replay_cdp_send(cdp, "DOM.focus", {"objectId": object_id})
        rt.log.debug("Replay fill focus: DOM.focus applied to %r before %s", target_label, reason)
        persistence._telemetry_set("fill_prefocus_strategy", "cdp_dom_focus")
        persistence._telemetry_set("fill_prefocus_target", target_label)
        return True
    except Exception as e:
        rt.log.debug("Replay fill focus via DOM.focus failed for %r: %s", target_label, e)
        return False
    finally:
        if cdp:
            try:
                await cdp.detach()
            except Exception:
                pass


def _cdp_key_info(ch: str) -> dict:
    if len(ch) != 1:
        return {"key": ch, "code": "Unidentified", "windowsVirtualKeyCode": 0, "modifiers": 0}
    if "0" <= ch <= "9":
        return {
            "key": ch,
            "code": f"Digit{ch}",
            "windowsVirtualKeyCode": ord(ch),
            "modifiers": 0,
        }
    lower = ch.lower()
    if "a" <= lower <= "z":
        return {
            "key": ch,
            "code": f"Key{lower.upper()}",
            "windowsVirtualKeyCode": ord(lower.upper()),
            "modifiers": 8 if ch.isupper() else 0,
        }
    punctuation = {
        " ": (" ", "Space", 32),
        "/": ("/", "Slash", 191),
        "\\": ("\\", "Backslash", 220),
        "-": ("-", "Minus", 189),
        "_": ("_", "Minus", 189),
        ".": (".", "Period", 190),
        ",": (",", "Comma", 188),
        ":": (":", "Semicolon", 186),
        ";": (";", "Semicolon", 186),
        "'": ("'", "Quote", 222),
        '"': ('"', "Quote", 222),
        "(": ("(", "Digit9", 57),
        ")": (")", "Digit0", 48),
        "+": ("+", "Equal", 187),
        "=": ("=", "Equal", 187),
        "@": ("@", "Digit2", 50),
        "#": ("#", "Digit3", 51),
        "&": ("&", "Digit7", 55),
    }
    key, code, vk = punctuation.get(ch, (ch, "Unidentified", 0))
    shift_chars = set('_:"()+@#&')
    return {
        "key": key,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "modifiers": 8 if ch in shift_chars else 0,
    }


async def _fill_via_browser_use_cdp_typing(page, action: dict, text: str, metadata: dict | None = None) -> None:
    """Fallback that mirrors browser-use's CDP input path.

    Instead of setting ``el.value`` in one Runtime.evaluate call, focus the target,
    clear it with Runtime.callFunctionOn, type through Input.dispatchKeyEvent, fire
    framework events, and read the value back through CDP.
    """
    element_id = str(action.get("id") or "").strip()
    selectors = _runtime_fill_selectors(action, metadata)
    if not element_id and not selectors:
        raise rt.ReplayError("fill fallback missing selector/id")

    expected = "" if text is None else str(text)
    target_label = f"#{element_id}" if element_id else selectors[0]
    lookup_expression = f"""
(function() {{
  const elementId = {rt.json.dumps(element_id)};
  const selectors = {rt.json.dumps(selectors)};
  let el = null;

  if (elementId) {{
    el = document.getElementById(elementId);
  }}
  if (!el) {{
    for (const selector of selectors) {{
      try {{
        el = document.querySelector(selector);
      }} catch (e) {{
        el = null;
      }}
      if (el) break;
    }}
  }}
  return el || null;
}})()
""".strip()
    clear_function = r"""
function() {
  const hasContentEditable = this.getAttribute('contenteditable') === 'true' ||
    this.getAttribute('contenteditable') === '' ||
    this.isContentEditable === true;

  if (hasContentEditable) {
    while (this.firstChild) {
      this.removeChild(this.firstChild);
    }
    this.textContent = "";
    this.innerHTML = "";
    this.focus();
    const selection = window.getSelection();
    const range = document.createRange();
    range.setStart(this, 0);
    range.setEnd(this, 0);
    selection.removeAllRanges();
    selection.addRange(range);
    this.dispatchEvent(new Event("input", { bubbles: true }));
    this.dispatchEvent(new Event("change", { bubbles: true }));
    return { cleared: true, method: "contenteditable", finalText: this.textContent };
  }

  if (this.value !== undefined) {
    try {
      this.select();
    } catch (e) {}
    this.value = "";
    this.dispatchEvent(new Event("input", { bubbles: true }));
    this.dispatchEvent(new Event("change", { bubbles: true }));
    return { cleared: true, method: "value", finalText: this.value };
  }

  return { cleared: false, method: "none", error: "Not a supported input type" };
}
""".strip()
    framework_events_function = r"""
function() {
  const element = this;
  if (!element) return false;
  element.focus();

  const events = [
    { type: "input", bubbles: true, cancelable: true },
    { type: "change", bubbles: true, cancelable: true },
    { type: "blur", bubbles: true, cancelable: true },
  ];
  let success = true;

  events.forEach(eventConfig => {
    try {
      if (eventConfig.type === "input") {
        const inputEvent = new InputEvent("input", {
          bubbles: true,
          cancelable: true,
          data: element.value,
          inputType: "insertText",
        });
        element.dispatchEvent(inputEvent);
      } else {
        element.dispatchEvent(new Event(eventConfig.type, {
          bubbles: eventConfig.bubbles,
          cancelable: eventConfig.cancelable,
        }));
      }
    } catch (e) {
      success = false;
      console.warn("Framework event dispatch failed:", eventConfig.type, e);
    }
  });

  if (element._reactInternalFiber || element._reactInternalInstance || element.__reactInternalInstance) {
    try {
      const syntheticInputEvent = new InputEvent("input", {
        bubbles: true,
        cancelable: true,
        data: element.value,
      });
      Object.defineProperty(syntheticInputEvent, "isTrusted", { value: true });
      element.dispatchEvent(syntheticInputEvent);
    } catch (e) {
      console.warn("React synthetic event failed:", e);
    }
  }

  if (element.__vue__ || element._vnode || element.__vueParentComponent) {
    try {
      const vueEvent = new Event("input", { bubbles: true });
      setTimeout(() => element.dispatchEvent(vueEvent), 0);
    } catch (e) {
      console.warn("Vue reactivity trigger failed:", e);
    }
  }

  return success;
}
""".strip()
    read_value_function = "function() { return this.value !== undefined ? this.value : this.textContent; }"

    cdp = None
    try:
        cdp = await page.context.new_cdp_session(page)
        lookup_result = await _replay_cdp_send(
            cdp,
            "Runtime.evaluate",
            {
                "expression": lookup_expression,
                "returnByValue": False,
                "awaitPromise": True,
            },
        )
        object_id = ((lookup_result.get("result") or {}).get("objectId") or "").strip()
        if not object_id:
            raise rt.ReplayError(f"fill fallback could not resolve target object for {target_label}")

        await _replay_cdp_send(cdp, "DOM.focus", {"objectId": object_id})
        clear_result = await _replay_cdp_send(
            cdp,
            "Runtime.callFunctionOn",
            {
                "objectId": object_id,
                "functionDeclaration": clear_function,
                "returnByValue": True,
            },
        )
        clear_value = _runtime_cdp_result(clear_result).get("value") or {}
        if not isinstance(clear_value, dict) or not clear_value.get("cleared"):
            raise rt.ReplayError(f"fill fallback clear failed for {target_label}: {clear_value}")

        # The date mask library keeps internal state independent of the DOM value.
        # JS clear resets the DOM but the mask restores its buffer on the input event.
        # Backspace keypresses ARE handled by the mask natively, so pressing End then
        # Backspace × 12 forces the mask to clear its own internal state before we type.
        try:
            for _key, _code, _vk in [
                ("End", "End", 35),
                *([("Backspace", "Backspace", 8)] * 12),
            ]:
                await _replay_cdp_send(cdp, "Input.dispatchKeyEvent", {
                    "type": "keyDown", "key": _key, "code": _code,
                    "windowsVirtualKeyCode": _vk, "modifiers": 0,
                })
                await _replay_cdp_send(cdp, "Input.dispatchKeyEvent", {
                    "type": "keyUp", "key": _key, "code": _code,
                    "windowsVirtualKeyCode": _vk, "modifiers": 0,
                })
        except Exception:
            pass

        for ch in expected:
            key_info = _cdp_key_info(ch)
            base = {
                "key": key_info["key"],
                "code": key_info["code"],
                "modifiers": key_info["modifiers"],
                "windowsVirtualKeyCode": key_info["windowsVirtualKeyCode"],
            }
            await _replay_cdp_send(cdp, "Input.dispatchKeyEvent", {"type": "keyDown", **base})
            await _replay_cdp_send(
                cdp,
                "Input.dispatchKeyEvent",
                {"type": "char", "text": ch, "key": key_info["key"]},
            )
            await _replay_cdp_send(cdp, "Input.dispatchKeyEvent", {"type": "keyUp", **base})

        events_result = await _replay_cdp_send(
            cdp,
            "Runtime.callFunctionOn",
            {
                "objectId": object_id,
                "functionDeclaration": framework_events_function,
                "returnByValue": True,
            },
        )
        events_ok = _runtime_cdp_result(events_result).get("value")
        if events_ok is not True:
            rt.log.debug("Replay fill fallback framework events returned %r for %s", events_ok, target_label)

        read_result = await _replay_cdp_send(
            cdp,
            "Runtime.callFunctionOn",
            {
                "objectId": object_id,
                "functionDeclaration": read_value_function,
                "returnByValue": True,
            },
        )
        actual = str(_runtime_cdp_result(read_result).get("value") or "")
    finally:
        if cdp:
            try:
                await cdp.detach()
            except Exception:
                pass

    if not workflow_helpers._values_equivalent(actual, expected, None):
        raise rt.ReplayError(
            f"fill fallback CDP typing did not persist value for {target_label}: "
            f"expected {expected!r}, got {actual!r}"
        )
    rt.log.debug("Replay fill fallback CDP typing succeeded for %r with value %r", target_label, actual)
    rt.log.info("Replay fill fallback: browser-use style CDP typing filled %r", target_label)
    persistence._telemetry_set("fill_fallback_strategy", "browser_use_cdp_typing")
    persistence._telemetry_set("fill_fallback_target", target_label)


async def _set_date_via_widget(page, action: dict) -> bool:
    """Open/use the calendar widget: navigate prev/next month until aligned with the
    recorded month/year, then click the day cell. Returns True on success."""
    day = action.get("date_picker_day")
    target_month = action.get("date_picker_month")
    target_year = action.get("date_picker_year")
    if not day:
        return False
    cal_root = page.locator(
        '[class*="calendar"], [class*="picker"], [class*="datepicker"], [role="grid"]'
    ).last
    try:
        if not await cal_root.count():
            return False
    except Exception:
        return False
    aligned = False
    if target_month and target_year:
        for _ in range(24):
            try:
                header_loc = cal_root.locator(
                    '[class*="header"], [class*="title"], [class*="caption"], thead'
                ).first
                header = await header_loc.inner_text(timeout=500)
            except Exception:
                header = ""
            cur_month, cur_year = _parse_calendar_header(header)
            if cur_month is None or cur_year is None:
                # Fail closed: navigating without knowing where we are could click prev/next
                # 24 times forward and then commit to a wrong day. Return False so the
                # caller surfaces the error rather than silently picking a wrong date.
                rt.log.debug("set_date widget: cannot parse calendar header %r — aborting", header)
                return False
            if cur_month == int(target_month) and cur_year == int(target_year):
                aligned = True
                break
            forward = (cur_year, cur_month) < (int(target_year), int(target_month))
            btn_selector = (
                '[aria-label*="next" i], [class*="next"], button:has-text(">")'
                if forward
                else '[aria-label*="prev" i], [class*="prev"], button:has-text("<")'
            )
            try:
                btn = cal_root.locator(btn_selector).first
                if not await btn.count():
                    rt.log.debug("set_date widget: no nav button (forward=%s)", forward)
                    return False
                await btn.click(timeout=2000)
            except Exception as e:
                rt.log.debug("set_date widget nav click failed: %s", e)
                return False
            await page.wait_for_timeout(150)
        if not aligned:
            rt.log.debug("set_date widget: failed to align month/year within iteration cap")
            return False
    # Click the day cell in the aligned month. Filter out disabled cells and out-of-month
    # placeholder cells (CSS classes commonly used: "disabled", "outside", "other-month",
    # "not-this-month"). Using `:not()` chained against text-is keeps the matcher inside
    # the live calendar root.
    day_cell_selector = (
        f'td:text-is("{day}"):not([disabled]):not([aria-disabled="true"]):not([class*="disabled"]):not([class*="outside"]):not([class*="other-month"]):not([class*="not-this-month"]):not([class*="prev-month"]):not([class*="next-month"]),'
        f' [role="gridcell"]:text-is("{day}"):not([disabled]):not([aria-disabled="true"]):not([class*="disabled"]):not([class*="outside"]):not([class*="other-month"]):not([class*="not-this-month"]):not([class*="prev-month"]):not([class*="next-month"])'
    )
    try:
        cells = cal_root.locator(day_cell_selector)
        cell_count = await cells.count()
        if cell_count == 0:
            # Fall back to a permissive selector but only when we know the month is aligned.
            if not aligned:
                return False
            cells = cal_root.locator(
                f'td:text-is("{day}"), [role="gridcell"]:text-is("{day}"), div:text-is("{day}")'
            )
            cell_count = await cells.count()
        if cell_count == 0:
            return False
        await cells.first.click(timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    except Exception as e:
        rt.log.debug("set_date widget: day-cell click failed: %s", e)
        return False
    await page.wait_for_timeout(int(action.get("post_click_wait_ms", 350)))
    input_sel = action.get("date_picker_input_selector")
    if input_sel and target_month and target_year:
        try:
            value = await page.locator(input_sel).first.input_value(timeout=1000)
            order = workflow_helpers._date_order_hint(
                value,
                action.get("date_picker_input_value_before"),
                action.get("date_picker_input_placeholder"),
            )
            if not order and str(action.get("date_picker_input_type") or "").lower() == "date":
                order = "YMD"
            if order:
                action["date_order"] = order
                persistence._telemetry_set("set_date_order", order)
                persistence._telemetry_set("set_date_widget_value", value[:120])
            elif workflow_helpers._check_value_mode(value, f"{int(day)}/{int(target_month)}/{int(target_year)}", "date_components"):
                action["date_components_confirmed"] = True
                persistence._telemetry_set("set_date_components_confirmed", True)
                persistence._telemetry_set("set_date_widget_value", value[:120])
        except Exception as e:
            rt.log.debug("set_date widget: could not infer date order from input value: %s", e)
    return True


async def _set_date(page, action: dict, metadata: dict | None = None) -> None:
    """Execute a date-picker click via a tiered ladder: direct fill -> widget semantics.
    Falls through to a ReplayError so the normal recovery path engages if both fail."""
    if await _set_date_via_fill(page, action):
        persistence._telemetry_set("set_date_strategy", "fill")
        return
    if await _set_date_via_widget(page, action):
        persistence._telemetry_set("set_date_strategy", "widget")
        return
    raise rt.ReplayError("set_date: neither fill nor widget strategy succeeded")


async def _dispatch_action(page, action: dict, metadata: dict | None = None):
    t = action.get("type")
    await workflow_helpers._replay_trace(
        "dispatch",
        f"Performing goal: {workflow_helpers._action_goal(action)}",
        action_type=t,
        selector=action.get("selector", ""),
        step_id=(rt._current_step_telemetry or {}).get("step_id"),
    )
    if t == "navigate":
        url = action.get("url", "")
        if not url:
            raise rt.ReplayError("navigate missing url")
        if page == rt._page:
            await workflow_helpers._navigate_current_page(url)
        else:
            if "://" not in url and not url.startswith("about:"):
                url = "https://" + url
            await page.goto(url, wait_until="domcontentloaded", timeout=rt.BROWSER_SESSION_TIMEOUT_MS)
            await page.wait_for_load_state("domcontentloaded", timeout=rt.BROWSER_SESSION_TIMEOUT_MS)
        await _wait_for_page_load_best_effort(page, rt.PAGE_LOAD_SETTLE_TIMEOUT_MS)
    elif t == "antd_select":
        await _replay_antd_select(page, action, metadata)
    elif t in {"click", "fill"}:
        if t == "click" and action.get("date_picker_day"):
            # Date-picker cell: tiered set_date (direct fill -> widget month-nav -> click day).
            # The previous shortcut used `.last calendar` and clicked the day text without
            # month navigation, silently picking the wrong cell when the picker opened on a
            # different month. _set_date raises ReplayError on failure so the normal
            # recovery flow (overlay dismissal / agent) still engages.
            await _set_date(page, action, metadata)
        else:
            if t == "click" and await _modal_dismiss_already_satisfied(page, action, metadata):
                rt.log.info("Skipping stale modal dismiss click for %r: modal already gone", workflow_helpers._action_label_text(action, metadata))
                persistence._telemetry_set("dispatch_skipped", "modal_dismiss_already_satisfied")
                return
            loc = await _resolve_replay_locator(page, action, metadata)
            if t == "click":
                try:
                    await loc.scroll_into_view_if_needed(timeout=3000)
                except Exception:
                    pass
                await loc.click(button=action.get("button", "left"), timeout=rt.CLICK_ACTION_TIMEOUT_MS)
                await page.wait_for_timeout(int(action.get("post_click_wait_ms", 350)))
            else:
                text = action.get("text", "")
                fill_succeeded = False
                try:
                    await _focus_action_target_via_cdp(page, action, metadata, reason="Locator.fill")
                    rt.log.debug(
                        "Replay fill via Locator.fill start for %r",
                        action.get("selector") or action.get("id") or "",
                    )
                    await loc.fill(text, timeout=rt.CLICK_ACTION_TIMEOUT_MS)
                    rt.log.debug(
                        "Replay fill via Locator.fill succeeded for %r",
                        action.get("selector") or action.get("id") or "",
                    )
                    fill_succeeded = True
                except Exception as e:
                    rt.log.debug(
                        "Replay fill via Locator.fill failed for %r; falling back to CDP typing: %s",
                        action.get("selector") or action.get("id") or "",
                        e,
                    )
                    await _fill_via_browser_use_cdp_typing(page, action, text, metadata)
                if fill_succeeded:
                    # Fire blur so mask libraries (e.g. date pickers) commit the typed
                    # value before the post-action settle wait runs.
                    try:
                        await loc.first.evaluate(
                            "el => el && el.dispatchEvent(new Event('blur', {bubbles:true}))",
                            timeout=500,
                        )
                    except Exception:
                        pass
                    try:
                        actual = await loc.first.evaluate(
                            "el => el && el.value !== undefined ? el.value : (el ? el.textContent : '')",
                            timeout=1000,
                        )
                    except Exception as read_error:
                        actual = None
                        rt.log.debug("Replay fill post-check read failed: %s", read_error)
                    if actual is not None and not workflow_helpers._values_equivalent(str(actual), str(text), None):
                        rt.log.debug(
                            "Replay fill post-check mismatch for %r; falling back to CDP typing: expected %r, got %r",
                            action.get("selector") or action.get("id") or "",
                            text,
                            actual,
                        )
                        await _fill_via_browser_use_cdp_typing(page, action, text, metadata)
    elif t in {"upload", "upload_file"}:
        loc = await _resolve_file_input_locator(page, action, metadata)
        await workflow_helpers._broadcast_selector_highlight(loc, workflow_helpers._action_goal(action), "upload_file")
        await loc.set_input_files(_resolve_upload_path(action.get("path", "")), timeout=rt.CLICK_ACTION_TIMEOUT_MS)
    elif t == "accept_declaration_modal":
        await _accept_declaration_modal(page, action)
    elif t == "canvas_click":
        loc = page.locator(action["selector"])
        box = await loc.bounding_box()
        if box is None:
            raise rt.ReplayError("canvas has no bounding box")
        await page.mouse.click(box["x"] + action["x"], box["y"] + action["y"])
    elif t == "press":
        await page.keyboard.press(action["key"])
    elif t == "scroll":
        dx, dy = action.get("dx", 0), action.get("dy", 0)
        cdp_method = action.get("cdp_method") or ""
        cdp_params = action.get("cdp_params") or {}
        if cdp_method and isinstance(cdp_params, dict):
            cdp = None
            try:
                cdp = await page.context.new_cdp_session(page)
                await _replay_cdp_send(cdp, cdp_method, cdp_params)
                return
            except Exception as e:
                rt.log.debug("CDP scroll replay failed; falling back to DOM scroll: %s", e)
            finally:
                if cdp:
                    try:
                        await cdp.detach()
                    except Exception:
                        pass
        scroll_sel = action.get("scroll_target_selector", "")
        if scroll_sel:
            try:
                await page.locator(scroll_sel).first.evaluate(
                    "(el, args) => el.scrollBy(args[0], args[1])", [dx, dy]
                )
            except Exception:
                await _scroll_active_context(page, dx, dy)
        else:
            await _scroll_active_context(page, dx, dy)
    elif t == "scrollIntoView":
        target_sel = action.get("target_selector")
        if not target_sel:
            raise rt.ReplayError("scrollIntoView missing target_selector")
        loc = _locator_from_selector_value(page, target_sel).first
        await loc.evaluate("(el, block) => el.scrollIntoView({block, inline: 'nearest'})", action.get("block", "center"))
    elif t == "switchToNewTab":
        pattern_str = action.get("match_url") or ".*"
        pattern = rt.re.compile(pattern_str)
        ctx = page.context
        matched = next((p for p in ctx.pages if pattern.search(p.url)), None)
        if not matched:
            # Wait briefly for the tab to finish loading then retry.
            await page.wait_for_timeout(1500)
            matched = next((p for p in ctx.pages if pattern.search(p.url)), None)
        if not matched:
            raise rt.ReplayError(f"switchToNewTab: no tab matched {pattern_str!r}")
        await matched.bring_to_front()
        await browser_session._bind_active_page(matched)
    elif t == "wait":
        await page.wait_for_timeout(action.get("ms", 0))
    else:
        raise rt.ReplayError(f"unknown action type {t}")


async def _snapshot_created_new(page, validation: dict) -> int:
    selector = validation.get("selector")
    if not selector:
        return 0
    if validation.get("frame_selector"):
        loc = page.frame_locator(validation["frame_selector"]).locator(selector)
    elif validation.get("container"):
        loc = page.locator(validation["container"]).locator(selector)
    else:
        loc = _locator_from_selector_value(page, selector)
    return await loc.count()


async def _validation_locator(page, validation: dict, action: dict | None = None, metadata: dict | None = None):
    if validation.get("role") and validation.get("name"):
        return page.get_by_role(validation["role"], name=validation["name"], exact=False)
    if validation.get("label_text"):
        label = validation["label_text"]
        if validation.get("type") == "checked":
            return page.get_by_label(label, exact=False).or_(page.locator(f'input[type="checkbox"]:near(:text("{workflow_helpers._css_attr_value(label)}"))'))
        return page.get_by_label(label, exact=False)
    selector = validation.get("selector")
    if action and selector and selector == action.get("selector"):
        return await _resolve_replay_locator(page, action, metadata)
    if selector:
        return _locator_from_selector_value(page, selector)
    if action:
        return await _resolve_replay_locator(page, action, metadata)
    raise rt.ReplayError("validation has no locator")


async def _check_validation(page, validation: dict, before_count: int = 0, action: dict | None = None, metadata: dict | None = None) -> bool:
    validation = validation or {}
    action = action or {}
    metadata = metadata or {}
    vtype = validation.get("type", "none")
    timeout = validation.get("timeout_ms", 5000)
    selector = validation.get("selector")
    try:
        if vtype == "none":
            return True
        if vtype == "urlMatches":
            return rt.re.search(validation.get("pattern", ""), page.url or "") is not None
        if vtype == "pageChanged":
            before = validation.get("before_state") or {}
            if not before:
                return False
            after = await _capture_page_state(page)
            return _page_state_changed(before, after)
        if vtype == "clickEffect":
            if await _modal_dismiss_already_satisfied(page, action, metadata):
                persistence._telemetry_set("validation_reason", "modal_dismiss_already_satisfied")
                return True
            deadline = persistence._now() + (timeout / 1000)
            while persistence._now() < deadline:
                if await _click_effect_observed(page, validation, action, metadata):
                    return True
                await page.wait_for_timeout(250)
            return False
        if vtype == "modalGone":
            text_hint = workflow_helpers._clean_text(validation.get("text") or "")
            if text_hint:
                try:
                    base = page.locator(validation.get("selector") or '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]')
                    narrowed = base.filter(has_text=rt.re.compile(rt.re.escape(text_hint), rt.re.I))
                    if await narrowed.count() == 0:
                        return True
                    modal = narrowed
                except Exception:
                    modal = await _declaration_modal_locator(page, action, validation)
            else:
                modal = await _declaration_modal_locator(page, action, validation)
            deadline = persistence._now() + (timeout / 1000)
            while persistence._now() < deadline:
                try:
                    if await modal.count() == 0 or not await modal.first.is_visible(timeout=250):
                        return True
                except Exception:
                    return True
                await page.wait_for_timeout(250)
            return False
        if vtype in {"ifExists", "notExist", "createdNew", "textExists", "checked", "enabled", "selected", "expanded", "valueEquals", "fileSelected"}:
            loc = await _validation_locator(page, validation, action, metadata)
            if vtype == "ifExists":
                await loc.first.wait_for(state="attached", timeout=timeout)
                return await loc.count() > 0
            if vtype == "notExist":
                try:
                    await loc.first.wait_for(state="detached", timeout=timeout)
                except Exception:
                    pass
                return await loc.count() == 0
            if vtype == "createdNew":
                after = await _snapshot_created_new(page, validation)
                return (after - before_count) >= validation.get("min_delta", 1)
            if vtype == "textExists":
                text = await loc.first.text_content(timeout=timeout)
                return validation.get("text", "") in (text or "")
            if vtype == "checked":
                await loc.first.wait_for(state="attached", timeout=timeout)
                try:
                    return await loc.first.is_checked(timeout=timeout)
                except Exception:
                    checked = await loc.first.get_attribute("aria-checked", timeout=timeout)
                    return str(checked).lower() == "true"
            if vtype == "enabled":
                await loc.first.wait_for(state="attached", timeout=timeout)
                return await loc.first.is_enabled(timeout=timeout)
            if vtype == "selected":
                await loc.first.wait_for(state="attached", timeout=timeout)
                selected = await loc.first.get_attribute("aria-selected", timeout=timeout)
                current = await loc.first.get_attribute("aria-current", timeout=timeout)
                checked = await loc.first.get_attribute("aria-checked", timeout=timeout)
                cls = await loc.first.get_attribute("class", timeout=timeout)
                return str(selected).lower() == "true" or bool(current) or str(checked).lower() == "true" or bool(rt.re.search(r"\b(active|selected|current)\b", cls or "", rt.re.I))
            if vtype == "expanded":
                await loc.first.wait_for(state="attached", timeout=timeout)
                expanded = await loc.first.get_attribute("aria-expanded", timeout=timeout)
                controls = await loc.first.get_attribute("aria-controls", timeout=timeout)
                if str(expanded).lower() == "true":
                    return True
                if controls:
                    controlled = page.locator(f'[id="{workflow_helpers._css_attr_value(controls)}"]')
                    return await controlled.count() > 0 and await controlled.first.is_visible(timeout=timeout)
                return False
            if vtype == "valueEquals":
                await loc.first.wait_for(state="attached", timeout=timeout)
                if validation.get("normalization") == "antd_select" or action.get("type") == "antd_select":
                    expected_val = validation.get("text", "") or action.get("value", "") or action.get("text", "")
                    expected_norm = _norm_select_text(expected_val)
                    antd_deadline = persistence._now() + timeout / 1000
                    while True:
                        value = await _read_antd_selected_text_from_locator(loc)
                        actual_norm = _norm_select_text(value)
                        # Accept exact match OR if the recorded option key is a prefix/substring
                        # of the displayed label (e.g. "ordinary" matches "Ordinary passport").
                        # Mirrors the same substring check used by _wait_for_antd_selection.
                        if expected_norm and (actual_norm == expected_norm or expected_norm in actual_norm):
                            return True
                        if persistence._now() >= antd_deadline:
                            return False
                        await page.wait_for_timeout(250)
                value = await loc.first.input_value(timeout=timeout)
                if validation.get("normalization") == "date_tuple":
                    parts = validation.get("date_parts") or {}
                    order_hint = validation.get("date_order") or (action or {}).get("date_order")
                    if not order_hint:
                        order_hint = workflow_helpers._date_order_from_sample((action or {}).get("date_picker_input_value_before"))
                    if not order_hint:
                        order_hint = workflow_helpers._date_order_from_text_hint((action or {}).get("date_picker_input_placeholder"))
                    if not order_hint and str((action or {}).get("date_picker_input_type") or "").lower() == "date":
                        order_hint = "YMD"
                    if not order_hint and (action or {}).get("date_components_confirmed"):
                        return workflow_helpers._check_value_mode(value, validation.get("text", ""), "date_components")
                    return workflow_helpers._date_tuple_matches(
                        value,
                        parts.get("day") or (action or {}).get("date_picker_day"),
                        parts.get("month") or (action or {}).get("date_picker_month"),
                        parts.get("year") or (action or {}).get("date_picker_year"),
                        order_hint,
                    )
                return workflow_helpers._values_equivalent(
                    value,
                    validation.get("text", ""),
                    validation.get("normalization"),
                    strict=bool(validation.get("strict")),
                )
            if vtype == "fileSelected":
                if (action.get("type") or "") == "upload_file":
                    loc = await _resolve_file_input_locator(page, action, metadata)
                await loc.first.wait_for(state="attached", timeout=timeout)
                return bool(await loc.first.evaluate("el => el.files && el.files.length > 0", timeout=timeout))
    except Exception as e:
        rt.log.debug("Validation failed (%s): %s", vtype, e)
        return False
    return False


def _validation_for_step(step: dict) -> dict:
    validation = step.get("validation") or {"type": "none"}
    action = step.get("action") or {}
    metadata = step.get("metadata") or {}
    if action.get("type") == "click" and metadata.get("url_after") and (validation.get("type") == "none" or workflow_helpers._is_weak_self_existence_validation(validation, action)):
        return {"type": "urlMatches", "pattern": workflow_helpers._url_pattern(metadata["url_after"]), "synthetic": True}
    if action.get("type") == "click" and validation.get("type") == "clickEffect":
        inferred = workflow_helpers._state_validation_for_action(action, metadata)
        if inferred and inferred.get("type") == "modalGone":
            inferred["synthetic"] = True
            inferred["replaces_click_effect_validation"] = True
            return inferred
    if workflow_helpers._is_weak_self_existence_validation(validation, action):
        inferred = workflow_helpers._state_validation_for_action(action, metadata)
        if inferred:
            inferred["synthetic"] = True
            inferred["replaces_weak_selector_validation"] = True
            return inferred
    if validation.get("type") != "none":
        return validation
    state_validation = workflow_helpers._state_validation_for_action(action, metadata)
    if state_validation:
        state_validation["synthetic"] = True
        return state_validation
    if action.get("type") == "upload_file":
        return {"type": "fileSelected", "selector": action.get("selector") or action.get("file_selector") or "input[type=\"file\"]", "timeout_ms": 5000, "synthetic": True}
    if action.get("type") in {"canvas_click"} and action.get("selector"):
        return {"type": "ifExists", "selector": action["selector"], "timeout_ms": 5000, "synthetic": True}
    return validation


def _sample_images_for_recovery(step: dict) -> list | None:
    metadata = step.get("metadata") or {}
    images = []
    before = persistence._read_action_screencast(metadata.get("screencast_before_id"))
    after = persistence._read_action_screencast(metadata.get("screencast_after_id"))
    if not before and not after:
        return None
    try:
        from browser_use.llm.messages import ContentPartImageParam, ContentPartTextParam, ImageURL
    except ImportError as e:
        rt.log.warning("Could not import browser-use image message types for recovery context: %s", e)
        return None

    def add_image(label: str, image: dict | None):
        if not image:
            return
        media_type = image.get("media_type") or "image/jpeg"
        images.append(ContentPartTextParam(text=f"{label} URL: {image.get('url') or ''}"))
        images.append(ContentPartImageParam(
            image_url=ImageURL(
                url=f"data:{media_type};base64,{image.get('data', '')}",
                media_type=media_type,
                detail="auto",
            )
        ))

    add_image("Recorded page before the failed action", before)
    add_image("Recorded page after that action, captured before the next action", after)
    return images or None


async def _run_replay_recovery(step: dict, validation) -> tuple[bool, bool]:
    session_id = rt._active_session_id or await browser_session._ensure_active_session()
    step_id = step.get("step_id")
    action = step.get("action", {})
    metadata = step.get("metadata", {})
    goal = step.get("goal") or workflow_helpers._action_goal(action, step.get("description", ""))
    persistence._telemetry_set("recovery_invoked", True)
    await workflow_helpers._replay_trace("recovery", f"Starting recovery for goal: {goal}", step_id=step_id, goal=goal)
    if await _check_validation(rt._page, validation, action=action, metadata=metadata):
        await agent._allow_agent_cdp_for_replay_recovery()
        persistence._telemetry_set("recovery_kind", "passive")
        persistence._telemetry_set("recovery_reason", "validation_passed_without_action")
        return True, False
    # Uploads have a deterministic Playwright API (set_input_files). The agent fallback
    # for upload steps has historically tried things like `fileInput.files = new FileList(...)`
    # which is invalid JS. If the deterministic upload path could not find the right input,
    # an LLM is unlikely to do better — surface the error so the user can re-record or
    # adjust the workflow rather than burn tokens on a doomed agent run.
    if action.get("type") in {"upload_file", "upload"}:
        rt.log.warning("Skipping agent recovery for upload step %s: uploads must use set_input_files", step_id)
        persistence._telemetry_set("recovery_kind", "skipped_upload")
        persistence._telemetry_set("recovery_reason", "upload_recovery_disabled")
        return False, False
    challenge = await _detect_challenge_page(rt._page)
    if challenge.get("detected"):
        rt.log.warning("Replay recovery stopped on challenge page: %s", challenge)
        persistence._telemetry_set("recovery_kind", "challenge")
        persistence._telemetry_set("recovery_reason", "challenge_page_detected")
        return False, True
    expected_url = (metadata.get("url_before") or "").strip()
    if await _recover_blank_or_partial_page(rt._page, expected_url):
        if await _check_validation(rt._page, validation, action=action, metadata=metadata):
            await agent._allow_agent_cdp_for_replay_recovery()
            persistence._telemetry_set("recovery_kind", "heuristic")
            persistence._telemetry_set("recovery_reason", "blank_page_recovered")
            return True, False
    if await _dismiss_blocking_overlay(rt._page):
        try:
            await _dispatch_action(rt._page, action, metadata)
        except Exception as e:
            rt.log.debug("Replay action still failed after overlay dismissal: %s", e)
        if await _check_validation(rt._page, validation, action=action, metadata=metadata):
            await agent._allow_agent_cdp_for_replay_recovery()
            persistence._telemetry_set("recovery_kind", "heuristic")
            persistence._telemetry_set("recovery_reason", "overlay_dismissed")
            return True, False
    prompt = agent._compose_agent_task(
        f"Workflow replay failed at step {step_id}.\n"
        f"Current step goal: {goal}\n"
        f"Action: {rt.json.dumps(action)}\n"
        f"Step description: {step.get('description', '')}\n"
        f"Recorded element context: {rt.json.dumps(metadata)}\n"
        f"Expected validation: {rt.json.dumps(validation)}\n"
        f"Current URL: {rt._page.url}\n\n"
        "Recover this failed workflow step. You may take multiple browser actions if they are necessary "
        "to reach the expected validation for this step, including prerequisite clicks or waits that reveal "
        "the recorded target. Stop as soon as this failed step's intended state is reached. "
        "Do not continue into later workflow steps after the failed step is recovered. "
        "Do not submit forms or perform irreversible actions. "
        "Validation comparison is forgiving by default: case-folding, whitespace collapse, "
        "and mask removal are tried automatically, so a field that the site canonicalises "
        "(e.g. capitalises) will still match. Do not stop with WAITING_FOR_USER for purely "
        "cosmetic differences from the recorded text. "
        "Never call `new FileList(...)` (no public constructor) or `Object.defineProperty(input, 'files', ...)` "
        "(bypasses framework input/change events) — both are rejected at the CDP layer. "
        "Prefer the upload tool, which calls Playwright's set_input_files. "
        "If a real human-only blocker remains, respond with WAITING_FOR_USER and describe the smallest "
        "action needed from the user.",
        session_id,
    )
    await workflow_helpers._broadcast_workflow_status("recovery_agent", step_id=step_id)
    await agent._allow_agent_cdp_for_replay_recovery()
    t_agent = persistence._now()
    run_result = await agent._run_agent(prompt, session_id, sample_images=_sample_images_for_recovery(step), directly_open_url=False)
    persistence._telemetry_phase("recovery_agent_ms", (persistence._now() - t_agent) * 1000)
    persistence._telemetry_add_tokens(run_result.usage)
    persistence._telemetry_set("recovery_kind", "agent")
    persistence._telemetry_set("recovery_agent_status", run_result.status)
    passed = await _check_validation(rt._page, validation, action=action, metadata=metadata)
    if passed:
        await agent._allow_agent_cdp_for_replay_recovery()
        persistence._telemetry_set("recovery_reason", "agent_resolved")
        return True, False
    if run_result.waiting_for_user:
        persistence._telemetry_set("recovery_reason", "waiting_for_user")
        return False, True
    if run_result.status in {"error", "no_llm", "interrupted", "completed_failed", "max_steps_exceeded"}:
        persistence._telemetry_set("recovery_reason", f"agent_{run_result.status}")
        return False, False
    # Recovery is accepted only when the validation actually passes (checked above).
    # No string-search override on the agent's free-text final_result — validation is the
    # single source of truth, telemetry distinguishes recorded vs inferred validations.
    persistence._telemetry_set("recovery_reason", "agent_did_not_resolve")
    return False, False


async def _wait_for_replay_target(page, action: dict, metadata: dict | None = None, timeout_ms: int = 8000) -> bool:
    action_type = action.get("type")
    if action_type not in {"click", "fill", "antd_select", "accept_declaration_modal"}:
        return True
    # Date-picker click steps own their readiness via _set_date's tiered ladder. Waiting on
    # the recorded day-cell xpath here would block dispatch from ever reaching _set_date if
    # the brittle day xpath is missing — even though the strategy ladder could still succeed
    # via direct fill or month-nav. Wait on the date input if present, otherwise let
    # dispatch proceed.
    if action_type == "click" and action.get("date_picker_day"):
        input_sel = action.get("date_picker_input_selector")
        if not input_sel:
            return True
        deadline = persistence._now() + (timeout_ms / 1000)
        while persistence._now() < deadline:
            try:
                if await page.locator(input_sel).count() > 0:
                    return True
            except Exception:
                pass
            await page.wait_for_timeout(400)
        return True  # fall through to dispatch — _set_date will fail loudly if input is gone
    if action_type == "click" and await _modal_dismiss_already_satisfied(page, action, metadata):
        return True
    deadline = persistence._now() + (timeout_ms / 1000)
    last_error = ""
    while persistence._now() < deadline:
        try:
            if action_type == "accept_declaration_modal":
                loc = await _declaration_modal_locator(page, action)
                if await loc.count() > 0 and await loc.first.is_visible(timeout=500):
                    return True
            else:
                loc = await _resolve_replay_locator(page, action, metadata, allow_llm_heal=False)
                if await loc.count() > 0:
                    return True
        except Exception as e:
            last_error = str(e)
        await page.wait_for_timeout(400)
    if action_type == "accept_declaration_modal":
        try:
            if await page.locator('input[type="checkbox"], button:has-text("Next"), button:has-text("Continue"), button:has-text("Proceed")').count() > 0:
                return True
        except Exception as e:
            last_error = str(e)
    elif action_type in {"click", "fill", "antd_select"}:
        # One final LLM-assisted attempt after the poll deadline
        try:
            loc = await _resolve_replay_locator(page, action, metadata, allow_llm_heal=True)
            if await loc.count() > 0:
                return True
        except Exception as e:
            last_error = str(e)
    if last_error:
        rt.log.debug("Replay target did not appear before dispatch: %s", last_error)
    return False


async def _upcoming_step_target_visible(page, steps: list[dict], start_index: int, lookahead: int = 8) -> bool:
    for future in steps[start_index + 1:start_index + 1 + lookahead]:
        action = future.get("action") or {}
        atype = action.get("type")
        if atype in {"navigate", "wait", "scroll", "press"}:
            continue
        metadata = future.get("metadata") or {}
        try:
            if atype == "accept_declaration_modal":
                loc = await _declaration_modal_locator(page, action, future.get("validation") or {})
            elif atype in {"click", "fill", "antd_select", "upload_file", "upload"} and (action.get("selector") or action.get("selector_chain") or action.get("frame_selector")):
                loc = await _resolve_replay_locator(page, action, metadata, allow_llm_heal=False)
            else:
                continue
            if await loc.count() > 0:
                try:
                    if await loc.first.is_visible(timeout=500):
                        rt.log.info("Click effect accepted because upcoming step %s target is visible", future.get("step_id"))
                        return True
                except Exception:
                    rt.log.info("Click effect accepted because upcoming step %s target is attached", future.get("step_id"))
                    return True
        except Exception:
            continue
    return False


async def _ensure_expected_page_before_step(step: dict) -> bool:
    action = step.get("action") or {}
    if action.get("type") == "navigate":
        return True
    expected = ((step.get("metadata") or {}).get("url_before") or "").strip()
    if not expected or workflow_helpers._url_matches(rt._page.url, expected):
        return True
    # The previous step may have opened a new tab (e.g. a modal Next button that
    # spawns the application form in a separate tab). Before treating the URL
    # mismatch as drift, scan all sibling pages in the context — if one matches
    # the expected url_before, switch to it.
    try:
        ctx = rt._page.context
        for cand in (ctx.pages or []):
            if cand is rt._page or cand.is_closed():
                continue
            try:
                cand_url = cand.url
            except Exception:
                continue
            if workflow_helpers._url_matches(cand_url, expected):
                await cand.bring_to_front()
                rt._page = cand
                rt.log.info("Replay switched to sibling tab matching expected URL: %s", cand_url)
                return True
    except Exception as e:
        rt.log.debug("Sibling-tab scan before step %s failed: %s", step.get("step_id"), e)
    rt.log.warning("Replay URL before step %s drifted: current=%s expected=%s", step.get("step_id"), rt._page.url, expected)
    # Before re-navigating, check if a declaration modal is blocking the expected page.
    # This covers workflows recorded before accept_declaration_modal was captured.
    modal_sel = '[role="dialog"], dialog, .ant-modal, .modal, div[class*="modal"]'
    try:
        modal_visible = await rt._page.locator(modal_sel).filter(visible=True).count() > 0
        if modal_visible:
            rt.log.info("Blocking modal detected before step %s — auto-dismissing", step.get("step_id"))
            await _accept_declaration_modal(rt._page, {
                "checkbox_labels": [],
                "next_button_name": "Next",
                "modal_selector": modal_sel,
            })
            await rt._page.wait_for_timeout(1500)
            if workflow_helpers._url_matches(rt._page.url, expected):
                return True
    except Exception as e:
        rt.log.debug("Modal auto-dismiss attempt before step %s failed: %s", step.get("step_id"), e)
    try:
        await workflow_helpers._navigate_current_page(expected)
    except Exception as e:
        rt.log.warning("Could not navigate to recorded URL before step %s: %s", step.get("step_id"), e)
        return False
    return workflow_helpers._url_matches(rt._page.url, expected)
