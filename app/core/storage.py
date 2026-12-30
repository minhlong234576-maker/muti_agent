"""Async SQLite persistence (WAL mode) and OS Keyring secret management."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Literal

import aiosqlite
import keyring
from keyring.errors import KeyringError

from .models import (
    AGENT_PROFILES,
    AgentApiConfig,
    AgentId,
    Artifact,
    ChatEntry,
    InboxItem,
    NotificationConfig,
    ProjectInfo,
    ProjectStatus,
    ProviderKind,
    ServiceApiBinding,
    normalize_project_type,
)

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "agent-office-py"


class SecretStore:
    """Stores API keys & Telegram tokens in OS Keyring with RAM-only fallback."""

    def __init__(self, use_keyring: bool = True) -> None:
        self._use_keyring = use_keyring
        self._memory_secrets: dict[str, str] = {}
        self.mode: Literal["keyring", "memory_only"] = "keyring" if use_keyring else "memory_only"

    def set_secret(self, key: str, value: str) -> None:
        cleaned = value.strip()
        if not cleaned:
            self.delete_secret(key)
            return
        if self._use_keyring:
            try:
                keyring.set_password(KEYRING_SERVICE, key, cleaned)
                self.mode = "keyring"
                return
            except (KeyringError, Exception) as exc:
                logger.warning("OS Keyring unavailable (%s); falling back to memory_only.", exc)
                self._use_keyring = False
                self.mode = "memory_only"
        self._memory_secrets[key] = cleaned

    def get_secret(self, key: str) -> str | None:
        if self._use_keyring:
            try:
                val = keyring.get_password(KEYRING_SERVICE, key)
                if val:
                    return val
            except (KeyringError, Exception) as exc:
                logger.warning("OS Keyring read failed (%s); using memory_only.", exc)
                self._use_keyring = False
                self.mode = "memory_only"
        return self._memory_secrets.get(key)

    def delete_secret(self, key: str) -> None:
        self._memory_secrets.pop(key, None)
        if self._use_keyring:
            try:
                keyring.delete_password(KEYRING_SERVICE, key)
            except Exception:
                pass

    def has_secret(self, key: str) -> bool:
        return bool(self.get_secret(key))


class OfficeStorage:
    """Async SQLite storage with WAL mode and crash recovery."""

    def __init__(self, db_path: str | Path = "./agent_office.db", secret_store: SecretStore | None = None) -> None:
        self.db_path = str(db_path)
        self.secrets = secret_store or SecretStore()
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        if self._db is not None:
            return
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL;")
        await self._db.execute("PRAGMA busy_timeout=5000;")
        await self._db.execute("PRAGMA foreign_keys=ON;")
        await self._init_schema()
        await self._seed_default_configs()

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("OfficeStorage is not connected. Call connect() first.")
        return self._db

    async def _init_schema(self) -> None:
        await self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                project_brief TEXT NOT NULL DEFAULT '',
                project_type TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step_index INTEGER NOT NULL DEFAULT 0,
                rework_count INTEGER NOT NULL DEFAULT 0,
                max_rework_cycles INTEGER NOT NULL DEFAULT 2,
                auto_mode INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                max_project_tokens INTEGER NOT NULL DEFAULT 120000,
                workspace_dir TEXT NOT NULL DEFAULT '',
                workspace_summary TEXT NOT NULL DEFAULT '',
                pending_inbox_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                step_key TEXT NOT NULL,
                cycle INTEGER NOT NULL DEFAULT 0,
                file_name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(project_id, step_key, cycle),
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chat_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                color TEXT NOT NULL,
                text TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_configs (
                agent_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                base_url TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL,
                temperature REAL NOT NULL DEFAULT 0.4,
                max_tokens INTEGER NOT NULL DEFAULT 1600,
                timeout_seconds INTEGER NOT NULL DEFAULT 180,
                system_prompt TEXT NOT NULL DEFAULT '',
                override_base_prompt INTEGER NOT NULL DEFAULT 0,
                enabled_skills_json TEXT NOT NULL DEFAULT '[]',
                enabled_mcps_json TEXT NOT NULL DEFAULT '[]',
                service_apis_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS graph_nodes (
                scope_id TEXT NOT NULL,
                node_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                label TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY(scope_id, node_id)
            );

            CREATE TABLE IF NOT EXISTS graph_edges (
                scope_id TEXT NOT NULL,
                src_id TEXT NOT NULL,
                dst_id TEXT NOT NULL,
                rel TEXT NOT NULL,
                PRIMARY KEY(scope_id, src_id, dst_id, rel)
            );
            """
        )
        await self.db.commit()
        await self._migrate_projects_columns()
        await self._migrate_artifacts_table()
        await self._migrate_agent_configs_columns()

    async def _migrate_projects_columns(self) -> None:
        cur = await self.db.execute("PRAGMA table_info(projects)")
        cols = {row[1] for row in await cur.fetchall()}
        if "workspace_dir" not in cols:
            await self.db.execute("ALTER TABLE projects ADD COLUMN workspace_dir TEXT NOT NULL DEFAULT ''")
        if "workspace_summary" not in cols:
            await self.db.execute("ALTER TABLE projects ADD COLUMN workspace_summary TEXT NOT NULL DEFAULT ''")
        if "rework_count" not in cols:
            await self.db.execute("ALTER TABLE projects ADD COLUMN rework_count INTEGER NOT NULL DEFAULT 0")
            if "qa_loop_count" in cols:
                await self.db.execute("UPDATE projects SET rework_count = qa_loop_count")
        if "max_rework_cycles" not in cols:
            await self.db.execute("ALTER TABLE projects ADD COLUMN max_rework_cycles INTEGER NOT NULL DEFAULT 2")
        if "project_brief" not in cols:
            await self.db.execute("ALTER TABLE projects ADD COLUMN project_brief TEXT NOT NULL DEFAULT ''")
        await self.db.execute(
            """
            UPDATE projects
            SET project_type = 'web'
            WHERE project_type IS NULL
               OR LOWER(TRIM(project_type)) IN ('both', 'webapp', '')
            """
        )
        await self.db.commit()

    async def _migrate_artifacts_table(self) -> None:
        cur = await self.db.execute("PRAGMA table_info(artifacts)")
        cols = {row[1] for row in await cur.fetchall()}
        if "cycle" in cols:
            return
        await self.db.executescript(
            """
            CREATE TABLE artifacts_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                step_key TEXT NOT NULL,
                cycle INTEGER NOT NULL DEFAULT 0,
                file_name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(project_id, step_key, cycle),
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            );
            INSERT INTO artifacts_new (id, project_id, step_key, cycle, file_name, content, created_at)
            SELECT id, project_id, step_key, 0, file_name, content, created_at FROM artifacts;
            DROP TABLE artifacts;
            ALTER TABLE artifacts_new RENAME TO artifacts;
            """
        )
        await self.db.commit()

    async def _migrate_agent_configs_columns(self) -> None:
        cur = await self.db.execute("PRAGMA table_info(agent_configs)")
        cols = {row[1] for row in await cur.fetchall()}
        migrated = False
        if "enabled_mcps_json" not in cols:
            await self.db.execute("ALTER TABLE agent_configs ADD COLUMN enabled_mcps_json TEXT NOT NULL DEFAULT '[]'")
            migrated = True
        if "service_apis_json" not in cols:
            await self.db.execute("ALTER TABLE agent_configs ADD COLUMN service_apis_json TEXT NOT NULL DEFAULT '[]'")
            migrated = True
        if migrated:
            await self.db.commit()

    async def _seed_default_configs(self) -> None:
        for agent_id, profile in AGENT_PROFILES.items():
            cur = await self.db.execute("SELECT 1 FROM agent_configs WHERE agent_id = ?", (agent_id.value,))
            exists = await cur.fetchone()
            if not exists:
                cfg = AgentApiConfig(
                    provider=ProviderKind.MOCK,
                    model="simulation-local",
                    enabled_skills=list(profile.default_skills),
                    enabled_mcps=list(profile.default_mcps),
                )
                await self.save_agent_config(agent_id, cfg)

    async def recover_interrupted_projects(self) -> int:
        """Mark any stale 'running' projects from a previous crash as 'interrupted'.

        Projects in 'waiting_approval' are preserved so Cold-Resume can handle them.
        """
        cur = await self.db.execute(
            "UPDATE projects SET status = ? WHERE status = ?",
            (ProjectStatus.INTERRUPTED.value, ProjectStatus.RUNNING.value),
        )
        await self.db.commit()
        return cur.rowcount

    # ------------------------------------------------------------------
    # Agent Configs & Secrets
    # ------------------------------------------------------------------

    async def get_agent_config(self, agent_id: AgentId) -> AgentApiConfig:
        cur = await self.db.execute("SELECT * FROM agent_configs WHERE agent_id = ?", (agent_id.value,))
        row = await cur.fetchone()
        if row is None:
            profile = AGENT_PROFILES[agent_id]
            return AgentApiConfig(enabled_skills=list(profile.default_skills))
        return AgentApiConfig(
            provider=ProviderKind(row["provider"]),
            base_url=row["base_url"],
            model=row["model"],
            temperature=row["temperature"],
            max_tokens=row["max_tokens"],
            timeout_seconds=row["timeout_seconds"],
            system_prompt=row["system_prompt"],
            override_base_prompt=bool(row["override_base_prompt"]),
            enabled_skills=json.loads(row["enabled_skills_json"]),
            enabled_mcps=json.loads(row["enabled_mcps_json"]) if "enabled_mcps_json" in row.keys() else [],
            service_apis=[
                ServiceApiBinding.model_validate(item)
                for item in json.loads(row["service_apis_json"] or "[]")
            ]
            if "service_apis_json" in row.keys()
            else [],
        )

    async def get_all_agent_configs(self) -> dict[AgentId, AgentApiConfig]:
        return {aid: await self.get_agent_config(aid) for aid in AgentId}

    async def save_agent_config(
        self,
        agent_id: AgentId,
        config: AgentApiConfig,
        api_key: str | None = None,
        service_api_secrets: dict[str, str] | None = None,
    ) -> None:
        prev_cfg = await self.get_agent_config(agent_id)
        old_ids = {b.id for b in prev_cfg.service_apis}
        new_ids = {b.id for b in config.service_apis}
        for removed_id in old_ids - new_ids:
            self.secrets.delete_secret(f"svc_{agent_id.value}_{removed_id}")
        await self.db.execute(
            """
            INSERT INTO agent_configs (
                agent_id, provider, base_url, model, temperature, max_tokens,
                timeout_seconds, system_prompt, override_base_prompt,
                enabled_skills_json, enabled_mcps_json, service_apis_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                provider = excluded.provider,
                base_url = excluded.base_url,
                model = excluded.model,
                temperature = excluded.temperature,
                max_tokens = excluded.max_tokens,
                timeout_seconds = excluded.timeout_seconds,
                system_prompt = excluded.system_prompt,
                override_base_prompt = excluded.override_base_prompt,
                enabled_skills_json = excluded.enabled_skills_json,
                enabled_mcps_json = excluded.enabled_mcps_json,
                service_apis_json = excluded.service_apis_json
            """,
            (
                agent_id.value,
                config.provider.value,
                config.base_url,
                config.model,
                config.temperature,
                config.max_tokens,
                config.timeout_seconds,
                config.system_prompt,
                int(config.override_base_prompt),
                json.dumps(config.enabled_skills),
                json.dumps(config.enabled_mcps),
                json.dumps([b.model_dump(mode="json") for b in config.service_apis]),
            ),
        )
        await self.db.commit()
        if api_key is not None:
            self.secrets.set_secret(f"api_key_{agent_id.value}", api_key)
        if service_api_secrets:
            for binding_id, secret_val in service_api_secrets.items():
                self.secrets.set_secret(f"svc_{agent_id.value}_{binding_id}", secret_val)

    def get_service_api_secret(self, agent_id: AgentId, binding_id: str) -> str | None:
        return self.secrets.get_secret(f"svc_{agent_id.value}_{binding_id}")

    def get_service_apis_has_secret(self, agent_id: AgentId, config: AgentApiConfig) -> dict[str, bool]:
        return {
            b.id: self.secrets.has_secret(f"svc_{agent_id.value}_{b.id}")
            for b in config.service_apis
        }

    def get_agent_api_key(self, agent_id: AgentId) -> str | None:
        return self.secrets.get_secret(f"api_key_{agent_id.value}")

    def has_agent_api_key(self, agent_id: AgentId) -> bool:
        return self.secrets.has_secret(f"api_key_{agent_id.value}")

    async def export_configs_safe(self) -> dict[str, dict]:
        """Export all 7 agent configs with zero secrets."""
        configs = await self.get_all_agent_configs()
        return {aid.value: cfg.model_dump(mode="json") for aid, cfg in configs.items()}

    async def get_all_service_env_vars(self) -> list[str]:
        configs = await self.get_all_agent_configs()
        return sorted({b.env_var_name for cfg in configs.values() for b in cfg.service_apis})

    # ------------------------------------------------------------------
    # Notification Settings
    # ------------------------------------------------------------------

    async def get_notification_config(self) -> NotificationConfig:
        cur = await self.db.execute("SELECT value_json FROM app_settings WHERE key = 'notifications'")
        row = await cur.fetchone()
        if row is None:
            return NotificationConfig()
        return NotificationConfig.model_validate_json(row["value_json"])

    async def save_notification_config(
        self,
        config: NotificationConfig,
        telegram_bot_token: str | None = None,
        callmebot_user: str | None = None,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO app_settings (key, value_json) VALUES ('notifications', ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (config.model_dump_json(),),
        )
        await self.db.commit()
        if telegram_bot_token is not None:
            self.secrets.set_secret("telegram_bot_token", telegram_bot_token)
        if callmebot_user is not None:
            self.secrets.set_secret("callmebot_user", callmebot_user)

    # ------------------------------------------------------------------
    # Projects, Artifacts & Chat Logs
    # ------------------------------------------------------------------

    async def create_project(self, project: ProjectInfo) -> None:
        await self.db.execute(
            """
            INSERT INTO projects (
                id, name, project_brief, project_type, status, current_step_index, rework_count,
                max_rework_cycles, auto_mode, total_tokens, max_project_tokens,
                workspace_dir, workspace_summary, pending_inbox_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project.id,
                project.name,
                project.project_brief,
                project.project_type.value,
                project.status.value,
                project.current_step_index,
                project.rework_count,
                project.max_rework_cycles,
                int(project.auto_mode),
                project.total_tokens,
                project.max_project_tokens,
                project.workspace_dir,
                project.workspace_summary,
                project.pending_inbox.model_dump_json() if project.pending_inbox else None,
                project.created_at,
            ),
        )
        await self.db.commit()

    async def update_project_state(
        self,
        project_id: str,
        *,
        status: ProjectStatus | None = None,
        current_step_index: int | None = None,
        rework_count: int | None = None,
        total_tokens: int | None = None,
        pending_inbox: InboxItem | None = ...,
    ) -> None:
        fields: list[str] = []
        values: list[object] = []
        if status is not None:
            fields.append("status = ?")
            values.append(status.value)
        if current_step_index is not None:
            fields.append("current_step_index = ?")
            values.append(current_step_index)
        if rework_count is not None:
            fields.append("rework_count = ?")
            values.append(rework_count)
        if total_tokens is not None:
            fields.append("total_tokens = ?")
            values.append(total_tokens)
        if pending_inbox is not ...:
            fields.append("pending_inbox_json = ?")
            values.append(pending_inbox.model_dump_json() if pending_inbox else None)
        if not fields:
            return
        values.append(project_id)
        await self.db.execute(f"UPDATE projects SET {', '.join(fields)} WHERE id = ?", tuple(values))
        await self.db.commit()

    def _row_to_project(self, row: aiosqlite.Row) -> ProjectInfo:
        inbox_raw = row["pending_inbox_json"]
        inbox = InboxItem.model_validate_json(inbox_raw) if inbox_raw else None
        return ProjectInfo(
            id=row["id"],
            name=row["name"],
            project_brief=row["project_brief"] if "project_brief" in row.keys() else "",
            project_type=normalize_project_type(row["project_type"]),
            status=ProjectStatus(row["status"]),
            current_step_index=row["current_step_index"],
            rework_count=row["rework_count"],
            max_rework_cycles=row["max_rework_cycles"],
            auto_mode=bool(row["auto_mode"]),
            total_tokens=row["total_tokens"],
            max_project_tokens=row["max_project_tokens"],
            workspace_dir=row["workspace_dir"],
            workspace_summary=row["workspace_summary"],
            pending_inbox=inbox,
            created_at=row["created_at"],
        )

    async def get_project(self, project_id: str) -> ProjectInfo | None:
        cur = await self.db.execute("SELECT * FROM projects WHERE id = ?", (project_id,))
        row = await cur.fetchone()
        return self._row_to_project(row) if row else None

    async def get_latest_project(self) -> ProjectInfo | None:
        cur = await self.db.execute("SELECT * FROM projects ORDER BY created_at DESC LIMIT 1")
        row = await cur.fetchone()
        return self._row_to_project(row) if row else None

    async def list_projects(self, limit: int = 30) -> list[ProjectInfo]:
        cur = await self.db.execute("SELECT * FROM projects ORDER BY created_at DESC LIMIT ?", (limit,))
        rows = await cur.fetchall()
        return [self._row_to_project(r) for r in rows]

    async def upsert_artifact(self, artifact: Artifact) -> None:
        await self.db.execute(
            """
            INSERT INTO artifacts (project_id, step_key, cycle, file_name, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id, step_key, cycle) DO UPDATE SET
                file_name = excluded.file_name,
                content = excluded.content,
                created_at = excluded.created_at
            """,
            (
                artifact.project_id,
                artifact.step_key.value,
                artifact.cycle,
                artifact.file_name,
                artifact.content,
                artifact.created_at,
            ),
        )
        await self.db.commit()

    async def get_artifacts(self, project_id: str) -> list[Artifact]:
        cur = await self.db.execute(
            "SELECT * FROM artifacts WHERE project_id = ? ORDER BY cycle ASC, id ASC",
            (project_id,),
        )
        rows = await cur.fetchall()
        return [
            Artifact(
                id=r["id"],
                project_id=r["project_id"],
                step_key=AgentId(r["step_key"]),
                cycle=r["cycle"],
                file_name=r["file_name"],
                content=r["content"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def add_chat_log(self, entry: ChatEntry) -> None:
        await self.db.execute(
            """
            INSERT INTO chat_logs (project_id, sender, color, text, timestamp)
            VALUES (?, ?, ?, ?, ?)
            """,
            (entry.project_id, entry.sender, entry.color, entry.text, entry.timestamp),
        )
        await self.db.commit()

    async def get_chat_logs(self, project_id: str, limit: int = 200) -> list[ChatEntry]:
        cur = await self.db.execute(
            "SELECT * FROM chat_logs WHERE project_id = ? ORDER BY id ASC LIMIT ?",
            (project_id, limit),
        )
        rows = await cur.fetchall()
        return [
            ChatEntry(
                id=r["id"],
                project_id=r["project_id"],
                sender=r["sender"],
                color=r["color"],
                text=r["text"],
                timestamp=r["timestamp"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # GraphCode Memory Nodes & Edges
    # ------------------------------------------------------------------

    async def upsert_graph_node(
        self, scope_id: str, node_id: str, kind: str, label: str, meta: dict | None = None
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO graph_nodes (scope_id, node_id, kind, label, meta_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(scope_id, node_id) DO UPDATE SET
                kind = excluded.kind,
                label = excluded.label,
                meta_json = excluded.meta_json
            """,
            (scope_id, node_id, kind, label, json.dumps(meta or {})),
        )
        await self.db.commit()

    async def upsert_graph_edge(self, scope_id: str, src_id: str, dst_id: str, rel: str) -> None:
        await self.db.execute(
            """
            INSERT OR IGNORE INTO graph_edges (scope_id, src_id, dst_id, rel)
            VALUES (?, ?, ?, ?)
            """,
            (scope_id, src_id, dst_id, rel),
        )
        await self.db.commit()

    async def get_graph_nodes(self, scope_id: str, limit: int = 250) -> list[dict]:
        cur = await self.db.execute(
            "SELECT node_id, kind, label, meta_json FROM graph_nodes WHERE scope_id = ? LIMIT ?",
            (scope_id, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_graph_edges(self, scope_id: str, limit: int = 400) -> list[dict]:
        cur = await self.db.execute(
            "SELECT src_id, dst_id, rel FROM graph_edges WHERE scope_id = ? LIMIT ?",
            (scope_id, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_graph_stats(self, scope_id: str) -> dict[str, int]:
        c1 = await self.db.execute("SELECT COUNT(*) FROM graph_nodes WHERE scope_id = ?", (scope_id,))
        c2 = await self.db.execute("SELECT COUNT(*) FROM graph_edges WHERE scope_id = ?", (scope_id,))
        n_count = (await c1.fetchone())[0]
        e_count = (await c2.fetchone())[0]
        return {"nodes": n_count, "edges": e_count}
