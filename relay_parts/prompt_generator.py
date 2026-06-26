"""
Generates a browser-use .md prompt file from form_schema.json + user-supplied values.

Each field type + metadata combination maps to a specific fill instruction:
  - date + scw_calendar  → evaluate with double-set + keyup Escape + verify
  - date + native        → input action
  - dropdown             → select_dropdown (or evaluate if quirked)
  - text + evaluate      → evaluate with input+change
  - text                 → input action with clear
  - file                 → upload_file instruction
  - checkbox / radio     → click
  - re-enter fields      → combined evaluate
"""
from pathlib import Path
from . import runtime as rt

_PROMPTS_DIR = rt.APP_ROOT / "prompts"

_DUMMY_VALS = {"dummy", "test", "sample", "placeholder", "n/a", ""}

# Common nationality adjectives → country names used in form dropdowns.
# Passports print the adjective ("INDIAN") but forms list the country ("India").
_NATIONALITY_ADJECTIVE_TO_COUNTRY = {
    "INDIAN": "India", "AMERICAN": "United States", "CHINESE": "China",
    "BRITISH": "United Kingdom", "AUSTRALIAN": "Australia", "CANADIAN": "Canada",
    "FRENCH": "France", "GERMAN": "Germany", "JAPANESE": "Japan",
    "KOREAN": "Korea", "SOUTH KOREAN": "Korea, Republic of",
    "RUSSIAN": "Russia", "ITALIAN": "Italy", "SPANISH": "Spain",
    "PORTUGUESE": "Portugal", "BRAZILIAN": "Brazil", "MEXICAN": "Mexico",
    "DUTCH": "Netherlands", "SWEDISH": "Sweden", "NORWEGIAN": "Norway",
    "DANISH": "Denmark", "FINNISH": "Finland", "SWISS": "Switzerland",
    "BELGIAN": "Belgium", "AUSTRIAN": "Austria", "GREEK": "Greece",
    "TURKISH": "Turkey", "PAKISTANI": "Pakistan", "BANGLADESHI": "Bangladesh",
    "SRI LANKAN": "Sri Lanka", "NEPALI": "Nepal", "THAI": "Thailand",
    "VIETNAMESE": "Vietnam", "INDONESIAN": "Indonesia", "MALAYSIAN": "Malaysia",
    "SINGAPOREAN": "Singapore", "FILIPINO": "Philippines",
    "EGYPTIAN": "Egypt", "NIGERIAN": "Nigeria", "SOUTH AFRICAN": "South Africa",
    "SAUDI": "Saudi Arabia", "EMIRATI": "United Arab Emirates",
    "ISRAELI": "Israel", "IRANIAN": "Iran", "IRAQI": "Iraq",
    "NEW ZEALANDER": "New Zealand", "ARGENTINIAN": "Argentina",
    "COLOMBIAN": "Colombia", "CHILEAN": "Chile", "PERUVIAN": "Peru",
}


def _normalize_nationality_to_country(value: str) -> str:
    """
    Convert a nationality adjective from a passport to the country name used
    in form dropdowns. E.g. "INDIAN" → "India", "AMERICAN" → "United States".
    Falls back to the original value if no mapping found.
    """
    upper = (value or "").strip().upper()
    if upper in _NATIONALITY_ADJECTIVE_TO_COUNTRY:
        return _NATIONALITY_ADJECTIVE_TO_COUNTRY[upper]
    return value


def _resolve_option(value: str, options: list[str]) -> str:
    """
    Return the best display text to pass to select_dropdown.

    Rules:
      1. Empty / dummy value  → first real option text (agent has nothing to go on)
      2. Exact value or text match → canonical option text
      3. Punctuation-stripped match (e.g. "Mr." → "MR", "U.S.A" → "USA")
      4. Short value (≤6 chars) + option text starts with stripped value → canonical text
      5. Otherwise → return original value unchanged; browser-use fuzzy-matches on its own
    """
    import re as _re
    if not options:
        return value

    def _parse(opt: str):
        if "|" in opt:
            v, t = opt.split("|", 1)
            return v.strip(), t.strip()
        return opt.strip(), opt.strip()

    def _norm(s: str) -> str:
        return _re.sub(r"[^a-z0-9]", "", s.lower())

    val_lower = (value or "").lower().strip()
    val_norm = _norm(value or "")

    # Rule 1: dummy / empty → first real option
    if not val_lower or val_lower in _DUMMY_VALS:
        for opt in options:
            ov, ot = _parse(opt)
            if ov and ov not in ("0", ""):
                return ot
        return _parse(options[0])[1]

    # Rule 2: exact match on value or text
    for opt in options:
        ov, ot = _parse(opt)
        if val_lower == ov.lower() or val_lower == ot.lower():
            return ot

    # Rule 3: punctuation-stripped match (handles "Mr." → "MR", "INDIA" → "INDIA")
    if val_norm:
        for opt in options:
            ov, ot = _parse(opt)
            if val_norm == _norm(ov) or val_norm == _norm(ot):
                return ot

    # Rule 4: short stripped value as prefix of option text
    if val_norm and len(val_norm) <= 6:
        for opt in options:
            ov, ot = _parse(opt)
            if _norm(ot).startswith(val_norm):
                return ot

    # Rule 5: no match — return as-is, browser-use handles fuzzy matching
    return value


def _resolve_option_value(value: str, options: list[str]) -> str:
    """
    Return the best OPTION VALUE to embed in evaluate JS.

    Rules mirror _resolve_option but returns the value part (for el.value = ...).
    """
    import re as _re
    if not options:
        return value

    def _parse(opt: str):
        if "|" in opt:
            v, t = opt.split("|", 1)
            return v.strip(), t.strip()
        return opt.strip(), opt.strip()

    def _norm(s: str) -> str:
        return _re.sub(r"[^a-z0-9]", "", s.lower())

    val_lower = (value or "").lower().strip()
    val_norm = _norm(value or "")

    # dummy / empty → first real option VALUE
    if not val_lower or val_lower in _DUMMY_VALS:
        for opt in options:
            ov, ot = _parse(opt)
            if ov and ov not in ("0", ""):
                return ov
        return _parse(options[0])[0]

    # exact match
    for opt in options:
        ov, ot = _parse(opt)
        if val_lower == ov.lower() or val_lower == ot.lower():
            return ov

    # punctuation-stripped match
    if val_norm:
        for opt in options:
            ov, ot = _parse(opt)
            if val_norm == _norm(ov) or val_norm == _norm(ot):
                return ov

    # short prefix match
    if val_norm and len(val_norm) <= 6:
        for opt in options:
            ov, ot = _parse(opt)
            if _norm(ot).startswith(val_norm):
                return ov

    # no match — return as-is (evaluate JS fuzzy-matches o.value===v || o.text.startsWith(v))
    return value


# ── Per-field instruction builders ────────────────────────────────────────────

def _navigation_section(schema: dict) -> str:
    nav = schema.get("navigation", {})
    steps = nav.get("steps", [])
    # Treat blank_page_risk as true if schema says so OR if the notes mention it
    notes = nav.get("notes", "")
    blank_risk = nav.get("blank_page_risk", False) or bool(
        notes and any(w in notes.lower() for w in ("blank", "empty page", "wait", "loading"))
    )
    wait_secs = nav.get("wait_after_nav_seconds", 0)

    lines = [
        "NAVIGATION — IMPORTANT:",
        "",
        "FIRST — CHECK IF THE FORM IS ALREADY OPEN:",
        "Before doing any navigation, look at the current page.",
        "If you can already see form input fields (surname, passport number, dropdowns, etc.),",
        "the form is already open. In that case SKIP ALL navigation steps below and go",
        "straight to filling the fields.",
        "",
        "If the form is NOT yet open, follow these steps:",
    ]

    for i, step in enumerate(steps, 1):
        action = step.get("action", "")
        if action == "navigate":
            lines.append(f"Step {i} — Navigate to: {step.get('url', schema.get('url', ''))}")
        elif action == "click_radio":
            lines.append(f"Step {i} — Click the radio button labelled \"{step.get('label', '')}\" (name={step.get('name', '')}), then click the Proceed/Next button.")
        elif action == "click_link":
            under = f" under \"{step.get('under', '')}\"" if step.get("under") else ""
            lines.append(f"Step {i} — Click \"{step.get('label', '')}\" link{under}.")
        else:
            desc = step.get("description") or step.get("label") or action
            lines.append(f"Step {i} — {desc}")

    # Always add blank page warning for this kind of multi-step navigation
    wait = max(wait_secs, 3)
    lines += [
        "",
        f"BLANK PAGE: After any navigation click that should load the form, call wait(seconds={wait}).",
        "If the page is still blank after waiting, wait 3 more seconds — do NOT re-navigate.",
        "The page will load. Only re-navigate if the blank persists after 2 waits.",
    ]

    if notes:
        lines += ["", f"Note: {notes}"]

    return "\n".join(lines)


def _date_evaluate_js(field_id: str, value: str, label: str = "") -> str:
    """Return the evaluate code string for a single date field.

    After setting the value, patches the element's value setter so React's
    updateWrapper cannot clear it during subsequent form re-renders.
    """
    tag = f"_f='{field_id}'"
    return (
        f"(function(){{ var {tag}; "
        f"function sd(el,v){{"
        f"el.value=v;el.dispatchEvent(new Event('input',{{bubbles:true}}));"
        f"el.dispatchEvent(new KeyboardEvent('keydown',{{key:'Escape',bubbles:true}}));"
        f"el.dispatchEvent(new KeyboardEvent('keyup',{{key:'Escape',bubbles:true}}));"
        f"el.value=v;"
        f"el.dispatchEvent(new Event('change',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('blur',{{bubbles:true}}));"
        f"if(!el.__valPatched){{"
        f"var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');"
        f"Object.defineProperty(el,'value',{{get:function(){{return orig.get.call(el);}},"
        f"set:function(nv){{if((nv===''||nv===null||nv===undefined)&&el.__blockClear){{el.__blockedClears=(el.__blockedClears||0)+1;return;}}orig.set.call(el,nv);}},"
        f"configurable:true}});"
        f"el.__valPatched=true;el.__blockClear=true;}}"
        f"}}"
        f"sd(document.getElementById('{field_id}'),'{value}'); "
        f"return '{field_id}='+document.getElementById('{field_id}').value; }})() "
    )


def _date_pair_evaluate_js(id1: str, id2: str, val1: str, val2: str) -> str:
    """Combined evaluate for a date field + its re-enter sibling.

    Patches both elements' value setters to prevent React clearing them on re-render.
    """
    tag = f"_f='{id1}+{id2}'"
    return (
        f"(function(){{ var {tag}; "
        f"function sd(el,v){{"
        f"el.value=v;el.dispatchEvent(new Event('input',{{bubbles:true}}));"
        f"el.dispatchEvent(new KeyboardEvent('keydown',{{key:'Escape',bubbles:true}}));"
        f"el.dispatchEvent(new KeyboardEvent('keyup',{{key:'Escape',bubbles:true}}));"
        f"el.value=v;"
        f"el.dispatchEvent(new Event('change',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('blur',{{bubbles:true}}));"
        f"if(!el.__valPatched){{"
        f"var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');"
        f"Object.defineProperty(el,'value',{{get:function(){{return orig.get.call(el);}},"
        f"set:function(nv){{if((nv===''||nv===null||nv===undefined)&&el.__blockClear){{el.__blockedClears=(el.__blockedClears||0)+1;return;}}orig.set.call(el,nv);}},"
        f"configurable:true}});"
        f"el.__valPatched=true;el.__blockClear=true;}}"
        f"}}"
        f"sd(document.getElementById('{id1}'),'{val1}'); "
        f"sd(document.getElementById('{id2}'),'{val2}'); "
        f"return '{id1}='+document.getElementById('{id1}').value+' {id2}='+document.getElementById('{id2}').value; }})() "
    )


def _text_evaluate_js(field_id: str, value: str) -> str:
    return (
        f"(function(){{ var _t='text_{field_id}'; var el=document.getElementById('{field_id}');"
        f"if(!el) return 'not_found'; el.value='{value}';"
        f"el.dispatchEvent(new Event('input',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('change',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('blur',{{bubbles:true}}));"
        f"return '{field_id}='+el.value; }})() "
    )


def _react_input_js(field_id: str, value: str) -> str:
    """Native HTMLInputElement setter for React/Angular — bypasses synthetic event system."""
    return (
        f"(function(){{ var el=document.getElementById('{field_id}');"
        f"if(!el) return 'not_found';"
        f"var ns=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;"
        f"ns.call(el,'{value}');"
        f"el.dispatchEvent(new Event('focus',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('input',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('change',{{bubbles:true}}));"
        f"el.dispatchEvent(new Event('blur',{{bubbles:true}}));"
        f"return '{field_id}='+el.value; }})() "
    )


def _field_instruction(field: dict, values: dict, already_paired: set) -> list[str]:
    """Return the lines for a single field's fill instruction."""
    fid = field.get("id") or field.get("name") or ""
    label = field.get("label") or fid
    ftype = field.get("type", "text")
    meta = field.get("metadata") or {}
    fill_method = meta.get("fill_method", "input")
    widget = meta.get("widget", "native")
    quirk = meta.get("quirk", "")
    option_format = meta.get("option_format", "")
    options = meta.get("options", [])
    re_enter_id = meta.get("re_enter_field_id", "")
    verify = meta.get("verify_after_set", False)
    fmt = meta.get("format", "")
    cond = meta.get("conditional_on")
    # search_query: stored by form explorer for Ant Design / custom searchable dropdowns
    # Contains the short string to type in the search box (e.g. "india" for nationality)

    # Skip re-enter fields — they're handled together with their primary field
    if fid in already_paired:
        return []

    # Skip fields with no usable id (e.g. remLen2 counter display — id="" in schema).
    # These are typically read-only character-count widgets, not fillable inputs.
    if not field.get("id") and not field.get("name"):
        return []
    # If id is empty but name exists (e.g. remLen2), skip silently — it's a display widget.
    if not field.get("id") and field.get("name"):
        return [f"# {label} — SKIP (no element id; display-only widget)\n"]

    # Find the value for this field
    # 1. Use value_key from schema (explicit mapping set by Gemini during schema build)
    value_key = field.get("value_key", "")
    value = values.get(value_key, "") if value_key else ""

    # 2. Fallback: exact id/name match against values keys
    if not value:
        req_key = next(
            (k for k in values if k.upper().replace("-", "_") == fid.upper().replace("-", "_")), None
        )
        if req_key is None:
            # 3. Last resort: substring match
            req_key = next(
                (k for k in values if fid.upper() in k.upper() or k.upper() in fid.upper()), None
            )
        value = values.get(req_key, "") if req_key else ""

    lines = []

    # Conditional field: check if the parent checkbox/field is enabled
    # If parent value is "no"/"false", skip this field entirely
    if cond:
        parent_key = cond.get("field") if isinstance(cond, dict) else cond
        # Look up parent value by field id or value_key
        parent_val = ""
        for f in values:
            if f.upper().replace("-", "_") == str(parent_key).upper().replace("-", "_"):
                parent_val = values[f]
                break
        # Also check by the parent field's value_key (e.g. redDep → HAS_DEPENDENTS)
        if not parent_val:
            parent_val = values.get("HAS_DEPENDENTS", "") if str(parent_key).upper() == "REDDEP" else ""

        parent_falsy = str(parent_val).lower().strip() in ("no", "false", "0", "n", "off", "")
        if parent_falsy:
            return [f"# {label} — SKIP (parent '{parent_key}' is disabled/no)\n"]
        if isinstance(cond, dict):
            lines.append(f"# {label} — only fill if {cond.get('field')} = {cond.get('value')}")
        else:
            lines.append(f"# {label} — only fill if {cond} is enabled")

    if ftype == "date" and (widget in ("scw_calendar", "datepicker", "custom") or fill_method == "evaluate"):
        if not value:
            value = fmt or "MM/DD/YYYY"

        if re_enter_id and re_enter_id not in already_paired:
            # Paired date + re-enter in one evaluate
            already_paired.add(re_enter_id)
            js = _date_pair_evaluate_js(fid, re_enter_id, value, value)
            lines += [
                f"# {label} + Re-Enter {label} — set both in ONE evaluate",
                f"# IMPORTANT: verify return value shows both fields filled (not empty)",
                f"evaluate: {js}",
            ]
        else:
            js = _date_evaluate_js(fid, value)
            lines += [
                f"# {label}",
                f"# IMPORTANT: verify return value shows field filled",
                f"evaluate: {js}",
            ]
        if verify:
            lines.append(f"# If return value shows empty ('{fid}='), re-run the same evaluate once more.")

    elif ftype == "date":
        if not value:
            value = fmt or "MM/DD/YYYY"
        if widget == "ant_date_picker":
            # Ant Design DatePicker: focus input, clear, type date string, Tab to commit
            lines += [
                f"# {label} — Ant Design DatePicker: type directly, do NOT use calendar UI",
                f"input: id={fid}, text={value}, clear=True",
                f"send_keys: keys=Tab",
                f"# If calendar popup appears, ignore it — it will close when focus moves",
            ]
        else:
            lines += [
                f"# {label}",
                f"input: id={fid}, text={value}, clear=True",
            ]

    elif ftype == "dropdown":
        opt_note = ""
        if option_format == "ALL_CAPS":
            opt_note = " (use exact ALL CAPS value)"

        if fill_method == "evaluate":
            is_custom_search = "custom_search_dropdown" in (quirk or "").lower()
            is_custom_list = "custom_list_dropdown" in (quirk or "").lower()
            search_query = meta.get("search_query") or ""

            if is_custom_list:
                # Ant Design list dropdown (no search input) — e.g. Occupation.
                # Click the shell then click the exact option text directly.
                display_val = _resolve_option(value, options) if options else value
                lines += [
                    f"# {label}{opt_note} — Ant Design list dropdown (no search)",
                    f"# Click the field, then click the target option text directly",
                    f"click: selector=#{fid}",
                    f"# Wait for dropdown list to appear, then click the option",
                    f"# Target option text: '{display_val}'",
                    f"# Verify the field now shows: '{display_val}'",
                ]
                if options:
                    opt_list = ", ".join(str(o) if isinstance(o, str) else o.get("text","") for o in options[:8])
                    lines.append(f"# Available options: {opt_list}")
            elif is_custom_search:
                # Ant Design / custom searchable dropdown (e.g. Vietnam eVisa).
                # These are NOT native <select> — they render a search <input> overlay.
                # playwright_focus_and_arrowdown does NOT work for these.
                # Correct pattern: click field → type search text → ArrowDown → Enter.
                display_val = _resolve_option(value, options) if options else value
                # Normalize nationality: passports say "INDIAN", forms say "India"
                value_key_upper = (meta.get("value_key") or fid or "").upper()
                if "NATIONAL" in value_key_upper or "CITIZENSHIP" in value_key_upper:
                    display_val = _normalize_nationality_to_country(display_val)
                # Use stored search_query if available, else derive from display value
                if search_query:
                    search_text = search_query
                else:
                    # Derive: use first ~6 chars, lowercase, as search prefix
                    raw = (display_val or value or "").strip()
                    search_text = raw[:min(len(raw), 8)].lower()
                lines += [
                    f"# {label}{opt_note} — searchable dropdown",
                    f"# Step 1: click to open the dropdown",
                    f"click: selector=#{fid}",
                    f"# Step 2: type search text — if results appear, ArrowDown + Enter to select",
                    f"send_keys: keys={search_text}",
                    f"send_keys: keys=ArrowDown",
                    f"send_keys: keys=Return",
                    f"# Step 3: verify the field shows the expected value: '{display_val}'",
                    f"# RECOVERY — if no results appeared after typing '{search_text}':",
                    f"#   Clear the field (Ctrl+A then Delete), then progressively shorten:",
                    f"#   Try first 5 chars of '{display_val}' → still nothing? try 3 chars → 2 chars → 1 char",
                    f"#   Accept the first matching option that appears",
                    f"# MISMATCH — if after all attempts no option matches '{display_val}':",
                    f"#   Report exactly: FIELD_MISMATCH: {fid} — value '{display_val}' not found.",
                    f"#   Then read the visible options and ask the user which one to select.",
                    f"#   Do NOT guess or pick a random option.",
                ]
            else:
                # Native React <select> with AJAX-loaded options (e.g. Sri Lanka ETA).
                # Uses playwright_focus_and_arrowdown which patches selectedIndex and
                # sends real CDP ArrowDown keyboard event.
                lines += [
                    f"# {label}{opt_note} — React-controlled select",
                    f"# Use playwright_focus_and_arrowdown: it installs a MutationObserver guard,",
                    f"# then uses Playwright's real CDP-level focus + isTrusted ArrowDown keyboard event.",
                    f"# The action returns the selected option text and idx so you can verify.",
                    f"playwright_focus_and_arrowdown: selector=#{fid}, presses=1",
                    f"# Expected result contains 'idx=1' if successful.",
                    f"# If result shows 'idx=0', call it once more with presses=1.",
                    f"# IMPORTANT: attempt AT MOST 2 times total, then move on to the next field.",
                ]
        else:
            # Resolve value to best matching display text for select_dropdown
            display_val = _resolve_option(value, options) if options else value
            lines += [
                f"# {label}{opt_note}",
                f"select_dropdown: id={fid}, text={display_val}",
            ]

        if options and option_format == "ALL_CAPS":
            sample = ", ".join(str(o) if isinstance(o, str) else o.get("v", "") for o in options[:6])
            lines.append(f"# Available options (ALL CAPS): {sample}{', ...' if len(options) > 6 else ''}")

    elif ftype == "file":
        if not value and values:
            # Use the first staged file path as hint
            value = "/path/to/document.jpg"
        lines += [
            f"# {label} — file upload",
            f"upload_file: path={value}",
        ]

    elif ftype in ("checkbox", "radio"):
        val_lower = (value or "").lower().strip()
        is_truthy = val_lower in ("yes", "true", "1", "y", "on")
        is_falsy = val_lower in ("no", "false", "0", "n", "off")

        if ftype == "radio":
            # Detect Yes/No polarity from field ID (e.g. vlrYQN1=Yes, vlrNQN1=No)
            fid_upper = fid.upper()
            # Look for Y/N polarity markers in the ID
            is_yes_radio = ("VLRY" in fid_upper or "_YES" in fid_upper or "YESQN" in fid_upper
                            or (len(fid) >= 4 and fid[3].upper() == "Y"))
            is_no_radio  = ("VLRN" in fid_upper or "_NO" in fid_upper or "NOQN" in fid_upper
                            or (len(fid) >= 4 and fid[3].upper() == "N"))

            if is_yes_radio and not is_truthy and value:
                return [f"# {label} — SKIP (answer is '{value}', not clicking Yes radio)\n"]
            if is_no_radio and not is_falsy and value:
                return [f"# {label} — SKIP (answer is '{value}', not clicking No radio)\n"]
            lines += [f"# {label}", f"click: id={fid}"]

        else:  # checkbox
            # If field has a value_key and value is explicitly false/no, skip (don't enable)
            if value_key and is_falsy:
                return [f"# {label} — SKIP (value='{value}', not enabling checkbox)\n"]
            lines += [f"# {label}", f"click: id={fid}"]

    elif fill_method == "click_open_select":
        # Fully custom SPA dropdown (Material UI, Ant Design) — click-based interaction
        lines += [
            f"# {label} — custom SPA dropdown: click to open, then click the option",
            f"click: id={fid}",
            f"# After the dropdown opens, click the option matching '{value}'",
            f"click: text={value}",
        ]

    else:
        # Plain text field
        if fill_method == "evaluate_react":
            # React/Angular native setter — bypasses framework synthetic events
            if re_enter_id and re_enter_id not in already_paired:
                already_paired.add(re_enter_id)
                js = (
                    f"(function(){{ var pval='{value}';"
                    f"var pf=document.getElementById('{fid}');"
                    f"var rf=document.getElementById('{re_enter_id}');"
                    f"if(!pf) return 'not_found';"
                    f"var ns=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;"
                    f"ns.call(pf,pval);pf.dispatchEvent(new Event('input',{{bubbles:true}}));pf.dispatchEvent(new Event('change',{{bubbles:true}}));"
                    f"if(rf){{ns.call(rf,pval);rf.dispatchEvent(new Event('input',{{bubbles:true}}));rf.dispatchEvent(new Event('change',{{bubbles:true}}));}}"
                    f"return '{fid}='+pf.value+' {re_enter_id}='+(rf?rf.value:'n/a'); }})() "
                )
                lines += [
                    f"# {label} + Re-Enter {label} — React native setter (both fields)",
                    f"evaluate: {js}",
                ]
            else:
                lines += [
                    f"# {label} — React/Angular native setter",
                    f"evaluate: {_react_input_js(fid, value)}",
                ]
        elif fill_method == "evaluate":
            if re_enter_id and re_enter_id not in already_paired:
                already_paired.add(re_enter_id)
                js = (
                    f"(function(){{ var _tag='text_{fid}+{re_enter_id}'; var pval='{value}';"
                    f"var pf=document.getElementById('{fid}');"
                    f"var rf=document.getElementById('{re_enter_id}');"
                    f"if(!pf) return 'not_found';"
                    f"pf.value=pval;pf.dispatchEvent(new Event('input',{{bubbles:true}}));pf.dispatchEvent(new Event('change',{{bubbles:true}}));"
                    f"if(rf){{rf.value=pval;rf.dispatchEvent(new Event('input',{{bubbles:true}}));rf.dispatchEvent(new Event('change',{{bubbles:true}}));}}"
                    f"return '{fid}='+pf.value+' {re_enter_id}='+(rf?rf.value:'n/a'); }})() "
                )
                lines += [
                    f"# {label} + Re-Enter {label} — set both via evaluate",
                    f"evaluate: {js}",
                ]
            else:
                lines += [
                    f"# {label} — use evaluate (typed value gets cleared by page)",
                    f"evaluate: {_text_evaluate_js(fid, value)}",
                ]
        else:
            lines += [
                f"# {label}",
                f"input: id={fid}, text={value}, clear=True",
            ]

    if quirk:
        lines.append(f"# NOTE: {quirk}")

    lines.append("")
    return lines


# ── After-Next diagnostics section ───────────────────────────────────────────

_AFTER_NEXT_SECTION = """
AFTER CLICKING NEXT — IF PAGE DOES NOT ADVANCE:
Step 1 — Check ALL date field values (do this first):
  evaluate: (function(){ var ids={DATE_FIELD_IDS}; var r={}; ids.forEach(function(id){var el=document.getElementById(id); r[id]=el?el.value:'missing';}); return JSON.stringify(r); })()
  If ANY date field is empty, re-run its evaluate to re-set it, then click Next again.

Step 2 — Check for visible validation errors:
  evaluate: (function(){ var errs=[]; document.querySelectorAll('input,select,textarea').forEach(function(el){ var s=window.getComputedStyle(el); if(s.borderColor.indexOf('255, 0')>=0||el.classList.contains('error')||el.classList.contains('invalid')){ errs.push(el.id||el.name); } }); return JSON.stringify(errs)||'no visible errors'; })()

Step 3 — Check for hidden validation messages:
  evaluate: (function(){ var msgs=[]; document.querySelectorAll('span,div,p').forEach(function(el){ var t=(el.innerText||'').trim(); if(t&&t.length<200&&(t.toLowerCase().includes('required')||t.toLowerCase().includes('invalid'))&&el.children.length===0){ msgs.push({id:el.id,text:t,vis:window.getComputedStyle(el).display}); } }); return JSON.stringify(msgs.slice(0,10)); })()

Fix any empty or flagged fields, then click Next again.
"""


# ── Main entry point ──────────────────────────────────────────────────────────

def generate(schema: dict, values: dict, output_name: str | None = None) -> Path:
    """
    Generate a browser-use .md prompt file.

    Args:
        schema: form_schema.json dict
        values: resolved user values {FIELD_KEY: value}
        output_name: optional filename (default: derived from task)

    Returns:
        Path to the generated .md file.
    """
    _PROMPTS_DIR.mkdir(exist_ok=True)

    task = schema.get("task", "fill form")
    url = schema.get("url", "")

    # Derive filename
    if not output_name:
        slug = task.lower()
        for ch in " /\\:*?\"<>|":
            slug = slug.replace(ch, "_")
        slug = slug[:60].strip("_")
        output_name = f"{slug}_prompt.md"

    out_path = _PROMPTS_DIR / output_name

    sections: list[str] = []

    # 1. Navigation
    sections.append(_navigation_section(schema))

    # 2. Date format note
    fmt_fields = [f for f in schema.get("fields", []) if f.get("type") == "date"]
    if fmt_fields:
        sample_fmt = (fmt_fields[0].get("metadata") or {}).get("format", "MM/DD/YYYY")
        sections.append(
            f"DATE FORMAT — IMPORTANT:\n"
            f"This form uses {sample_fmt} format (month first, then day, then year).\n"
            f"Do NOT use DD/MM/YYYY."
        )

    # 3. Dropdown format note
    quirks = schema.get("page_quirks") or {}
    if quirks.get("dropdown_value_format") == "ALL_CAPS":
        sections.append(
            "DROPDOWN VALUES ARE ALL CAPS — IMPORTANT:\n"
            "All dropdowns on this form use ALL CAPS values (e.g. INDIA, not India).\n"
            "Always use the ALL CAPS version when selecting from dropdowns."
        )

    # 4. React/Angular framework note
    framework = quirks.get("framework", "unknown")
    if framework in ("react", "angular"):
        sections.append(
            f"REACT/ANGULAR FORM — IMPORTANT:\n"
            f"This form uses {framework.title()} (auto-detected). Direct el.value assignment "
            f"does NOT update framework state — the field appears filled but the form rejects it.\n"
            f"Fields marked 'evaluate_react' use the native HTMLInputElement setter which bypasses "
            f"this. For custom dropdown components (Material UI, Ant Design), click to open the "
            f"dropdown trigger, wait for options to appear, then click the desired option by text."
        )

    # 5. No file writing
    sections.append(
        "DO NOT WRITE FILES — IMPORTANT:\n"
        "Do NOT create, write, or modify any files (todo.md, notes.txt, etc.) to track your progress.\n"
        "Do NOT use write_file, replace_file, or any file operation during form filling.\n"
        "Fill the form fields directly and only use browser actions."
    )

    # 5. CLEAR FIELDS note
    sections.append(
        "CLEAR FIELDS BEFORE TYPING — IMPORTANT:\n"
        "If any field already has a default or pre-filled value, clear it before typing:\n"
        "  1. Click the field to focus it.\n"
        "  2. Press Ctrl+A to select all, then Backspace to delete.\n"
        "  3. Confirm the field is empty, then type the new value in one go."
    )

    # 5. PASSPORT IMAGE section (if passport is in uploadable_documents)
    docs = schema.get("uploadable_documents", [])
    passport_doc = next((d for d in docs if d.get("key") == "passport"), None)
    staged_files = list(rt._staged_file_paths)
    passport_path = next(
        (p for p in staged_files if "passport" in Path(p).name.lower()), None
    )
    if passport_doc and passport_path:
        extracts = passport_doc.get("extracts", [])
        sections.append(
            f"PASSPORT IMAGE — IMPORTANT:\n"
            f"The passport image is saved at: {passport_path}\n"
            f"Use the `read_file` action to read this file. The model can see images — read the file\n"
            f"and extract the following fields directly from the passport image:\n"
            + "\n".join(f"  - {e}" for e in extracts)
            + "\nDo NOT ask for confirmation — read the file and use the extracted values directly."
        )

    # 6. Per-section field instructions
    # Group fields by page
    pages: dict[int, list[dict]] = {}
    for field in schema.get("fields", []):
        pg = field.get("page", 1)
        pages.setdefault(pg, []).append(field)

    already_paired: set = set()

    for page_num in sorted(pages.keys()):
        sections.append(f"# ── PAGE {page_num} FIELDS {'─' * 50}")
        field_lines: list[str] = []
        for field in pages[page_num]:
            field_lines.extend(_field_instruction(field, values, already_paired))
        sections.append("\n".join(field_lines))

    # 7. After-Next diagnostics
    cal_ids = quirks.get("calendar_widget_field_ids") or [
        f.get("id") for f in schema.get("fields", []) if f.get("type") == "date"
    ]
    if cal_ids:
        diag = _AFTER_NEXT_SECTION.replace("{DATE_FIELD_IDS}", str(cal_ids))
        sections.append(diag)

    # 8. Full structured data block (for reference / overrides)
    sections.append("## Structured Data\n")
    for inp in schema.get("required_inputs", []):
        val = values.get(inp["key"], "")
        fmt_note = f" ← {inp['format']}" if inp.get("format") else ""
        sections.append(f"- `{inp['key']}`: `{val}`{fmt_note}")

    content = "\n\n".join(sections)
    out_path.write_text(content, encoding="utf-8")
    rt.log.info("Prompt generated: %s (%d chars)", out_path, len(content))

    # Save URL → prompt path mapping for reuse
    _save_manifest(url, out_path)
    return out_path


# ── Manifest (URL → prompt file) ─────────────────────────────────────────────

_MANIFEST_FILE = _PROMPTS_DIR / "manifest.json"


def _save_manifest(url: str, prompt_path: Path):
    try:
        manifest = {}
        if _MANIFEST_FILE.exists():
            manifest = rt.json.loads(_MANIFEST_FILE.read_text(encoding="utf-8"))
        manifest[url] = str(prompt_path)
        _PROMPTS_DIR.mkdir(exist_ok=True)
        _MANIFEST_FILE.write_text(rt.json.dumps(manifest, indent=2), encoding="utf-8")
    except Exception as exc:
        rt.log.debug("prompt_generator: manifest save failed: %s", exc)


def get_cached_prompt(url: str) -> Path | None:
    """Return the previously generated prompt path for this URL, if it exists."""
    try:
        if not _MANIFEST_FILE.exists():
            return None
        manifest = rt.json.loads(_MANIFEST_FILE.read_text(encoding="utf-8"))
        p = manifest.get(url)
        if p and Path(p).exists():
            return Path(p)
    except Exception:
        pass
    return None


async def repair_prompt(prompt_path: Path, failed_field_id: str, error_info: str) -> bool:
    """
    After a run where a specific field consistently failed, ask Gemini to patch
    that field's section in the prompt file with corrected steps.
    Returns True if the prompt was updated.
    """
    if not rt._GEMINI_API_KEY or not prompt_path.exists():
        return False
    try:
        import google.genai as genai
        client = genai.Client(api_key=rt._GEMINI_API_KEY)

        content = prompt_path.read_text(encoding="utf-8")
        prompt = (
            f"You are a browser automation expert. A form-filling agent failed to fill "
            f"the field '{failed_field_id}'.\n\n"
            f"Error observed: {error_info}\n\n"
            f"Here is the current prompt file section for that field:\n"
            f"(search for '{failed_field_id}' in the prompt below)\n\n"
            f"FULL PROMPT:\n{content[:8000]}\n\n"
            f"Provide a corrected replacement block for the '{failed_field_id}' section only. "
            f"Return ONLY the corrected lines (starting with # {failed_field_id}), nothing else."
        )
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        fix = (resp.text or "").strip()
        if not fix:
            return False

        # Find and replace the old field block
        import re
        pattern = rf"(# {re.escape(failed_field_id)}.*?)(?=\n# |\Z)"
        new_content = re.sub(pattern, fix + "\n", content, count=1, flags=re.DOTALL)
        if new_content != content:
            prompt_path.write_text(new_content, encoding="utf-8")
            rt.log.info("prompt_generator: repaired field '%s' in %s", failed_field_id, prompt_path.name)
            return True
    except Exception as exc:
        rt.log.warning("prompt_generator: repair failed for '%s': %s", failed_field_id, exc)
    return False
