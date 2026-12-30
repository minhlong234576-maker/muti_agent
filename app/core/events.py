"""WebSocket UiCommand and CoreEvent schemas for UI <-> Core communication."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from .models import (
    AgentApiConfig,
    AgentId,
    Artifact,
    ChatEntry,
    InboxItem,
    IssueOwner,
    NormalizedProjectType,
    ProjectBudget,
    ProjectInfo,
    ProjectStatus,
    ProjectType,
    ReviewIssue,
    StepStatus,
    TokenUsage,
    utc_now_iso,
)


# ---------------------------------------------------------------------------
# UI -> Core Commands
# ---------------------------------------------------------------------------


class StartProjectCommand(BaseModel):
    type: Literal["start_project"] = "start_project"
    name: str = Field(min_length=1, max_length=120)
    project_brief: str = Field(default="", max_length=4000)
    project_type: NormalizedProjectType = ProjectType.WEB
    auto_mode: bool = False
    max_project_tokens: int = Field(default=0, ge=0, le=10_000_000)
    workspace_dir: str = ""


class ResumeProjectCommand(BaseModel):
    type: Literal["resume_project"] = "resume_project"
    project_id: str


class ApproveStepCommand(BaseModel):
    type: Literal["approve_step"] = "approve_step"
    project_id: str | None = None


class RequestReworkCommand(BaseModel):
    type: Literal["request_rework"] = "request_rework"
    project_id: str | None = None
    note: str = Field(min_length=1, max_length=2000)


class SendUserMessageCommand(BaseModel):
    type: Literal["send_user_message"] = "send_user_message"
    target: AgentId | Literal["all"] = "all"
    text: str = Field(min_length=1, max_length=2000)


class UpdateAgentConfigCommand(BaseModel):
    type: Literal["update_agent_config"] = "update_agent_config"
    agent_id: AgentId
    config: AgentApiConfig
    api_key: str | None = None


class TestAgentConnectionCommand(BaseModel):
    type: Literal["test_agent_connection"] = "test_agent_connection"
    agent_id: AgentId


class CancelRunCommand(BaseModel):
    type: Literal["cancel_run"] = "cancel_run"


class ExportProjectCommand(BaseModel):
    type: Literal["export_project"] = "export_project"
    project_id: str | None = None
    target_dir: str | None = None


UiCommand = Annotated[
    Union[
        StartProjectCommand,
        ResumeProjectCommand,
        ApproveStepCommand,
        RequestReworkCommand,
        SendUserMessageCommand,
        UpdateAgentConfigCommand,
        TestAgentConnectionCommand,
        CancelRunCommand,
        ExportProjectCommand,
    ],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Core -> UI Events
# ---------------------------------------------------------------------------


class StepSnapshotState(BaseModel):
    step_index: int
    agent_id: AgentId
    status: StepStatus = StepStatus.IDLE
    progress: float = 0.0
    rework_cycle: int = 0


class StateSnapshotEvent(BaseModel):
    type: Literal["state_snapshot"] = "state_snapshot"
    project: ProjectInfo | None = None
    steps: list[StepSnapshotState] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    chat_logs: list[ChatEntry] = Field(default_factory=list)
    pending_inbox: InboxItem | None = None
    budget: ProjectBudget = Field(default_factory=ProjectBudget)
    secret_storage_mode: Literal["keyring", "memory_only"] = "keyring"


class StepChangedEvent(BaseModel):
    type: Literal["step_changed"] = "step_changed"
    project_id: str
    step_index: int
    status: StepStatus
    agent_id: AgentId
    progress: float = 0.0
    rework_cycle: int = 0


class StepStreamChunkEvent(BaseModel):
    type: Literal["step_stream_chunk"] = "step_stream_chunk"
    project_id: str
    step_index: int
    agent_id: AgentId
    delta: str
    token_usage: TokenUsage | None = None


class PacketTransferredEvent(BaseModel):
    type: Literal["packet_transferred"] = "packet_transferred"
    from_agent: AgentId
    to_agent: AgentId
    label: str


class ArtifactReadyEvent(BaseModel):
    type: Literal["artifact_ready"] = "artifact_ready"
    project_id: str
    step_index: int
    agent_id: AgentId
    file_name: str
    content: str


class QaBugDetectedEvent(BaseModel):
    type: Literal["qa_bug_detected"] = "qa_bug_detected"
    project_id: str
    back_to: Literal["be", "fe"]
    reason: str
    issues: list[str] = Field(default_factory=list)


class ReworkTriggeredEvent(BaseModel):
    type: Literal["rework_triggered"] = "rework_triggered"
    project_id: str
    cycle: int
    max_cycles: int
    owners: list[IssueOwner] = Field(default_factory=list)
    issues_count: int = 0


class HumanReviewRequiredEvent(BaseModel):
    type: Literal["human_review_required"] = "human_review_required"
    project_id: str
    remaining_issues: list[ReviewIssue] = Field(default_factory=list)
    reason: str = ""


class NeedsYouUpdatedEvent(BaseModel):
    type: Literal["needs_you_updated"] = "needs_you_updated"
    inbox: InboxItem | None = None


class BudgetUpdatedEvent(BaseModel):
    type: Literal["budget_updated"] = "budget_updated"
    budget: ProjectBudget
    warning: str | None = None


class ChatMessageEvent(BaseModel):
    type: Literal["chat_message"] = "chat_message"
    project_id: str | None = None
    sender: str
    color: str = "#94a3b8"
    text: str
    timestamp: str = Field(default_factory=utc_now_iso)


class ConnectionTestResultEvent(BaseModel):
    type: Literal["connection_test_result"] = "connection_test_result"
    agent_id: AgentId
    ok: bool
    message: str


class RunFinishedEvent(BaseModel):
    type: Literal["run_finished"] = "run_finished"
    project_id: str
    status: ProjectStatus
    message: str = ""
    export_path: str | None = None


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    message: str
    code: str = "internal_error"


CoreEvent = Annotated[
    Union[
        StateSnapshotEvent,
        StepChangedEvent,
        StepStreamChunkEvent,
        PacketTransferredEvent,
        ArtifactReadyEvent,
        QaBugDetectedEvent,
        ReworkTriggeredEvent,
        HumanReviewRequiredEvent,
        NeedsYouUpdatedEvent,
        BudgetUpdatedEvent,
        ChatMessageEvent,
        ConnectionTestResultEvent,
        RunFinishedEvent,
        ErrorEvent,
    ],
    Field(discriminator="type"),
]
