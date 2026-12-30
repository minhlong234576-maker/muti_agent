"""Protected REST API routes (all require X-Session-Token + local Origin)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .core.exporter import export_project_artifacts
from .core.llm import test_agent_connection
from .core.models import (
    AGENT_PROFILES,
    AgentConfigUpdate,
    AgentConfigView,
    AgentId,
    NotificationConfig,
    NotificationConfigUpdate,
    ServiceApiTestRequest,
)
from .core.service_tester import test_service_api_binding
from .core.skills import (
    MCP_REGISTRY,
    PLUGIN_REGISTRY,
    SKILL_REGISTRY,
    get_mcps_for_agent,
    get_skills_for_agent,
)
from .core.workspace import pick_folder_subprocess, scan_workspace_summary, validate_workspace_dir
from .security import verify_api_session

router = APIRouter(prefix="/api", dependencies=[Depends(verify_api_session)])
_browse_lock = asyncio.Lock()


class WorkspaceInspectRequest(BaseModel):
    workspace_dir: str = ""


@router.get("/agents", response_model=list[AgentConfigView])
async def list_agents(request: Request) -> list[AgentConfigView]:
    storage = request.app.state.storage
    views: list[AgentConfigView] = []
    for aid, profile in AGENT_PROFILES.items():
        cfg = await storage.get_agent_config(aid)
        views.append(
            AgentConfigView(
                profile=profile,
                config=cfg,
                has_api_key=storage.has_agent_api_key(aid),
                service_apis_has_secret=storage.get_service_apis_has_secret(aid, cfg),
                secret_storage_mode=storage.secrets.mode,
            )
        )
    return views


@router.put("/agents/{agent_id}", response_model=AgentConfigView)
async def update_agent(agent_id: AgentId, payload: AgentConfigUpdate, request: Request) -> AgentConfigView:
    storage = request.app.state.storage
    await storage.save_agent_config(
        agent_id,
        payload.config,
        payload.api_key,
        payload.service_api_secrets,
    )
    updated_cfg = await storage.get_agent_config(agent_id)
    return AgentConfigView(
        profile=AGENT_PROFILES[agent_id],
        config=updated_cfg,
        has_api_key=storage.has_agent_api_key(agent_id),
        service_apis_has_secret=storage.get_service_apis_has_secret(agent_id, updated_cfg),
        secret_storage_mode=storage.secrets.mode,
    )


@router.post("/agents/{agent_id}/test-service")
async def test_agent_service_api(
    agent_id: AgentId, payload: ServiceApiTestRequest, request: Request
) -> dict:
    storage = request.app.state.storage
    http_client = request.app.state.http_client
    secret = payload.api_secret or storage.get_service_api_secret(agent_id, payload.binding.id)
    ok, message = await test_service_api_binding(payload.binding, secret=secret, client=http_client)
    return {"agent_id": agent_id.value, "binding_id": payload.binding.id, "ok": ok, "message": message}


@router.post("/agents/{agent_id}/test")
async def test_agent(agent_id: AgentId, request: Request) -> dict:
    storage = request.app.state.storage
    http_client = request.app.state.http_client
    cfg = await storage.get_agent_config(agent_id)
    api_key = storage.get_agent_api_key(agent_id)
    ok, message = await test_agent_connection(cfg, api_key=api_key, client=http_client)
    return {"agent_id": agent_id.value, "ok": ok, "message": message}


@router.get("/agents/export-config")
async def export_agents_config(request: Request) -> dict:
    storage = request.app.state.storage
    return await storage.export_configs_safe()


@router.get("/skills")
async def list_skills() -> dict:
    return {
        "all": [s.model_dump() for s in SKILL_REGISTRY.values()],
        "by_agent": {
            aid.value: [s.model_dump() for s in get_skills_for_agent(aid)] for aid in AgentId
        },
        "mcps": [m.model_dump() for m in MCP_REGISTRY.values()],
        "mcps_by_agent": {
            aid.value: [m.model_dump() for m in get_mcps_for_agent(aid)] for aid in AgentId
        },
        "plugins": [p.model_dump() for p in PLUGIN_REGISTRY.values()],
    }


@router.get("/notifications")
async def get_notifications(request: Request) -> dict:
    storage = request.app.state.storage
    cfg = await storage.get_notification_config()
    return {
        "config": cfg.model_dump(),
        "has_telegram_bot_token": storage.secrets.has_secret("telegram_bot_token"),
        "has_callmebot_user": storage.secrets.has_secret("callmebot_user"),
        "secret_storage_mode": storage.secrets.mode,
    }


@router.put("/notifications")
async def update_notifications(payload: NotificationConfigUpdate, request: Request) -> dict:
    storage = request.app.state.storage
    await storage.save_notification_config(
        payload.config,
        telegram_bot_token=payload.telegram_bot_token,
        callmebot_user=payload.callmebot_user,
    )
    return {
        "config": payload.config.model_dump(),
        "has_telegram_bot_token": storage.secrets.has_secret("telegram_bot_token"),
        "has_callmebot_user": storage.secrets.has_secret("callmebot_user"),
        "secret_storage_mode": storage.secrets.mode,
    }


@router.post("/notifications/test")
async def test_notifications(request: Request) -> dict:
    storage = request.app.state.storage
    notifier = request.app.state.notifier
    cfg: NotificationConfig = await storage.get_notification_config()
    results: dict[str, object] = {}

    if cfg.telegram_enabled:
        ok, msg = await notifier.send_telegram_message(
            cfg.telegram_chat_id, "✅ Agent Office connection test successful."
        )
        results["telegram"] = {"ok": ok, "message": msg}
    if cfg.enable_voice_call:
        ok, msg = await notifier.trigger_voice_call(lang=cfg.callmebot_lang, status_label="test")
        results["voice_call"] = {"ok": ok, "message": msg}
    if not results:
        results["info"] = "Both Telegram Bot and CallMeBot Voice Call are currently disabled."
    return results


@router.get("/projects")
async def list_projects(request: Request) -> list[dict]:
    storage = request.app.state.storage
    projects = await storage.list_projects()
    return [p.model_dump() for p in projects]


@router.get("/projects/{project_id}")
async def get_project_detail(project_id: str, request: Request) -> dict:
    storage = request.app.state.storage
    engine = request.app.state.engine
    proj = await storage.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Project not found")
    artifacts = await storage.get_artifacts(project_id)
    chats = await storage.get_chat_logs(project_id)
    steps = engine.build_steps_for_project(proj, artifacts)
    return {
        "project": proj.model_dump(),
        "steps": [s.model_dump() for s in steps],
        "artifacts": [a.model_dump() for a in artifacts],
        "chat_logs": [c.model_dump() for c in chats],
    }


@router.get("/projects/{project_id}/graph")
async def get_project_graph(project_id: str, request: Request) -> dict:
    storage = request.app.state.storage
    proj = await storage.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Project not found")
    stats = await storage.get_graph_stats(project_id)
    nodes = await storage.get_graph_nodes(project_id)
    edges = await storage.get_graph_edges(project_id)
    return {"project_id": project_id, "stats": stats, "nodes": nodes, "edges": edges}


@router.post("/projects/{project_id}/resume")
async def resume_project(project_id: str, request: Request) -> dict:
    engine = request.app.state.engine
    try:
        proj = await engine.resume_project(project_id)
        return proj.model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/projects/{project_id}/export")
async def export_project(project_id: str, request: Request, target_dir: str | None = None) -> dict:
    storage = request.app.state.storage
    engine = request.app.state.engine
    proj = await storage.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Project not found")
    artifacts = await storage.get_artifacts(project_id)
    env_vars = await storage.get_all_service_env_vars()
    try:
        out_path = export_project_artifacts(proj, artifacts, engine.export_root, target_dir, env_vars=env_vars)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"project_id": project_id, "export_path": str(out_path), "files": len(artifacts)}


@router.post("/workspace/browse")
async def browse_workspace_folder() -> dict:
    if _browse_lock.locked():
        raise HTTPException(status_code=409, detail="Folder picker dialog is already open.")
    async with _browse_lock:
        try:
            selected = await pick_folder_subprocess(timeout_seconds=120)
        except TimeoutError as exc:
            raise HTTPException(status_code=408, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"path": selected or ""}


@router.post("/workspace/inspect")
async def inspect_workspace_folder(payload: WorkspaceInspectRequest) -> dict:
    if not payload.workspace_dir.strip():
        return {"valid": True, "path": "", "summary": "", "error": None}
    try:
        ws_path = validate_workspace_dir(payload.workspace_dir)
        summary = await asyncio.to_thread(scan_workspace_summary, ws_path)
        return {"valid": True, "path": str(ws_path), "summary": summary, "error": None}
    except ValueError as exc:
        return {"valid": False, "path": payload.workspace_dir, "summary": "", "error": str(exc)}
