"""FastAPI application entrypoint with lifespan, CSWSH protection, and static UI serving."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api_routes import router as api_router
from .core.notifier import TelegramNotifier
from .core.storage import OfficeStorage, SecretStore
from .core.workflow import OfficeWorkflowEngine
from .security import generate_session_token, install_log_redaction, is_allowed_host
from .ws_bridge import WebSocketManager, handle_ws_endpoint

load_dotenv()

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def create_app(
    *,
    db_path: str | Path | None = None,
    export_root: str | Path | None = None,
    use_keyring: bool = True,
    session_token: str | None = None,
) -> FastAPI:
    resolved_db = db_path or os.getenv("DB_PATH", "./agent_office.db")
    resolved_export = export_root or os.getenv("EXPORT_ROOT", "./exports")
    token = session_token or generate_session_token()

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        install_log_redaction()
        secrets = SecretStore(use_keyring=use_keyring)
        storage = OfficeStorage(db_path=resolved_db, secret_store=secrets)
        await storage.connect()
        await storage.recover_interrupted_projects()

        http_client = httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0))
        ws_manager = WebSocketManager()
        notifier = TelegramNotifier(secrets=secrets, client=http_client)
        engine = OfficeWorkflowEngine(
            storage=storage,
            emit=ws_manager.broadcast,
            notifier=notifier,
            http_client=http_client,
            export_root=resolved_export,
        )

        app_instance.state.session_token = token
        app_instance.state.storage = storage
        app_instance.state.http_client = http_client
        app_instance.state.ws_manager = ws_manager
        app_instance.state.notifier = notifier
        app_instance.state.engine = engine

        try:
            yield
        finally:
            await engine.cancel_run()
            await http_client.aclose()
            await storage.close()

    app_instance = FastAPI(title="Agent Office 2.5D", version="0.1.0", lifespan=lifespan)
    app_instance.state.session_token = token
    app_instance.include_router(api_router)

    if UI_DIR.exists():
        app_instance.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

    @app_instance.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(status_code=204)

    @app_instance.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        if not is_allowed_host(request.headers.get("host")):
            return HTMLResponse("Forbidden host", status_code=403)
        index_file = UI_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse("<h1>Agent Office UI not found</h1>", status_code=404)
        html = index_file.read_text(encoding="utf-8")
        rendered = html.replace("__SESSION_TOKEN__", app_instance.state.session_token)
        return HTMLResponse(
            content=rendered,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'self'; img-src 'self' data:; "
                    "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                    "connect-src 'self' ws: wss:; frame-ancestors 'none'"
                ),
            },
        )

    @app_instance.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await handle_ws_endpoint(
            ws,
            expected_token=app_instance.state.session_token,
            manager=app_instance.state.ws_manager,
            engine=app_instance.state.engine,
            storage=app_instance.state.storage,
        )

    return app_instance


app = create_app()
