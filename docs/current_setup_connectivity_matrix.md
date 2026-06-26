# Autowser Current Setup Connectivity Matrix

Generated: 2026-05-19

Scope: active setup launched by `launch.sh`: Chromium on `:9222`, relay/admin service on `:9121`, and user-facing FastAPI app on `:9122`. `server.py` is treated as legacy because `launch.sh` no longer starts it.

## Nodes

| ID | Node | Role | Key code |
|---|---|---|---|
| N01 | `launch.sh` | Process supervisor and test controller | `launch.sh` |
| N02 | Headless Chromium | Browser target, external site renderer, CDP endpoint | `--remote-debugging-port=9222` |
| N03 | Relay aiohttp app | Admin UI, CDP proxy, replay engine, workflow/template API | `relay.py`, `relay_parts/app_logging.py` |
| N04 | Relay Playwright client | Direct CDP client for screencast, active-page binding, human/replay actions | `relay_parts/browser_session.py`, `relay_parts/replay_actions.py` |
| N05 | Admin browser UI | Operator console, browser frame viewer, mode/workflow controls | `public/index.html` |
| N06 | Browser-use agent | Autonomous agent that controls browser through relay CDP proxy | `relay_parts/agent.py` |
| N07 | Google Gemini via browser-use `ChatGoogle` | LLM for browser-use agent, fallback models, selector self-heal | `relay_parts/agent.py`, `relay_parts/replay_actions.py` |
| N08 | Relay persistence | Sessions, events, tabs, screencasts, templates, workflows, reports, uploads, logs | `relay_parts/persistence.py`, `relay_parts/file_staging.py` |
| N09 | User-facing FastAPI app | Visa application lifecycle, file upload, extraction, replay submission | `user_app/main.py`, `user_app/routes/applications.py` |
| N10 | User-facing browser UI | Applicant dashboard/review/status SPA | `user_app/public/app.js` |
| N11 | User app persistence | Application DB and uploaded passport/photo files | `user_app/db.py` |
| N12 | Google Gemini via `google-genai` | Passport image extraction | `user_app/extractor.py` |
| N13 | External target website | Form/site being automated | Runtime pages in Chromium |
| N14 | Legacy remote desktop server | Older bridge not launched by current supervisor | `server.py` |

## Adjacency Matrix

Cell values are connection IDs from the edge inventory below.

| From \ To | N01 | N02 | N03 | N04 | N05 | N06 | N07 | N08 | N09 | N10 | N11 | N12 | N13 | N14 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| N01 launch | - | C01 | C02 | - | - | - | - | C04 | C03 | - | - | - | - | - |
| N02 Chromium | - | - | C10 | C08 | - | - | - | - | - | - | - | - | C22 | - |
| N03 Relay app | - | C10 | - | C07 | C05,C16 | C11,C14 | - | C15 | - | - | - | - | - | - |
| N04 Relay Playwright | - | C07,C08,C13 | - | - | - | - | - | - | - | - | - | - | C22 | - |
| N05 Admin UI | - | - | C06,C16 | - | - | - | - | - | - | - | - | - | - | - |
| N06 Browser-use | - | - | C09 | - | - | - | C12 | - | - | - | - | - | C22 | - |
| N07 Gemini browser-use | - | - | - | - | - | C12 | - | - | - | - | - | - | - | - |
| N08 Relay persistence | - | - | C15 | - | - | - | - | - | - | - | - | - | - | - |
| N09 User app | - | - | C19 | - | - | - | - | - | - | C17 | C20 | C21 | - | - |
| N10 User UI | - | - | C18 | - | - | - | - | - | C17 | - | - | - | - | - |
| N11 User persistence | - | - | - | - | - | - | - | - | C20 | - | - | - | - | - |
| N12 Gemini extractor | - | - | - | - | - | - | - | - | C21 | - | - | - | - | - |
| N13 Target site | - | C22 | - | - | - | - | - | - | - | - | - | - | - | - |
| N14 Legacy server | - | - | C23 | - | C24 | - | - | - | - | - | - | - | - | - |

## Edge Inventory

| ID | Source | Target | Channel | Port/path | Payload/control | Notes and source |
|---|---|---|---|---|---|---|
| C01 | `launch.sh` | Chromium | Process + CDP HTTP/WS endpoint | `:9222` | Starts headless browser with `--remote-debugging-port=9222` | `launch.sh` |
| C02 | `launch.sh` | Relay app | Process | `relay.py`, `:9121` | Optional `--workflow`, repeated `--file` staging args | `launch.sh`, `relay_parts/main.py` |
| C03 | `launch.sh` | User app | Process | `uvicorn user_app.main:app`, `:9122` | Starts applicant-facing FastAPI service unless `--no-user-app` | `launch.sh` |
| C04 | `launch.sh` | Relay filesystem | Shell file staging | prompt absolute paths, CLI `--file` | Auto-discovers upload files from prompt in test mode | `launch.sh` |
| C05 | Relay app | Admin UI | WebSocket server push | `/ws` | Frames, logs, mode, session, staged files, workflow status, selector highlights | `relay_parts/frontend_ws.py`, `public/index.html` |
| C06 | Admin UI | Relay app | WebSocket client commands | `/ws` | Human mouse/key/nav, mode switches, agent tasks, record/replay controls, settings | `public/index.html`, `relay_parts/frontend_ws.py` |
| C07 | Relay Playwright client | Chromium | Playwright CDP connect | `http://localhost:9222` | Direct `connect_over_cdp` for the relay's own page/session control | `relay_parts/browser_session.py` |
| C08 | Relay Playwright client | Chromium | Page CDP session | `Page.startScreencast`, `Input.*`, lifecycle | Screencast frames, human input dispatch, replay CDP fallback, lifecycle events | `relay_parts/browser_session.py`, `relay_parts/human_input.py`, `relay_parts/replay_actions.py` |
| C09 | Browser-use agent | Relay app | CDP HTTP discovery + WebSocket | `http://localhost:9121/json`, `/devtools/*` | Browser-use `BrowserSession(cdp_url=http://localhost:9121)` | `relay_parts/agent.py`, `relay_parts/cdp_proxy.py` |
| C10 | Relay CDP proxy | Chromium | CDP HTTP proxy + WS relay | Relay `/json*` and `/devtools/*` to Chromium `:9222` | Rewrites `webSocketDebuggerUrl`; filters targets to active Autowser session | `relay_parts/cdp_proxy.py` |
| C11 | Relay CDP proxy | Relay control state | In-process gate | `_mode`, `_agent_cdp_allowed` | Holds browser-use CDP commands while human mode is active, then resumes | `relay_parts/agent.py`, `relay_parts/cdp_proxy.py` |
| C12 | Browser-use agent | Gemini `ChatGoogle` | LLM API | `AGENT_MODELS`, default `gemini-2.5-flash,gemini-2.0-flash` | Main agent reasoning, vision, fallback model retry, LLM selector self-heal | `relay_parts/runtime.py`, `relay_parts/agent.py`, `relay_parts/replay_actions.py` |
| C13 | Replay engine | Chromium | Playwright actions + CDP fallback | Locators, keyboard, mouse, `set_input_files`, CDP typing | Deterministic workflow replay dispatch | `relay_parts/replay_runner.py`, `relay_parts/replay_actions.py` |
| C14 | Replay engine | Browser-use agent | In-process recovery handoff | `_run_replay_recovery()` -> `_run_agent()` | On validation failure, calls an agent to recover the failed step only | `relay_parts/replay_runner.py`, `relay_parts/replay_actions.py` |
| C15 | Relay app | Relay persistence | SQLite + files | `sessions.sqlite3`, `workflows/`, `reports/`, `uploads/`, `logs/` | Session/event ledger, templates, workflow JSON, evidence frames/videos, staged files | `relay_parts/persistence.py`, `relay_parts/file_staging.py`, `relay_parts/agent.py` |
| C16 | Relay app | Admin UI | HTTP static + REST | `/`, `/upload`, `/workflow/*`, `/api/workflows/*`, `/api/templates/*`, `/api/replay/*` | Admin shell, workflow storage, template registry, replay launch/status/cancel | `relay_parts/app_logging.py`, `relay_parts/file_staging.py` |
| C17 | User app | User UI | HTTP static + REST | `:9122`, `/api/applications/*` | Application dashboard, upload, extraction, review, submit, cancel/status | `user_app/main.py`, `user_app/routes/applications.py`, `user_app/public/app.js` |
| C18 | User UI | Relay app | Cross-port browser fetch | `http://<host>:9121/api/templates*` | Applicant UI reads country templates directly from relay | `user_app/public/app.js` |
| C19 | User app | Relay app | Server-side HTTP client | `AUTOWSER_RELAY_URL`, default `http://127.0.0.1:9121` | Template fetch, replay launch, status poll, cancel | `user_app/relay_client.py`, `user_app/routes/applications.py` |
| C20 | User app | User persistence | SQLite + files | `user_app/user_app.db`, `user_app/uploads/` | Application state and uploaded passport/photo storage | `user_app/db.py`, `user_app/routes/applications.py` |
| C21 | User app extractor | Gemini `google-genai` | LLM/vision API | model `gemini-2.5-flash` | Passport image to template placeholder JSON extraction | `user_app/extractor.py` |
| C22 | Chromium | External target website | Browser navigation/network | `https://...` | Form rendering and site interaction; relay/agent only act through browser | `relay_parts/replay_actions.py`, prompts |
| C23 | Legacy server | Relay app | Playwright CDP | `http://localhost:9121` | Older remote desktop bridge connects through relay, but inactive in launch path | `server.py` |
| C24 | Legacy server | Admin UI | WebSocket/static | historical `:8080` | Older screencast/input bridge, superseded by relay-integrated admin UI | `server.py` |

## Fallback And Guard Matrix

| Area | Primary path | Fallback/guard path | Terminal state |
|---|---|---|---|
| Agent model | `ChatGoogle(model=AGENT_MODELS[0])` | On transient LLM/parser/server errors, retry next model from `AGENT_MODELS`; CDP/AX tree errors get up to 2 page-settle retries first | Agent error, no LLM, max steps, waiting for user, or success |
| Agent CDP access | Browser-use sends CDP commands through relay proxy | In human mode, proxy waits on `_agent_cdp_allowed`; target commands are filtered to active session targets | Blocked target gets CDP error `Target belongs to another Autowser session` |
| Selector replay | Semantic locators, primary selector, recorded fallback selectors | Coordinate capture with fingerprint; then Gemini self-heal selector with uniqueness/fingerprint guards | `ReplayError` if ambiguous or missing |
| Fill replay | Playwright `Locator.fill()` | Focus via CDP, clear via `Runtime.callFunctionOn`, type through `Input.dispatchKeyEvent`, fire framework events, read value back | `ReplayError` if value does not persist |
| Upload replay | Resolve file input and call Playwright `set_input_files()` | Widget context disambiguation only; LLM recovery is deliberately skipped for uploads | User/re-recording required if input cannot be resolved |
| Replay action failure | Deterministic action + validation | Detect challenge, recover blank/partial page, dismiss overlay, retry action, then LLM recovery agent for non-upload steps | Waiting for user, failed, paused/resumable, or complete |
| Workflow start URL | Replay starts from current page when matching | Navigate to `start_url` unless first workflow step already navigates there; blank navigation retries up to 3 times | Failure after repeated blank navigation |
| User-app extraction | Gemini passport extraction against deployed template schema | Returns parse errors as `_error`; FastAPI marks app failed on runtime/config errors | User sees failed/extraction error |
| Frontend availability | Admin UI opens `/ws` | Browser reconnects WebSocket every 3 seconds on close | Disconnected UI until relay is back |

## Notes

- The relay is intentionally both a direct CDP client and a CDP proxy. Direct CDP is for Autowser-owned screencast/human/replay control; proxied CDP is for browser-use so the relay can gate, filter, inspect, and record commands.
- There are two Gemini integration surfaces: browser-use `ChatGoogle` for automation/recovery, and `google-genai` for passport extraction.
- The active user app has no WebSocket of its own. It polls `GET /api/applications/{id}`, and the user app fetches relay status server-side.
- `integration.md` was open in the IDE context but was not present in this workspace during this pass.
