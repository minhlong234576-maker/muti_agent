import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app


def test_cswsh_protection_and_ws_snapshot(tmp_path):
    app = create_app(
        db_path=tmp_path / "api.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="test-token-123",
    )

    with TestClient(app) as client:
        # 1. HTML injects session token into <meta>
        html_resp = client.get("/")
        assert html_resp.status_code == 200
        assert '<meta name="session-token" content="test-token-123"' in html_resp.text

        # 2. All /api/* routes (including GET) reject missing/invalid token
        assert client.get("/api/agents").status_code == 401
        assert client.get("/api/projects", headers={"X-Session-Token": "wrong"}).status_code == 401
        assert (
            client.get(
                "/api/agents",
                headers={"X-Session-Token": "test-token-123", "Origin": "https://evil.example.com"},
            ).status_code
            == 403
        )

        # 3. Valid token succeeds on GET/PUT
        ok_resp = client.get("/api/agents", headers={"X-Session-Token": "test-token-123"})
        assert ok_resp.status_code == 200
        assert len(ok_resp.json()) == 8

        notif_resp = client.get("/api/notifications", headers={"X-Session-Token": "test-token-123"})
        assert notif_resp.status_code == 200

        # 4. WebSocket accepts and immediately closes bad token with 1008
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws?token=stale-token") as ws:
                ws.receive_json()
        assert exc_info.value.code == 1008

        # 5. WebSocket with valid token receives state_snapshot immediately
        with client.websocket_connect("/ws?token=test-token-123") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "state_snapshot"
            assert len(snap["steps"]) == 8

        # 6. Favicon returns 204 & safe config export omits secrets
        assert client.get("/favicon.ico").status_code == 204
        cfg_exp = client.get("/api/agents/export-config", headers={"X-Session-Token": "test-token-123"})
        assert cfg_exp.status_code == 200
        assert len(cfg_exp.json()) == 8


def test_project_detail_returns_steps_and_token_log_redaction(tmp_path):
    import logging
    from app.security import TokenRedactFilter

    # Verify log filter masks ?token=...
    flt = TokenRedactFilter()
    rec = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s" %d',
        args=("127.0.0.1", "WebSocket /ws?token=SECRET_XYZ_999", 200),
        exc_info=None,
    )
    assert flt.filter(rec) is True
    assert "SECRET_XYZ_999" not in str(rec.args)
    assert "token=***" in str(rec.args)

    # Verify GET /api/projects/{id} returns computed steps after auto run
    app = create_app(
        db_path=tmp_path / "detail.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="det-tok",
    )
    with TestClient(app) as client:
        with client.websocket_connect("/ws?token=det-tok") as ws:
            _ = ws.receive_json()
            ws.send_json({"type": "start_project", "name": "Detail Check", "auto_mode": True})
            proj_id = None
            for _ in range(500):
                ev = ws.receive_json()
                if ev["type"] == "run_finished":
                    proj_id = ev["project_id"]
                    break
            assert proj_id is not None

        detail = client.get(f"/api/projects/{proj_id}", headers={"X-Session-Token": "det-tok"})
        assert detail.status_code == 200
        body = detail.json()
        assert len(body["steps"]) == 8
        assert all(s["status"] == "completed" for s in body["steps"])
