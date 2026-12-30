import pytest
from fastapi.testclient import TestClient

from app.core.events import CoreEvent
from app.core.graph_memory import GraphCodeMemory
from app.core.models import AgentId, ArchitectContract, IssueOwner, ReviewIssue
from app.core.storage import OfficeStorage, SecretStore
from app.core.workflow import OfficeWorkflowEngine
from app.main import create_app


@pytest.mark.asyncio
async def test_graph_memory_indexes_python_js_and_records_decisions(tmp_path):
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "app.py").write_text(
        "import os\nclass AuthService:\n    def login(self):\n        return True\n",
        encoding="utf-8",
    )
    (ws / "client.js").write_text(
        "import { api } from './api.js';\nexport function renderApp() {}\n",
        encoding="utf-8",
    )
    (ws / ".env").write_text("SECRET=xyz", encoding="utf-8")

    storage = OfficeStorage(db_path=tmp_path / "gm.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    try:
        gm = GraphCodeMemory(storage)
        stats = await gm.index_workspace("prj_gm", ws)
        assert stats["files"] == 2
        assert stats["nodes"] >= 5
        assert stats["edges"] >= 4

        await gm.record_architect_contract(
            "prj_gm",
            ArchitectContract(
                data_schema="USER ||--o{ SESSION",
                api_endpoints=["POST /api/login"],
                auth_strategy="JWT",
                target_stack="FastAPI",
            ),
        )
        await gm.record_qa_issues(
            "prj_gm",
            1,
            [
                ReviewIssue(
                    id="SEC-9",
                    category="security",
                    severity="high",
                    owner=IssueOwner.BACKEND,
                    description="Rate limit login endpoint",
                )
            ],
        )

        ctx = await gm.query_memory_context("prj_gm", AgentId.BE)
        assert "AuthService" in ctx
        assert "renderApp" in ctx
        assert "POST /api/login" in ctx
        assert "Rate limit login endpoint" in ctx
        assert ".env" not in ctx
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_workflow_populates_graph_memory_and_api_serves_it(tmp_path):
    ws = tmp_path / "project_ws"
    ws.mkdir()
    (ws / "main.py").write_text("def run_server():\n    pass\n", encoding="utf-8")

    storage = OfficeStorage(db_path=tmp_path / "wf_gm.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        proj = await engine.start_project(
            name="Graph Demo [simulate-bug]",
            auto_mode=True,
            workspace_dir=str(ws),
        )
        await engine._active_task

        stats = await storage.get_graph_stats(proj.id)
        assert stats["nodes"] >= 4
        assert stats["edges"] >= 2
    finally:
        await storage.close()

    # Verify /api/projects/{id}/graph endpoint
    app = create_app(
        db_path=tmp_path / "wf_gm.db",
        export_root=tmp_path / "exports",
        use_keyring=False,
        session_token="gm-tok",
    )
    with TestClient(app) as client:
        resp = client.get(f"/api/projects/{proj.id}/graph", headers={"X-Session-Token": "gm-tok"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["stats"]["nodes"] >= 4
        assert any(n["kind"] == "decision" for n in data["nodes"])
        assert any(n["kind"] == "issue" for n in data["nodes"])
