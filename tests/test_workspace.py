import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.exporter import export_project_artifacts
from app.core.models import AgentId, Artifact, ProjectInfo
from app.core.workspace import scan_workspace_summary, validate_workspace_dir
from app.main import create_app


def test_validate_workspace_dir_blocks_system_root_and_home(tmp_path):
    # Drive root blocked
    drive_root = Path(tmp_path.anchor)
    with pytest.raises(ValueError):
        validate_workspace_dir(str(drive_root))

    # Home root blocked
    with pytest.raises(ValueError):
        validate_workspace_dir(str(Path.home()))

    # Non-existent blocked
    with pytest.raises(ValueError):
        validate_workspace_dir(str(tmp_path / "does-not-exist"))

    # Valid directory passes
    ws = tmp_path / "my_project"
    ws.mkdir()
    assert validate_workspace_dir(str(ws)) == ws.resolve()


def test_scan_workspace_summary_filters_secrets_and_bounds_length(tmp_path):
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / ".git").mkdir()
    (ws / ".git" / "config").write_text("secret", encoding="utf-8")
    (ws / ".ssh").mkdir()
    (ws / ".env").write_text("API_KEY=123", encoding="utf-8")
    (ws / "secrets.json").write_text("{}", encoding="utf-8")
    (ws / "README.md").write_text("# My App\n" + ("A" * 5000), encoding="utf-8")
    (ws / "package.json").write_text('{"name":"demo","scripts":{"dev":"vite"},"dependencies":{"react":"19"}}', encoding="utf-8")

    summary = scan_workspace_summary(ws, max_chars=3500)
    assert len(summary) <= 3500
    assert ".env" not in summary
    assert "secrets.json" not in summary
    assert ".ssh" not in summary
    assert ".git" not in summary
    assert "demo" in summary


def test_export_into_workspace_subfolder(tmp_path):
    ws = tmp_path / "real_repo"
    ws.mkdir()
    (ws / "README.md").write_text("Original README", encoding="utf-8")

    proj = ProjectInfo(id="p1", name="Quản Lý Kho", workspace_dir=str(ws))
    arts = [Artifact(project_id="p1", step_key=AgentId.PM, file_name="PRD_Backlog.md", content="# PRD")]
    out = export_project_artifacts(proj, arts, tmp_path / "exports")

    assert out == (ws / "agent-office-output" / "quan-ly-kho").resolve()
    assert (out / "PRD_Backlog.md").exists()
    assert (ws / "README.md").read_text(encoding="utf-8") == "Original README"


def test_workspace_api_inspect_and_browse_lock(tmp_path, monkeypatch):
    ws = tmp_path / "app_dir"
    ws.mkdir()
    app = create_app(
        db_path=tmp_path / "ws_api.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="ws-tok",
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/workspace/inspect",
            headers={"X-Session-Token": "ws-tok"},
            json={"workspace_dir": str(ws)},
        )
        assert resp.status_code == 200
        assert resp.json()["valid"] is True

        bad = client.post(
            "/api/workspace/inspect",
            headers={"X-Session-Token": "ws-tok"},
            json={"workspace_dir": str(Path.home())},
        )
        assert bad.status_code == 200
        assert bad.json()["valid"] is False

        # Verify 409 Conflict when browse lock is already held
        import app.api_routes as api_routes

        async def _fake_pick(timeout_seconds: int = 120):
            return str(ws)

        monkeypatch.setattr(api_routes, "pick_folder_subprocess", _fake_pick)

        # Acquire lock manually to simulate an open dialog
        asyncio.run(api_routes._browse_lock.acquire())
        try:
            conflict = client.post("/api/workspace/browse", headers={"X-Session-Token": "ws-tok"})
            assert conflict.status_code == 409
        finally:
            api_routes._browse_lock.release()
