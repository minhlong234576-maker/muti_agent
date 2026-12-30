import json
import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.events import CoreEvent
from app.core.models import AgentApiConfig, AgentId, ServiceApiBinding, ServiceApiKind
from app.core.service_tester import test_service_api_binding
from app.core.storage import OfficeStorage, SecretStore
from app.core.workflow import OfficeWorkflowEngine
from app.main import create_app


@pytest.mark.asyncio
async def test_service_api_secret_not_in_sqlite_or_safe_export(tmp_path):
    db_file = tmp_path / "svc.db"
    storage = OfficeStorage(db_path=db_file, secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    try:
        binding = ServiceApiBinding(
            id="svc_sb",
            name="Supabase",
            kind=ServiceApiKind.SUPABASE,
            base_url="https://demo.supabase.co",
            auth_header="Authorization",
            env_var_name="supabase-service key",
            spec_notes="Use /rest/v1/tasks",
        )
        assert binding.env_var_name == "SUPABASE_SERVICE_KEY"

        cfg = AgentApiConfig(service_apis=[binding])
        await storage.save_agent_config(
            AgentId.BE,
            cfg,
            service_api_secrets={"svc_sb": "sb_secret_token_999"},
        )

        loaded = await storage.get_agent_config(AgentId.BE)
        assert len(loaded.service_apis) == 1
        assert loaded.service_apis[0].name == "Supabase"
        assert storage.get_service_api_secret(AgentId.BE, "svc_sb") == "sb_secret_token_999"

        # Secret must NOT appear in SQLite file or safe export
        assert b"sb_secret_token_999" not in db_file.read_bytes()
        safe = await storage.export_configs_safe()
        assert "sb_secret_token_999" not in json.dumps(safe)
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_service_api_tester_and_env_example_export(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer cf_tok"
        return httpx.Response(200, json={"success": True})

    binding = ServiceApiBinding(
        id="svc_cf",
        name="Cloudflare",
        kind=ServiceApiKind.CLOUDFLARE,
        base_url="https://api.cloudflare.com/client/v4",
        env_var_name="CLOUDFLARE_API_TOKEN",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ok, msg = await test_service_api_binding(binding, secret="cf_tok", client=client)
        assert ok is True
        assert "200" in msg

    # Verify workflow exports .env.example with env_var_name and never leaks secret
    storage = OfficeStorage(db_path=tmp_path / "wf_svc.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    try:
        await storage.save_agent_config(
            AgentId.DEVOPS,
            AgentApiConfig(service_apis=[binding]),
            service_api_secrets={"svc_cf": "cf_tok"},
        )
        engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
        await engine.start_project(name="CF Deploy", auto_mode=True)
        await engine._active_task

        finished = [e for e in events if e.type == "run_finished"][-1]
        env_example = tmp_path / "exports" / "cf-deploy" / ".env.example"
        assert env_example.exists()
        assert "CLOUDFLARE_API_TOKEN=" in env_example.read_text(encoding="utf-8")
        assert "cf_tok" not in env_example.read_text(encoding="utf-8")
        assert finished.export_path is not None
    finally:
        await storage.close()


def test_agent_service_api_routes(tmp_path):
    app = create_app(
        db_path=tmp_path / "api_svc.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="svc-tok",
    )
    with TestClient(app) as client:
        resp = client.put(
            "/api/agents/be",
            headers={"X-Session-Token": "svc-tok"},
            json={
                "config": {
                    "provider": "mock",
                    "model": "simulation-local",
                    "service_apis": [
                        {
                            "id": "svc_1",
                            "name": "Supabase",
                            "kind": "supabase",
                            "base_url": "https://abc.supabase.co",
                            "env_var_name": "SUPABASE_KEY",
                        }
                    ],
                },
                "service_api_secrets": {"svc_1": "secret_abc"},
            },
        )
        assert resp.status_code == 200
        assert resp.json()["service_apis_has_secret"]["svc_1"] is True
