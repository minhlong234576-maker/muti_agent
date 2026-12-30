from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from app.core.exporter import resolve_safe_export_dir
from app.core.models import AgentApiConfig, AgentId, ServiceApiBinding, ServiceApiKind
from app.core.service_tester import test_service_api_binding
from app.core.storage import OfficeStorage, SecretStore
from app.core.workspace import validate_workspace_dir
from app.main import create_app


def test_security_headers_and_dns_rebinding_host_protection(tmp_path):
    app = create_app(
        db_path=tmp_path / "sec.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="sec-tok-999",
    )
    with TestClient(app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("referrer-policy") == "no-referrer"
        assert "default-src 'self'" in resp.headers.get("content-security-policy", "")
        assert resp.headers.get("cache-control") == "no-store"

        # DNS rebinding: foreign Host header blocked on / and /api/*
        assert client.get("/", headers={"Host": "evil.attacker.com"}).status_code == 403
        assert (
            client.get(
                "/api/agents",
                headers={"Host": "evil.attacker.com", "X-Session-Token": "sec-tok-999"},
            ).status_code
            == 403
        )

        # Oversized WebSocket payload (>256KB) rejected cleanly
        with client.websocket_connect("/ws?token=sec-tok-999") as ws:
            _ = ws.receive_json()  # state_snapshot
            ws.send_text("A" * 300_000)
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "payload_too_large"


@pytest.mark.asyncio
async def test_ssrf_metadata_and_unspecified_hosts_blocked():
    for bad_url in ("http://169.254.169.254/latest/meta-data/", "http://0.0.0.0:8080/"):
        b = ServiceApiBinding(
            id="bad",
            name="Bad",
            kind=ServiceApiKind.CUSTOM_REST,
            base_url=bad_url,
        )
        ok, msg = await test_service_api_binding(b)
        assert ok is False
        assert "blocked" in msg.lower()


def test_exporter_and_workspace_reject_reserved_names_and_null_bytes(tmp_path):
    for bad_sub in ("CON", "NUL", "AUX.txt", "sub\x00dir", "../escape"):
        with pytest.raises(ValueError):
            resolve_safe_export_dir(tmp_path, "Demo", requested_subdir=bad_sub)

    with pytest.raises(ValueError):
        validate_workspace_dir("V:/doc\x00/bad")

    appdata_roaming = Path.home() / "AppData" / "Roaming"
    if appdata_roaming.exists():
        with pytest.raises(ValueError):
            validate_workspace_dir(str(appdata_roaming))


@pytest.mark.asyncio
async def test_removed_service_api_secret_is_cleaned_up(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "cleanup.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    try:
        b1 = ServiceApiBinding(id="svc_old", name="Old", base_url="https://example.com")
        await storage.save_agent_config(
            AgentId.BE,
            AgentApiConfig(service_apis=[b1]),
            service_api_secrets={"svc_old": "secret_to_delete"},
        )
        assert storage.get_service_api_secret(AgentId.BE, "svc_old") == "secret_to_delete"

        # Save config with binding removed -> secret must be deleted
        await storage.save_agent_config(AgentId.BE, AgentApiConfig(service_apis=[]))
        assert storage.get_service_api_secret(AgentId.BE, "svc_old") is None
    finally:
        await storage.close()


def test_frontend_has_no_unsafe_dom_xss_sinks():
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    sink_re = re.compile(r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new Function)\b")
    for path in list((ui_dir / "js").glob("*.js")) + [ui_dir / "index.html"]:
        content = path.read_text(encoding="utf-8")
        assert not sink_re.search(content), f"Unsafe DOM sink found in {path.name}"
