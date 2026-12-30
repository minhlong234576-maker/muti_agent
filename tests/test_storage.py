import json
import pytest

from app.core.models import AgentApiConfig, AgentId, Artifact, ProjectInfo, ProjectStatus, ProjectType, ProviderKind
from app.core.storage import OfficeStorage, SecretStore


@pytest.mark.asyncio
async def test_storage_wal_and_no_plaintext_secrets(tmp_path):
    db_file = tmp_path / "test.db"
    secrets = SecretStore(use_keyring=False)
    storage = OfficeStorage(db_path=db_file, secret_store=secrets)
    await storage.connect()

    try:
        cur = await storage.db.execute("PRAGMA journal_mode;")
        mode = (await cur.fetchone())[0]
        assert mode.lower() == "wal"

        cfg = AgentApiConfig(provider=ProviderKind.OPENAI, model="gpt-4o-mini")
        await storage.save_agent_config(AgentId.PM, cfg, api_key="sk-super-secret-12345")
        assert secrets.mode == "memory_only"
        assert storage.get_agent_api_key(AgentId.PM) == "sk-super-secret-12345"

        # Verify SQLite does not contain the secret
        raw_db_bytes = db_file.read_bytes()
        assert b"sk-super-secret-12345" not in raw_db_bytes

        # Safe export omits secrets
        exported = await storage.export_configs_safe()
        assert "sk-super-secret-12345" not in json.dumps(exported)
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_recover_interrupted_projects(tmp_path):
    db_file = tmp_path / "recover.db"
    storage = OfficeStorage(db_path=db_file, secret_store=SecretStore(use_keyring=False))
    await storage.connect()

    try:
        await storage.create_project(ProjectInfo(id="p_run", name="Running", status=ProjectStatus.RUNNING))
        await storage.create_project(ProjectInfo(id="p_wait", name="Waiting", status=ProjectStatus.WAITING_APPROVAL))

        recovered = await storage.recover_interrupted_projects()
        assert recovered == 1

        p_run = await storage.get_project("p_run")
        p_wait = await storage.get_project("p_wait")
        assert p_run.status == ProjectStatus.INTERRUPTED
        assert p_wait.status == ProjectStatus.WAITING_APPROVAL
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_legacy_project_type_migration_and_web_insert(tmp_path):
    db_file = tmp_path / "legacy.db"
    storage = OfficeStorage(db_path=db_file, secret_store=SecretStore(use_keyring=False))
    await storage.connect()

    try:
        # Insert legacy rows directly into NOT NULL column
        for idx, raw_type in enumerate(("both", "webapp", "WebApp", "")):
            await storage.db.execute(
                "INSERT INTO projects (id, name, project_type, status, created_at) VALUES (?, ?, ?, ?, ?)",
                (f"old_{idx}", f"Old {idx}", raw_type, "completed", "2026-01-01T00:00:00Z"),
            )
        await storage.db.commit()

        # Re-run migration on reconnect
        await storage.close()
        await storage.connect()

        for idx in range(4):
            proj = await storage.get_project(f"old_{idx}")
            assert proj is not None
            assert proj.project_type == ProjectType.WEB

        # Verify SQL WHERE project_type = 'web' sees all migrated rows
        cur = await storage.db.execute("SELECT COUNT(*) FROM projects WHERE project_type = 'web'")
        assert (await cur.fetchone())[0] == 4

        # Verify new insert with ProjectType.WEB works cleanly
        await storage.create_project(ProjectInfo(id="new_web", name="New Web", project_type=ProjectType.WEB))
        new_p = await storage.get_project("new_web")
        assert new_p.project_type == ProjectType.WEB
        assert new_p.rework_count == 0

        # Verify cycle-based artifacts do not overwrite prior cycles
        await storage.upsert_artifact(
            Artifact(project_id="new_web", step_key=AgentId.QA, cycle=0, file_name="QA_Security_Report.md", content="cycle 0")
        )
        await storage.upsert_artifact(
            Artifact(project_id="new_web", step_key=AgentId.QA, cycle=1, file_name="QA_Security_Report.md", content="cycle 1")
        )
        arts = await storage.get_artifacts("new_web")
        assert len(arts) == 2
        assert [a.content for a in arts] == ["cycle 0", "cycle 1"]
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_legacy_db_schema_migrates_artifacts_cycle_and_columns(tmp_path):
    """Simulate an old SQLite DB lacking cycle, project_brief, rework_count, service_apis_json."""
    import aiosqlite

    db_file = tmp_path / "very_old.db"
    async with aiosqlite.connect(db_file) as raw:
        await raw.executescript(
            """
            CREATE TABLE projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                project_type TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step_index INTEGER NOT NULL DEFAULT 0,
                qa_loop_count INTEGER NOT NULL DEFAULT 1,
                auto_mode INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                max_project_tokens INTEGER NOT NULL DEFAULT 120000,
                pending_inbox_json TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                step_key TEXT NOT NULL,
                file_name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(project_id, step_key)
            );
            CREATE TABLE agent_configs (
                agent_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                base_url TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL,
                temperature REAL NOT NULL DEFAULT 0.4,
                max_tokens INTEGER NOT NULL DEFAULT 1600,
                timeout_seconds INTEGER NOT NULL DEFAULT 180,
                system_prompt TEXT NOT NULL DEFAULT '',
                override_base_prompt INTEGER NOT NULL DEFAULT 0,
                enabled_skills_json TEXT NOT NULL DEFAULT '[]'
            );
            INSERT INTO projects (id, name, project_type, status, qa_loop_count, created_at)
            VALUES ('old_p', 'Legacy App', 'both', 'completed', 1, '2026-01-01T00:00:00Z');
            INSERT INTO artifacts (project_id, step_key, file_name, content, created_at)
            VALUES ('old_p', 'qa', 'QA_Security_Report.md', 'old cycle 0', '2026-01-01T00:00:00Z');
            """
        )
        await raw.commit()

    storage = OfficeStorage(db_path=db_file, secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    try:
        proj = await storage.get_project("old_p")
        assert proj is not None
        assert proj.project_type == ProjectType.WEB
        assert proj.rework_count == 1
        assert proj.project_brief == ""

        # Inserting cycle=1 for the same (project_id, step_key) must now succeed
        await storage.upsert_artifact(
            Artifact(project_id="old_p", step_key=AgentId.QA, cycle=1, file_name="QA_Security_Report.md", content="new cycle 1")
        )
        arts = await storage.get_artifacts("old_p")
        assert [a.content for a in arts] == ["old cycle 0", "new cycle 1"]
    finally:
        await storage.close()
