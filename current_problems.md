# Recording Pipeline Problems

## Completely Dropped (never appears in recorded workflow)

### 1. File uploads dropped from workflow steps

The agent calls `upload_file(index=2658)`. The `index` here is browser-use's internal element highlight ID, not a `querySelectorAll` array position — so `document.querySelectorAll('input[type="file"]')[index]` would be wrong. The actual `DOM.setInputFiles` CDP call targets a different node ID (2663 in the May 11 run), which browser-use resolves internally from the highlight index.

Recording tries to get a CSS selector from the agent's element object, gets nothing for hidden `input[type="file"]` elements, and drops the step at `relay.py:2881`. A `browser-use upload selector missing` warning is written to `metadata.generation_warnings` (workflow.json line 1940). The workflow action step itself is not emitted.

The 37ec workflow contains two upload steps (workflow.json lines 117 and 165) with XPath selectors — so when browser-use does have a selector, the step is captured. The 40-step May 11 workflow has zero upload steps even though the log shows successful uploads at 12:57:31 and 12:57:49.

**Fix:** Intercept the `DOM.setInputFiles` CDP *command* that browser-use sends to Chromium. Because relay.py is a CDP proxy, it sees all commands passing through — this command contains the `nodeId` of the actual file input element. At the proxy layer, when `DOM.setInputFiles` is seen, call `DOM.resolveNode` + `Runtime.callFunctionOn` on that `nodeId` to extract a CSS selector, then stash it so the recording pipeline can use it when building the workflow step.

Note: `DOM.setInputFiles` is a command (browser-use → Chromium), not an event — `_cdp.on()` will not fire for it. It must be intercepted in the proxy message handler where relay.py forwards raw CDP frames.

Example selector extractor (runs synchronously in the proxy handler before forwarding):

```python
async def _selector_for_file_input_from_node(node_id: int) -> str:
    resolved = await _cdp.send("DOM.resolveNode", {"nodeId": node_id})
    object_id = resolved["object"]["objectId"]
    result = await _cdp.send(
        "Runtime.callFunctionOn",
        {
            "objectId": object_id,
            "functionDeclaration": """
            function () {
              const cssEscape = window.CSS && CSS.escape ? CSS.escape : (s) => String(s).replace(/"/g, '\\"');
              if (this.id) return `input[type="file"]#${cssEscape(this.id)}`;
              if (this.name) return `input[type="file"][name="${cssEscape(this.name)}"]`;
              const label = this.closest("label") || document.querySelector(`label[for="${cssEscape(this.id || "")}"]`);
              if (label && label.textContent.trim()) {
                return `label:has-text("${label.textContent.trim()}") input[type="file"]`;
              }
              return "";
            }
            """,
            "returnByValue": True,
        },
    )
    return ((result.get("result") or {}).get("value") or "").strip()
```

---

### 2. JS `evaluate` calls not recorded

The recorder handles `navigate`, `click`, `input`, `upload_file`, `scroll`, `press`, `wait`/`done`, then warns for unimplemented action kinds at `relay.py:2925`. There is no branch for `evaluate`.

The agent uses three evaluate calls to handle Province/City (workflow.json line 2176 has three `browser-use action evaluate not implemented` warnings):
1. DOM traversal searching for a div containing "Ho Chi Minh City" text
2. Direct injection: `document.getElementById('basic_ttcdTinhTp').value = 'Ho Chi Minh City'` + event dispatch
3. Ant Design option selection: clicking `div.ant-select-item-option-content` matching "Ho Chi Minh City"

The JS contains hardcoded target values and site-specific selectors. The scripts are deterministic — re-running the same JS would produce the same result — but they are site-specific and rely on the exact DOM structure of the Vietnam evisa form.

**Fix:** Rather than replaying the raw JS (which is fragile and site-specific), parse the evaluate call to extract the target element selector and the injected value, then record a standard `fill` step. The element ID `basic_ttcdTinhTp` is stable across sessions. Recording `fill("input[id='basic_ttcdTinhTp']", "Ho Chi Minh City")` is site-agnostic and works on any website that has a stable element selector.

Example extractor:

```python
_SET_VALUE_RE = re.compile(
    r"getElementById\(['\"](?P<id>[^'\"]+)['\"]\).*?\.value\s*=\s*['\"](?P<value>[^'\"]+)['\"]",
    re.S,
)

def _evaluate_to_fill(params: dict) -> dict | None:
    code = params.get("code") or params.get("expression") or ""
    match = _SET_VALUE_RE.search(code)
    if not match:
        return None
    field_id = match.group("id")
    return {
        "type": "fill",
        "selector": f'input[id="{_css_attr_value(field_id)}"]',
        "text": match.group("value"),
        "selector_source": "evaluate_extract",
    }
```

Recorder branch:

```python
elif kind == "evaluate":
    action = _evaluate_to_fill(params)
    if not action:
        warnings.append({"event_id": event["id"], "reason": "browser-use action evaluate not implemented"})
        continue
    validation = {"type": "valueEquals", "selector": action["selector"], "text": action["text"], "timeout_ms": 5000}
    description = f"Fill {action['selector']} from evaluate"
```

---

### 3. Date field values discarded

`_looks_like_date_picker_context()` fires for any date-like input and unconditionally converts the agent's `input` action into a `click` (calendar-opener), throwing away the typed string (`relay.py:2849`). The 40-step workflow records all five date fields (DOB, visa-from, visa-to, passport issue, passport expiry) as bare clicks, not fills — no date value is stored in any of them.

**Fix:** After the agent's step completes, read the field's current value from the DOM. If it matches what the agent typed, the injection worked — record it as a `fill` with that value and stop. Only fall through to the calendar-opener click conversion if the field is still empty, meaning the site rejected the typed input.

Example check:

```python
async def _field_value(page, selector: str) -> str:
    return await page.locator(selector).first.evaluate("el => el.value || el.textContent || ''")

typed = params.get("text", params.get("value", ""))
if _looks_like_date_picker_context(details, params):
    # value_after is not currently captured — it must be added to the recording
    # pipeline by reading the field value from the DOM after each agent step completes.
    # The existing date_picker_input_value_before shows the pattern; mirror it post-step.
    current_value = details.get("date_picker_input_value_after") or ""
    if _same_date_value(current_value, typed):
        action = {"type": "fill", "selector": selector, "text": typed}
        _apply_selector_fingerprint(action, details)
        validation = {"type": "valueEquals", "selector": selector, "text": typed, "normalization": "date", "timeout_ms": 5000}
    else:
        action = {"type": "click", "selector": selector, "button": "left"}
        validation = {"type": "clickEffect", "selector": selector, "timeout_ms": 5000}
```

---

## Captured but Broken / Unreplayable

### 4. Calendar day confirm click has no stable selector

The day-confirmation click is recorded as `button:has-text("14")` / `button:has-text("20")` with `selector_source: synthesized_text`. These selectors likely match multiple elements on the page (day cells from multiple calendar panels or the full month grid) and are expected to cause ambiguous-match failures in replay, though a definitive per-step rejection artifact has not been isolated.

Day cells in most calendar widgets have `aria-label="14 May 2026"` or `title="2026-05-14"` which is unique. The `date_picker_input_selector` is already tracked in relay.py, so the calendar container associated with the triggering input is known.

**Fix:** Replace the text-only selector with one that uses the full date string from `aria-label` or `title` (e.g. `[aria-label*="14 May 2026"]`). Scope it to the calendar belonging to the input that was just clicked so it is unambiguous even when multiple calendars are open.

Example selector synthesis:

```python
def _date_cell_selector(details: dict) -> str:
    # aria_label is captured from el.getAttribute("aria-label") — e.g. "20 June 2026"
    aria = details.get("aria_label")
    # date_picker_iso is not captured; construct from the three fields that are.
    day   = details.get("date_picker_day")    # e.g. "20"
    month = details.get("date_picker_month")  # e.g. 6  (int)
    year  = details.get("date_picker_year")   # e.g. 2026 (int)
    iso = f"{year:04d}-{int(month):02d}-{int(day):02d}" if (day and month and year) else None
    if aria:
        return f'[role="dialog"] [aria-label="{_css_attr_value(aria)}"], .ant-picker-dropdown [aria-label="{_css_attr_value(aria)}"]'
    if iso:
        return f'[role="dialog"] [title="{_css_attr_value(iso)}"], .ant-picker-dropdown [title="{_css_attr_value(iso)}"]'
    return f'button:has-text("{_css_attr_value(day)}")'
```

---

### 5. Confirmation click missing for 3 of 5 date fields

The 40-step workflow has five date openers. DOB and visa-from have a follow-up day-click recorded. Visa-to, passport issue, and passport expiry do not — they are recorded as a bare `click` on the input field with no value and no follow-up. Replay opens the calendar and stops.

This is the same root cause as Problem 3: `_looks_like_date_picker_context()` converts the `input` to a `click`, and the confirmation click happens in a separate step that never gets linked back.

**Fix:** Once Fix 3 is in place (record as `fill` when injection succeeds), these fields become simple fill steps and the calendar confirm click becomes irrelevant. No separate fix needed.

Expected workflow after Fix 3:

```json
{
  "action": {
    "type": "fill",
    "selector": "input[id=\"basic_hcNgayCapStr\"]",
    "text": "08/11/2019"
  },
  "validation": {
    "type": "valueEquals",
    "selector": "input[id=\"basic_hcNgayCapStr\"]",
    "text": "08/11/2019",
    "normalization": "date"
  }
}
```

---

### 6. New-tab navigation not detected generically

The 40-step workflow records `button:has-text("Apply now")` with `urlMatches` validation only — no new-tab wait. The "Apply now" button opens the form in a new tab, and without detecting the tab switch, subsequent steps execute on the wrong page. The selector weakness is confirmed; the exact replay failure mode has not been isolated to a specific artifact.

This is not unique to "Apply now" — any website may use a button or link that opens a new tab. The recording pipeline has no generic mechanism to detect that an action caused a tab switch and that subsequent steps should target the new tab.

**Fix (selector):** Prefer `id`, `data-testid`, or `aria-label` attributes over text matching. At recording time, check these attributes on the clicked element before falling back to text synthesis.

**Fix (tab detection):** After any click action, check whether the number of open pages increased. If it did, record a `switchToNewTab` step immediately after the click. This is site-agnostic and will work on any website, not just Vietnam evisa.

Example workflow action and validation type:

```json
{
  "action": {
    "type": "switchToNewTab",
    "match_url": "https://evisa.gov.vn/e-visa/foreigners.*"
  },
  "validation": {
    "type": "urlMatches",
    "pattern": "https://evisa\\.gov\\.vn/e\\-visa/foreigners.*"
  }
}
```

Replay sketch:

```python
async def _replay_switch_to_new_tab(context, action):
    pattern = re.compile(action.get("match_url") or ".*")
    for page in context.pages:
        if pattern.search(page.url):
            await page.bring_to_front()
            return page
    raise ReplayError(f"no tab matched {pattern.pattern!r}")
```

---

### 7. Dropdown arrow clicks capture no value; direct injection not attempted first

When the agent clicks a chevron/arrow icon to open a dropdown and then selects an option, only the arrow click is captured. The 14-step workflow ends with steps 13–14 as `click role=img:name=down` with no selected option value. The option click that follows is an opaque click and gets dropped.

For many autocomplete dropdowns, the value can be injected directly into the search input (typing into it triggers the options list, then the first match can be clicked). The arrow-click path is the hard way.

**Fix (direct injection first):** Before recording a dropdown as arrow-click + option-click, check whether the associated input accepts typed values (i.e. it is a search/combobox input). If so, record it as a `fill` on the input followed by a `click` on the first matching option — the same pattern already used for nationality and other dropdowns. This avoids the arrow-click entirely and produces a stable, repeatable step.

**Fix (fallback — if arrow-click is unavoidable):** After an arrow click, scan the next CDP events for a click on a `[role="option"]` or `li` inside a listbox. Record the pair as a single logical step with the option's text or value attribute.

Example compaction:

```python
def _compact_dropdown_selection(steps: list[dict]) -> list[dict]:
    out = []
    i = 0
    while i < len(steps):
        action = steps[i].get("action") or {}
        next_action = (steps[i + 1].get("action") if i + 1 < len(steps) else {}) or {}
        # element_role is the correct key (not "role"); associated_input_selector
        # does not exist yet — it must be captured at record time from the nearby
        # combobox/input sibling of the arrow icon.
        if action.get("role_name") == "down" and next_action.get("element_role") == "option":
            input_sel = action.get("nearby_label_text") and f'input:near(:text("{action["nearby_label_text"]}"))'
            out.append({
                "action": {
                    "type": "select_option",
                    "selector": input_sel,
                    "text": next_action.get("element_text") or next_action.get("role_name"),
                },
                "validation": {"type": "selected", "selector": input_sel},
            })
            i += 2
            continue
        out.append(steps[i])
        i += 1
    return out
```

---

### 8. Opaque clicks: unrecoverable means workflow failure, not a warning

Clicks with no resolved selector are stored internally as `opaque`, retained briefly for modal detection, then removed if unconsumed at `relay.py:1975`. Real intermediate navigation and confirmation clicks are lost.

If an opaque click cannot be recovered, the workflow is incomplete — any step that depends on it will fail in replay. This is a workflow failure condition, not a warning.

**Fix:** Before discarding an opaque click, attempt recovery via two paths:
1. Use the CDP `targetNodeId` from the raw mouse event to look up the node in the DOM and extract its attributes.
2. Match the click's timestamp against the screencast frame to identify what was visible at that moment.

If both recovery paths fail, **mark the workflow as failed** and stop generation. Do not emit a partial workflow with missing steps — a workflow that silently skips interactions will replay incorrectly and is worse than no workflow at all.

Example hard failure:

```python
class WorkflowGenerationError(RuntimeError):
    pass

def _drop_or_fail_opaque_click(step: dict, warnings: list[dict]) -> None:
    event_id = ((step.get("source") or {}).get("event_ids") or [None])[-1]
    recovered = _recover_selector_from_target_node(step) or _recover_selector_from_frame(step)
    if recovered:
        step["action"]["selector"] = recovered
        return
    warnings.append({"event_id": event_id, "reason": "unrecoverable opaque click"})
    raise WorkflowGenerationError(f"cannot generate replayable workflow: opaque click event {event_id} has no selector")
```

---

## Captured but Structurally Weak

### 9. Scroll steps have no target element

The recorder creates fixed-pixel scroll actions at `relay.py:2910`. The 40-step workflow has three bare scrolls (workflow.json line 1710) with no target element and `selector_source: missing`. Replay scrolls a fixed pixel amount, which lands in the wrong position on pages with dynamic content or different viewport sizes.

**Fix:** At recording time, capture two sets of elements:
- **Elements that scrolled out of view** (were visible before, gone after) — the scroll origin anchor
- **Elements that came into view** (appeared after the scroll) — the scroll target anchor

Store both in the step. On replay, use `element.scrollIntoView()` targeting the first newly-visible element, and verify that the origin anchor is no longer in the viewport. Having multiple reference elements makes the scroll position deterministic across viewport sizes and dynamic pages.

Example step shape:

```json
{
  "action": {
    "type": "scrollIntoView",
    "target_selector": "label:has-text(\"Ward / commune\")",
    "origin_selector": "label:has-text(\"Residential address in Viet Nam\")",
    "block": "center"
  },
  "validation": {
    "type": "ifExists",
    "selector": "label:has-text(\"Ward / commune\")"
  }
}
```

Replay sketch:

```python
elif action["type"] == "scrollIntoView":
    loc = page.locator(action["target_selector"]).first
    await loc.evaluate("(el, block) => el.scrollIntoView({block, inline: 'nearest'})", action.get("block", "center"))
```

---

### 10. Option-list selectors are text-only, unscoped

The 40-step workflow has `button:has-text("Ordinary passport")` (workflow.json line 859) and `button:has-text("Tourist")` (workflow.json line 1618), both unscoped to a visible listbox. These break if the site adds a second option with similar text or renders options in a different order.

**Fix:** Scope the selector to the open listbox container: `[role="listbox"]:visible >> button:has-text("Ordinary passport")`. If the option element has a `value` attribute, record that instead of visible text — it is stable across UI language changes. Store both the scoped selector and the value attribute as fallbacks.

Example selector preference:

```python
def _scoped_option_selector(details: dict) -> str:
    value = details.get("value") or details.get("data_value")
    text = _clean_text(details.get("element_text") or details.get("role_name") or "")
    if value:
        return f'[role="listbox"]:visible [value="{_css_attr_value(value)}"]'
    return f'[role="listbox"]:visible >> text="{_css_attr_value(text)}"'
```
