#!/usr/bin/env python3
"""Replay the workflow already loaded in a running relay.

The script is intentionally small and log-light so repeat validations can write
compact timing/status evidence without reading relay logs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time

import aiohttp


def compact(value: str, limit: int = 240) -> str:
    value = " ".join((value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


async def replay(port: int, timeout: float, skip_step_ids: list[str]) -> int:
    start = time.monotonic()
    ws_url = f"ws://127.0.0.1:{port}/ws"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(ws_url, heartbeat=20) as ws:
            drain_until = time.monotonic() + 1.0
            while time.monotonic() < drain_until:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=0.1)
                except asyncio.TimeoutError:
                    break
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break

            print("[replayctl] Starting workflow replay", flush=True)
            await ws.send_str(json.dumps({"type": "workflow_replay", "overrides": {}, "skip_step_ids": skip_step_ids}))

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=min(5.0, max(0.1, deadline - time.monotonic())))
                except asyncio.TimeoutError:
                    continue
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") == "workflow_status":
                        state = data.get("state")
                        print(f"[replayctl] workflow status: {state}", flush=True)
                        if state == "complete":
                            print("[replayctl] Replay completed", flush=True)
                            print(f"[replayctl] Timing: workflow_replay_s={time.monotonic() - start:.1f}", flush=True)
                            return 0
                        if state in {"failed", "waiting_for_user", "stopped", "blocked", "missing_params"}:
                            print(f"[replayctl] Replay ended with state: {state}", flush=True)
                            print(f"[replayctl] Timing: workflow_replay_s={time.monotonic() - start:.1f}", flush=True)
                            return 2
                    elif data.get("type") == "agent_msg":
                        print(f"[replayctl] agent {data.get('role', 'message')}: {compact(data.get('content', ''))}", flush=True)

            print(f"[replayctl] Replay timed out after {timeout:.1f}s", flush=True)
            await ws.send_str(json.dumps({"type": "workflow_replay_stop"}))
            print(f"[replayctl] Timing: workflow_replay_s={time.monotonic() - start:.1f}", flush=True)
            return 2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9121)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--skip-step-id", action="append", default=[])
    args = parser.parse_args()
    return asyncio.run(replay(args.port, args.timeout, [str(v) for v in args.skip_step_id]))


if __name__ == "__main__":
    raise SystemExit(main())
