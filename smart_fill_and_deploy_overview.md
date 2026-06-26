# Smart Fill & Deploy as Template — Feature Overview

## Smart Fill

### What it is

Smart Fill is an end-to-end form automation feature. The user gives it a URL and a task description, and the system:

1. Navigates to the form automatically
2. Analyses every field on the page (types, options, validation quirks)
3. Asks the user only for the information that is actually needed
4. Generates a precise browser-use prompt from that information
5. Runs the browser-use agent to fill and submit the form
6. Records every action so the same form can be replayed later with one click

The user never has to write a prompt or understand how the form works internally.

---

### How it works — step by step

#### Phase 1 — Form Exploration (`form_explorer.py`)

When the user clicks **Smart Fill** and enters a URL, the system runs a three-phase exploration:

**Phase 1a — Navigation agent**
A short browser-use agent task navigates to the URL and clicks through any pre-form steps (accept terms, choose form type, etc.) until the actual form fields are visible. It does not fill anything.

**Phase 1b — Playwright field extraction**
Once the form is on screen, Playwright runs JavaScript directly in the page to extract every `<input>`, `<select>`, and `<textarea>` element. For each field it records:
- element id / name / label
- field type (text, dropdown, date, checkbox, radio, file)
- all available options (for dropdowns)
- placeholder text and current default value
- Angular `formcontrolname` if present

On top of raw field extraction, four additional probes run:
- **Calendar widget detection** — finds fields with `onfocus="scw..."` or `class="datepick..."` attributes that need a special JS evaluate approach instead of a plain text input
- **Framework detection** — identifies React, Angular, Vue, or jQuery so the correct fill strategy is chosen
- **Reverted select detection** — probes each `<select>` by setting its value programmatically and reading it back after 400ms; if the value snapped back, the select is marked as "framework-reverted" and needs a different handling approach
- **Conditional field detection** — changes large dropdowns and checks which new fields appear, so dependent sections (e.g. dependent/child info) are only filled when enabled

**Phase 1c — Gemini schema build**
All raw data is sent to Gemini in a single API call. Gemini returns a structured `form_schema.json` containing:
- `fields[]` — per-field instructions (fill method, options, conditional_on, quirk)
- `required_inputs[]` — the flat list of values the user must provide
- `navigation` — how to reach the form from the URL
- `page_quirks` — framework, calendar widget IDs, reverted selects
- `uploadable_documents` — documents (e.g. passport) that can be scanned to auto-extract fields

The schema is cached on disk. If the same URL is explored again, the cached schema is reused (unless it has empty `required_inputs`, in which case it re-explores).

---

#### Phase 2 — Data Collection (`data_collector.py`)

After exploration, the system broadcasts a `waiting_for_data` message to the frontend listing exactly which fields the user must provide, including:
- available options for dropdown fields (e.g. "options: MR, MRS, MISS, DR")
- which fields can be auto-extracted from an attached photo or document

The user can reply in three ways:
1. **Type values** — plain text or key=value format (`arrival date: 20 June 2026`)
2. **Attach a file** — a passport photo or PDF; Gemini vision extracts field values from it automatically
3. **Ask for dummy data** — typing "use dummy values" generates realistic placeholder data for all missing fields

Data collection runs in rounds. Values are accumulated across multiple messages so the user can provide passport data first, then travel details in a second message, without losing previously entered information. The system tracks which fields are still missing and only asks for those.

---

#### Phase 3 — Prompt Generation (`prompt_generator.py`)

Once all required fields are collected, the system generates a `.md` prompt file for the browser-use agent. The prompt contains:

- Navigation instructions to reach the form
- One instruction per field in the correct fill order, using the right method for each field type:
  - `input: id=X, text=Y, clear=True` — plain text fields
  - `select_dropdown: id=X, text=Y` — standard dropdowns
  - `evaluate: ...` — calendar widgets and React-controlled selects (special JS)
  - `playwright_focus_and_arrowdown: selector=#X, presses=1` — React selects whose options are loaded dynamically via AJAX (these revert any programmatic value change, so a real CDP-level keyboard event is needed)
  - `click: id=X` — checkboxes, radio buttons
  - SKIP comments for conditional fields (e.g. dependent info when `HAS_DEPENDENTS=no`)
- A "Structured Data" section at the end listing every value for reference
- Fallback recovery instructions (what to check if Next button doesn't advance the page)

The prompt also handles edge cases like:
- Date fields that use calendar popup widgets (double-set + Escape pattern)
- Re-enter fields (passport number confirm, email confirm) — handled automatically alongside the primary field
- Dropdown options stored as `value|text` pairs — resolved to the correct display text
- Title/nationality dropdowns that use ALL CAPS values — handled with punctuation-stripped matching

---

#### Phase 4 — Agent Run (`smart_fill.py`)

The generated prompt is passed to the browser-use agent. While the agent runs:
- Every browser action is **recorded** via the relay's CDP event capture
- When the agent finishes, the recording is saved as a replayable workflow
- The result is broadcast to the frontend as `done` or `failed` with a summary

The frontend shows: "Recording saved (N steps) — click Replay to reuse."

---

### Pipeline state machine

```
idle
  → exploring          (form explorer navigates and analyses)
  → waiting_for_data   (asking user for required values)
  → collecting         (processing user reply)
  → waiting_for_data   (if fields still missing — loops until all collected)
  → generating         (writing the .md prompt)
  → running            (browser-use agent filling the form)
  → done / failed
```

---

### What gets stored

| File | Purpose |
|---|---|
| `uploads/form_schema.json` | Cached schema for the current URL — reused on next run |
| `prompts/<task_name>_prompt.md` | Generated prompt for the current fill session |
| `reports/<session_id>/` | Per-run report with step outcomes, token usage, screenshots |
| Workflow file (in-memory) | Recorded steps from the agent run, available for Replay |

---

---

## Deploy as Template

### What it is

**Deploy as Template** turns a recorded Smart Fill session into a reusable automation template. Once a form has been filled once and the browser actions recorded, those steps are saved as a workflow file. Deploying that workflow as a template makes it available over a REST API so any external system — a CRM, a case-management tool, a scheduling script — can trigger it with new applicant data without needing the browser UI at all.

Think of it as the difference between a user doing a task manually and a pipeline doing the same task on demand for many people.

---

### Two services, two ports

The system runs two separate HTTP services:

| Service | Port | Purpose |
|---|---|---|
| **Relay** | `9121` | Controls the browser, stores workflows and templates, runs replays |
| **User App** | `9122` | User-facing REST API for submitting applications and tracking status |

The relay is the internal engine. The user app is the external-facing interface that other systems (or a front-end SPA) call.

---

### Step-by-step: how a form fill happens end to end

```
[External system / SPA]
         |
         | POST /api/applications          (user app :9122)
         |   body: { "country": "srilanka" }
         | ← { "id": "app_20260604_abc123", "status": "draft" }
         |
         | POST /api/applications/{id}/uploads
         |   multipart: passport=<file>
         | ← { "status": "uploaded", "passport_path": "..." }
         |
         | POST /api/applications/{id}/extract
         |   (no body — uses passport already uploaded)
         | ← { "status": "review", "extracted": { "SURNAME": "RATHORE", ... } }
         |
         | PATCH /api/applications/{id}/fields
         |   body: { "fields": { "INTENDED_ARRIVAL_DATE": "2026-07-15", ... } }
         | ← { "status": "review", "fields": { merged dict } }
         |
         | POST /api/applications/{id}/submit
         |   body: { "overrides": {} }   ← optional last-minute field changes
         | ← { "status": "running" }
         |
         | GET  /api/applications/{id}    ← poll until status = done|failed
         | ← { "status": "done", "live_status": { ... } }
```

---

### Relay API endpoints (port 9121)

These are called by the user app internally — external code does not call the relay directly unless you are building admin tooling.

#### Template management

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/templates/deploy` | Register a workflow file as the active template for a country |
| `GET` | `/api/templates` | List all deployed templates |
| `GET` | `/api/templates/{country}` | Get template for a specific country (workflow filename + fields schema) |

**Deploy a template — request body:**
```json
{
  "country": "srilanka",
  "workflow_filename": "wf_20260604_150322_12e3.json",
  "fields_schema": []
}
```
- `country` — slug used as the lookup key (e.g. `"srilanka"`, `"vietnam"`)
- `workflow_filename` — name of a `.json` workflow file already on disk (recorded by Smart Fill or the Record button)
- `fields_schema` — optional; if omitted, the relay auto-derives it from the workflow's `{{PLACEHOLDER}}` steps

**Deploy a template — response:**
```json
{
  "ok": true,
  "country": "srilanka",
  "workflow_filename": "wf_20260604_150322_12e3.json",
  "fields_schema": [
    { "name": "SURNAME", "type": "string", "label": "Surname", "required": true, "options": [] },
    { "name": "DATE_OF_BIRTH", "type": "date", "label": "Date of Birth", "required": true, "options": [] },
    { "name": "passport", "type": "file", "label": "Passport photo", "required": true, "options": [] }
  ]
}
```

#### Replay control

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/replay/launch` | Run a workflow with a set of parameter values |
| `GET` | `/api/replay/status/{application_id}` | Poll live progress of a running replay |
| `POST` | `/api/replay/cancel/{application_id}` | Stop a running replay |

**Launch a replay — request body:**
```json
{
  "workflow_filename": "wf_20260604_150322_12e3.json",
  "parameters": {
    "SURNAME": "RATHORE",
    "GIVEN_NAMES": "ANIRUDH SINGH",
    "DATE_OF_BIRTH": "2000-07-01",
    "PASSPORT_NUMBER": "X6337086",
    "passport": "/path/to/uploaded/passport.jpg"
  },
  "application_id": "app_20260604_abc123"
}
```
The `parameters` dict maps `{{PLACEHOLDER}}` keys in the workflow to real values for this run. The relay replaces each placeholder before replaying the recorded steps.

---

### User App API endpoints (port 9122)

These are the endpoints an external system or SPA calls.

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/applications` | Create a new application record for a country |
| `GET` | `/api/applications` | List all applications |
| `GET` | `/api/applications/{id}` | Get application state + live replay status |
| `POST` | `/api/applications/{id}/uploads` | Upload passport image (and optional photo) |
| `POST` | `/api/applications/{id}/extract` | Run Gemini vision on the uploaded passport to extract field values |
| `PATCH` | `/api/applications/{id}/fields` | Merge additional field values (user-provided travel details, contact info) |
| `POST` | `/api/applications/{id}/submit` | Validate required fields, then trigger the relay replay |
| `GET` | `/api/applications/{id}/files/{kind}` | Download the uploaded passport or photo |
| `POST` | `/api/applications/{id}/cancel` | Cancel a running replay |

---

### Application lifecycle states

```
draft
  → uploaded      (passport file received)
  → extracting    (Gemini vision running)
  → review        (extracted fields ready; user can correct them)
  → submitted     (passed to relay for replay)
  → running       (replay in progress on the browser)
  → done          (relay confirmed completion)
  → failed        (relay error or user cancelled)
```

---

### What `fields_schema` is and why it matters

When a template is deployed, the relay saves a `fields_schema` list alongside the workflow. This schema is the contract between the relay and the user app — it describes every `{{PLACEHOLDER}}` the workflow needs, what type it is, and whether it is required.

Example entry:
```json
{
  "name": "INTENDED_ARRIVAL_DATE",
  "type": "date",
  "label": "Intended Arrival Date *",
  "placeholder": "YYYY-MM-DD",
  "required": true,
  "default": "",
  "options": []
}
```

The user app uses this schema for two things:
1. **Passport extraction** — tells Gemini which fields to extract from the passport image (file-type and user-only fields are filtered out so Gemini isn't asked to hallucinate values a passport can never supply)
2. **Submit validation** — checks that all `required: true` fields have a value before calling the relay; if any are missing, it returns `400 { "missing_required_fields": [...] }`

The schema is auto-derived from the workflow's recorded steps: any step that writes a value to a form field gets its value replaced with `{{PLACEHOLDER_NAME}}` during parameterization, and the field's label, input type, options, and required flag are captured from the DOM at recording time.

---

### Parameterization — how hardcoded values become variables

When Smart Fill records a session, each browser action contains the actual value that was typed or selected (e.g. `text: "RATHORE"`). To reuse the workflow for a different applicant, those hardcoded values must become variables.

The relay provides a **parameterize** endpoint:

```
POST /api/workflows/{filename}/parameterize
```

This rewrites every fill step in-place, replacing the actual value with a `{{PLACEHOLDER_NAME}}` derived from the field label captured at recording time. The result is a parameterized workflow that the replay engine substitutes before executing each step.

Before parameterization:
```json
{ "action": { "type": "input", "text": "RATHORE" } }
```

After parameterization:
```json
{ "action": { "type": "input", "text": "{{SURNAME}}" } }
```

---

### How it relates to Smart Fill

| Smart Fill | Deploy as Template |
|---|---|
| For new forms — explores, collects data, fills once | For known forms — runs the same fill with new data |
| Interactive — user provides values via chat | Automated — values passed via REST API |
| Output: filled form + recorded workflow | Input: parameterized workflow from a previous Smart Fill run |
| One-time or exploratory use | Repeatable, per-applicant, API-driven |

**Typical team workflow:**
1. One person uses **Smart Fill** to fill the form successfully for the first time (e.g. Sri Lanka ETA)
2. The recording is saved automatically (e.g. `wf_20260604_150322_12e3.json`, 34 steps)
3. Click **Deploy as template** in the UI → the workflow is parameterized and registered under `"srilanka"`
4. Any system can now POST to `/api/applications`, upload a passport, extract fields, and submit — the relay runs the recorded browser session with the new applicant's data

---

### Current status

The relay-side infrastructure (template registry, replay launch, status polling, parameterization) is fully implemented. The user app REST API is complete. The "Deploy as template" button in the admin UI triggers parameterization of the current workflow and calls `POST /api/templates/deploy` on the relay. Smart Fill auto-records every run so a deployable workflow is always available after a successful fill.

---

## Known open issue — `RequestedVisaDays` on the Sri Lanka ETA form(solved)


Why RequestedVisaDays Failed Before
The form is built with React. When fromDeparture is selected, an AJAX call injects the <option value="30">30</option> directly into the DOM — outside React's render cycle. React's virtual DOM doesn't know this option exists.

Every time we tried to set the value, React's reconciler ran synchronously and called updateOptions(el, "0X") — its internal function that forces the DOM to match React's internal state ("0X" = the placeholder). This reset el.selectedIndex back to 0 instantly.

Why each approach failed:

What we tried	Why it failed
el.value = "30" + dispatch change	React's reconciler fired synchronously and reset el.selectedIndex = 0 via its internal updateOptions()
Native HTMLSelectElement.prototype.value setter	React doesn't override the select's value setter — it overrides reconciliation instead. Same reset happened
React fiber onChange dispatch	setState is async in React 18 concurrent mode; DOM was reset before the state committed
400ms async wait	React reset synchronously — waiting didn't help
option[0].selected setter patch	React calls el.selectedIndex = 0 directly (not via option[0].selected), bypassing that patch
send_keys: ArrowDown after el.focus() in evaluate	el.focus() sets DOM focus but NOT Playwright's CDP keyboard focus — ArrowDown went to the wrong element
locator.press("ArrowDown")	Correct CDP focus. ArrowDown DID move idx to 1. But React immediately reset el.selectedIndex = 0 during the same synchronous event handling
How We Finally Solved It
The diagnostic logs showed the critical clue:


blockedResets=1
After patching el.selectedIndex setter on the specific element to block setting to 0 while locked:


Object.defineProperty(el, 'selectedIndex', {
  get: function() { return orig.get.call(el); },
  set: function(v) {
    if (v === 0 && el.__blockIdx0) {
      // Block React from resetting to placeholder
      return;
    }
    orig.set.call(el, v);
  }
});
el.__blockIdx0 = true;
Then locator.press("ArrowDown") — a real CDP trusted keyboard event:

Browser moves selectedIndex from 0 → 1 natively
change event fires (isTrusted=true)
React's onChange runs, calls setState("30")
React re-renders, calls updateOptions(el, "0X") which tries el.selectedIndex = 0
Our patch intercepts and blocks it → selectedIndex stays at 1
val=30 sticks ✅




### Background

The Sri Lanka ETA form (`https://eta.gov.lk/etaslvisa/etaNavServ`) is built with React. The `RequestedVisaDays` dropdown (`<select id="RequestedVisaDays">`) starts with only a placeholder option (`value="0X"`, text `"Select Please"`). After the user selects a departure country in the `fromDeparture` field, the form's backend jQuery/AJAX code injects a new `<option>` for `"30"` directly into the real DOM — but this injection happens **outside React's render cycle**, so React's virtual DOM never knows the option exists.

When React next reconciles the select (triggered by any event we dispatch), it runs its internal `updateOptions(el, stateValue)` function. Since its vdom only has the placeholder, it cannot find a match for `"30"` and falls back to `options[0].selected = true` — the placeholder. This reversion happens **synchronously within the same JS execution tick**, not asynchronously.

This was confirmed by an async evaluate with `awaitPromise: true` that set `selectedIndex=1`, dispatched events, waited 400 ms, and read back `el.selectedIndex` — it still showed `0` after 400 ms, ruling out any timing or async-rendering theory.

---

### All methods attempted and why each failed

#### Method 1 — `select_dropdown` (Playwright `select_option`)

browser-use's `select_dropdown` action calls Playwright's `element.selectOption()` internally, which uses CDP to set the select value and then dispatches `input` and `change` events.

**Why it failed:** Playwright sets `element.value = "30"`, fires the events, then immediately reads back `element.value`. React's event delegation captures the change event synchronously, runs `updateOptions` with its vdom state (which has no "30" option), and resets `selectedIndex` back to 0. Playwright reads the value after the reset and reports "Selection was set but reverted by page framework." browser-use then attempts a click fallback (mousedown → selectedIndex → option.click → mouseup → change → blur) — this also fails for the same reason.

---

#### Method 2 — JS `evaluate` with `el.value = "30"` and DOM events

The generated prompt included an `evaluate` block that:
- found the option at `ti=1` via `findIndex`
- set `el.selectedIndex = ti`
- dispatched `input` and `change` events
- read back `el.options[el.selectedIndex]`

**Why it failed:** Setting `selectedIndex` and dispatching `new Event('change', {bubbles:true})` triggers React's event delegation. React processes the event synchronously and calls `updateOptions(el, "0X")` (the current state, since `setState` was either not called or called with the reverted value). `el.selectedIndex` is back to 0 by the time the evaluate reads it. Every attempt returned `"RequestedVisaDays selected=>[Select Please](val=0X) idx=0"`.

---

#### Method 3 — React fiber `onChange` direct call

The evaluate walked the React fiber tree attached to the element (`el[__reactFiber...]`), traversed parent nodes looking for `memoizedProps.onChange`, and called it directly with a synthetic event object:

```js
nd.memoizedProps.onChange({ target: el, type: 'change', bubbles: true, persist: () => {} });
```

**Why it failed:** Calling the fiber's onChange handler does schedule a `setState` call, but:
1. React's state update is asynchronous in React 18's concurrent mode — the DOM is reset synchronously before the state commit completes.
2. Even if the state updated, React's `updateOptions` would look for an option with `value === newState` in the DOM. If the state became `"30"` but React also triggered a re-render that removed the dynamically-added option (because it's not in the vdom), the option would no longer be in the DOM and `updateOptions` would fall back to `options[0]`.

The evaluate still returned `idx=0`.

---

#### Method 4 — JS `evaluate` with React native setter (input-level hack)

For `<input>` elements, React overrides the `value` property setter. The standard React automation hack is:
```js
var ns = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
ns.call(el, "30");
el.dispatchEvent(new Event('change', {bubbles: true}));
```

This was adapted for the select element using `HTMLSelectElement.prototype.value`.

**Why it failed:** For `<select>` elements, React does not override the `value` property setter the way it does for `<input>`. The native setter just maps to `selectedIndex`, which React's reconciliation overrides immediately on the next render cycle. The result was identical — `idx=0`.

---

#### Method 5 — Async evaluate with `setTimeout` delay (400 ms)

Since React's async rendering (React 18 concurrent mode) could theoretically defer state commits, an evaluate that returned a `Promise` resolving after 400 ms was tried. The CDP call already uses `awaitPromise: true`, so it waited for the promise.

```js
return new Promise(resolve => {
  setTimeout(() => {
    resolve('RequestedVisaDays after_wait=>' + el.value + ' idx=' + el.selectedIndex);
  }, 400);
});
```

**Why it failed:** Even after 400 ms the result was `"RequestedVisaDays after_wait=>[Select Please](val=0X) idx=0"`. This definitively ruled out async rendering as the cause — the reversion is permanent and synchronous, not a timing issue.

---

#### Method 6 — KeyboardEvent dispatch inside `evaluate` (type-ahead)

An evaluate was written that:
1. Set `el.selectedIndex = 1`
2. Dispatched `keydown` and `keypress` events for the character `"3"` (to trigger browser type-ahead selection on the option starting with "3")
3. Dispatched `input` and `change`
4. Read back `el.selectedIndex`

```js
el.dispatchEvent(new KeyboardEvent('keydown', {
  key: '3', charCode: 51, keyCode: 51, bubbles: true, cancelable: true
}));
```

**Why it failed:** `dispatchEvent` with `new KeyboardEvent(...)` creates a synthetic event where `isTrusted = false`. Chromium's native select type-ahead behaviour only fires for **real** browser keyboard events (`isTrusted = true`). A synthetic keydown event is dispatched but does not trigger the native character-based option jump. The result was still `idx=0`.

---

#### Method 7 — `send_keys: ArrowDown` after JS `el.focus()`

The prompt was changed to two steps:
1. `evaluate`: call `el.focus()` to focus the select element
2. `send_keys: keys=ArrowDown`: send a real ArrowDown via browser-use

The idea was that `page.keyboard.press('ArrowDown')` uses CDP `Input.dispatchKeyEvent`, which creates a real `isTrusted=true` keyboard event that the browser handles natively.

**Why it failed:** `el.focus()` inside `page.evaluate()` sets the DOM-level focus (`document.activeElement === el` becomes true), but it does **not** update Playwright's CDP-level keyboard focus state. Playwright's `page.keyboard.press()` sends the key to whatever element has **CDP keyboard focus** — which was still the previous element or the page body. The ArrowDown was confirmed sent (`⌨️ Sent keys: ArrowDown` in logs) but the select value did not change, confirming the key never reached the select element.

---

#### Method 8 — `send_keys: ArrowDown` after JS type-ahead char

Similar to Method 7 but the prompt instructed `send_keys: keys=3` to trigger browser type-ahead.

**Why it failed:** Same root cause as Method 7 — `el.focus()` in evaluate does not set CDP keyboard focus. The `"3"` keypress went to the wrong element.

---

### Root cause summary

All failures trace to **two underlying facts**:

1. **Options are outside React's vdom.** The `"30"` option is injected into the real DOM by jQuery/AJAX after `fromDeparture` is selected. React's virtual DOM only knows about the placeholder. Any event that triggers React reconciliation causes `updateOptions` to remove or ignore the dynamically-added option and reset `selectedIndex=0`.

2. **`el.focus()` in `page.evaluate()` ≠ CDP keyboard focus.** DOM focus and Playwright's internal CDP focus are two separate things. `el.focus()` sets the former; only `page.locator(selector).focus()` sets both. All keyboard-via-send_keys attempts failed because the ArrowDown went to the wrong element.

---

### Fix currently being tested

A custom browser-use action `playwright_focus_and_arrowdown` was registered in `relay_parts/agent.py`. Unlike any evaluate-based approach, it runs at the **Python/Playwright level** rather than inside the browser:

```python
page = await browser_session.get_current_page()
locator = page.locator('#RequestedVisaDays')
await locator.focus()          # sets CDP-level keyboard focus
await page.keyboard.press('ArrowDown')  # real isTrusted=true event
```

`locator.focus()` uses Playwright's CDP `DOM.focus` command which properly updates both DOM focus and CDP keyboard focus state. The subsequent `keyboard.press('ArrowDown')` is a genuine trusted browser event that:
- moves `selectedIndex` natively via the browser's built-in select keyboard navigation
- fires a real browser `change` event (`isTrusted=true`)
- React's event delegation captures it, calls `onChange` with `e.target.value = "30"`
- `setState("30")` is called
- React re-renders, `updateOptions` finds the "30" option in the DOM, keeps `selectedIndex=1`

The prompt instruction for this field is now:
```
playwright_focus_and_arrowdown: selector=#RequestedVisaDays, presses=1
```

This is the only approach that uses proper CDP-level focus followed by a trusted keyboard event, which is the same event path a real human user would trigger.
