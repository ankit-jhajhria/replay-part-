#!/usr/bin/env python3
"""Run prompt pairs and record compact Autowser progress metrics.

This intentionally writes verbose launch output to files and only prints compact
summaries. Use it for repeatable improvement loops without pulling giant logs
into the assistant context.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
RUN_LOGS = ROOT / "iteration_logs"
DB = ROOT / "sessions.sqlite3"
DEFAULT_PROMPTS = ("vietnam_prompt.md", "srilanka_prompt.md")
INPUT_ACTIONS = {"fill", "upload_file", "upload"}
INPUT_VALIDATIONS = {"valueEquals", "fileSelected", "checked", "selected"}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
CRITICAL_RE = re.compile(
    r"(\[launch:test\]|workflow status|📍 Step \d+|Eval:|Next goal:|▶️|"
    r"Uploaded file|Successfully uploaded|Typed |Browser-use recovery|Replay|"
    r"WAITING_FOR_USER|Agent loop|ERROR|WARNING|FATAL|Trace/breakpoint|"
    r"Last Chromium log lines|DevToolsActivePort|zygote|timed out|failed)",
    re.I,
)
PROGRESS_RE = re.compile(
    r"(📍 Step \d+|▶️|Uploaded file|Successfully uploaded|Typed |workflow status: (replaying|complete|loaded|recording))",
    re.I,
)


def prompt_name(path: Path) -> str:
    return path.stem.replace("_prompt", "")


def prompt_field_count(path: Path) -> int:
    count = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() and value.strip():
            count += 1
    return count


def workflow_input_steps(workflow: dict) -> list[dict]:
    steps = []
    for step in workflow.get("steps", []):
        action = step.get("action") or {}
        validation = step.get("validation") or {}
        if action.get("type") in INPUT_ACTIONS:
            steps.append(step)
        elif validation.get("type") in INPUT_VALIDATIONS and action.get("type") == "click":
            steps.append(step)
    return steps


def report_dirs_since(start_ts: float) -> list[Path]:
    if not REPORTS.exists():
        return []
    dirs = [
        p for p in REPORTS.iterdir()
        if p.is_dir() and not p.name.startswith("_frames_") and p.stat().st_mtime >= start_ts - 2
    ]
    return sorted(dirs, key=lambda p: p.stat().st_mtime, reverse=True)


def report_dir_snapshot() -> set[Path]:
    if not REPORTS.exists():
        return set()
    return {
        p for p in REPORTS.iterdir()
        if p.is_dir() and not p.name.startswith("_frames_") and not p.name.startswith("_replay_frames_")
    }


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def replay_metrics(session_id: str) -> dict:
    metrics = {
        "replay_steps": 0,
        "replay_passed_steps": 0,
        "replay_input_passed": 0,
        "recovery_invocations": 0,
        "first_replay_failure_step": None,
        "complete": False,
    }
    if not session_id or not DB.exists():
        return metrics
    with sqlite3.connect(DB) as db:
        rows = db.execute(
            """
            select type, details
            from events
            where session_id = ?
              and type in ('replay_step_outcome', 'replay_step_failure', 'replay_complete')
            order by id
            """,
            (session_id,),
        ).fetchall()
    for event_type, details_json in rows:
        details = json.loads(details_json or "{}")
        if event_type == "replay_complete":
            metrics["complete"] = True
            continue
        if event_type == "replay_step_failure" and metrics["first_replay_failure_step"] is None:
            continue
        if event_type != "replay_step_outcome":
            continue
        metrics["replay_steps"] += 1
        if details.get("validation_pass"):
            metrics["replay_passed_steps"] += 1
            if details.get("action_type") in INPUT_ACTIONS or details.get("validation_type") in INPUT_VALIDATIONS:
                metrics["replay_input_passed"] += 1
        if details.get("recovery_invoked"):
            metrics["recovery_invocations"] += 1
        if not details.get("validation_pass") and metrics["first_replay_failure_step"] is None:
            metrics["first_replay_failure_step"] = details.get("step_id")
    return metrics


def summarize_run(prompt: Path, started_at: float, exit_code: int, output_file: Path, before_reports: set[Path]) -> dict:
    new_reports = [p for p in report_dirs_since(started_at) if p not in before_reports]
    report_dir = next(iter(new_reports), None)
    report = load_json(report_dir / "report.json") if report_dir else {}
    workflow = load_json(report_dir / "workflow.json") if report_dir else {}
    session_id = report.get("session_id") or (report_dir.name.split("_", 1)[0] if report_dir else "")
    replay = replay_metrics(session_id)
    input_steps = workflow_input_steps(workflow)
    video = report_dir / "video.mp4" if report_dir else None
    replay_video = report_dir / "replay_video.mp4" if report_dir else None
    return {
        "prompt": str(prompt.relative_to(ROOT) if prompt.is_relative_to(ROOT) else prompt),
        "site": prompt_name(prompt),
        "started_at": datetime.fromtimestamp(started_at).isoformat(timespec="seconds"),
        "exit_code": exit_code,
        "output_file": str(output_file.relative_to(ROOT)),
        "report_dir": str(report_dir.relative_to(ROOT)) if report_dir else None,
        "report_status": report.get("status"),
        "agent_duration_seconds": report.get("duration_seconds"),
        "agent_steps": report.get("steps"),
        "agent_success": report.get("success"),
        "agent_input_steps_generated": len(input_steps),
        "prompt_fields": prompt_field_count(prompt),
        "workflow_steps": len(workflow.get("steps", [])),
        "workflow_warnings": len((workflow.get("metadata") or {}).get("generation_warnings") or []),
        "upload_paths": sorted({
            (step.get("action") or {}).get("path")
            for step in workflow.get("steps", [])
            if (step.get("action") or {}).get("type") in {"upload", "upload_file"}
        }),
        "video_bytes": video.stat().st_size if video and video.exists() else 0,
        "replay_video_bytes": replay_video.stat().st_size if replay_video and replay_video.exists() else 0,
        **replay,
    }


def clean_log_line(line: str) -> str:
    return ANSI_RE.sub("", line).strip()


def compact_line(line: str, limit: int = 360) -> str:
    line = " ".join(line.split())
    if len(line) <= limit:
        return line
    return line[: limit - 3] + "..."


def stop_process_group(proc: subprocess.Popen[str], reason: str) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except Exception:
        proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            proc.kill()
        proc.wait(timeout=10)


def run_prompt(
    prompt: Path,
    iteration_dir: Path,
    seconds: int,
    *,
    stream_critical: bool,
    max_empty_dom: int,
    max_no_lifecycle: int,
    max_agent_loops: int,
    max_no_progress_seconds: int,
) -> dict:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_file = iteration_dir / f"{stamp}-{prompt_name(prompt)}.launch.log"
    env = os.environ.copy()
    env["AUTOWSER_TEST_SECONDS"] = str(seconds)
    before_reports = report_dir_snapshot()
    started_at = time.time()
    cmd = ["./launch.sh", "--test", "--prompt", str(prompt)]
    bad_counts = {"empty_dom": 0, "no_lifecycle": 0, "agent_loop": 0}
    exit_code = 0
    early_stop_reason = ""
    last_progress = time.monotonic()
    deadline = time.monotonic() + seconds + 900

    print(f"[iteration:{prompt_name(prompt)}] start -> {out_file.relative_to(ROOT)}", flush=True)
    with out_file.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            cmd,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        assert proc.stdout is not None
        while True:
            if time.monotonic() > deadline:
                early_stop_reason = "iteration timeout"
                print(f"[iteration:{prompt_name(prompt)}] EARLY STOP: {early_stop_reason}", flush=True)
                stop_process_group(proc, early_stop_reason)
                exit_code = 124
                break

            ready, _, _ = select.select([proc.stdout], [], [], 0.5)
            if not ready:
                if proc.poll() is not None:
                    exit_code = proc.returncode or 0
                    break
                if time.monotonic() - last_progress > max_no_progress_seconds:
                    early_stop_reason = f"no critical progress for {max_no_progress_seconds}s"
                    print(f"[iteration:{prompt_name(prompt)}] EARLY STOP: {early_stop_reason}", flush=True)
                    stop_process_group(proc, early_stop_reason)
                    exit_code = 124
                    break
                continue

            line = proc.stdout.readline()
            if line == "" and proc.poll() is not None:
                exit_code = proc.returncode or 0
                break

            out.write(line)
            out.flush()
            text = clean_log_line(line)
            if not text:
                continue

            if PROGRESS_RE.search(text):
                last_progress = time.monotonic()

            lowered = text.lower()
            if "empty dom detected" in lowered or "still empty after" in lowered:
                bad_counts["empty_dom"] += 1
            if "no lifecycle events received" in lowered:
                bad_counts["no_lifecycle"] += 1
            if "agent loop" in lowered:
                bad_counts["agent_loop"] += 1

            if stream_critical and CRITICAL_RE.search(text):
                print(f"[{prompt_name(prompt)}] {compact_line(text)}", flush=True)

            if bad_counts["empty_dom"] >= max_empty_dom:
                early_stop_reason = f"empty DOM repeated {bad_counts['empty_dom']} times"
            elif bad_counts["no_lifecycle"] >= max_no_lifecycle:
                early_stop_reason = f"navigation lifecycle failures repeated {bad_counts['no_lifecycle']} times"
            elif bad_counts["agent_loop"] >= max_agent_loops:
                early_stop_reason = f"agent loop detected {bad_counts['agent_loop']} times"

            if early_stop_reason:
                print(f"[iteration:{prompt_name(prompt)}] EARLY STOP: {early_stop_reason}", flush=True)
                stop_process_group(proc, early_stop_reason)
                exit_code = 124
                break

    row = summarize_run(prompt, started_at, exit_code, out_file, before_reports)
    row["early_stop_reason"] = early_stop_reason or None
    return row


def append_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n")


def write_markdown(path: Path, rows: list[dict]) -> None:
    lines = [
        f"# Iteration {datetime.now().isoformat(timespec='seconds')}",
        "",
        "| site | exit | agent inputs | replay inputs | replay pass/steps | first failure | video | replay video | report |",
        "| --- | ---: | ---: | ---: | --- | --- | ---: | ---: | --- |",
    ]
    for row in rows:
        lines.append(
            "| {site} | {exit_code} | {agent_input_steps_generated}/{prompt_fields} | "
            "{replay_input_passed}/{agent_input_steps_generated} | {replay_passed_steps}/{replay_steps} | "
            "{first_replay_failure_step} | {video_bytes} | {replay_video_bytes} | {report_dir} |".format(**row)
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--prompts", nargs="+", default=list(DEFAULT_PROMPTS))
    parser.add_argument("--no-stream-critical", action="store_true")
    parser.add_argument("--max-empty-dom", type=int, default=4)
    parser.add_argument("--max-no-lifecycle", type=int, default=8)
    parser.add_argument("--max-agent-loops", type=int, default=2)
    parser.add_argument("--max-no-progress-seconds", type=int, default=240)
    args = parser.parse_args(argv)

    RUN_LOGS.mkdir(exist_ok=True)
    iteration_dir = RUN_LOGS / datetime.now().strftime("%Y%m%d-%H%M%S")
    iteration_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for prompt_arg in args.prompts:
        prompt = Path(prompt_arg)
        if not prompt.is_absolute():
            prompt = ROOT / prompt
        if not prompt.exists():
            raise SystemExit(f"Prompt not found: {prompt}")
        row = run_prompt(
            prompt,
            iteration_dir,
            args.seconds,
            stream_critical=not args.no_stream_critical,
            max_empty_dom=args.max_empty_dom,
            max_no_lifecycle=args.max_no_lifecycle,
            max_agent_loops=args.max_agent_loops,
            max_no_progress_seconds=args.max_no_progress_seconds,
        )
        rows.append(row)
        print(json.dumps(row, ensure_ascii=True, sort_keys=True))

    append_jsonl(RUN_LOGS / "results.jsonl", rows)
    write_markdown(iteration_dir / "summary.md", rows)
    return 0 if all(row["exit_code"] == 0 for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
