from . import runtime as rt
from . import persistence as persistence
from . import workflow_building as workflow_building
from . import browser_session as browser_session
from . import app_logging as app_logging

# ── Main ──────────────────────────────────────────────────────────────────────
def parse_cli_args():
    return workflow_building._parse_cli_args()


async def main():
    persistence.init_db()
    rt.UPLOAD_DIR.mkdir(exist_ok=True)
    rt.WORKFLOWS_DIR.mkdir(exist_ok=True)
    rt.REPORTS_DIR.mkdir(exist_ok=True)
    (rt.APP_ROOT / "prompts").mkdir(exist_ok=True)
    try:
        test_path = rt.WORKFLOWS_DIR / ".write-test"
        test_path.write_text("ok", encoding="utf-8")
        test_path.unlink()
    except Exception as e:
        rt.log.error("Workflow directory is not writable: %s", e)
    rt._agent_cdp_allowed = rt.asyncio.Event()
    if rt._mode == "browser_use":
        rt._agent_cdp_allowed.set()
    log_file = app_logging.setup_logging()
    rt.log.info("CDP relay starting on :%d", rt.RELAY_PORT)
    rt.log.info("Log file: %s", log_file)
    for upload_file in (rt._cli_args.upload_files if rt._cli_args else []):
        staged = workflow_building._stage_cli_upload_file(upload_file)
        rt.log.info("Staged CLI upload file: %s", staged)
    workflow_path = (rt._cli_args.workflow or rt._cli_args.workflow_path) if rt._cli_args else ""
    if workflow_path:
        rt._loaded_workflow = workflow_building._load_workflow_from_path(workflow_path)
        rewrites = workflow_building._rewrite_workflow_upload_paths_from_staged(rt._loaded_workflow)
        rt.log.info("Loaded workflow from CLI: %s (%d steps)", workflow_path, len(rt._loaded_workflow.get("steps", [])))
        if rewrites:
            rt.log.info("Rewrote %d workflow upload path(s) from CLI staged files", rewrites)

    await browser_session.start_playwright()

    app = app_logging.build_app()
    runner = rt.web.AppRunner(app)
    await runner.setup()
    site = rt.web.TCPSite(runner, "0.0.0.0", rt.RELAY_PORT)
    await site.start()
    rt.log.info("Serving on http://localhost:%d", rt.RELAY_PORT)

    try:
        await rt.asyncio.Event().wait()
    finally:
        if rt._playwright_inst:
            await rt._playwright_inst.stop()
        await runner.cleanup()


if __name__ == "__main__":
    rt._cli_args = parse_cli_args()
    rt.asyncio.run(main())
