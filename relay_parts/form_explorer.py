"""
Form Explorer — 2-pass approach for any URL/component library.

Phases:
  1. Navigation agent  — navigate to the form, handle any pre-form modals/steps
  2. Discovery agent   — tab through every field, click every dropdown, report structure
  3. Gemini API        — convert discovery output into form_schema.json
"""
import asyncio
from . import runtime as rt

_SCHEMA_FILENAME = "form_schema.json"

# ── Phase 1: Navigation prompt ─────────────────────────────────────────────────

_NAV_PROMPT = """\
You are a browser navigation agent. Your ONLY job is to reach the correct web form.

URL: {url}
Task hint: {task}

Instructions:
1. Navigate to the URL.
2. Complete pre-form steps ONLY: accept terms & conditions, click through menus,
   select the correct form type based on the task hint, etc.
3. Stop as soon as the main form fields (input boxes, select dropdowns) are visible.
4. Do NOT fill any fields. Do NOT extract any data. Do NOT click Submit or Next.
5. Once the form is on screen, return: FORM_READY

IMPORTANT — blank page behaviour:
Some sites briefly show a blank or empty page after a click while loading the next step.
If you see a blank page after a click, do NOT re-navigate to the start URL.
Instead, wait one step and check again — the content will appear.
Only re-navigate if the blank page persists for two consecutive steps.

Navigate only — keep it short.
"""

# ── Phase 2: Discovery agent task ─────────────────────────────────────────────

_DISCOVERY_TASK = """\
You are a FORM DISCOVERY agent. Your ONLY job is to map every interactive field on \
this form. Do NOT fill any values. Do NOT click Submit or Next.

Work through the form from top to bottom. For EVERY field output this exact block:

---FIELD---
ID: <html id attribute, or name if no id>
LABEL: <visible label text shown to the user>
COMPONENT: text_input | textarea | searchable_select | list_select | native_select | date_input | file_upload | checkbox | radio
INTERACTION: <how to fill — e.g. "type text directly" / "click shell, type search, ArrowDown, Enter" / "click, pick from list">
SEARCH_QUERY: <searchable_select ONLY: the short string (3-8 chars) to type in the search box to find the right option — derive this from the option text, e.g. "india" for India, "ho chi" for Ho Chi Minh City>
SAMPLE_OPTIONS: <any select: first 3 visible option texts after opening>
REQUIRED: yes | no
---

For every dropdown/select field you find:
  1. Click it to open
  2. Check: does a search/filter text input appear inside? → searchable_select
     Or does a plain list of options appear with no search box? → list_select
     Or is it a native HTML select element? → native_select
  3. Note the first 3 visible option texts in SAMPLE_OPTIONS
  4. Close it (press Escape or click elsewhere) before moving to the next field

For date fields: check if typing directly into it works (date_input) or if clicking \
opens a calendar widget. Either way, set COMPONENT as date_input — the fill agent \
will type the date directly without using the calendar.

When you have covered ALL fields from top to bottom, output exactly on its own line:
MAPPING_COMPLETE
"""

_DISCOVERY_SCHEMA_PROMPT = """\
You are a form automation expert. A discovery agent explored a live web form and \
produced the field map below. Convert it into a complete form schema JSON.

URL: {url}
TASK: {task}

DISCOVERED FIELDS:
{discovery_output}

Return ONLY valid JSON matching this structure exactly — no markdown, no explanation:

{{
  "url": "{url}",
  "task": "{task}",
  "navigation": {{
    "steps": [{{"action": "navigate", "url": "{url}"}}],
    "blank_page_risk": false,
    "wait_after_nav_seconds": 0,
    "notes": ""
  }},
  "form": {{
    "id": "",
    "pages": 1,
    "next_button_id": "",
    "next_button_label": "Next",
    "submit_button_id": "",
    "submit_button_label": "Submit"
  }},
  "page_quirks": {{
    "framework": "react|angular|vue|jquery|ant_design|unknown",
    "dropdown_value_format": "unknown",
    "calendar_widget_type": "none",
    "calendar_widget_field_ids": [],
    "fields_requiring_evaluate": [],
    "notes": ""
  }},
  "fields": [
    {{
      "id": "...",
      "name": "...",
      "label": "...",
      "type": "text|dropdown|date|file|checkbox|radio|textarea",
      "required": true,
      "page": 1,
      "value_key": "SNAKE_CASE_KEY",
      "metadata": {{
        "format": "",
        "fill_method": "input|evaluate|select_dropdown|click|upload_file",
        "widget": "select|native|text|none",
        "quirk": "custom_search_dropdown|custom_list_dropdown|reverted_select|",
        "option_format": "",
        "options": [],
        "search_query": "",
        "conditional_on": null,
        "re_enter_field_id": null,
        "verify_after_set": false
      }}
    }}
  ],
  "required_inputs": [
    {{
      "key": "SNAKE_CASE_KEY",
      "label": "...",
      "description": "...",
      "source": "document_or_typed|typed_only",
      "format": "",
      "example": ""
    }}
  ],
  "uploadable_documents": []
}}

CONVERSION RULES — apply strictly:

fill_method mapping from COMPONENT:
  text_input / textarea → fill_method: "input"
  searchable_select → fill_method: "evaluate", widget: "select", quirk: "custom_search_dropdown"
    copy the SEARCH_QUERY from the discovery output into metadata.search_query
  list_select → fill_method: "evaluate", widget: "select", quirk: "custom_list_dropdown"
    copy SAMPLE_OPTIONS into metadata.options as string array
  native_select → fill_method: "select_dropdown"
    copy SAMPLE_OPTIONS into metadata.options
  date_input → fill_method: "input", widget: "native"
  file_upload → fill_method: "upload_file"
  checkbox / radio → fill_method: "click"

value_key: infer from the field LABEL using SNAKE_CASE.
  Examples: "Nationality" → NATIONALITY, "Date of Birth" → DATE_OF_BIRTH,
  "Passport Number" → PASSPORT_NUMBER, "Province/City" → PROVINCE_CITY_VIETNAM

required_inputs: include every field where REQUIRED=yes.
  source="document_or_typed" for name, DOB, passport number, nationality, place of birth.
  source="typed_only" for everything else.

If two fields share semantically similar labels (e.g. "Email" and "Re-enter Email"),
  set re_enter_field_id on the PRIMARY field pointing to the re-enter field's id.
"""

# ── Phase 2: Playwright JS snippets (kept as fallback) ────────────────────────

_FIELDS_JS = """
(function() {
  var res = [];
  var seen = new Set();
  document.querySelectorAll('input:not([type="hidden"]),select,textarea').forEach(function(el) {
    var cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return;
    var uid = el.id || el.name || '';
    if (uid) seen.add(uid);
    var label = '';
    if (el.id) {
      var lbl = document.querySelector('label[for="' + el.id + '"]');
      if (lbl) label = lbl.innerText.trim();
    }
    if (!label && el.closest) {
      var pl = el.closest('label');
      if (pl) label = pl.innerText.trim();
    }
    if (!label && el.placeholder) label = el.placeholder;
    if (!label && el.name) label = el.name;
    if (!label && el.id) label = el.id;
    var opts = [];
    if (el.tagName === 'SELECT') {
      Array.from(el.options).forEach(function(o) {
        if (o.value) opts.push({v: o.value, t: o.text.trim()});
      });
    }
    res.push({
      id: el.id || '',
      name: el.name || '',
      lbl: label,
      tag: el.tagName,
      typ: el.type || 'text',
      req: el.required,
      ph: el.placeholder || '',
      opts: opts,
      val: el.value || '',
      angular_fcn: el.getAttribute('formcontrolname') || ''
    });
  });
  // Pass 2: SPA custom components (Material UI, Ant Design, etc.) not already captured
  document.querySelectorAll('[role="textbox"],[role="combobox"],[role="spinbutton"]').forEach(function(el) {
    if (['INPUT','SELECT','TEXTAREA'].indexOf(el.tagName) >= 0) return;
    var cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return;
    var uid = el.id || el.getAttribute('aria-label') || '';
    if (!uid || seen.has(uid)) return;
    seen.add(uid);
    var lbl = '';
    if (el.id) {
      var lb = document.querySelector('label[for="' + el.id + '"]');
      if (lb) lbl = lb.innerText.trim();
    }
    if (!lbl) lbl = el.getAttribute('aria-label') || el.getAttribute('placeholder') || uid;
    res.push({
      id: el.id || '',
      name: '',
      lbl: lbl,
      tag: el.tagName,
      typ: el.getAttribute('role') || 'textbox',
      req: el.getAttribute('aria-required') === 'true',
      ph: el.getAttribute('placeholder') || '',
      opts: [],
      val: el.innerText || el.getAttribute('aria-valuenow') || '',
      spa: true
    });
  });
  return res;
})()
"""

_ANT_FIELDS_JS = """
(function() {
  var res = [];

  function getLabel(el) {
    var id = el.id || '';
    if (id) { var lbl = document.querySelector('label[for="' + id + '"]'); if (lbl) return lbl.innerText.trim().replace(/\\s*\\*\\s*$/, ''); }
    var item = el.closest('.ant-form-item, .form-item, [class*="form-item"]');
    if (item) { var lbl2 = item.querySelector('label'); if (lbl2) return lbl2.innerText.trim().replace(/\\s*\\*\\s*$/, ''); }
    return el.getAttribute('aria-label') || el.placeholder || id;
  }

  function isRequired(el) {
    var item = el.closest('.ant-form-item, .form-item, [class*="form-item"]');
    return item ? (item.classList.contains('ant-form-item-required') || !!item.querySelector('.ant-form-item-required, [class*="required"]')) : false;
  }

  function isVisible(el) {
    var cs = window.getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity) > 0;
  }

  var seen = new Set();

  // ── Ant Design Select (ant-select) ───────────────────────────────
  document.querySelectorAll('.ant-select').forEach(function(c) {
    if (!isVisible(c)) return;
    var inp = c.querySelector('input');
    var id = c.id || (inp && inp.id) || '';
    if (!id || seen.has(id)) return;
    seen.add(id);
    var isSearch = c.classList.contains('ant-select-show-search');
    var dispEl = c.querySelector('.ant-select-selection-item');
    res.push({ id: id, name: id, lbl: getLabel(inp || c), tag: 'ANT-SELECT',
      typ: isSearch ? 'ant_search_select' : 'ant_list_select',
      req: isRequired(c), ph: (inp && inp.placeholder) || '', opts: [], val: dispEl ? dispEl.innerText.trim() : '',
      ant: true, isSearchable: isSearch });
  });

  // ── Ant Design DatePicker (ant-picker) ───────────────────────────
  document.querySelectorAll('.ant-picker').forEach(function(c) {
    if (!isVisible(c)) return;
    var inp = c.querySelector('input:not([type="hidden"])');
    if (!inp) return;
    var id = inp.id || c.id || '';
    if (!id || seen.has(id)) return;
    seen.add(id);
    res.push({ id: id, name: id, lbl: getLabel(inp), tag: 'ANT-PICKER',
      typ: 'ant_date_picker', req: isRequired(c), ph: inp.placeholder || '',
      opts: [], val: inp.value || '', ant: true });
  });

  // ── Material UI / React Select / Generic combobox not already caught ──────
  document.querySelectorAll('[role="combobox"],[role="listbox"]').forEach(function(el) {
    if (!isVisible(el)) return;
    var id = el.id || el.getAttribute('data-testid') || '';
    if (!id || seen.has(id) || el.tagName === 'INPUT' || el.tagName === 'SELECT') return;
    seen.add(id);
    res.push({ id: id, name: id, lbl: getLabel(el), tag: el.tagName,
      typ: 'custom_select', req: isRequired(el), ph: el.getAttribute('placeholder') || '',
      opts: [], val: el.innerText.trim().split('\\n')[0] || '', ant: false });
  });

  return res;
})()
"""

_FRAMEWORK_JS = """
(function() {
  var fw = 'unknown';
  if (window.__REACT_DEVTOOLS_GLOBAL_HOOK__ || document.querySelector('[data-reactroot],[data-reactid]')) fw = 'react';
  else if (window.ng || document.querySelector('[ng-version]') || window.angular || document.querySelector('[_nghost-],[_ngcontent-]')) fw = 'angular';
  else if (window.__vue_app__ || window.Vue) fw = 'vue';
  else if (window.jQuery || window.$) fw = 'jquery';
  return fw;
})()
"""

_CALENDAR_JS = """
(function() {
  var cals = new Set();
  document.querySelectorAll('input').forEach(function(el) {
    // Only text-type inputs can be calendar fields (not email, tel, number, etc.)
    var t = (el.type || 'text').toLowerCase();
    if (t !== 'text' && t !== '') return;

    var id = el.id || el.name || '';

    // Skip SCW calendar widget's own UI elements (scwHeadLeft, scwClearButton, etc.)
    if (/^scw/i.test(id)) return;

    // PRIMARY signal: onfocus attribute calling a calendar function
    var onfocus = el.getAttribute('onfocus') || '';
    if (onfocus && /scw|showCal|datePick|calendar\.show|picker\.show|DatePicker/i.test(onfocus)) {
      cals.add(id);
      return;
    }

    // SECONDARY: element's own class name contains date/calendar/picker
    var cls = el.className || '';
    if (/\bdate\b|\bdatepick\b|\bcalendar\b|\bpicker\b/i.test(cls)) {
      cals.add(id);
    }
  });
  return Array.from(cals).filter(Boolean);
})()
"""


async def _extract_fields(page) -> list:
    """Extract native fields AND custom component fields (Ant Design, etc.)."""
    try:
        native = await page.evaluate(_FIELDS_JS) or []
    except Exception as exc:
        rt.log.error("Field extraction JS failed: %s", exc)
        native = []

    # Also extract Ant Design / Material UI / custom combobox components
    try:
        custom = await page.evaluate(_ANT_FIELDS_JS) or []
    except Exception as exc:
        rt.log.debug("Custom component extraction failed: %s", exc)
        custom = []

    # Merge: custom fields fill gaps where native extraction missed components.
    # Use ID as the dedup key — native fields take precedence if both found.
    native_ids = {f.get("id") or f.get("name") for f in native if f.get("id") or f.get("name")}
    for cf in custom:
        cf_id = cf.get("id") or cf.get("name")
        if cf_id and cf_id not in native_ids:
            native.append(cf)
            native_ids.add(cf_id)

    if custom:
        rt.log.info("Form explorer: found %d custom component fields (Ant Design etc.), total=%d",
                    len(custom), len(native))
    return native


async def _detect_calendar_fields(page) -> list:
    try:
        return await page.evaluate(_CALENDAR_JS) or []
    except Exception as exc:
        rt.log.error("Calendar detection JS failed: %s", exc)
        return []


async def _detect_conditional_fields(page, fields: list) -> list:
    """
    Change key SELECT dropdowns and detect which new fields appear.
    Best-effort — skips on any error.
    """
    conditionals = []
    initial_ids = {f["id"] for f in fields if f.get("id")}
    # Only probe selects with >10 options (Country, Nationality, State type dropdowns)
    probe_selects = [
        f for f in fields
        if f.get("tag") == "SELECT" and len(f.get("opts", [])) > 10
    ]
    for sel in probe_selects[:3]:
        sel_id = sel.get("id") or sel.get("name")
        if not sel_id:
            continue
        opts = sel.get("opts", [])
        probe_val = next((o["v"] for o in opts[1:4] if o["v"]), None)
        if not probe_val:
            continue
        try:
            await page.select_option(f"#{sel_id}", probe_val)
            await asyncio.sleep(0.6)
            new_fields = await _extract_fields(page)
            new_ids = {f["id"] for f in new_fields if f.get("id")} - initial_ids
            for new_id in new_ids:
                conditionals.append({
                    "field_id": new_id,
                    "conditional_on": sel_id,
                    "when_value": probe_val,
                })
            # Restore original value
            orig = sel.get("val") or (opts[0]["v"] if opts else "")
            if orig:
                await page.select_option(f"#{sel_id}", orig)
            await asyncio.sleep(0.3)
        except Exception as exc:
            rt.log.debug("Conditional probe for '%s' skipped: %s", sel_id, exc)
    return conditionals


async def _detect_reverted_selects(page, fields: list) -> list:
    """
    Probe SELECT elements to find which ones get their value reverted by the page
    framework after programmatic selection. These need the React native setter.
    Best-effort — skips on any error.
    """
    reverted = []
    select_fields = [f for f in fields if f.get("tag") == "SELECT" and len(f.get("opts", [])) > 1]
    for sel in select_fields[:10]:
        sel_id = sel.get("id")
        if not sel_id:
            continue
        opts = sel.get("opts", [])
        orig_val = sel.get("val", "")
        probe_val = next((o["v"] for o in opts if o["v"] and o["v"] != orig_val), None)
        if not probe_val:
            continue
        try:
            await page.select_option(f"#{sel_id}", probe_val)
            await asyncio.sleep(0.4)
            current = await page.evaluate(f"document.getElementById('{sel_id}')?.value || ''")
            if current != probe_val:
                reverted.append(sel_id)
                rt.log.info("Form explorer: select '%s' is framework-reverted (%s→%s)", sel_id, probe_val, current)
            # Restore
            if orig_val:
                try:
                    await page.select_option(f"#{sel_id}", orig_val)
                except Exception:
                    pass
            await asyncio.sleep(0.2)
        except Exception as exc:
            rt.log.debug("Reversion probe for '%s' skipped: %s", sel_id, exc)
    return reverted


async def _detect_framework(page) -> str:
    try:
        return await page.evaluate(_FRAMEWORK_JS) or "unknown"
    except Exception as exc:
        rt.log.debug("Framework detection failed: %s", exc)
        return "unknown"


def _slim_fields_for_prompt(fields: list) -> list:
    """Trim large opts arrays to keep Gemini prompt size manageable."""
    result = []
    for f in fields:
        f = dict(f)
        opts = f.get("opts", [])
        if len(opts) > 8:
            f["opts"] = opts[:5]
            f["opts_total"] = len(opts)
            f["opts_note"] = f"{len(opts)} options total; first 5 shown. Format example: '{opts[1]['v'] if len(opts) > 1 else ''}'"
        result.append(f)
    return result


# ── Phase 3: Gemini schema build ───────────────────────────────────────────────

_SCHEMA_BUILD_PROMPT = """\
You are a form automation expert. Given raw form field data extracted from a live web page,
produce a complete structured schema for a browser-use agent to fill the form.

URL: {url}
TASK: {task}
CURRENT PAGE URL: {current_url}
DETECTED FRAMEWORK: {framework}
CALENDAR FIELD IDs (have popup widgets — MUST use evaluate with double-set + Escape): {calendar_ids_json}
FRAMEWORK-REVERTED SELECT IDs (value snaps back after programmatic set — MUST use evaluate with React native setter): {reverted_selects_json}
CONDITIONAL FIELDS: {conditional_json}

RAW FIELDS (from querySelectorAll):
{fields_json}

Produce a JSON object with EXACTLY this structure. Return ONLY JSON — no markdown, no explanation.

{{
  "url": "{url}",
  "task": "{task}",
  "navigation": {{
    "steps": [
      {{"action": "navigate", "url": "{url}"}},
      {{"action": "click_radio|click_button|click_link", "label": "...", "description": "pre-form step"}}
    ],
    "blank_page_risk": false,
    "wait_after_nav_seconds": 0,
    "notes": ""
  }},
  "form": {{
    "id": "",
    "pages": 1,
    "next_button_id": "",
    "next_button_label": "Next",
    "submit_button_id": "",
    "submit_button_label": "Submit"
  }},
  "page_quirks": {{
    "framework": "jQuery|React|Vue|Angular|custom|unknown",
    "dropdown_value_format": "ALL_CAPS|Title_Case|mixed|unknown",
    "calendar_widget_type": "scw|datepicker|native|none",
    "calendar_widget_field_ids": {calendar_ids_json},
    "fields_requiring_evaluate": {calendar_ids_json},
    "notes": ""
  }},
  "fields": [
    {{
      "id": "...",
      "name": "...",
      "label": "...",
      "type": "text|dropdown|date|file|checkbox|radio|textarea",
      "required": true,
      "page": 1,
      "value_key": "SNAKE_CASE_KEY_from_required_inputs_that_provides_the_value_for_this_field",
      "metadata": {{
        "format": "",
        "fill_method": "input|evaluate|select_dropdown|click|upload_file",
        "widget": "scw_calendar|datepicker|native|text|select|none",
        "quirk": "",
        "option_format": "",
        "options": [],
        "search_query": "",
        "conditional_on": null,
        "re_enter_field_id": null,
        "verify_after_set": false
      }}
    }}
  ],
  "required_inputs": [
    {{
      "key": "SNAKE_CASE_KEY",
      "label": "...",
      "description": "...",
      "source": "document_or_typed|typed_only",
      "format": "",
      "example": ""
    }}
  ],
  "uploadable_documents": [
    {{
      "key": "passport",
      "description": "Passport photo page",
      "extracts": ["SURNAME", "GIVEN_NAMES", "DATE_OF_BIRTH", "PASSPORT_NUMBER", "NATIONALITY"]
    }}
  ]
}}

VALUE_KEY rules (critical — this is how the prompt generator finds the right value for each field):
- Every field in the "fields" array MUST have a "value_key" set to the corresponding key from "required_inputs"
- Example: field id="bdate" (Date of Birth) → value_key="DATE_OF_BIRTH"
- Example: field id="passportno" → value_key="PASSPORT_NUMBER"
- Example: field id="pidate" (Passport Issue Date) → value_key="PASSPORT_ISSUE_DATE"
- For re-enter fields: value_key should match the PRIMARY field's value_key (same value)
- For optional fields not in required_inputs: value_key=""
- Match by SEMANTIC MEANING, not by string similarity of the id

PLACEHOLDER VALUE warning (critical):
- The "val" field in RAW FIELDS is the CURRENT DEFAULT of the element when the page loaded — it is NOT a valid fill value
- Values like "0X", "0", "" in "val" are placeholders — NEVER use them as fill values in the schema
- For SELECT fields: only use values from the "opts" array as valid options in the schema

FILL METHOD rules (apply strictly, in this priority order):
1. field id is in calendar_field_ids → fill_method: "evaluate", widget: "scw_calendar", verify_after_set: true
2. tag=ANT-PICKER (Ant Design date picker detected by extractor) → fill_method: "input", widget: "ant_date_picker"; type DD/MM/YYYY directly into the input
3. tag=ANT-SELECT AND isSearchable=true → fill_method: "evaluate", widget: "select", quirk: "custom_search_dropdown"; set search_query (see below)
4. tag=ANT-SELECT AND isSearchable=false → fill_method: "evaluate", widget: "select", quirk: "custom_list_dropdown"; options: list the option texts
5. tag=SELECT AND id IS in framework-reverted list → fill_method: "evaluate", widget: "reverted_select"
6. tag=SELECT AND id NOT in framework-reverted list → fill_method: "select_dropdown"; options: use exact "v" values from raw opts array
7. tag=custom_select OR (spa=true AND role=combobox) → fill_method: "evaluate", widget: "select", quirk: "custom_search_dropdown"; set search_query
8. type="file" → fill_method: "upload_file"
9. type="checkbox" or type="radio" → fill_method: "click"
10. framework is "react" or "angular" AND field is text/textarea/email/tel/number/password → fill_method: "evaluate_react"
11. all other text/textarea/input → fill_method: "input"
- If field name/id contains "reenter|re_enter|confirm|retype|repeat" → it is a re-enter field; set re_enter_field_id on the PRIMARY field pointing to this field's id

COMPONENT LIBRARY INTERACTION PATTERNS (use these to set fill_method + quirk + search_query):

Ant Design Select (searchable) — tag=ANT-SELECT with isSearchable=true:
  Interaction: click the select shell → a search <input> appears inside the dropdown overlay →
  type the search_query string into that search input → ArrowDown to highlight first result → Enter to confirm.
  Set quirk="custom_search_dropdown" and fill in search_query.

Ant Design Select (list, not searchable) — tag=ANT-SELECT with isSearchable=false:
  Interaction: click the select shell → a dropdown list of options appears →
  click the desired option text directly (no typing needed).
  Set quirk="custom_list_dropdown". Store option texts in "options" array.

Ant Design DatePicker — tag=ANT-PICKER:
  Interaction: focus the text input inside the picker, clear with Ctrl+A+Delete,
  type the date in DD/MM/YYYY format, press Tab to commit. Do NOT use the calendar popup.
  Set fill_method="input".

Material UI / React Select / other custom comboboxes — tag=custom_select:
  Treat same as Ant Design searchable: click → type search → ArrowDown → Enter.
  Set quirk="custom_search_dropdown".

CUSTOM SEARCHABLE DROPDOWN rules (Ant Design, Vue Select, React Select, etc.):
When a SELECT or combobox field has a search/filter input inside its dropdown overlay (not a native HTML <select>), set:
  - fill_method: "evaluate"
  - widget: "select"
  - quirk: "custom_search_dropdown"
  - search_query: the SHORTEST unique string to type in the search box to narrow options to EXACTLY ONE match.
    Examples:
    - Nationality "India" → search_query: "india"  (not "Indian" — the option text is the country name)
    - Province "Ho Chi Minh City" → search_query: "ho chi"  (not just "ho" — too many matches)
    - Ward/commune "Pham Ngu Lao" → search_query: "pha"  (type whatever filters to the correct option)
    - Airport "Tan Son Nhat International Airport" → search_query: "tan s"
    - Purpose "Tourist" → search_query: "tou"
    Rules for search_query:
    a) Use lowercase
    b) Use 3-8 characters minimum for uniqueness
    c) If the expected value text in the field exactly matches an option, use the first 5 chars of that option text
    d) If you cannot determine a unique prefix (options not visible at extract time), set search_query to the full expected value lowercase

REQUIRED INPUTS rules — read carefully, these are strict:
1. ONLY include a field in required_inputs if ALL of these are true:
   - it appears in the RAW FIELDS data above (do NOT invent fields that are not in the raw data)
   - its "req" value is true OR its label contains "*" (asterisk means required on the form)
   - it is NOT conditional on another field being enabled/checked first (conditional_on is set)
2. Optional fields (req: false, no asterisk) must NOT appear in required_inputs. They may still be in the "fields" array with required: false.
3. Conditional sub-sections (e.g. dependent/child info gated by an "Enable" checkbox, co-applicant fields) must NOT be in required_inputs. Mark them as conditional in the fields array only.
4. Do NOT include re-enter/confirm fields in required_inputs — they duplicate the primary field.
5. source "document_or_typed": fields extractable from a passport/ID — name, DOB, passport number, nationality, gender, country of birth
6. source "typed_only": fields the user must type — address, travel dates, arrival date, email, phone, purpose of visit, flight details, hotel/accommodation

Infer navigation steps from the task hint and the current URL structure.
"""


async def _build_schema_via_gemini(raw: dict, url: str, task: str) -> dict | None:
    try:
        import google.genai as genai
        from google.genai import types as genai_types
        client = genai.Client(api_key=rt._GEMINI_API_KEY)

        slimmed_fields = _slim_fields_for_prompt(raw.get("fields", []))
        calendar_ids = raw.get("calendar_field_ids", [])
        conditional = raw.get("conditional_fields", [])

        prompt = _SCHEMA_BUILD_PROMPT.format(
            url=url,
            task=task,
            current_url=raw.get("current_url", url),
            framework=raw.get("framework", "unknown"),
            fields_json=rt.json.dumps(slimmed_fields, indent=2),
            calendar_ids_json=rt.json.dumps(calendar_ids),
            reverted_selects_json=rt.json.dumps(raw.get("reverted_selects", [])),
            conditional_json=rt.json.dumps(conditional),
        )

        # Build contents: screenshot (if available) + text prompt.
        # The screenshot lets Gemini visually identify Ant Design, React Select,
        # custom date-pickers, etc. that JavaScript DOM extraction cannot see.
        screenshot_b64 = raw.get("screenshot_b64")
        if screenshot_b64:
            import base64 as _b64
            img_bytes = _b64.b64decode(screenshot_b64)
            contents = [
                genai_types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                (
                    "The image above is a screenshot of the live form page. "
                    "Use it to visually identify the UI component library "
                    "(e.g. Ant Design, React Select, Material UI, native HTML) "
                    "for each dropdown/select field, and set fill_method and quirk accordingly. "
                    "Ant Design selects are visually recognizable by their rounded border, "
                    "down-arrow icon on the right, and search-input when opened. "
                    "If you see Ant Design selects, set quirk='custom_search_dropdown' "
                    "and fill in search_query with the short text to type to find the right option.\n\n"
                    + prompt
                ),
            ]
            rt.log.info("Form explorer: sending screenshot + prompt to Gemini (vision mode)")
        else:
            contents = [prompt]
            rt.log.info("Form explorer: sending text-only prompt to Gemini")

        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=contents,
        )
        text = resp.text.strip()
        if text.startswith("```"):
            text = text.split("```", 2)[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.rsplit("```", 1)[0].strip()
        return rt.json.loads(text)
    except Exception as exc:
        rt.log.error("Schema build via Gemini failed: %s", exc, exc_info=True)
        return None


async def _run_discovery_agent(session_id: str) -> str:
    """
    Phase 2: Run the discovery browser-use agent to map every form field.
    Returns the raw structured text output from the agent.
    """
    from . import agent as ag

    rt.log.info("Form explorer phase 2: running discovery agent")
    result = await ag._run_agent(_DISCOVERY_TASK, session_id, directly_open_url=False)

    # Extract the discovery map from the agent's final result
    final = getattr(result, "final_result", "") or ""
    status = getattr(result, "status", "")
    rt.log.info("Form explorer discovery agent: status=%s, output_len=%d", status, len(final))

    if not final:
        rt.log.warning("Form explorer: discovery agent returned empty output")

    return final


async def _build_schema_from_discovery(discovery_output: str, url: str, task: str) -> dict | None:
    """
    Phase 3: Send discovery output to Gemini to build the form_schema.json.
    """
    if not rt._GEMINI_API_KEY:
        return None
    if not discovery_output or "---FIELD---" not in discovery_output:
        rt.log.warning("Form explorer: discovery output has no field blocks, falling back to JS extraction")
        return None
    try:
        import google.genai as genai
        client = genai.Client(api_key=rt._GEMINI_API_KEY)

        prompt = _DISCOVERY_SCHEMA_PROMPT.format(
            url=url,
            task=task,
            discovery_output=discovery_output,
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        text = (resp.text or "").strip()
        if text.startswith("```"):
            text = text.split("```", 2)[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.rsplit("```", 1)[0].strip()
        schema = rt.json.loads(text)
        rt.log.info(
            "Form explorer: schema from discovery — %d fields, %d required_inputs",
            len(schema.get("fields", [])),
            len(schema.get("required_inputs", [])),
        )
        return schema
    except Exception as exc:
        rt.log.error("Form explorer: schema build from discovery failed: %s", exc, exc_info=True)
        return None


# ── Public entry point ─────────────────────────────────────────────────────────

async def _run_form_explorer(url: str, task: str) -> dict | None:
    """
    Phase 1: Navigation agent reaches the form.
    Phase 2: Discovery agent maps every field by interacting with the live page.
    Phase 3: Gemini converts discovery output into form_schema.json.
    Falls back to Playwright JS extraction if discovery agent produces no output.
    """
    schema_file = rt.UPLOAD_DIR / _SCHEMA_FILENAME

    # Reuse cached schema if URL matches and schema is valid — skip re-exploration
    if schema_file.exists():
        try:
            cached = rt.json.loads(schema_file.read_text(encoding="utf-8"))
            if cached.get("url") == url and cached.get("required_inputs"):
                rt.log.info("Form explorer: reusing cached schema for %s", url)
                return cached
            elif cached.get("url") == url:
                rt.log.warning("Form explorer: cached schema for %s has empty required_inputs, rebuilding", url)
        except Exception:
            pass
        schema_file.unlink(missing_ok=True)

    # ── Phase 1: Navigation ───────────────────────────────────────────────────
    from . import agent as ag
    from . import browser_session as browser_session

    rt.log.info("Form explorer phase 1: navigating to form at %s", url)
    session_id = await browser_session._ensure_active_session()
    nav_prompt = _NAV_PROMPT.format(url=url, task=task)
    await ag._run_agent(nav_prompt, session_id)

    await asyncio.sleep(1.0)

    page = rt._page
    if not page:
        rt.log.error("Form explorer: no active Playwright page after navigation")
        return None

    # ── Phase 2: Discovery agent — maps every field by interacting with page ──
    discovery_output = await _run_discovery_agent(session_id)

    schema = None
    if discovery_output and "---FIELD---" in discovery_output:
        # ── Phase 3a: Build schema from discovery output ──────────────────────
        rt.log.info("Form explorer phase 3: building schema from discovery output")
        schema = await _build_schema_from_discovery(discovery_output, url, task)

    if not schema:
        # ── Phase 3b: Fallback — Playwright JS + Gemini (old approach) ────────
        rt.log.warning("Form explorer: discovery produced no output, falling back to JS extraction")
        current_url = page.url
        fields = await _extract_fields(page)
        if not fields:
            rt.log.warning("Form explorer: no fields found on %s", current_url)
            return None
        calendar_ids = await _detect_calendar_fields(page)
        conditional_fields = await _detect_conditional_fields(page, fields)
        reverted_selects = await _detect_reverted_selects(page, fields)
        framework = await _detect_framework(page)
        screenshot_b64 = None
        try:
            img_bytes = await page.screenshot(full_page=False)
            import base64 as _b64
            screenshot_b64 = _b64.b64encode(img_bytes).decode()
        except Exception:
            pass
        raw = {
            "url": url, "task": task, "current_url": current_url,
            "fields": fields, "calendar_field_ids": calendar_ids,
            "conditional_fields": conditional_fields,
            "reverted_selects": reverted_selects,
            "framework": framework, "screenshot_b64": screenshot_b64,
        }
        rt.log.info("Form explorer phase 3 (fallback): building schema via Gemini API")
        schema = await _build_schema_via_gemini(raw, url, task)

    if not schema:
        rt.log.error("Form explorer: all schema build attempts failed")
        return None

    if schema.get("required_inputs"):
        schema_file.write_text(rt.json.dumps(schema, indent=2), encoding="utf-8")
        rt.log.info(
            "Form explorer: schema saved — %d fields, %d required_inputs",
            len(schema.get("fields", [])),
            len(schema.get("required_inputs", [])),
        )
    else:
        rt.log.warning("Form explorer: schema has empty required_inputs — NOT cached")
    return schema
