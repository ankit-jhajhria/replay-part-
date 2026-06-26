#!/usr/bin/env python3
"""Generate an SVG flow summary from Autowser log files only.

The SVG is intentionally log-derived: it does not read report.json, workflow.json,
or the relay SQLite database. If screenshots/videos/workflows are mentioned in the
logs, they are listed as logged artifacts; screenshots are embedded only when the
logged path still exists on disk.

Example:
  python tools/log_flow_viz.py logs/relay_2026-05-19_10-07-34.log \
      --output logs/relay_2026-05-19_10-07-34.flow.svg
"""
from __future__ import annotations

import argparse
import base64
import html
import re
import textwrap
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable


LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) "
    r"\[(?P<logger>[^\]]+)\] (?P<level>[A-Z]+) (?P<msg>.*)$"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
PATH_RE = re.compile(r"(/[^ \n\r\t'\")]+(?:\.png|\.jpg|\.jpeg|\.mp4|\.json|/screenshots))")
URL_RE = re.compile(r"https?://[^\s,)'\"<>]+")
AGENT_ACTION_RE = re.compile(
    r"\b(?P<action>navigate|click|input_text|input|type|upload_file|find_elements|scroll|wait|done|go_back)"
    r"\b\s*:",
    re.IGNORECASE,
)
IMPORTANT_LONG_LINE_MARKERS = (
    "DOM.setFileInputFiles",
    "Screenshot stored at:",
    "Workflow recording",
    "Recorded ",
    "Replay trace",
    "Replay video saved",
    "Session report saved",
    "Recovered click selector",
)


@dataclass
class LogEvent:
    ts: str
    level: str
    kind: str
    title: str
    detail: str = ""
    source: str = ""
    weight: int = 1


@dataclass
class LoggedPath:
    ts: str
    path: Path
    kind: str
    context: str = ""
    linked_workflow_id: str = ""


@dataclass
class ParsedRun:
    events: list[LogEvent] = field(default_factory=list)
    issues: list[LogEvent] = field(default_factory=list)
    workflow_inputs: list[LogEvent] = field(default_factory=list)
    screenshots: list[LoggedPath] = field(default_factory=list)
    artifacts: list[LoggedPath] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    log_files: list[Path] = field(default_factory=list)
    first_ts: str = ""
    last_ts: str = ""
    recording_active: bool = False


def clean_text(value: str) -> str:
    value = ANSI_RE.sub("", value)
    value = value.replace("\u2014", "-").replace("\u2192", "->")
    value = value.encode("ascii", "ignore").decode("ascii")
    return " ".join(value.split())


def parse_ts(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S,%f")
    except ValueError:
        return None


def shorten(value: object, limit: int = 150) -> str:
    text = clean_text("" if value is None else str(value))
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def trim_for_parse(msg: str) -> str:
    """Keep huge CDP payloads from dominating log-only parsing.

    Relay DEBUG logs can include base64 screenshots or full DOM dumps on one line.
    Those lines are useful only when they carry a workflow-relevant marker, and even
    then the first chunk is enough for the SVG summary.
    """
    if len(msg) <= 12_000:
        return msg
    if any(marker in msg for marker in IMPORTANT_LONG_LINE_MARKERS):
        return msg[:12_000] + " ... <truncated>"
    if "← Chromium:" in msg or "→ Chromium:" in msg:
        return msg[:1_500] + " ... <large CDP payload omitted>"
    return msg[:4_000] + " ... <truncated>"


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def wrapped_text(text: object, width: int, max_lines: int) -> list[str]:
    source = shorten(text, width * max_lines + 30)
    lines = textwrap.wrap(source, width=width, break_long_words=False, replace_whitespace=True)
    return lines[:max_lines] or [""]


def add_event(
    events: list[LogEvent],
    ts: str,
    level: str,
    kind: str,
    title: str,
    detail: str,
    source: str,
    weight: int = 1,
) -> None:
    events.append(LogEvent(ts, level, kind, title, detail, source, weight))


def classify_line(ts: str, logger: str, level: str, msg: str, source: str) -> list[LogEvent]:
    text = clean_text(msg)
    low = text.lower()
    events: list[LogEvent] = []

    def add(kind: str, title: str, detail: str = "", weight: int = 1) -> None:
        add_event(events, ts, level, kind, title, detail, source, weight)

    if "cdp relay starting" in low:
        add("startup", "Relay started", text, 2)
    elif "connecting to chromium" in low:
        add("startup", "Relay connecting to Chromium", text, 2)
    elif "connected to chromium" in low:
        add("startup", "Chromium CDP connected", text, 2)
    elif "screencast started" in low:
        add("startup", "Screencast started", text, 2)
    elif "serving on http://localhost" in low:
        add("startup", "Relay HTTP server ready", text, 2)
    elif "frontend client connected" in low:
        add("frontend", "Admin UI connected", text, 2)
    elif "staged file for upload" in low or "staged cli upload file" in low:
        add("workflow_input", "Upload file staged", text, 3)
    elif "workflow recording started" in low:
        add("workflow_input", "Workflow recording started", text, 4)
    elif "workflow recording stopped" in low:
        m = re.search(r"\((\d+) steps?\)", text)
        title = f"Workflow built from recorded inputs ({m.group(1)} steps)" if m else "Workflow recording stopped"
        add("workflow_input", title, text, 5)
    elif "recorded " in low and "browser-use actions for workflow capture" in low:
        m = re.search(r"Recorded (\d+) browser-use actions", text, re.I)
        count = m.group(1) if m else "?"
        add("workflow_input", f"Captured browser-use action batch ({count})", text, 4)
    elif "recovered click selector" in low:
        add("workflow_input", "Selector recovered for workflow step", text, 4)
    elif "dom.setfileinputfiles" in low and ("stashed file input selector" in low or "workflow selector recovery" in low):
        add("workflow_input", "File input selector captured from CDP", text, 4)
    elif "workflow saved" in low or "saved generated workflow" in low:
        add("workflow_input", "Workflow saved", text, 3)
    elif "parameterize" in low and "/api/workflows/" in low:
        add("workflow_input", "Workflow parameterized", text, 3)
    elif "/api/templates/deploy" in low:
        add("workflow_input", "Workflow deployed as template", text, 3)
    elif "agent task received:" in low:
        add("agent", "Agent task received", text.split("Agent task received:", 1)[-1].strip(), 4)
    elif "starting a browser-use agent" in low:
        model = re.search(r"model=([^\s,]+)", text)
        add("agent", "Browser-use agent started", model.group(0) if model else text, 3)
    elif "starting agent for:" in low:
        add("agent", "Agent run started", text.split("Starting agent for:", 1)[-1].strip(), 3)
    elif "task completed successfully" in low:
        add("agent", "Agent completed successfully", text, 4)
    elif "agent error:" in low:
        add("issue", "Agent error", text, 5)
    elif "screenshot service initialized" in low:
        add("screenshot", "Screenshot service initialized", text, 2)
    elif "screenshot stored at:" in low:
        add("screenshot", "Screenshot stored", text.split("Screenshot stored at:", 1)[-1].strip(), 2)
    elif "clean screenshot captured" in low:
        add("screenshot", "Screenshot captured", text, 1)
    elif "got browser state with screenshot" in low:
        add("screenshot", "Browser state included screenshot", text, 1)
    elif "not taking screenshot" in low or "without screenshot" in low:
        add("screenshot", "Screenshot skipped/missing", text, 1)
    elif "Replay trace [" in text:
        m = re.search(r"Replay trace \[([^\]]+)\] (.*)", text)
        if m:
            add("replay", f"Replay: {m.group(1)}", m.group(2), 3)
    elif "replay video saved to" in low:
        add("artifact", "Replay video saved", text, 3)
    elif "session report saved to" in low:
        add("artifact", "Session report saved", text, 2)
    elif "replay locator resolved" in low:
        add("fallback", "Replay selector resolved", text, 3)
    elif "falling back" in low or "fallback" in low:
        add("fallback", "Fallback used", text, 3)
    elif "recovery" in low:
        add("recovery", "Recovery path", text, 3)
    elif re.search(r"\bStep \d+:", text):
        m = re.search(r"\bStep \d+:", text)
        add("step", m.group(0), text, 2)
    elif "next goal:" in low:
        add("goal", "Next goal", re.split(r"Next goal:", text, flags=re.I)[-1].strip(), 2)
    elif "verdict:" in low:
        verdict = "Failure" if "verdict: failure" in low else "Success" if "verdict: success" in low else "Verdict"
        add("verdict_failure" if verdict == "Failure" else "verdict", f"Evaluation: {verdict}", text, 2)
    else:
        action = AGENT_ACTION_RE.search(text)
        if action and "browser_use.agent" not in logger.lower():
            name = action.group("action").lower()
            title = f"Agent action: {name}"
            detail = text
            url = URL_RE.search(text)
            if url and name == "navigate":
                detail = url.group(0)
            add("agent_action", title, detail, 2)

    issue_markers = (
        level in {"WARNING", "ERROR", "CRITICAL"}
        or " failed" in low
        or " failure" in low
        or "timeout" in low
        or "timed out" in low
        or "waiting_for_user" in low
        or "challenge page" in low
        or "blocked" in low
        or "unable to" in low
        or "cannot " in low
    )
    if issue_markers and not any(e.kind == "issue" and e.detail == text for e in events):
        title = level.title() if level in {"WARNING", "ERROR", "CRITICAL"} else "Issue"
        add("issue", title, text, 4 if level in {"ERROR", "CRITICAL"} else 3)

    return events


def path_kind(path: Path, context: str = "") -> str:
    suffix = path.suffix.lower()
    path_text = str(path)
    context_low = context.lower()
    if suffix in {".png", ".jpg", ".jpeg"}:
        if "screenshot" in context_low or "/screenshots/" in path_text or path.name.startswith("step_"):
            return "screenshot"
        return "image"
    if suffix == ".mp4":
        return "video"
    if suffix == ".json":
        return "json"
    if path_text.endswith("/screenshots"):
        return "screenshot_dir"
    return "path"


def read_log(path: Path, parsed: ParsedRun) -> None:
    parsed.log_files.append(path)
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            m = LINE_RE.match(raw.rstrip("\n"))
            if not m:
                continue
            ts = m.group("ts")
            level = m.group("level")
            logger = m.group("logger")
            msg = trim_for_parse(m.group("msg"))
            text = clean_text(msg)
            parsed.first_ts = parsed.first_ts or ts
            parsed.last_ts = ts
            for ev in classify_line(ts, logger, level, msg, str(path)):
                parsed.events.append(ev)
                parsed.counts[ev.kind] = parsed.counts.get(ev.kind, 0) + 1
                if ev.kind == "issue":
                    parsed.issues.append(ev)
                if ev.kind == "workflow_input":
                    parsed.workflow_inputs.append(ev)
            for found in PATH_RE.findall(text):
                p = Path(found)
                lp = LoggedPath(ts=ts, path=p, kind=path_kind(p, text), context=shorten(text, 180))
                if lp.kind == "screenshot":
                    parsed.screenshots.append(lp)
                else:
                    parsed.artifacts.append(lp)
    parsed.screenshots = dedupe_logged_paths(parsed.screenshots)
    parsed.artifacts = dedupe_logged_paths(parsed.artifacts)


def parse_inputs(logs: Iterable[Path]) -> ParsedRun:
    parsed = ParsedRun()
    for log_path in logs:
        read_log(log_path, parsed)
    return parsed


def dedupe_logged_paths(paths: Iterable[LoggedPath]) -> list[LoggedPath]:
    out: list[LoggedPath] = []
    seen: set[str] = set()
    for item in paths:
        key = str(item.path)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def pick_timeline_events(events: list[LogEvent], limit: int) -> list[LogEvent]:
    if len(events) <= limit:
        return events
    priority = {"issue", "workflow_input", "agent", "agent_action", "replay", "fallback", "recovery", "artifact"}
    base = [e for e in events if e.kind in priority][:limit]
    if len(base) >= limit:
        return base
    stride = max(1, len(events) // max(1, limit - len(base)))
    for ev in events[::stride]:
        if ev not in base:
            base.append(ev)
        if len(base) >= limit:
            break
    return sorted(base, key=lambda e: e.ts)


def pick_workflow_inputs(events: list[LogEvent], limit: int) -> list[LogEvent]:
    if len(events) <= limit:
        return events
    critical_markers = (
        "recording started",
        "workflow built",
        "recording stopped",
        "workflow saved",
        "parameterized",
        "deployed",
        "upload file staged",
    )
    selected: list[LogEvent] = []
    for ev in events:
        text = f"{ev.title} {ev.detail}".lower()
        if any(marker in text for marker in critical_markers):
            selected.append(ev)
    for ev in events:
        if ev not in selected and "selector" in ev.title.lower():
            selected.append(ev)
        if len(selected) >= limit:
            break
    stride = max(1, len(events) // max(1, limit))
    for ev in events[::stride]:
        if ev not in selected:
            selected.append(ev)
        if len(selected) >= limit:
            break
    if events[-1] not in selected:
        selected[-1] = events[-1]
    return sorted(selected[:limit], key=lambda e: e.ts)


def link_workflow_to_screenshots(
    workflow_inputs: list[LogEvent],
    screenshots: list[LoggedPath],
    max_seconds: float = 18.0,
) -> dict[int, int]:
    """Map rendered workflow-input index -> rendered screenshot index.

    This is deliberately log-only. We use timestamps because the log does not
    persist an explicit foreign key between screenshot files and workflow events.
    The closest screenshot after an input is preferred; otherwise the closest
    nearby screenshot before it is used.
    """
    shot_times = [parse_ts(s.ts) for s in screenshots]
    links: dict[int, int] = {}
    used: set[int] = set()
    for wi, event in enumerate(workflow_inputs):
        ev_ts = parse_ts(event.ts)
        if ev_ts is None:
            continue
        best_idx: int | None = None
        best_score: float | None = None
        for si, shot_ts in enumerate(shot_times):
            if shot_ts is None:
                continue
            delta = (shot_ts - ev_ts).total_seconds()
            abs_delta = abs(delta)
            if abs_delta > max_seconds:
                continue
            # Prefer screenshots taken after the workflow event, then avoid reusing.
            score = abs_delta + (0 if delta >= 0 else 3.0) + (4.0 if si in used else 0)
            if best_score is None or score < best_score:
                best_score = score
                best_idx = si
        if best_idx is not None:
            links[wi] = best_idx
            used.add(best_idx)
            workflow_id = f"W{wi + 1}"
            if screenshots[best_idx].linked_workflow_id:
                screenshots[best_idx].linked_workflow_id += f",{workflow_id}"
            else:
                screenshots[best_idx].linked_workflow_id = workflow_id
    return links


def data_uri(path: Path) -> str | None:
    if not path.exists() or path.stat().st_size > 4_000_000:
        return None
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    raw = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{raw}"


def event_color(kind: str) -> tuple[str, str]:
    return {
        "startup": ("#e8f2ff", "#275d9f"),
        "frontend": ("#e8f2ff", "#275d9f"),
        "agent": ("#fff4df", "#a06b1f"),
        "agent_action": ("#e9f7ef", "#2f7d4f"),
        "step": ("#f7f9fb", "#66717d"),
        "goal": ("#f7f9fb", "#66717d"),
        "workflow_input": ("#f5f1ff", "#6f52a3"),
        "replay": ("#e9f7ef", "#2f7d4f"),
        "screenshot": ("#f1f3f5", "#66717d"),
        "artifact": ("#f5f1ff", "#6f52a3"),
        "fallback": ("#fff0ef", "#a43b35"),
        "recovery": ("#fff0ef", "#a43b35"),
        "issue": ("#fff0ef", "#a43b35"),
        "verdict_failure": ("#fff0ef", "#a43b35"),
        "verdict": ("#e9f7ef", "#2f7d4f"),
    }.get(kind, ("#ffffff", "#39485a"))


def render_event_card(parts: list[str], ev: LogEvent, x: int, y: int, w: int, h: int, text_width: int) -> None:
    fill, stroke = event_color(ev.kind)
    parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>')
    parts.append(f'<text class="muted" x="{x+14}" y="{y+17}">{esc(ev.ts)} | {esc(ev.kind)}</text>')
    parts.append(f'<text class="label" x="{x+14}" y="{y+37}">{esc(shorten(ev.title, 70))}</text>')
    for j, line in enumerate(wrapped_text(ev.detail, text_width, 2)):
        parts.append(f'<text class="tiny" x="{x+14}" y="{y+56+j*15}">{esc(line)}</text>')


def render_svg(parsed: ParsedRun, output: Path, max_events: int, max_issues: int, max_images: int, max_workflow_inputs: int) -> str:
    timeline = pick_timeline_events(parsed.events, max_events)
    issues = parsed.issues[:max_issues]
    workflow_inputs = pick_workflow_inputs(parsed.workflow_inputs, max_workflow_inputs)
    images = parsed.screenshots[:max_images]
    workflow_image_links = link_workflow_to_screenshots(workflow_inputs, images)
    artifacts = parsed.artifacts[:20]

    row_h = 88
    workflow_row_h = 82
    workflow_card_h = 74
    timeline_h = max(360, 90 + len(timeline) * row_h)
    workflow_h = 106 + max(1, len(workflow_inputs)) * workflow_row_h
    issues_h = 120 + max(1, len(issues)) * 66
    artifact_h = 90 + max(1, len(artifacts)) * 22
    image_rows = 1 if not images else (len(images) + 3) // 4
    image_h = 96 if not images else 78 + image_rows * 162
    height = max(980, 250 + timeline_h + 32 + image_h, 250 + workflow_h + 24 + issues_h + 24 + artifact_h + 60)
    width = 1600

    parts: list[str] = []
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">')
    parts.append("""
<defs>
  <style>
    .bg { fill: #f7f9fb; }
    .panel { fill: #ffffff; stroke: #d7dee8; stroke-width: 1.4; }
    .title { font: 700 24px Arial, sans-serif; fill: #17202a; }
    .section { font: 700 15px Arial, sans-serif; fill: #344255; }
    .label { font: 700 13px Arial, sans-serif; fill: #1f2933; }
    .small { font: 12px Arial, sans-serif; fill: #344255; }
    .tiny { font: 11px Arial, sans-serif; fill: #52616f; }
    .muted { font: 11px Arial, sans-serif; fill: #75808c; }
    .timeline-line { stroke: #9aa8b8; stroke-width: 2; }
    .chip { font: 700 11px Arial, sans-serif; fill: #ffffff; }
    .connector { fill: none; stroke: #6f52a3; stroke-width: 1.6; stroke-dasharray: 6 5; opacity: 0.58; marker-end: url(#arrowhead); }
    .connector-dot { fill: #ffffff; stroke: #6f52a3; stroke-width: 1.4; }
    .connector-label { font: 700 10px Arial, sans-serif; fill: #6f52a3; }
  </style>
  <marker id="arrowhead" markerWidth="9" markerHeight="7" refX="8" refY="3.5" orient="auto" markerUnits="strokeWidth">
    <path d="M0,0 L8,3.5 L0,7 Z" fill="#6f52a3"/>
  </marker>
</defs>
""")
    parts.append(f'<rect class="bg" x="0" y="0" width="{width}" height="{height}"/>')
    parts.append('<text class="title" x="40" y="46">Autowser Log-Only Flow Visualization</text>')
    summary = f"{len(parsed.events)} signal events from {len(parsed.log_files)} log file(s)"
    if parsed.first_ts and parsed.last_ts:
        summary += f" | {parsed.first_ts} to {parsed.last_ts}"
    parts.append(f'<text class="small" x="40" y="72">{esc(summary)}</text>')
    parts.append('<text class="tiny" x="40" y="94">Inputs: log files only. No report.json, workflow.json, or database reads.</text>')
    parts.append(f'<text class="tiny" x="40" y="112">Generated {esc(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))}</text>')

    cards = [
        ("Events", len(parsed.events)),
        ("Workflow inputs", len(parsed.workflow_inputs)),
        ("Issues", len(parsed.issues)),
        ("Screenshots logged", len(parsed.screenshots)),
        ("Artifacts logged", len(parsed.artifacts)),
    ]
    for i, (label, value) in enumerate(cards):
        x = 40 + i * 180
        parts.append(f'<rect class="panel" x="{x}" y="136" width="160" height="64" rx="8"/>')
        parts.append(f'<text class="tiny" x="{x+16}" y="160">{esc(label)}</text>')
        parts.append(f'<text class="title" x="{x+16}" y="188" style="font-size:24px">{esc(value)}</text>')

    source_x = 980
    parts.append(f'<rect class="panel" x="{source_x}" y="136" width="560" height="64" rx="8"/>')
    parts.append(f'<text class="section" x="{source_x+18}" y="162">Log Sources</text>')
    source_names = ", ".join(p.name for p in parsed.log_files)
    parts.append(f'<text class="small" x="{source_x+18}" y="184">{esc(shorten(source_names, 88))}</text>')

    # Timeline
    tl_x, tl_y, tl_w = 40, 240, 900
    parts.append(f'<rect class="panel" x="{tl_x}" y="{tl_y}" width="{tl_w}" height="{timeline_h}" rx="8"/>')
    parts.append(f'<text class="section" x="{tl_x+18}" y="{tl_y+28}">Overall Flow From Logs</text>')
    parts.append(f'<line class="timeline-line" x1="{tl_x+48}" y1="{tl_y+58}" x2="{tl_x+48}" y2="{tl_y+timeline_h-28}"/>')
    for idx, ev in enumerate(timeline):
        y = tl_y + 64 + idx * row_h
        _, stroke = event_color(ev.kind)
        parts.append(f'<circle cx="{tl_x+48}" cy="{y+18}" r="10" fill="{stroke}"/>')
        render_event_card(parts, ev, tl_x + 72, y, tl_w - 100, row_h - 14, 112)
    hidden = len(parsed.events) - len(timeline)
    if hidden > 0:
        parts.append(f'<text class="muted" x="{tl_x+72}" y="{tl_y+timeline_h-12}">+ {hidden} lower-priority signal events hidden. Increase --max-events to show more.</text>')

    # Workflow build inputs
    side_x, side_y, side_w = 980, 240, 560
    workflow_anchors: dict[int, tuple[float, float]] = {}
    screenshot_anchors: dict[int, tuple[float, float]] = {}
    parts.append(f'<rect class="panel" x="{side_x}" y="{side_y}" width="{side_w}" height="{workflow_h}" rx="8"/>')
    parts.append(f'<text class="section" x="{side_x+18}" y="{side_y+28}">What Was Taken To Build The Workflow</text>')
    parts.append(f'<text class="tiny" x="{side_x+18}" y="{side_y+48}">Log evidence only: recording, action batches, selector recovery, upload/file staging, save/deploy.</text>')
    parts.append(f'<text class="tiny" x="{side_x+18}" y="{side_y+64}">Arrow lines connect workflow events to nearest logged screenshots by timestamp.</text>')
    if workflow_inputs:
        for i, ev in enumerate(workflow_inputs):
            y = side_y + 82 + i * workflow_row_h
            workflow_anchors[i] = (side_x + 18, y + workflow_card_h / 2)
            render_event_card(parts, ev, side_x + 18, y, side_w - 36, workflow_card_h, 78)
            parts.append(f'<rect x="{side_x+side_w-72}" y="{y+9}" width="36" height="18" rx="9" fill="#6f52a3"/>')
            parts.append(f'<text class="chip" x="{side_x+side_w-62}" y="{y+22}">W{i+1}</text>')
            if i in workflow_image_links:
                shot = images[workflow_image_links[i]]
                status = "exists" if shot.path.exists() else "logged/missing"
                link_text = f"linked screenshot: S{workflow_image_links[i] + 1} | {shot.path.name} | {status}"
                parts.append(f'<text class="tiny" x="{side_x+32}" y="{y+68}">{esc(shorten(link_text, 82))}</text>')
        if len(parsed.workflow_inputs) > len(workflow_inputs):
            parts.append(f'<text class="muted" x="{side_x+22}" y="{side_y+workflow_h-12}">+ {len(parsed.workflow_inputs)-len(workflow_inputs)} more workflow-input events hidden.</text>')
    else:
        parts.append(f'<text class="small" x="{side_x+22}" y="{side_y+76}">No workflow-build evidence found in these logs.</text>')

    # Issues
    issues_y = side_y + workflow_h + 24
    parts.append(f'<rect class="panel" x="{side_x}" y="{issues_y}" width="{side_w}" height="{issues_h}" rx="8"/>')
    parts.append(f'<text class="section" x="{side_x+18}" y="{issues_y+28}">Issues And Likely Causes From Logs</text>')
    if issues:
        for i, issue in enumerate(issues):
            y = issues_y + 54 + i * 66
            render_event_card(parts, issue, side_x + 18, y, side_w - 36, 54, 78)
        if len(parsed.issues) > len(issues):
            parts.append(f'<text class="muted" x="{side_x+22}" y="{issues_y+issues_h-14}">+ {len(parsed.issues)-len(issues)} more issues hidden.</text>')
    else:
        parts.append(f'<text class="small" x="{side_x+22}" y="{issues_y+62}">No warning/error/failure markers found.</text>')

    # Artifacts
    art_y = issues_y + issues_h + 24
    parts.append(f'<rect class="panel" x="{side_x}" y="{art_y}" width="{side_w}" height="{artifact_h}" rx="8"/>')
    parts.append(f'<text class="section" x="{side_x+18}" y="{art_y+28}">Artifacts Mentioned In Logs</text>')
    if artifacts:
        for i, item in enumerate(artifacts):
            y = art_y + 54 + i * 22
            status = "exists" if item.path.exists() else "logged/missing"
            parts.append(f'<text class="tiny" x="{side_x+22}" y="{y}">{esc(status)}: {esc(shorten(str(item.path), 82))}</text>')
    else:
        parts.append(f'<text class="small" x="{side_x+22}" y="{art_y+62}">No non-image artifact paths were logged.</text>')

    # Screenshots
    img_y = tl_y + timeline_h + 32
    parts.append(f'<rect class="panel" x="40" y="{img_y}" width="900" height="{image_h}" rx="8"/>')
    parts.append(f'<text class="section" x="58" y="{img_y+28}">Screenshots Taken / Mentioned</text>')
    parts.append(f'<text class="tiny" x="58" y="{img_y+46}">Arrowheads land on screenshot evidence associated with workflow construction events.</text>')
    if images:
        thumb_w, thumb_h = 190, 112
        for i, item in enumerate(images):
            x = 58 + (i % 4) * 214
            y = img_y + 66 + (i // 4) * 162
            screenshot_anchors[i] = (x + thumb_w / 2, y + 6)
            uri = data_uri(item.path)
            parts.append(f'<rect x="{x}" y="{y}" width="{thumb_w}" height="{thumb_h}" rx="6" fill="#eef2f6" stroke="#ccd6e2"/>')
            if uri:
                parts.append(f'<image x="{x+4}" y="{y+4}" width="{thumb_w-8}" height="{thumb_h-8}" preserveAspectRatio="xMidYMid meet" href="{uri}"/>')
            else:
                status = "missing" if not item.path.exists() else "too large"
                parts.append(f'<text class="tiny" x="{x+12}" y="{y+52}">logged screenshot {esc(status)}</text>')
            parts.append(f'<rect x="{x+8}" y="{y+8}" width="34" height="18" rx="9" fill="#52616f" opacity="0.92"/>')
            parts.append(f'<text class="chip" x="{x+17}" y="{y+21}">S{i+1}</text>')
            if item.linked_workflow_id:
                parts.append(f'<rect x="{x+thumb_w-76}" y="{y+8}" width="66" height="18" rx="9" fill="#6f52a3" opacity="0.94"/>')
                parts.append(f'<text class="chip" x="{x+thumb_w-70}" y="{y+21}">to {esc(shorten(item.linked_workflow_id, 8))}</text>')
            linked = f" | linked to {item.linked_workflow_id}" if item.linked_workflow_id else ""
            parts.append(f'<text class="muted" x="{x}" y="{y+132}">S{i+1} | {esc(item.ts)}{esc(linked)}</text>')
            parts.append(f'<text class="muted" x="{x}" y="{y+146}">{esc(shorten(item.path.name, 30))}</text>')
        for workflow_idx, screenshot_idx in workflow_image_links.items():
            if workflow_idx not in workflow_anchors or screenshot_idx not in screenshot_anchors:
                continue
            sx, sy = workflow_anchors[workflow_idx]
            ex, ey = screenshot_anchors[screenshot_idx]
            c1x = sx - 260
            c2x = ex + 260
            mid_x = (sx + ex) / 2
            mid_y = (sy + ey) / 2
            parts.append(
                f'<path class="connector" d="M {sx:.1f} {sy:.1f} C {c1x:.1f} {sy:.1f}, {c2x:.1f} {ey:.1f}, {ex:.1f} {ey:.1f}"/>'
            )
            parts.append(f'<circle class="connector-dot" cx="{sx:.1f}" cy="{sy:.1f}" r="3.2"/>')
            parts.append(f'<text class="connector-label" x="{mid_x-22:.1f}" y="{mid_y-6:.1f}">W{workflow_idx+1}->S{screenshot_idx+1}</text>')
        if len(parsed.screenshots) > len(images):
            parts.append(f'<text class="muted" x="58" y="{img_y+image_h-14}">+ {len(parsed.screenshots)-len(images)} more screenshot paths hidden. Increase --max-images.</text>')
    else:
        parts.append(f'<text class="small" x="58" y="{img_y+62}">No screenshot file paths were logged. Screenshot events may still appear in the flow timeline.</text>')

    parts.append("</svg>")
    svg = "\n".join(parts)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg, encoding="utf-8")
    return svg


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create an SVG flow visualization from Autowser log files only.")
    parser.add_argument("logs", nargs="+", type=Path, help="Log file(s) to parse.")
    parser.add_argument("-o", "--output", type=Path, default=Path("log_flow.svg"), help="SVG output path.")
    parser.add_argument("--max-events", type=int, default=36, help="Maximum timeline events to render.")
    parser.add_argument("--max-issues", type=int, default=12, help="Maximum issue cards to render.")
    parser.add_argument("--max-images", type=int, default=8, help="Maximum logged screenshot paths to render.")
    parser.add_argument("--max-workflow-inputs", type=int, default=14, help="Maximum workflow-build input events to render.")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    missing = [str(p) for p in args.logs if not p.exists()]
    if missing:
        raise SystemExit(f"Missing log file(s): {', '.join(missing)}")
    parsed = parse_inputs(args.logs)
    render_svg(parsed, args.output, args.max_events, args.max_issues, args.max_images, args.max_workflow_inputs)
    print(f"Wrote {args.output}")
    print(
        f"Events: {len(parsed.events)} | workflow inputs: {len(parsed.workflow_inputs)} | "
        f"issues: {len(parsed.issues)} | screenshots logged: {len(parsed.screenshots)} | "
        f"artifacts logged: {len(parsed.artifacts)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
