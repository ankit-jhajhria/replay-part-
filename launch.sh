#!/usr/bin/env bash
# Launch all autowser_2 services: Chromium → relay → server
# Ctrl+C shuts everything down cleanly.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV="$SCRIPT_DIR/venv"
CHROMIUM_PORT=9222
RELAY_PORT=9121
USER_APP_PORT=9122
START_USER_APP=1

CHROMIUM_PID=""
RELAY_PID=""
USER_APP_PID=""
_CLEANED=0
WORKFLOW_ARG=""
PROMPT_ARG=""
TEST_MODE=0
TEST_SECONDS="${AUTOWSER_TEST_SECONDS:-300}"
UPLOAD_ARGS=()
CHROMIUM_LOG="$SCRIPT_DIR/chromium.log"

# ── helpers ────────────────────────────────────────────────────────────────────

log() { echo "[launch] $*"; }

die() { echo "[launch] ERROR: $*" >&2; exit 1; }

usage() {
    cat <<EOF
Usage: ./launch.sh [--workflow path/to/workflow.json] [--file path/to/upload]
       ./launch.sh path/to/workflow.json [--file path/to/upload]
       ./launch.sh --test --prompt path/to/prompt.md [--file path/to/upload]
       ./launch.sh --no-user-app   (skip starting the user-facing FastAPI service)

Starts Chromium, the admin relay (:9121), and the user-facing FastAPI app (:9122)
unless --no-user-app is passed. If a workflow is provided, the relay loads it on
startup. Upload files may be repeated and are made available to workflow replay
and recovery.

Test mode reads the markdown prompt, records a browser-use run for 5 minutes, saves the
generated workflow, then starts replay immediately. Override the duration with
AUTOWSER_TEST_SECONDS. Absolute file paths found in the prompt are staged
automatically; --file is still useful for extra files.
EOF
}

auto_stage_prompt_files() {
    local prompt_file="$1"
    local discovered path already
    while IFS= read -r discovered; do
        [ -n "$discovered" ] || continue
        already=0
        for path in "${UPLOAD_ARGS[@]}"; do
            if [ "$path" = "$discovered" ]; then
                already=1
                break
            fi
        done
        [ "$already" -eq 1 ] || UPLOAD_ARGS+=("$discovered")
    done < <(grep -Eo '/[^`"'"'"'[:space:]]+\.(jpg|jpeg|png|webp|gif|pdf)' "$prompt_file" | sort -u)
}

run_test_controller() {
    local prompt_file="$1"
    local duration_seconds="$2"

    "$VENV/bin/python" - "$RELAY_PORT" "$prompt_file" "$duration_seconds" <<'PY'
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import aiohttp


relay_port = int(sys.argv[1])
prompt_path = Path(sys.argv[2])
record_seconds = int(sys.argv[3])
replay_timeout_seconds = int(os.environ.get("AUTOWSER_TEST_REPLAY_TIMEOUT_SECONDS", "600"))


def log(message: str) -> None:
    print(f"[launch:test] {message}", flush=True)


def compact(value: str, limit: int = 240) -> str:
    value = " ".join((value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


async def main() -> int:
    total_start = time.monotonic()
    prompt = prompt_path.read_text(encoding="utf-8").strip()
    if not prompt:
        log(f"Prompt file is empty: {prompt_path}")
        return 2

    base_url = f"http://127.0.0.1:{relay_port}"
    ws_url = f"ws://127.0.0.1:{relay_port}/ws"

    async with aiohttp.ClientSession() as session:
        log(f"Connecting automation controller to {ws_url}")
        async with session.ws_connect(ws_url, heartbeat=20) as ws:
            async def send(payload: dict) -> None:
                await ws.send_str(json.dumps(payload))

            async def receive(timeout: float | None = None) -> dict | None:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=timeout)
                except asyncio.TimeoutError:
                    return None
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        return json.loads(msg.data)
                    except json.JSONDecodeError:
                        return None
                if msg.type in {aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR}:
                    raise RuntimeError("relay WebSocket closed")
                return None

            async def wait_for_workflow_state(states: set[str], timeout: float) -> dict:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    msg = await receive(timeout=min(1.0, max(0.1, deadline - time.monotonic())))
                    if not msg:
                        continue
                    if msg.get("type") == "workflow_status":
                        state = msg.get("state")
                        log(f"workflow status: {state}")
                        if state in states:
                            return msg
                    elif msg.get("type") == "agent_msg":
                        log(f"agent {msg.get('role', 'message')}: {compact(msg.get('content', ''))}")
                raise TimeoutError(f"Timed out waiting for workflow state: {', '.join(sorted(states))}")

            async def wait_for_replay_artifacts(timeout: float = 60) -> None:
                try:
                    msg = await wait_for_workflow_state({"replay_artifacts_saved"}, timeout=timeout)
                    video = msg.get("replay_video") or "replay_video.mp4"
                    frames = msg.get("replay_video_frames")
                    log(f"Replay artifacts saved: {video} ({frames} frames)")
                except TimeoutError as exc:
                    log(f"Replay artifact wait timed out: {exc}")

            # Drain the initial info/mode/session burst so later waits are easier to read.
            drain_deadline = time.monotonic() + 1.0
            while time.monotonic() < drain_deadline:
                if await receive(timeout=0.1) is None:
                    break

            log("Starting workflow recording")
            await send({"type": "workflow_record_start"})
            await wait_for_workflow_state({"recording"}, timeout=15)
            recording_start = time.monotonic()

            log(f"Starting browser-use agent from prompt: {prompt_path}")
            await send({"type": "agent_task", "task": prompt})

            record_deadline = time.monotonic() + record_seconds
            while time.monotonic() < record_deadline:
                remaining = record_deadline - time.monotonic()
                msg = await receive(timeout=min(5.0, max(0.1, remaining)))
                if not msg:
                    continue
                if msg.get("type") == "agent_msg":
                    log(f"agent {msg.get('role', 'message')}: {compact(msg.get('content', ''))}")
                elif msg.get("type") == "workflow_status":
                    log(f"workflow status: {msg.get('state')}")

            recording_elapsed = time.monotonic() - recording_start
            log(f"Timing: browser_use_recording_s={recording_elapsed:.1f}")
            log("Pausing browser-use agent before replay")
            await send({"type": "mode_switch", "mode": "human"})
            await asyncio.sleep(0.5)

            log("Stopping workflow recording")
            generation_start = time.monotonic()
            await send({"type": "workflow_record_stop"})
            await wait_for_workflow_state({"loaded"}, timeout=60)
            log(f"Timing: workflow_generation_s={time.monotonic() - generation_start:.1f}")

            try:
                save_start = time.monotonic()
                async with session.post(f"{base_url}/workflow/save") as response:
                    body = await response.text()
                    if response.status >= 400:
                        log(f"Workflow save failed ({response.status}): {compact(body)}")
                    else:
                        saved = json.loads(body)
                        log(f"Saved generated workflow: {saved.get('path') or saved.get('filename')}")
                log(f"Timing: workflow_save_s={time.monotonic() - save_start:.1f}")
            except Exception as exc:
                log(f"Workflow save failed: {exc}")

            log("Starting workflow replay")
            replay_start = time.monotonic()
            await send({"type": "workflow_replay", "overrides": {}})

            replay_deadline = time.monotonic() + replay_timeout_seconds
            while time.monotonic() < replay_deadline:
                msg = await receive(timeout=min(5.0, max(0.1, replay_deadline - time.monotonic())))
                if not msg:
                    continue

                if msg.get("type") == "workflow_status":
                    state = msg.get("state")
                    log(f"workflow status: {state}")
                    if state == "complete":
                        log("Replay completed")
                        await wait_for_replay_artifacts()
                        log(f"Timing: workflow_replay_s={time.monotonic() - replay_start:.1f}")
                        log(f"Timing: total_test_s={time.monotonic() - total_start:.1f}")
                        return 0
                    if state == "recovery_agent":
                        log("Browser-use recovery was triggered during replay; waiting for final replay state")
                        continue
                    if state in {"failed", "waiting_for_user", "stopped", "blocked", "missing_params"}:
                        log(f"Replay ended with state: {state}")
                        if state != "missing_params":
                            await wait_for_replay_artifacts(timeout=30)
                        log(f"Timing: workflow_replay_s={time.monotonic() - replay_start:.1f}")
                        log(f"Timing: total_test_s={time.monotonic() - total_start:.1f}")
                        return 2
                elif msg.get("type") == "agent_msg":
                    content = msg.get("content", "")
                    log(f"agent {msg.get('role', 'message')}: {compact(content)}")
                    if content.startswith("Starting agent for:"):
                        log("Browser-use recovery started during replay")

            log(f"Replay timed out after {replay_timeout_seconds}s")
            await send({"type": "workflow_replay_stop"})
            log(f"Timing: workflow_replay_s={time.monotonic() - replay_start:.1f}")
            log(f"Timing: total_test_s={time.monotonic() - total_start:.1f}")
            return 2


try:
    raise SystemExit(asyncio.run(main()))
except KeyboardInterrupt:
    raise SystemExit(130)
PY
}

# Kill anything on a port and block until the port is actually free.
kill_port() {
    local port="$1"
    local pids
    pids=$(lsof -ti:"$port" 2>/dev/null || true)
    if [ -n "$pids" ]; then
        log "Clearing stale process(es) on :$port …"
        echo "$pids" | xargs kill -9 2>/dev/null || true
    fi
    # Wait until port is confirmed closed
    local elapsed=0
    while nc -z 127.0.0.1 "$port" 2>/dev/null; do
        sleep 0.3
        elapsed=$((elapsed + 1))
        [ "$elapsed" -lt 20 ] || die "Port $port still occupied after 6s — cannot continue"
    done
}

# Wait until a port opens, and also abort if the tracked PID dies first.
wait_for_port() {
    local name="$1" port="$2" pid="$3" timeout="${4:-15}" log_file="${5:-}"
    local elapsed=0
    while ! nc -z 127.0.0.1 "$port" 2>/dev/null; do
        if ! kill -0 "$pid" 2>/dev/null; then
            if [ -n "$log_file" ] && [ -s "$log_file" ]; then
                echo "[launch] Last ${name} log lines:" >&2
                tail -40 "$log_file" >&2 || true
            fi
            die "$name (PID $pid) exited before opening port $port — check its output above"
        fi
        sleep 0.5
        elapsed=$((elapsed + 1))
        if [ "$elapsed" -ge $((timeout * 2)) ]; then
            if [ -n "$log_file" ] && [ -s "$log_file" ]; then
                echo "[launch] Last ${name} log lines:" >&2
                tail -40 "$log_file" >&2 || true
            fi
            die "$name did not open port $port within ${timeout}s"
        fi
    done
    log "$name ready on :$port"
}

cleanup() {
    [ "$_CLEANED" -eq 1 ] && return
    _CLEANED=1
    echo ""
    log "Shutting down…"
    [ -n "$USER_APP_PID" ] && kill "$USER_APP_PID" 2>/dev/null || true
    [ -n "$RELAY_PID" ]    && kill "$RELAY_PID"    2>/dev/null || true
    [ -n "$CHROMIUM_PID" ] && kill "$CHROMIUM_PID" 2>/dev/null || true
    wait 2>/dev/null || true
    log "Done."
}
trap cleanup EXIT INT TERM

# ── pre-flight checks ──────────────────────────────────────────────────────────

while [ "$#" -gt 0 ]; do
    case "$1" in
        -w|--workflow)
            [ "$#" -ge 2 ] || die "$1 requires a workflow JSON path"
            WORKFLOW_ARG="$2"
            shift 2
            ;;
        -f|--file|--upload-file)
            [ "$#" -ge 2 ] || die "$1 requires a file path"
            UPLOAD_ARGS+=("$2")
            shift 2
            ;;
        -p|--prompt)
            [ "$#" -ge 2 ] || die "$1 requires a prompt markdown path"
            PROMPT_ARG="$2"
            shift 2
            ;;
        --test)
            TEST_MODE=1
            shift
            ;;
        --no-user-app)
            START_USER_APP=0
            shift
            ;;
        -h|--help)
            usage
            _CLEANED=1
            exit 0
            ;;
        --)
            shift
            break
            ;;
        -*)
            die "Unknown option: $1"
            ;;
        *)
            [ -z "$WORKFLOW_ARG" ] || die "Only one workflow path can be provided"
            WORKFLOW_ARG="$1"
            shift
            ;;
    esac
done

if [ "$#" -gt 0 ]; then
    [ -z "$WORKFLOW_ARG" ] || die "Only one workflow path can be provided"
    WORKFLOW_ARG="$1"
    shift
fi

if [ "$#" -gt 0 ]; then
    die "Unexpected extra arguments: $*"
fi

case "$TEST_SECONDS" in
    ''|*[!0-9]*)
        die "AUTOWSER_TEST_SECONDS must be a positive integer"
        ;;
esac
[ "$TEST_SECONDS" -gt 0 ] || die "AUTOWSER_TEST_SECONDS must be greater than zero"

[ -d "$VENV" ] || die "venv not found — run: python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt && playwright install chromium"

if [ -n "$WORKFLOW_ARG" ] && [ ! -f "$WORKFLOW_ARG" ]; then
    die "Workflow file not found: $WORKFLOW_ARG"
fi

if [ "$TEST_MODE" -eq 1 ]; then
    [ -n "$PROMPT_ARG" ] || die "--test requires --prompt path/to/prompt.md"
    [ -z "$WORKFLOW_ARG" ] || die "--test records a new workflow; do not pass --workflow"
    [ -f "$PROMPT_ARG" ] || die "Prompt file not found: $PROMPT_ARG"
    auto_stage_prompt_files "$PROMPT_ARG"
else
    [ -z "$PROMPT_ARG" ] || die "--prompt is only used with --test"
fi

for upload_file in "${UPLOAD_ARGS[@]}"; do
    [ -f "$upload_file" ] || die "Upload file not found: $upload_file"
done

# Find Chromium binary
CHROMIUM_BIN=""
for candidate in chromium chromium-browser google-chrome google-chrome-stable; do
    if command -v "$candidate" &>/dev/null; then
        CHROMIUM_BIN="$candidate"
        break
    fi
done
[ -n "$CHROMIUM_BIN" ] || die "No Chromium/Chrome binary found in PATH"
log "Using browser: $(command -v "$CHROMIUM_BIN")"

# Clear any stale processes from a previous run, verify ports are free
kill_port "$RELAY_PORT"
kill_port "$CHROMIUM_PORT"
if [ "$START_USER_APP" -eq 1 ]; then
    kill_port "$USER_APP_PORT"
fi

# ── 1. Chromium ────────────────────────────────────────────────────────────────

export DISPLAY="${DISPLAY:-:0}"

log "Starting Chromium on :$CHROMIUM_PORT (DISPLAY=$DISPLAY) …"
: > "$CHROMIUM_LOG"
"$CHROMIUM_BIN" \
    --remote-debugging-port="$CHROMIUM_PORT" \
    --no-sandbox \
    --no-first-run \
    --disable-default-apps \
    --headless \
    --window-size=1920,1080 \
    >"$CHROMIUM_LOG" 2>&1 &
CHROMIUM_PID=$!

wait_for_port "Chromium" "$CHROMIUM_PORT" "$CHROMIUM_PID" 20 "$CHROMIUM_LOG"

# ── 2. Relay ───────────────────────────────────────────────────────────────────

log "Starting relay on :$RELAY_PORT (logs → relay.log) …"
RELAY_CMD=("$VENV/bin/python" relay.py)
if [ -n "$WORKFLOW_ARG" ]; then
    log "Loading workflow: $WORKFLOW_ARG"
    RELAY_CMD+=(--workflow "$WORKFLOW_ARG")
fi
for upload_file in "${UPLOAD_ARGS[@]}"; do
    log "Staging upload file: $upload_file"
    RELAY_CMD+=(--file "$upload_file")
done
"${RELAY_CMD[@]}" &
RELAY_PID=$!

wait_for_port "Relay" "$RELAY_PORT" "$RELAY_PID" 10

# ── 3. User app (FastAPI) ──────────────────────────────────────────────────────

if [ "$START_USER_APP" -eq 1 ]; then
    log "Starting user_app on :$USER_APP_PORT (logs → user_app.log) …"
    "$VENV/bin/python" -m uvicorn user_app.main:app --host 0.0.0.0 --port "$USER_APP_PORT" \
        >"$SCRIPT_DIR/user_app.log" 2>&1 &
    USER_APP_PID=$!
    wait_for_port "user_app" "$USER_APP_PORT" "$USER_APP_PID" 15 "$SCRIPT_DIR/user_app.log"
fi

# ── ready ──────────────────────────────────────────────────────────────────────

echo ""
log "All services up."
log "  Admin UI  → http://localhost:$RELAY_PORT"
if [ "$START_USER_APP" -eq 1 ]; then
    log "  User app  → http://localhost:$USER_APP_PORT"
fi
log "  Relay logs → $SCRIPT_DIR/logs/"
echo ""

if [ "$TEST_MODE" -eq 1 ]; then
    log "Test mode enabled: recording browser-use for ${TEST_SECONDS}s, then replaying."
    set +e
    run_test_controller "$PROMPT_ARG" "$TEST_SECONDS"
    TEST_STATUS=$?
    set -e
    if [ "$TEST_STATUS" -eq 0 ]; then
        log "Test mode complete."
    else
        log "Test mode exited with status $TEST_STATUS."
    fi
    exit "$TEST_STATUS"
fi

# Keep running; EXIT trap handles cleanup on Ctrl+C or child death
wait "$RELAY_PID"
