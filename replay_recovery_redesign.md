# Replay recovery redesign: Gemini as dispatcher, not selector adapter

## TL;DR

Today the replay fallback ladder treats Gemini as a one-trick component — it returns a Playwright selector or nothing. When the LLM can't find a selector, the ladder escalates straight to a browser-use agent run, which is slow, expensive, and overkill for most failures.

This document proposes promoting Gemini from "selector adapter" to "recovery dispatcher". It receives full step context and live browser diagnostics, and returns a typed decision — `selector`, `skip`, `reload`, `reveal`, `switch_tab`, or `agent` — that the ladder dispatches on. The agent is only invoked when Gemini explicitly says it can't handle the situation.

The change is small (one prompt rewrite, one parser change, one match block) and backward-compatible.

---

## Why

The cost case is straightforward. A Gemini 2.5 Flash call is sub-second and cheap. A browser-use agent run is multiple LLM calls, screenshots, and DOM evaluations — typically 10–30 seconds and orders of magnitude more expensive. Right now the ladder escalates to the agent for failures that are trivially diagnosable from one extra signal.

The coverage case is more interesting. Many real-world failures aren't selector problems at all:

- The page didn't load because a JS module was MIME-blocked → the fix is `page.reload()`, not a smarter selector
- The element is in a collapsed accordion → the fix is to click the accordion first, not to invent a selector that doesn't exist yet
- The previous action opened a new tab and focus is wrong → the fix is `bringToFront()`, not a selector
- The step is already satisfied (e.g., checkbox already checked) → the fix is to skip, not retry

The browser-use agent eventually figures these out, but at high cost and with non-determinism. Gemini, given the right context, can name the problem in one call and let the ladder dispatch the right deterministic action.

---

## Current state

The Gemini stage in the ladder currently has a very thin contract.

**Input.** A flat text snapshot of visible interactive elements (≤200 lines, format `[<role>#<id>] "<text>"`) plus a one-line element description derived from `element_signature` → `element_name` → row/column labels → originally-failed selector. Nothing else: no diagnostics, no step goal, no action type, no prior failure list, no nearby-label/ancestor context that the recorder already captured.

**Output.** A single selector string. Anything else collapses to `None`, which the caller treats as a `ReplayError` and propagates upward. The ladder then triggers the browser-use agent as the final recovery step.

**What this means in practice.** Gemini is being asked the wrong question. It's asked "what selector matches this element?" when the right question is often "what should we do here?". A MIME-blocked page has *no* matching selector — the correct answer is "reload the page", but Gemini has no way to say that.

---

## Proposed change

Promote the Gemini stage to a **recovery dispatcher** with a richer input and a typed output. The ladder dispatches on the decision kind; the existing selector-path machinery (locator, fingerprint check, count cap) becomes one branch of that dispatch rather than the only path.

### Enriched input

Everything the recorder already captured, plus the live diagnostics buffer:

| Field | Source | Why it matters |
|---|---|---|
| Action type | Step record | Distinguishes click/fill/upload/press — recovery differs |
| Step goal / description | Step record | Human-readable intent, often disambiguates the target |
| Element description | Existing derivation | Unchanged |
| Nearby label text | Recorder | Already captured, currently unused at the LLM stage |
| Parent section text | Recorder | Same |
| Ancestor roles | Recorder | Same |
| Previous failure list | Ladder accumulator | Tells the LLM what's already been ruled out |
| Browser diagnostics | New PageDiagnostics buffer | Console errors, MIME blocks, request failures, page errors |
| Page snapshot | Existing JS eval | Unchanged |

### Typed output

A small JSON object with a discriminator field:

```json
{
  "kind": "selector | skip | reload | reveal | switch_tab | agent",
  "selector": "<playwright selector, only when kind=selector>",
  "rationale": "<one sentence>"
}
```

The `rationale` is mandatory for every kind. It serves both as documentation and as telemetry — over time you can mine it to learn which sites trigger which recovery modes.

---

## The decision kinds

| Kind | Meaning | Ladder action |
|---|---|---|
| `selector` | Found a working selector | Existing path: locator + fingerprint + count-cap |
| `skip` | Step is already satisfied (e.g., checkbox already checked, modal already dismissed) | Return `StepResult(status="skipped")` |
| `reload` | Page is in a broken state (MIME block, blank page, JS errors) | `page.reload(wait_until="networkidle")` then retry the step |
| `reveal` | Element exists but a preceding action is needed (open accordion, expand section) | Escalate to agent with the hint scoped to "reveal X first" |
| `switch_tab` | Wrong tab or frame is active | Escalate to agent with the hint scoped to tab/frame correction |
| `agent` | Genuinely complex situation | Full browser-use agent invocation |

The two escalation kinds (`reveal`, `switch_tab`) still hand off to the agent today, but with a tighter task scope than a blind "fix this failed step". Future work could make these deterministic too, but they're a useful intermediate signal.

---

## Implementation

Three localised changes. Everything else in the ladder stays the same.

### 1. Prompts

**System prompt:**

```python
SYSTEM_PROMPT = """
You are a browser automation recovery assistant.
Given a failed replay step, page snapshot, and browser diagnostics, decide how to recover.

Respond with a JSON object — no markdown, no preamble:
{
  "kind": "selector" | "skip" | "reload" | "reveal" | "switch_tab" | "agent",
  "selector": "<playwright selector>",
  "rationale": "<one sentence>"
}

kind rules:
- selector: you found a working selector for the target element
- skip: step is already satisfied, current state matches goal
- reload: page did not load correctly (JS errors, MIME blocks, blank page)
- reveal: element exists but a preceding action is needed to expose it
- switch_tab: element is in a different tab or frame
- agent: situation is too complex for a single instruction; escalate

selector is required only when kind == selector. Always include rationale.
""".strip()
```

**User prompt:**

```python
user_prompt = f"""
Action type: {action_type}
Step goal: {goal or description}
Element description: {description}
Nearby label: {nearby_label_text or 'none'}
Parent section: {parent_section_text or 'none'}
Ancestor roles: {', '.join(ancestor_roles) if ancestor_roles else 'none'}
Previous failures: {'; '.join(failure_list) if failure_list else 'none'}

Browser diagnostics:
{diagnostics.summary() if diagnostics.has_events() else 'none'}

Page snapshot (interactive elements):
{snapshot}

Decide how to recover this failed step.
""".strip()
```

### 2. Parser (replaces L199–202 in `40_replay_actions.py`)

```python
import json

raw = (response.completion or "").strip().strip("`").strip()
if raw.startswith("json"):
    raw = raw[4:].strip()

try:
    decision = json.loads(raw)
    if "kind" not in decision:
        raise ValueError("missing kind")
except (json.JSONDecodeError, ValueError):
    # Backward compat: treat unparseable output as a raw selector
    decision = {
        "kind": "selector",
        "selector": raw,
        "rationale": "raw string fallback",
    }
```

### 3. Dispatcher (replaces L437–471 in `40_replay_actions.py`)

```python
kind = decision.get("kind", "agent")
rationale = decision.get("rationale", "")

match kind:
    case "selector":
        selector = decision.get("selector", "").strip()
        if not selector or len(selector) >= 500:
            raise ReplayError([*failure_list, f"gemini: invalid selector — {rationale}"])
        # Existing locator + fingerprint + count-cap path unchanged.
        locator = page.locator(selector)
        # ...

    case "skip":
        log.info(f"[gemini] skip — {rationale}")
        return StepResult(status="skipped", rationale=rationale)

    case "reload":
        log.info(f"[gemini] reload — {rationale}")
        await page.reload(wait_until="networkidle")
        raise ReplayError(
            [*failure_list, f"gemini: reload triggered — {rationale}"],
            retry=True,
        )

    case "reveal" | "switch_tab":
        log.info(f"[gemini] {kind} required — {rationale}")
        raise ReplayError(
            [*failure_list, f"gemini: {kind} — {rationale}"],
            escalate=True,
            hint=rationale,
        )

    case "agent":
        log.info(f"[gemini] escalating to agent — {rationale}")
        raise ReplayError(
            [*failure_list, f"gemini: agent escalation — {rationale}"],
            escalate=True,
            hint=rationale,
        )

    case _:
        raise ReplayError([*failure_list, f"gemini: unknown kind '{kind}'"])
```

The `ReplayError` class needs two new optional fields — `retry: bool = False` and `hint: str | None = None` — and the outer step driver needs to honour them. `retry=True` re-runs the step from the top of the ladder after reload. `hint` becomes part of the agent's task string when escalation reaches that level.

---

## What stays unchanged

- Selector-path machinery: locator construction, fingerprint threshold, count cap, telemetry keys
- Snapshot generation (`page.evaluate` walking interactive elements)
- Recorder schema and replay storage format
- Browser-use agent integration (it's just invoked from one new place)
- The PageDiagnostics layer from the prior design — `diagnostics.summary()` is a string injected into the prompt

---

## Telemetry win

Every Gemini decision now carries a `rationale`. Logging `{step_id, kind, rationale, succeeded}` per recovery gives you a clean dataset over time:

- Per-site recovery profile: which kinds dominate for which target sites
- Failure mode discovery: rationales cluster around recurring root causes
- Hand-off audit: which agent escalations could have been deterministic if the ladder had a new strategy

This is essentially free observability that the current selector-only contract doesn't provide.

---

## Open questions

1. **Should `reload` retry once or N times?** A single retry is safe (avoids reload loops). N retries with backoff could be useful for transiently broken sites but needs a retry-budget per step.

2. **Should the model see a screenshot?** Adds latency and cost. The current text snapshot has been sufficient for selector repair; defer screenshot input until rationale logs show a clear class of failure where vision would help.

3. **How does the dispatcher interact with upload steps?** The current ladder has a rule: "uploads: deterministic only, no agent recovery". With the dispatcher, `kind: selector` is still safe for uploads; `kind: reload` and `kind: skip` are also safe; `kind: reveal/switch_tab/agent` should probably still be blocked for uploads. Add a per-action-type allowlist on dispatch.

4. **Caching decisions per (site, step) pair.** If Gemini returns `reload` for the Vietnam e-visa form on every run, the deterministic replay should learn this and reload preemptively. This is a follow-on once enough rationale data exists.
