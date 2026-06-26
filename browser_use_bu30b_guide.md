# bu-30b-a3b-preview — Deployment & API Integration Guide

## What This Is

The `browser-use/bu-30b-a3b-preview` model runs on **Darvin** (192.168.1.8) via llama-server.
It is a 30B Mixture-of-Experts vision-language model (Qwen3-VL base), currently loaded as
**Q6_K** (24 GB). Attention layers run on the RTX GPU; MoE expert weights are CPU-offloaded.

The server exposes an **OpenAI-compatible REST API** on port 8000. Any client that speaks to
OpenAI's `/v1/chat/completions` endpoint works here with a `base_url` swap — no API key needed.

---

## 1. Managing the Server (darvin.sh)

`darvin.sh` is the single tool for all Darvin operations.

```bash
# Check if Darvin is reachable
bash /sdcard/Download/darvin.sh "echo ok"

# Wake Darvin from sleep
bash /sdcard/Download/darvin.sh wake

# Start (or restart) the inference server
bash /sdcard/Download/darvin.sh "pkill -f llama-server; nohup bash /tmp/run_llama_server.sh > /tmp/llama_server.log 2>&1 &"

# Check server health
bash /sdcard/Download/darvin.sh "curl -s http://localhost:8000/health"

# Tail the server log
bash /sdcard/Download/darvin.sh "tail -f /tmp/llama_server.log"

# Shut down Darvin
bash /sdcard/Download/darvin.sh shutdown
```

Wait for this line in the log before sending requests:
```
srv  load_model: loaded multimodal model
```

### Server config (`/tmp/run_llama_server.sh`)

| Flag | Value | Meaning |
|------|-------|---------|
| `--model` | `Q6_K.gguf` | 24 GB, 6-bit quantization |
| `--mmproj` | `mmproj-bu-30b-f16.gguf` | Vision projector (required for image input) |
| `--n-gpu-layers` | 48 | All attention layers on GPU |
| `--ctx-size` | 65536 | 65k token context window |
| `-ctk q8_0 -ctv q8_0` | — | Near-lossless KV cache quantization |
| `-ot "ffn_.*_exps=CPU"` | — | MoE expert weights stay in CPU RAM |
| `--port` | 8000 | Exposed on all interfaces |

---

## 2. API Endpoints

Base URL (from Darvin itself or LAN): `http://192.168.1.8:8000`

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Returns `{"status":"ok"}` when ready |
| `/v1/chat/completions` | POST | OpenAI-compatible chat |
| `/v1/completions` | POST | Raw text completion |
| `/props` | GET | Server properties and model info |
| `/slots` | GET | Active slot status |

---

## 3. API Integration

### 3.1 curl (quick test)

```bash
curl http://192.168.1.8:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "bu-30b",
    "messages": [{"role": "user", "content": "What is 2+2?"}],
    "temperature": 0.6,
    "max_tokens": 256
  }'
```

### 3.2 Python — `openai` library

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://192.168.1.8:8000/v1",
    api_key="dummy",
)

response = client.chat.completions.create(
    model="bu-30b",
    messages=[{"role": "user", "content": "Summarize the plot of Dune."}],
    temperature=0.6,
    top_p=0.95,
    max_tokens=512,
)
print(response.choices[0].message.content)
```

### 3.3 Python — streaming

```python
stream = client.chat.completions.create(
    model="bu-30b",
    messages=[{"role": "user", "content": "Write a haiku about servers."}],
    temperature=0.6,
    max_tokens=128,
    stream=True,
)
for chunk in stream:
    delta = chunk.choices[0].delta.content
    if delta:
        print(delta, end="", flush=True)
print()
```

### 3.4 Python — vision (image input)

The model is multimodal. Pass images as base64 or URL:

```python
import base64

with open("screenshot.png", "rb") as f:
    img_b64 = base64.b64encode(f.read()).decode()

response = client.chat.completions.create(
    model="bu-30b",
    messages=[{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
            {"type": "text", "text": "What is shown in this screenshot?"},
        ]
    }],
    max_tokens=512,
)
print(response.choices[0].message.content)
```

### 3.5 LangChain

```python
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage

llm = ChatOpenAI(
    base_url="http://192.168.1.8:8000/v1",
    api_key="dummy",
    model="bu-30b",
    temperature=0.6,
    top_p=0.95,
    max_tokens=512,
)

response = llm.invoke([HumanMessage(content="Hello, how are you?")])
print(response.content)
```

### 3.6 Accessing from outside the LAN

Set up an SSH tunnel through Oracle first:

```bash
ssh -i /sdcard/Download/ssh-key-2026-02-14.key \
    -L 8000:192.168.1.8:8000 ubuntu@140.245.219.255 \
    "ssh -p 2222 -L 8000:192.168.1.8:8000 eve@localhost -N"
```

Then replace `192.168.1.8` with `localhost` in all code above.

---

## 4. browser-use Integration

This section is for running an AI agent that autonomously controls a browser.

### 4.1 Environment

```bash
/home/t_hansda/browser_use/.venv/bin/python your_script.py
```

### 4.2 Required monkey-patch

The bu-30b model outputs Qwen3 native `<tool_call>` XML format, which browser-use cannot
parse. The patch below **must** be applied before creating any Agent or LLM object.

```python
import asyncio
import json
import os
import re

os.environ["OPENAI_API_KEY"] = "dummy"
os.environ["ANONYMIZED_TELEMETRY"] = "false"

from browser_use import Agent, Browser, BrowserConfig
import browser_use.agent.message_manager.utils as bu_utils
import browser_use.agent.service as bu_service
from langchain_openai import ChatOpenAI


# ── Monkey-patch (do not modify) ────────────────────────────────────────────

def _extract_balanced_json(content: str, key: str = None) -> dict | None:
    if key:
        m = re.search(rf'"{key}"\s*:\s*\{{', content)
        if not m:
            return None
        start = m.end() - 1
    else:
        start = content.find('{')
        if start == -1:
            return None
    depth = 0
    in_str = False
    esc = False
    for i, c in enumerate(content[start:], start):
        if esc:
            esc = False
            continue
        if c == '\\' and in_str:
            esc = True
            continue
        if c == '"' and not esc:
            in_str = not in_str
            continue
        if in_str:
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(content[start:i + 1])
                except json.JSONDecodeError:
                    return None
    candidate = content[start:] + '}' * depth
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


_orig_extract = bu_utils.extract_json_from_model_output
_ACTION_TRANSLATIONS = {'navigate': 'go_to_url'}


def _fix_agent_output(d: dict) -> dict:
    if 'done' in d and 'current_state' not in d and 'action' not in d:
        return {
            'current_state': {
                'evaluation_previous_goal': 'Task completed',
                'memory': '',
                'next_goal': 'done',
            },
            'action': [{'done': d['done']}],
        }
    if 'action' not in d and 'current_state' in d:
        cs = d.get('current_state', {})
        if isinstance(cs, dict) and 'action' in cs:
            d = dict(d)
            d['current_state'] = dict(cs)
            d['action'] = d['current_state'].pop('action')
    if 'action' in d and isinstance(d['action'], list):
        translated = []
        for item in d['action']:
            if isinstance(item, dict):
                item = {_ACTION_TRANSLATIONS.get(k, k): v for k, v in item.items()}
            translated.append(item)
        d = dict(d)
        d['action'] = translated
    return d


def _patched_extract(content: str) -> dict:
    content = content.strip()
    if '<tool_call>' in content:
        content = re.sub(r'<tool_call>\s*', '', content)
        content = re.sub(r'\s*</tool_call>', '', content)
        content = content.strip()

    def _try_extract(c: str) -> dict | None:
        if '"arguments"' in c:
            args = _extract_balanced_json(c, key='arguments')
            if args is not None:
                return _fix_agent_output(args)
        result = _extract_balanced_json(c)
        if result is not None:
            return _fix_agent_output(result)
        return None

    out = _try_extract(content)
    if out is not None:
        return out
    if re.search(r'\}{3,}\]', content):
        repaired = re.sub(r'\}{3,}\]', '}}]', content)
        out = _try_extract(repaired)
        if out is not None:
            return out
    return _orig_extract(content)


bu_utils.extract_json_from_model_output = _patched_extract
bu_service.extract_json_from_model_output = _patched_extract

# ── End monkey-patch ─────────────────────────────────────────────────────────


llm = ChatOpenAI(
    base_url="http://192.168.1.8:8000/v1",
    api_key="dummy",
    model="browser-use/bu-30b-a3b-preview",
    temperature=0.6,
    top_p=0.95,
    max_tokens=1024,
)


async def main():
    browser = Browser(config=BrowserConfig(headless=True))
    agent = Agent(
        task="YOUR TASK HERE",   # <-- change this
        llm=llm,
        browser=browser,
        enable_memory=False,
        tool_calling_method="raw",
    )
    result = await agent.run(max_steps=10)
    print(result.final_result())


asyncio.run(main())
```

### 4.3 Agent configuration reference

| Parameter | Value | Notes |
|-----------|-------|-------|
| `tool_calling_method` | `"raw"` | Required — model uses Qwen3 JSON, not OpenAI tool schemas |
| `enable_memory` | `False` | mem0 requires a real OpenAI key |
| `max_steps` | 10–20 | Simple tasks need 2–5 |
| `headless` | `True` | No display on Darvin |

### 4.4 Available browser actions

| Action | What it does |
|--------|-------------|
| `go_to_url` | Navigate to a URL |
| `search_google` | Search Google |
| `click_element_by_index` | Click a page element by index |
| `input_text` | Type text into a field |
| `extract_content` | Extract specific content from the page |
| `scroll_down` / `scroll_up` | Scroll |
| `go_back` | Browser back |
| `open_tab` / `close_tab` | Tab management |
| `done` | Finish and return result |

---

## 5. Performance Reference

| Quantization | Model size | Gen TPS (small ctx) | Gen TPS (browser-use ctx ~8k) | Avg task time |
|---|---|---|---|---|
| IQ4_XS | 16 GB | ~24 tok/s | ~7–8 tok/s | ~48 s |
| Q6_K | 24 GB | ~24 tok/s | ~5–7 tok/s | ~63 s |

- TPS is bottlenecked by **CPU memory bandwidth** reading MoE expert weights — not context length or GPU.
- KV cache at q8_0 is near-lossless; the 65k context window uses only 4.5 GB of VRAM.
- Upgrading to DDR5 or a multi-channel CPU (Threadripper/EPYC) would directly increase TPS.

---

## 6. Known Issues

- **`RuntimeError: Event loop is closed`** at script exit — harmless asyncio cleanup noise.
- **Headless warning** — most sites work fine; Cloudflare-protected sites may block.
- **Context grows each step** — browser-use accumulates screenshots; 20+ step tasks slow down noticeably.
- **`bu-30b-mmproj-F16.gguf` is 0 bytes** — use `mmproj-bu-30b-f16.gguf` (1.1 GB), not the zero-byte file.
- The monkey-patch must be applied **before** any `from browser_use import ...` call is executed.
