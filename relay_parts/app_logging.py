from . import runtime as rt
from . import file_staging as file_staging
from . import frontend_ws as frontend_ws
from . import cdp_proxy as cdp_proxy

# ── App ────────────────────────────────────────────────────────────────────────
async def serve_index(request: rt.web.Request) -> rt.web.FileResponse:
    return rt.web.FileResponse(rt.STATIC_DIR / "index.html")


def _cors_middleware_factory():
    @rt.web.middleware
    async def cors_middleware(request: rt.web.Request, handler):
        if request.method == "OPTIONS":
            resp = rt.web.Response(status=204)
        else:
            try:
                resp = await handler(request)
            except rt.web.HTTPException as exc:
                resp = exc
        resp.headers["Access-Control-Allow-Origin"] = request.headers.get("Origin", "*")
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = request.headers.get("Access-Control-Request-Headers", "Content-Type, Authorization")
        resp.headers["Access-Control-Allow-Credentials"] = "true"
        if isinstance(resp, rt.web.HTTPException):
            raise resp
        return resp
    return cors_middleware


def build_app() -> rt.web.Application:
    app = rt.web.Application(middlewares=[_cors_middleware_factory()])
    app.router.add_get("/ws",             frontend_ws.handle_frontend_ws)
    app.router.add_get("/",               serve_index)
    app.router.add_post("/upload",        file_staging.handle_upload)
    app.router.add_get("/workflow/current", file_staging.handle_workflow_current)
    app.router.add_post("/workflow/save", file_staging.handle_workflow_save)
    app.router.add_post("/workflow/upload", file_staging.handle_workflow_upload)
    app.router.add_get("/workflow/download/{filename}", file_staging.handle_workflow_download)
    app.router.add_get("/api/workflows", file_staging.handle_workflow_list)
    app.router.add_get("/api/workflows/{filename}/schema", file_staging.handle_workflow_schema)
    app.router.add_post("/api/workflows/{filename}/parameterize", file_staging.handle_workflow_parameterize)
    app.router.add_post("/api/replay/launch", file_staging.handle_replay_launch)
    app.router.add_get("/api/replay/status/{application_id}", file_staging.handle_replay_status)
    app.router.add_post("/api/replay/cancel/{application_id}", file_staging.handle_replay_cancel)
    app.router.add_post("/api/templates/deploy", file_staging.handle_template_deploy)
    app.router.add_get("/api/templates", file_staging.handle_template_list)
    app.router.add_get("/api/templates/{country}", file_staging.handle_template_get)
    app.router.add_get("/json",           cdp_proxy.handle_json)
    app.router.add_get("/json/",          cdp_proxy.handle_json)
    app.router.add_get("/json/{tail:.*}", cdp_proxy.handle_json)
    app.router.add_get("/devtools/{tail:.*}", cdp_proxy.handle_ws_proxy)
    return app


# ── Logging setup ──────────────────────────────────────────────────────────────
def _git_metadata() -> dict[str, object]:
    repo_dir = rt.APP_ROOT

    def run_git(*args: str) -> str:
        result = rt.subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            text=True,
            capture_output=True,
            timeout=2,
            check=True,
        )
        return result.stdout.strip()

    try:
        branch = run_git("branch", "--show-current") or "(detached)"
        commit = run_git("rev-parse", "--short", "HEAD")
        status_lines = [line for line in run_git("status", "--porcelain").splitlines() if line.strip()]
    except Exception as exc:
        return {"available": False, "error": str(exc)}

    return {
        "available": True,
        "branch": branch,
        "commit": commit,
        "dirty": bool(status_lines),
        "changed_files": len(status_lines),
    }


def setup_logging() -> rt.Path:
    rt.LOGS_DIR.mkdir(exist_ok=True)
    timestamp = rt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_file  = rt.LOGS_DIR / f"relay_{timestamp}.log"
    fmt = rt.logging.Formatter("%(asctime)s [%(name)s] %(levelname)s %(message)s")

    fh = rt.logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(rt.logging.DEBUG)
    fh.setFormatter(fmt)

    ch = rt.logging.StreamHandler()
    ch.setLevel(rt.logging.INFO)
    ch.setFormatter(fmt)

    wsh = rt._WsFrontendHandler()
    wsh.setLevel(rt.logging.DEBUG)
    wsh.setFormatter(fmt)

    root = rt.logging.getLogger()
    root.setLevel(rt.logging.DEBUG)
    root.addHandler(fh)
    root.addHandler(ch)
    root.addHandler(wsh)

    git_meta = _git_metadata()
    relay_log = rt.logging.getLogger("relay")
    if git_meta.get("available"):
        relay_log.info(
            "Codebase: branch=%s commit=%s dirty=%s changed_files=%s",
            git_meta["branch"],
            git_meta["commit"],
            git_meta["dirty"],
            git_meta["changed_files"],
        )
    else:
        relay_log.info("Codebase: git metadata unavailable: %s", git_meta.get("error"))

    return log_file
