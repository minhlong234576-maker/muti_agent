"""7-step SDLC workflow state machine with ArchitectContract, QASecurityReport Gate, Rework Loop, and Cold-Resume."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .events import (
    ArtifactReadyEvent,
    BudgetUpdatedEvent,
    ChatMessageEvent,
    CoreEvent,
    ErrorEvent,
    HumanReviewRequiredEvent,
    NeedsYouUpdatedEvent,
    PacketTransferredEvent,
    QaBugDetectedEvent,
    ReworkTriggeredEvent,
    RunFinishedEvent,
    StateSnapshotEvent,
    StepChangedEvent,
    StepSnapshotState,
    StepStreamChunkEvent,
)
from .exporter import export_project_artifacts
from .llm import create_provider
from .models import (
    AGENT_PROFILES,
    STEP_ORDER,
    AgentId,
    ArchitectContract,
    Artifact,
    ChatEntry,
    InboxItem,
    IssueOwner,
    MasterBriefPlan,
    ProjectBudget,
    ProjectInfo,
    ProjectStatus,
    ProjectType,
    QASecurityReport,
    QAVerdict,
    ReviewIssue,
    StepStatus,
    TokenUsage,
    normalize_project_type,
)
from .notifier import TelegramNotifier
from .skills import compose_system_prompt
from .storage import OfficeStorage
from .workspace import scan_workspace_summary, validate_workspace_dir
from .graph_memory import GraphCodeMemory

EventEmitter = Callable[[CoreEvent], Awaitable[None]]
TModel = TypeVar("TModel", bound=BaseModel)
logger = logging.getLogger(__name__)

STEP_DEPENDENCIES: dict[AgentId, list[AgentId]] = {
    AgentId.BOSS: [],
    AgentId.PM: [AgentId.BOSS],
    AgentId.UX: [AgentId.PM],
    AgentId.ARCH: [AgentId.PM, AgentId.UX],
    AgentId.BE: [AgentId.ARCH],
    AgentId.FE: [AgentId.UX, AgentId.ARCH, AgentId.BE],
    AgentId.QA: [AgentId.BE, AgentId.FE, AgentId.ARCH],
    AgentId.DEVOPS: [AgentId.ARCH, AgentId.BE, AgentId.FE, AgentId.QA],
}


def extract_structured_context(content: str, max_chars: int = 4000) -> str:
    """Keep headings, endpoints, and schemas intact when an artifact exceeds max_chars."""
    if len(content) <= max_chars:
        return content

    lines = content.splitlines()
    important: list[str] = []
    for line in lines:
        stripped = line.strip()
        if (
            stripped.startswith("#")
            or stripped.startswith("```")
            or "app." in stripped
            or "router." in stripped
            or "/api/" in stripped
            or stripped.startswith("- `")
            or "erDiagram" in stripped
            or "||--" in stripped
        ):
            important.append(line)

    summary_block = "\n".join(important)
    head_len = max_chars // 2
    tail_len = max_chars - head_len - len(summary_block) - 120
    if tail_len > 200 and len(summary_block) < max_chars // 2:
        return (
            f"{content[:head_len]}\n\n"
            f"... [EXTRACTED STRUCTURE] ...\n{summary_block}\n"
            f"... [TAIL] ...\n{content[-tail_len:]}"
        )
    return summary_block[:max_chars] if summary_block else content[:max_chars]


def extract_json_payload(raw_text: str) -> str:
    """Strip markdown ```json fences or extract the last JSON object."""
    matches = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, flags=re.DOTALL | re.IGNORECASE)
    if matches:
        return matches[-1]
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start != -1 and end > start:
        return raw_text[start : end + 1]
    return raw_text.strip()


def parse_contract_model(raw_text: str, model_cls: type[TModel]) -> TModel:
    candidate = extract_json_payload(raw_text)
    return model_cls.model_validate_json(candidate)


def _dynamic_role_guidance(agent_id: AgentId, project_type: ProjectType) -> str:
    if agent_id == AgentId.FE:
        if project_type == ProjectType.APP:
            return (
                "Target Platform: Mobile App. Focus on mobile navigation stacks, "
                "secure token storage (Keychain/Keystore), offline sync/retry, and device permissions."
            )
        return (
            "Target Platform: Web Frontend. Focus on responsive layout, browser auth/cookies, "
            "CORS-safe API calls, and accessible web components."
        )
    if agent_id == AgentId.DEVOPS:
        if project_type == ProjectType.APP:
            return (
                "Target Platform: Mobile Release Pipeline. Include mobile build steps, "
                "signing/secrets checklist, and store release verification."
            )
        return (
            "Target Platform: Web Production Deployment. Include multi-stage Docker build, "
            "CI lint/test, and zero-downtime deployment."
        )
    return ""


class OfficeWorkflowEngine:
    """Coordinates single-run 7-step SDLC execution, QA/Security Gate, Rework Loop, and Cold-Resume."""

    def __init__(
        self,
        storage: OfficeStorage,
        emit: EventEmitter,
        notifier: TelegramNotifier | None = None,
        http_client: httpx.AsyncClient | None = None,
        export_root: str | Path = "./exports",
        max_rework_cycles: int = 2,
    ) -> None:
        self.storage = storage
        self.emit = emit
        self.notifier = notifier or TelegramNotifier(storage.secrets, client=http_client)
        self.memory = GraphCodeMemory(storage)
        self.http_client = http_client
        self.export_root = Path(export_root)
        self.max_rework_cycles = max_rework_cycles

        self._run_lock = asyncio.Lock()
        self._active_task: asyncio.Task | None = None
        self._bg_tasks: set[asyncio.Task] = set()
        self._active_project_id: str | None = None
        self._step_states: dict[int, StepSnapshotState] = self._default_steps()
        self._approval_future: asyncio.Future[tuple[Literal["approve", "rework"], str | None]] | None = None

    @staticmethod
    def _default_steps() -> dict[int, StepSnapshotState]:
        return {
            idx: StepSnapshotState(step_index=idx, agent_id=aid, status=StepStatus.IDLE, progress=0.0)
            for idx, aid in enumerate(STEP_ORDER)
        }

    def is_running(self) -> bool:
        return self._active_task is not None and not self._active_task.done()

    def build_steps_for_project(
        self, project: ProjectInfo | None, artifacts: list[Artifact]
    ) -> list[StepSnapshotState]:
        if project is None:
            return [self._step_states[i] for i in range(len(STEP_ORDER))]
        if self.is_running() and project.id == self._active_project_id:
            return [self._step_states[i] for i in range(len(STEP_ORDER))]
        done_keys = {a.step_key for a in artifacts}
        rebuilt: list[StepSnapshotState] = []
        for idx, aid in enumerate(STEP_ORDER):
            if project.status == ProjectStatus.WAITING_APPROVAL and idx == project.current_step_index:
                st = StepStatus.WAITING_APPROVAL
                prog = 1.0
            elif aid in done_keys and (
                project.status == ProjectStatus.COMPLETED or idx < project.current_step_index
            ):
                st = StepStatus.COMPLETED
                prog = 1.0
            else:
                st = StepStatus.IDLE
                prog = 0.0
            rebuilt.append(
                StepSnapshotState(
                    step_index=idx,
                    agent_id=aid,
                    status=st,
                    progress=prog,
                    rework_cycle=project.rework_count,
                )
            )
        return rebuilt

    async def build_state_snapshot(self) -> StateSnapshotEvent:
        project: ProjectInfo | None = None
        if self._active_project_id:
            project = await self.storage.get_project(self._active_project_id)
        if project is None:
            project = await self.storage.get_latest_project()

        artifacts = await self.storage.get_artifacts(project.id) if project else []
        chats = await self.storage.get_chat_logs(project.id) if project else []
        steps_list = self.build_steps_for_project(project, artifacts)

        budget = ProjectBudget(
            max_project_tokens=project.max_project_tokens if project else 0,
            used_tokens=project.total_tokens if project else 0,
        )
        return StateSnapshotEvent(
            project=project,
            steps=steps_list,
            artifacts=artifacts,
            chat_logs=chats,
            pending_inbox=project.pending_inbox if project else None,
            budget=budget,
            secret_storage_mode=self.storage.secrets.mode,
        )

    async def start_project(
        self,
        name: str,
        project_type: ProjectType | str = ProjectType.WEB,
        auto_mode: bool = False,
        max_project_tokens: int = 0,
        workspace_dir: str = "",
        project_brief: str = "",
    ) -> ProjectInfo:
        project_type = normalize_project_type(project_type)
        async with self._run_lock:
            if self.is_running():
                raise RuntimeError("Another project is already running. Cancel or finish it first.")

            validated_ws = ""
            ws_summary = ""
            if workspace_dir.strip():
                ws_path = validate_workspace_dir(workspace_dir)
                validated_ws = str(ws_path)
                ws_summary = await asyncio.to_thread(scan_workspace_summary, ws_path)

            project = ProjectInfo(
                id=f"prj_{uuid.uuid4().hex[:10]}",
                name=name.strip(),
                project_brief=project_brief.strip(),
                project_type=project_type,
                status=ProjectStatus.RUNNING,
                current_step_index=0,
                rework_count=0,
                max_rework_cycles=self.max_rework_cycles,
                auto_mode=auto_mode,
                total_tokens=0,
                max_project_tokens=max_project_tokens,
                workspace_dir=validated_ws,
                workspace_summary=ws_summary,
            )
            await self.storage.create_project(project)
            if validated_ws:
                await self.memory.index_workspace(project.id, Path(validated_ws))
            self._step_states = self._default_steps()
            self._active_project_id = project.id
            self._approval_future = None
            self._active_task = asyncio.create_task(
                self._run_pipeline(project.id, start_index=0),
                name=f"workflow-{project.id}",
            )
            return project

    async def resume_project(
        self,
        project_id: str,
        *,
        cold_action: Literal["approve", "rework"] | None = None,
        cold_note: str | None = None,
    ) -> ProjectInfo:
        async with self._run_lock:
            if self.is_running():
                raise RuntimeError("Another project is already running.")
            project = await self.storage.get_project(project_id)
            if project is None:
                raise ValueError(f"Project {project_id} not found.")
            if project.status in {ProjectStatus.COMPLETED, ProjectStatus.CANCELLED}:
                raise ValueError(f"Project {project_id} is already {project.status.value}.")

            start_idx = project.current_step_index
            rework_note: str | None = None
            if cold_action == "approve":
                start_idx = project.current_step_index + 1
            elif cold_action == "rework":
                start_idx = project.current_step_index
                rework_note = cold_note

            await self.storage.update_project_state(
                project.id,
                status=ProjectStatus.RUNNING,
                current_step_index=start_idx,
                pending_inbox=None,
            )
            await self.emit(NeedsYouUpdatedEvent(inbox=None))

            self._active_project_id = project.id
            self._approval_future = None
            self._active_task = asyncio.create_task(
                self._run_pipeline(project.id, start_index=start_idx, initial_rework_note=rework_note),
                name=f"workflow-resume-{project.id}",
            )
            updated = await self.storage.get_project(project.id)
            return updated or project

    async def _cold_resume_if_waiting(
        self,
        project_id: str | None,
        action: Literal["approve", "rework"],
        note: str | None = None,
    ) -> bool:
        target_id = project_id or self._active_project_id
        if not target_id:
            latest = await self.storage.get_latest_project()
            target_id = latest.id if latest else None
        if not target_id:
            return False
        proj = await self.storage.get_project(target_id)
        if proj and proj.status == ProjectStatus.WAITING_APPROVAL:
            await self.resume_project(target_id, cold_action=action, cold_note=note)
            return True
        return False

    async def approve_step(self, project_id: str | None = None) -> None:
        if (
            self._approval_future is not None
            and not self._approval_future.done()
            and (project_id is None or project_id == self._active_project_id)
        ):
            self._approval_future.set_result(("approve", None))
            return
        if not await self._cold_resume_if_waiting(project_id, "approve"):
            await self.emit(ErrorEvent(message="No step is currently waiting for approval.", code="no_pending_approval"))

    async def request_rework(self, note: str, project_id: str | None = None) -> None:
        if (
            self._approval_future is not None
            and not self._approval_future.done()
            and (project_id is None or project_id == self._active_project_id)
        ):
            self._approval_future.set_result(("rework", note))
            return
        if not await self._cold_resume_if_waiting(project_id, "rework", note=note):
            await self.emit(ErrorEvent(message="No step is currently waiting for rework.", code="no_pending_approval"))

    async def cancel_run(self) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
            try:
                await self._active_task
            except asyncio.CancelledError:
                pass

    async def _log_chat(self, project_id: str, sender: str, color: str, text: str) -> None:
        entry = ChatEntry(project_id=project_id, sender=sender, color=color, text=text)
        await self.storage.add_chat_log(entry)
        await self.emit(
            ChatMessageEvent(
                project_id=project_id,
                sender=sender,
                color=color,
                text=text,
                timestamp=entry.timestamp,
            )
        )

    async def _set_step(
        self,
        project_id: str,
        idx: int,
        status: StepStatus,
        progress: float,
        rework_cycle: int = 0,
    ) -> None:
        aid = STEP_ORDER[idx]
        self._step_states[idx] = StepSnapshotState(
            step_index=idx,
            agent_id=aid,
            status=status,
            progress=progress,
            rework_cycle=rework_cycle,
        )
        await self.emit(
            StepChangedEvent(
                project_id=project_id,
                step_index=idx,
                status=status,
                agent_id=aid,
                progress=progress,
                rework_cycle=rework_cycle,
            )
        )

    async def _execute_agent_step(
        self,
        project: ProjectInfo,
        idx: int,
        artifacts_by_key: dict[AgentId, Artifact],
        rework_cycle: int,
        rework_note: str | None = None,
        architect_contract: ArchitectContract | None = None,
        master_plan: MasterBriefPlan | None = None,
    ) -> tuple[str, TokenUsage]:
        agent_id = STEP_ORDER[idx]
        profile = AGENT_PROFILES[agent_id]
        config = await self.storage.get_agent_config(agent_id)
        api_key = self.storage.get_agent_api_key(agent_id)
        provider = create_provider(config, api_key=api_key, client=self.http_client)

        sys_prompt = compose_system_prompt(agent_id, config)
        role_guidance = _dynamic_role_guidance(agent_id, project.project_type)

        dep_sections: list[str] = []
        for dep_id in STEP_DEPENDENCIES[agent_id]:
            dep_art = artifacts_by_key.get(dep_id)
            if dep_art:
                dep_sections.append(
                    f"### Dependency: {dep_art.file_name} ({dep_id.value})\n"
                    f"{extract_structured_context(dep_art.content)}"
                )

        user_prompt_parts = [
            f"Project Name: {project.name}",
            f"Project Type: {project.project_type.value}",
            f"Rework_Cycle: {rework_cycle}",
        ]
        if project.project_brief:
            user_prompt_parts.append(f"### User Project Brief\n{project.project_brief}")
        if master_plan:
            directive = master_plan.agent_directives.get(agent_id.value, "")
            if directive:
                user_prompt_parts.append(f"### Boss Directive (from Apex)\n{directive}")
        if role_guidance:
            user_prompt_parts.append(f"### Platform Guidance\n{role_guidance}")
        if project.workspace_summary:
            user_prompt_parts.append(f"### Workspace Context\n{project.workspace_summary}")
        graph_ctx = await self.memory.query_memory_context(project.id, agent_id)
        if graph_ctx:
            user_prompt_parts.append(f"### GraphCode Memory Context\n{graph_ctx}")
        if config.service_apis:
            svc_lines = [
                f"- {b.name} ({b.kind.value}): base_url={b.base_url}, "
                f"header={b.auth_header or 'none'} ({b.auth_prefix or 'raw'}), "
                f"env_var={b.env_var_name}"
                + (f" | notes: {b.spec_notes}" if b.spec_notes else "")
                for b in config.service_apis
            ]
            user_prompt_parts.append(
                "### External Service API Bindings (use env vars; never hardcode secrets)\n"
                + "\n".join(svc_lines)
            )
        if architect_contract and agent_id in {AgentId.BE, AgentId.FE}:
            user_prompt_parts.append(
                "### Fixed Architect Contract\n" + architect_contract.model_dump_json(indent=2)
            )
        if dep_sections:
            user_prompt_parts.append("\n".join(dep_sections))
        if rework_note:
            user_prompt_parts.append(f"### Rework / Bug-Fix Feedback\n{rework_note}")
        user_prompt = "\n\n".join(user_prompt_parts)

        await self._set_step(project.id, idx, StepStatus.RUNNING, 0.1, rework_cycle=rework_cycle)
        await self._log_chat(project.id, profile.name, profile.color, f"Starting {profile.artifact_file}...")

        chunks: list[str] = []
        final_usage: TokenUsage | None = None
        async for ev in provider.stream_complete(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=config.temperature,
            max_tokens=config.max_tokens,
        ):
            if ev.delta:
                chunks.append(ev.delta)
                await self.emit(
                    StepStreamChunkEvent(
                        project_id=project.id,
                        step_index=idx,
                        agent_id=agent_id,
                        delta=ev.delta,
                    )
                )
            if ev.done and ev.usage is not None:
                final_usage = ev.usage

        content = "".join(chunks)
        usage = final_usage or TokenUsage()
        return content, usage

    async def _parse_with_repair_retry(
        self,
        project: ProjectInfo,
        idx: int,
        raw_content: str,
        model_cls: type[TModel],
    ) -> tuple[TModel | None, str | None]:
        """Parse structured JSON contract with 1 LLM repair retry on ValidationError/JSONDecodeError."""
        try:
            return parse_contract_model(raw_content, model_cls), None
        except (ValidationError, json.JSONDecodeError, ValueError) as first_err:
            agent_id = STEP_ORDER[idx]
            config = await self.storage.get_agent_config(agent_id)
            api_key = self.storage.get_agent_api_key(agent_id)
            provider = create_provider(config, api_key=api_key, client=self.http_client)

            repair_prompt = (
                f"Your previous output failed JSON schema validation for {model_cls.__name__}.\n"
                f"Error: {first_err}\n"
                "Reply ONLY with a valid fenced ```json block matching the required schema."
            )
            try:
                repaired_text, _ = await provider.complete(
                    system_prompt=compose_system_prompt(agent_id, config),
                    user_prompt=repair_prompt,
                    temperature=0.0,
                    max_tokens=config.max_tokens,
                )
                return parse_contract_model(repaired_text, model_cls), None
            except Exception as second_err:
                return None, f"{model_cls.__name__} parse failed after retry: {second_err}"

    async def _halt_for_human_review(
        self,
        project_id: str,
        reason: str,
        remaining_issues: list[ReviewIssue],
        artifacts_by_key: dict[AgentId, Artifact],
    ) -> None:
        inbox = InboxItem(
            project_id=project_id,
            step_index=STEP_ORDER.index(AgentId.QA),
            agent_id=AgentId.QA,
            title="Human Review Required",
            reason=reason,
        )
        await self.storage.update_project_state(
            project_id,
            status=ProjectStatus.NEEDS_HUMAN_REVIEW,
            pending_inbox=inbox,
        )
        await self.emit(
            HumanReviewRequiredEvent(
                project_id=project_id,
                remaining_issues=remaining_issues,
                reason=reason,
            )
        )
        await self.emit(NeedsYouUpdatedEvent(inbox=inbox))
        await self.emit(
            RunFinishedEvent(
                project_id=project_id,
                status=ProjectStatus.NEEDS_HUMAN_REVIEW,
                message=reason,
            )
        )
        proj = await self.storage.get_project(project_id)
        if proj:
            notif_cfg = await self.storage.get_notification_config()
            await self.notifier.notify_project_event(
                notif_cfg, proj, [a.file_name for a in artifacts_by_key.values()], reason=reason
            )

    async def _run_and_record_step(
        self,
        project_id: str,
        idx: int,
        artifacts_by_key: dict[AgentId, Artifact],
        rework_cycle: int,
        rework_note: str | None = None,
        architect_contract: ArchitectContract | None = None,
        master_plan: MasterBriefPlan | None = None,
    ) -> tuple[str, bool]:
        """Run one agent step, update budget/artifact, and return (content, budget_ok)."""
        project = await self.storage.get_project(project_id)
        if project is None:
            return "", False

        await self.storage.update_project_state(project_id, current_step_index=idx)
        agent_id = STEP_ORDER[idx]
        profile = AGENT_PROFILES[agent_id]

        content, usage = await self._execute_agent_step(
            project,
            idx,
            artifacts_by_key,
            rework_cycle=rework_cycle,
            rework_note=rework_note,
            architect_contract=architect_contract,
            master_plan=master_plan,
        )

        new_total = project.total_tokens + usage.total_tokens
        await self.storage.update_project_state(project_id, total_tokens=new_total)
        budget = ProjectBudget(
            max_project_tokens=project.max_project_tokens,
            used_tokens=new_total,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
        )
        has_limit = project.max_project_tokens > 0
        warning_msg = (
            f"Token budget exceeded ({new_total}/{project.max_project_tokens})."
            if has_limit and new_total > project.max_project_tokens
            else None
        )
        await self.emit(BudgetUpdatedEvent(budget=budget, warning=warning_msg))

        artifact = Artifact(
            project_id=project_id,
            step_key=agent_id,
            cycle=rework_cycle,
            file_name=profile.artifact_file,
            content=content,
        )
        await self.storage.upsert_artifact(artifact)
        artifacts_by_key[agent_id] = artifact
        await self.emit(
            ArtifactReadyEvent(
                project_id=project_id,
                step_index=idx,
                agent_id=agent_id,
                file_name=profile.artifact_file,
                content=content,
            )
        )

        if has_limit and new_total > project.max_project_tokens:
            await self.storage.update_project_state(project_id, status=ProjectStatus.BUDGET_EXCEEDED)
            await self.emit(
                RunFinishedEvent(
                    project_id=project_id,
                    status=ProjectStatus.BUDGET_EXCEEDED,
                    message=warning_msg or "Token budget exceeded.",
                )
            )
            updated_proj = await self.storage.get_project(project_id)
            if updated_proj:
                notif_cfg = await self.storage.get_notification_config()
                await self.notifier.notify_project_event(
                    notif_cfg,
                    updated_proj,
                    [a.file_name for a in artifacts_by_key.values()],
                    reason=warning_msg or "",
                )
            return content, False

        return content, True

    async def _await_human_approval(
        self, project_id: str, idx: int, rework_cycle: int
    ) -> Literal["approve", "rework"] | tuple[Literal["rework"], str]:
        agent_id = STEP_ORDER[idx]
        profile = AGENT_PROFILES[agent_id]
        inbox = InboxItem(
            project_id=project_id,
            step_index=idx,
            agent_id=agent_id,
            title=f"Approve {profile.name} ({profile.artifact_file})",
            reason="Review the generated artifact and approve or request rework.",
        )
        await self._set_step(project_id, idx, StepStatus.WAITING_APPROVAL, 1.0, rework_cycle=rework_cycle)
        await self.storage.update_project_state(
            project_id, status=ProjectStatus.WAITING_APPROVAL, pending_inbox=inbox
        )
        await self.emit(NeedsYouUpdatedEvent(inbox=inbox))

        notif_cfg = await self.storage.get_notification_config()
        if notif_cfg.notify_on_approval_needed:
            proj_now = await self.storage.get_project(project_id)
            if proj_now:
                await self.notifier.notify_project_event(
                    notif_cfg, proj_now, reason=f"Waiting approval for {profile.artifact_file}"
                )

        loop = asyncio.get_running_loop()
        self._approval_future = loop.create_future()
        action, note = await self._approval_future
        self._approval_future = None

        await self.storage.update_project_state(project_id, status=ProjectStatus.RUNNING, pending_inbox=None)
        await self.emit(NeedsYouUpdatedEvent(inbox=None))

        if action == "rework":
            await self._set_step(project_id, idx, StepStatus.REWORK, 0.0, rework_cycle=rework_cycle)
            await self._log_chat(project_id, "User", "#e2e8f0", f"Rework requested: {note}")
            return "rework", note or ""
        return "approve"

    async def _run_rework_target(
        self,
        project_id: str,
        target_agent: AgentId,
        rework_count: int,
        max_cycles: int,
        reason: str,
        issues: list[ReviewIssue],
        artifacts_by_key: dict[AgentId, Artifact],
        architect_contract: ArchitectContract | None,
    ) -> bool:
        target_idx = STEP_ORDER.index(target_agent)
        dumped = [i.model_dump() for i in issues]
        await self.emit(
            QaBugDetectedEvent(
                project_id=project_id,
                back_to=target_agent.value,
                reason=reason,
                issues=[i["description"] for i in dumped],
            )
        )
        await self.emit(
            PacketTransferredEvent(
                from_agent=AgentId.QA,
                to_agent=target_agent,
                label=f"Rework {rework_count}/{max_cycles}",
            )
        )
        _, ok = await self._run_and_record_step(
            project_id,
            target_idx,
            artifacts_by_key,
            rework_cycle=rework_count,
            rework_note=f"Fix these QA/Security issues:\n{json.dumps(dumped, indent=2)}",
            architect_contract=architect_contract,
        )
        if not ok:
            return False
        await self._set_step(project_id, target_idx, StepStatus.COMPLETED, 1.0, rework_cycle=rework_count)
        return True

    async def _run_pipeline(
        self,
        project_id: str,
        start_index: int = 0,
        initial_rework_note: str | None = None,
    ) -> None:
        try:
            project = await self.storage.get_project(project_id)
            if project is None:
                return

            existing = await self.storage.get_artifacts(project_id)
            artifacts_by_key: dict[AgentId, Artifact] = {a.step_key: a for a in existing}

            architect_contract: ArchitectContract | None = None
            if AgentId.ARCH in artifacts_by_key:
                try:
                    architect_contract = parse_contract_model(
                        artifacts_by_key[AgentId.ARCH].content, ArchitectContract
                    )
                except Exception:
                    architect_contract = None

            master_plan: MasterBriefPlan | None = None
            if AgentId.BOSS in artifacts_by_key:
                try:
                    master_plan = parse_contract_model(
                        artifacts_by_key[AgentId.BOSS].content, MasterBriefPlan
                    )
                except Exception:
                    master_plan = None

            idx = start_index
            rework_count = project.rework_count
            rework_note = initial_rework_note

            while idx < len(STEP_ORDER):
                project = await self.storage.get_project(project_id)
                if project is None:
                    return

                agent_id = STEP_ORDER[idx]
                profile = AGENT_PROFILES[agent_id]

                content, budget_ok = await self._run_and_record_step(
                    project_id,
                    idx,
                    artifacts_by_key,
                    rework_cycle=rework_count,
                    rework_note=rework_note,
                    architect_contract=architect_contract,
                    master_plan=master_plan,
                )
                rework_note = None
                if not budget_ok:
                    return

                if not project.auto_mode:
                    decision = await self._await_human_approval(project_id, idx, rework_count)
                    if isinstance(decision, tuple):
                        rework_note = decision[1]
                        continue

                await self._set_step(project_id, idx, StepStatus.COMPLETED, 1.0, rework_cycle=rework_count)

                # Step 0 (Apex - Sếp Tổng): extract MasterBriefPlan directives
                if agent_id == AgentId.BOSS:
                    plan, err = await self._parse_with_repair_retry(
                        project, idx, content, MasterBriefPlan
                    )
                    if plan is None:
                        await self._halt_for_human_review(
                            project_id, err or "MasterBriefPlan validation failed.", [], artifacts_by_key
                        )
                        return
                    master_plan = plan

                # Step 3 (Nova): enforce ArchitectContract
                if agent_id == AgentId.ARCH:
                    contract, err = await self._parse_with_repair_retry(
                        project, idx, content, ArchitectContract
                    )
                    if contract is None:
                        await self._halt_for_human_review(
                            project_id, err or "ArchitectContract validation failed.", [], artifacts_by_key
                        )
                        return
                    architect_contract = contract
                    await self.memory.record_architect_contract(project_id, contract)

                # Step 6 (Vega): QA/Security Gate & Bounded Rework Loop
                if agent_id == AgentId.QA:
                    report, err = await self._parse_with_repair_retry(
                        project, idx, content, QASecurityReport
                    )
                    if report is None:
                        await self._halt_for_human_review(
                            project_id, err or "QASecurityReport validation failed.", [], artifacts_by_key
                        )
                        return

                    if report.verdict == QAVerdict.FAIL:
                        if rework_count >= project.max_rework_cycles:
                            await self._halt_for_human_review(
                                project_id,
                                f"QA/Security failed after {rework_count}/{project.max_rework_cycles} rework cycles.",
                                report.issues,
                                artifacts_by_key,
                            )
                            return

                        rework_count += 1
                        await self.storage.update_project_state(project_id, rework_count=rework_count)
                        await self.memory.record_qa_issues(project_id, rework_count, report.issues)
                        owners = sorted({issue.owner for issue in report.issues}, key=lambda o: o.value)
                        await self.emit(
                            ReworkTriggeredEvent(
                                project_id=project_id,
                                cycle=rework_count,
                                max_cycles=project.max_rework_cycles,
                                owners=owners,
                                issues_count=len(report.issues),
                            )
                        )
                        await self._log_chat(
                            project_id,
                            profile.name,
                            profile.color,
                            f"QA Gate FAIL (cycle {rework_count}/{project.max_rework_cycles}): {len(report.issues)} issue(s).",
                        )

                        be_issues = [i for i in report.issues if i.owner in {IssueOwner.BACKEND, IssueOwner.BOTH}]
                        fe_issues = [i for i in report.issues if i.owner in {IssueOwner.FRONTEND, IssueOwner.BOTH}]

                        if be_issues:
                            ok_be = await self._run_rework_target(
                                project_id,
                                AgentId.BE,
                                rework_count,
                                project.max_rework_cycles,
                                report.security_audit_summary,
                                be_issues,
                                artifacts_by_key,
                                architect_contract,
                            )
                            if not ok_be:
                                return

                        if fe_issues:
                            ok_fe = await self._run_rework_target(
                                project_id,
                                AgentId.FE,
                                rework_count,
                                project.max_rework_cycles,
                                report.functional_qa_summary,
                                fe_issues,
                                artifacts_by_key,
                                architect_contract,
                            )
                            if not ok_fe:
                                return

                        # Re-run Vega (Step 6) without advancing idx
                        continue

                if idx + 1 < len(STEP_ORDER):
                    await self.emit(
                        PacketTransferredEvent(
                            from_agent=agent_id,
                            to_agent=STEP_ORDER[idx + 1],
                            label=profile.artifact_file,
                        )
                    )
                idx += 1

            # Completed all steps
            final_proj = await self.storage.get_project(project_id)
            export_path_str: str | None = None
            all_arts: list[Artifact] = []
            if final_proj:
                await self.storage.update_project_state(
                    project_id, status=ProjectStatus.COMPLETED, current_step_index=len(STEP_ORDER) - 1
                )
                final_proj.status = ProjectStatus.COMPLETED
                all_arts = await self.storage.get_artifacts(project_id)
                env_vars = await self.storage.get_all_service_env_vars()
                export_dir = export_project_artifacts(final_proj, all_arts, self.export_root, env_vars=env_vars)
                export_path_str = str(export_dir)

            await self.emit(
                RunFinishedEvent(
                    project_id=project_id,
                    status=ProjectStatus.COMPLETED,
                    message="Hoàn tất toàn bộ quy trình.",
                    export_path=export_path_str,
                )
            )
            if final_proj:
                notif_cfg = await self.storage.get_notification_config()
                self._spawn_bg_notify(notif_cfg, final_proj, [a.file_name for a in all_arts])
        except asyncio.CancelledError:
            await self.storage.update_project_state(project_id, status=ProjectStatus.CANCELLED, pending_inbox=None)
            await self.emit(NeedsYouUpdatedEvent(inbox=None))
            await self.emit(
                RunFinishedEvent(
                    project_id=project_id,
                    status=ProjectStatus.CANCELLED,
                    message="Workflow cancelled by user.",
                )
            )
            raise
        except Exception as exc:
            await self.storage.update_project_state(project_id, status=ProjectStatus.FAILED, pending_inbox=None)
            await self.emit(NeedsYouUpdatedEvent(inbox=None))
            await self.emit(ErrorEvent(message=f"Workflow failed: {exc}", code="workflow_failed"))
            await self.emit(
                RunFinishedEvent(
                    project_id=project_id,
                    status=ProjectStatus.FAILED,
                    message=str(exc),
                )
            )
        finally:
            self._approval_future = None

    def _spawn_bg_notify(
        self,
        notif_cfg,
        project: ProjectInfo,
        artifact_names: list[str],
    ) -> None:
        async def _runner() -> None:
            try:
                await self.notifier.notify_project_event(notif_cfg, project, artifact_names)
            except Exception as exc:
                logger.warning("Background notification failed: %s", exc)

        task = asyncio.create_task(_runner(), name=f"notify-{project.id}")
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
