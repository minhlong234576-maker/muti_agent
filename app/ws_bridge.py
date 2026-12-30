"""WebSocket bridge between UI clients and OfficeWorkflowEngine."""

from __future__ import annotations

import logging
import secrets

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from .core.events import (
    ChatMessageEvent,
    ConnectionTestResultEvent,
    CoreEvent,
    ErrorEvent,
    UiCommand,
)
from .core.llm import test_agent_connection
from .core.models import AGENT_PROFILES, ChatEntry
from .core.exporter import export_project_artifacts
from .core.storage import OfficeStorage
from .core.workflow import OfficeWorkflowEngine
from .security import is_allowed_host, is_allowed_origin

logger = logging.getLogger(__name__)

_UI_COMMAND_ADAPTER = TypeAdapter(UiCommand)
MAX_WS_PAYLOAD_BYTES = 256_000


class WebSocketManager:
    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast(self, event: CoreEvent) -> None:
        if not self._connections:
            return
        payload = event.model_dump_json()
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)

    async def send_personal(self, ws: WebSocket, event: CoreEvent) -> None:
        await ws.send_text(event.model_dump_json())


async def handle_ws_endpoint(
    ws: WebSocket,
    *,
    expected_token: str,
    manager: WebSocketManager,
    engine: OfficeWorkflowEngine,
    storage: OfficeStorage,
) -> None:
    origin = ws.headers.get("origin")
    host = ws.headers.get("host")
    token = ws.query_params.get("token", "")
    if not is_allowed_origin(origin) or not is_allowed_host(host):
        await ws.close(code=1008, reason="Forbidden origin or host")
        return
    if not secrets.compare_digest(token, expected_token):
        # Accept first so browser receives WebSocket close code 1008 instead of generic 1006/403
        await ws.accept()
        await ws.close(code=1008, reason="Expired or invalid session token")
        return

    await manager.connect(ws)
    try:
        snapshot = await engine.build_state_snapshot()
        await manager.send_personal(ws, snapshot)

        while True:
            raw = await ws.receive_text()
            if len(raw.encode("utf-8", errors="ignore")) > MAX_WS_PAYLOAD_BYTES:
                await manager.send_personal(
                    ws, ErrorEvent(message="WebSocket payload exceeds 256KB limit.", code="payload_too_large")
                )
                continue
            try:
                cmd = _UI_COMMAND_ADAPTER.validate_json(raw)
            except ValidationError as exc:
                await manager.send_personal(
                    ws, ErrorEvent(message=f"Invalid command payload: {exc}", code="validation_error")
                )
                continue

            await _dispatch_command(ws, cmd, manager, engine, storage)
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception as exc:
        logger.exception("WebSocket error: %s", exc)
        manager.disconnect(ws)


async def _dispatch_command(
    ws: WebSocket,
    cmd: UiCommand,
    manager: WebSocketManager,
    engine: OfficeWorkflowEngine,
    storage: OfficeStorage,
) -> None:
    try:
        if cmd.type == "start_project":
            await engine.start_project(
                name=cmd.name,
                project_type=cmd.project_type,
                auto_mode=cmd.auto_mode,
                max_project_tokens=cmd.max_project_tokens,
                workspace_dir=cmd.workspace_dir,
                project_brief=cmd.project_brief,
            )
            snapshot = await engine.build_state_snapshot()
            await manager.broadcast(snapshot)

        elif cmd.type == "resume_project":
            await engine.resume_project(cmd.project_id)
            snapshot = await engine.build_state_snapshot()
            await manager.broadcast(snapshot)

        elif cmd.type == "approve_step":
            await engine.approve_step(cmd.project_id)

        elif cmd.type == "request_rework":
            await engine.request_rework(cmd.note, cmd.project_id)

        elif cmd.type == "cancel_run":
            await engine.cancel_run()

        elif cmd.type == "send_user_message":
            latest = await storage.get_latest_project()
            if latest:
                entry = ChatEntry(project_id=latest.id, sender="User", color="#e2e8f0", text=cmd.text)
                await storage.add_chat_log(entry)
            await manager.broadcast(
                ChatMessageEvent(
                    project_id=latest.id if latest else None,
                    sender="User",
                    color="#e2e8f0",
                    text=cmd.text,
                )
            )

        elif cmd.type == "update_agent_config":
            await storage.save_agent_config(cmd.agent_id, cmd.config, cmd.api_key)
            profile = AGENT_PROFILES[cmd.agent_id]
            await manager.broadcast(
                ChatMessageEvent(
                    sender="System",
                    color="#94a3b8",
                    text=f"Updated config for {profile.name} ({cmd.config.provider.value}/{cmd.config.model}).",
                )
            )

        elif cmd.type == "test_agent_connection":
            cfg = await storage.get_agent_config(cmd.agent_id)
            key = storage.get_agent_api_key(cmd.agent_id)
            ok, msg = await test_agent_connection(cfg, api_key=key, client=engine.http_client)
            await manager.send_personal(
                ws, ConnectionTestResultEvent(agent_id=cmd.agent_id, ok=ok, message=msg)
            )

        elif cmd.type == "export_project":
            proj_id = cmd.project_id
            proj = await storage.get_project(proj_id) if proj_id else await storage.get_latest_project()
            if proj is None:
                await manager.send_personal(ws, ErrorEvent(message="No project found to export.", code="not_found"))
                return
            arts = await storage.get_artifacts(proj.id)
            env_vars = await storage.get_all_service_env_vars()
            export_path = export_project_artifacts(proj, arts, engine.export_root, cmd.target_dir, env_vars=env_vars)
            await manager.broadcast(
                ChatMessageEvent(
                    project_id=proj.id,
                    sender="System",
                    color="#2dd4bf",
                    text=f"Exported {len(arts)} artifacts to {export_path}",
                )
            )
    except Exception as exc:
        await manager.send_personal(ws, ErrorEvent(message=str(exc), code="command_error"))
