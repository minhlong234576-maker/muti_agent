"""Core Pydantic v2 data models and agent profiles for Agent Office."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, model_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentId(str, Enum):
    BOSS = "boss"
    PM = "pm"
    UX = "ux"
    ARCH = "arch"
    BE = "be"
    FE = "fe"
    QA = "qa"
    DEVOPS = "devops"


class ProjectType(str, Enum):
    WEB = "web"
    APP = "app"


def normalize_project_type(value: object) -> ProjectType:
    if isinstance(value, ProjectType):
        return value
    if value is None:
        return ProjectType.WEB
    if not isinstance(value, str):
        raise ValueError(f"Invalid project_type type: {type(value).__name__}")
    raw = value.strip().lower()
    if raw in {"", "both", "webapp", "web"}:
        return ProjectType.WEB
    if raw == "app":
        return ProjectType.APP
    raise ValueError(f"Unsupported project_type: {value!r}")


NormalizedProjectType = Annotated[ProjectType, BeforeValidator(normalize_project_type)]


class ProviderKind(str, Enum):
    MOCK = "mock"
    GEMINI = "gemini"
    OPENAI = "openai"
    OPENROUTER = "openrouter"
    ANTHROPIC = "anthropic"
    CUSTOM = "custom"


class ServiceApiKind(str, Enum):
    SUPABASE = "supabase"
    CLOUDFLARE = "cloudflare"
    CUSTOM_REST = "custom_rest"
    GRAPHQL = "graphql"


class ServiceApiBinding(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    kind: ServiceApiKind = ServiceApiKind.CUSTOM_REST
    base_url: str = Field(min_length=8, max_length=300)
    auth_header: str = Field(default="Authorization", max_length=60)
    auth_prefix: str = Field(default="Bearer", max_length=30)
    env_var_name: str = Field(default="SERVICE_API_KEY", min_length=1, max_length=64)
    spec_notes: str = Field(default="", max_length=3000)

    @model_validator(mode="after")
    def _validate_url_and_env(self) -> "ServiceApiBinding":
        if not (self.base_url.startswith("http://") or self.base_url.startswith("https://")):
            raise ValueError("base_url must start with http:// or https://")
        cleaned_env = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in self.env_var_name.upper()).strip("_")
        self.env_var_name = cleaned_env or "SERVICE_API_KEY"
        return self


class ServiceApiTestRequest(BaseModel):
    binding: ServiceApiBinding
    api_secret: str | None = None


class StepStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    REWORK = "rework"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProjectStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    NEEDS_HUMAN_REVIEW = "needs_human_review"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BUDGET_EXCEEDED = "budget_exceeded"


class QAVerdict(str, Enum):
    PASS = "pass"
    FAIL = "fail"


class IssueOwner(str, Enum):
    BACKEND = "backend"
    FRONTEND = "frontend"
    BOTH = "both"


class AgentProfile(BaseModel):
    agent_id: AgentId
    name: str
    role: str
    color: str
    artifact_file: str
    desk_x: int
    desk_y: int
    default_skills: list[str] = Field(default_factory=list)
    default_mcps: list[str] = Field(default_factory=list)


STEP_ORDER: list[AgentId] = [
    AgentId.BOSS,
    AgentId.PM,
    AgentId.UX,
    AgentId.ARCH,
    AgentId.BE,
    AgentId.FE,
    AgentId.QA,
    AgentId.DEVOPS,
]

AGENT_PROFILES: dict[AgentId, AgentProfile] = {
    AgentId.BOSS: AgentProfile(
        agent_id=AgentId.BOSS,
        name="Apex",
        role="Sếp Tổng (Orchestrator)",
        color="#f59e0b",
        artifact_file="Executive_Brief.md",
        desk_x=3,
        desk_y=0,
        default_skills=["ponytail", "prd-template"],
        default_mcps=["filesystem-mcp", "github-mcp"],
    ),
    AgentId.PM: AgentProfile(
        agent_id=AgentId.PM,
        name="Atlas",
        role="PM / Product Owner",
        color="#38bdf8",
        artifact_file="PRD_Backlog.md",
        desk_x=1,
        desk_y=1,
        default_skills=["spec-driven-intent", "prd-template", "user-story-mapper"],
        default_mcps=["github-mcp", "filesystem-mcp"],
    ),
    AgentId.UX: AgentProfile(
        agent_id=AgentId.UX,
        name="Pixel",
        role="UI/UX Designer",
        color="#f472b6",
        artifact_file="UI_Spec_Flows.md",
        desk_x=3,
        desk_y=1,
        default_skills=["ui-ux-pro-max", "frontend-design", "web-design-guidelines", "design-tokens", "a11y-wcag-checklist"],
        default_mcps=["playwright-mcp", "context7-mcp"],
    ),
    AgentId.ARCH: AgentProfile(
        agent_id=AgentId.ARCH,
        name="Nova",
        role="System Architect",
        color="#a78bfa",
        artifact_file="Architecture_ERD.md",
        desk_x=5,
        desk_y=1,
        default_skills=["openapi-schema", "erd-mermaid"],
        default_mcps=["postgres-mcp", "context7-mcp"],
    ),
    AgentId.BE: AgentProfile(
        agent_id=AgentId.BE,
        name="Cipher",
        role="Backend & API Dev",
        color="#34d399",
        artifact_file="backend_api_setup.ts",
        desk_x=1,
        desk_y=4,
        default_skills=["ponytail", "code-simplifier", "rest-auth-jwt", "rate-limit-security"],
        default_mcps=["filesystem-mcp", "postgres-mcp", "context7-mcp"],
    ),
    AgentId.FE: AgentProfile(
        agent_id=AgentId.FE,
        name="Lyra",
        role="Frontend & Mobile Dev",
        color="#fbbf24",
        artifact_file="client_structure.md",
        desk_x=3,
        desk_y=4,
        default_skills=["ui-ux-pro-max", "frontend-design", "web-design-guidelines", "ponytail", "responsive-ui", "state-management"],
        default_mcps=["context7-mcp", "playwright-mcp"],
    ),
    AgentId.QA: AgentProfile(
        agent_id=AgentId.QA,
        name="Vega",
        role="QA & Security Tester",
        color="#fb7185",
        artifact_file="QA_Security_Report.md",
        desk_x=5,
        desk_y=4,
        default_skills=["ponytail", "claude-bughunter", "open-code-review", "owasp-top10-audit", "e2e-test-matrix"],
        default_mcps=["playwright-mcp", "github-mcp"],
    ),
    AgentId.DEVOPS: AgentProfile(
        agent_id=AgentId.DEVOPS,
        name="Orion",
        role="DevOps & Release",
        color="#2dd4bf",
        artifact_file="deploy_pipeline.yml",
        desk_x=3,
        desk_y=6,
        default_skills=["docker-multistage", "github-actions-ci"],
        default_mcps=["github-mcp", "docker-mcp"],
    ),
}


class AgentApiConfig(BaseModel):
    provider: ProviderKind = ProviderKind.MOCK
    base_url: str = ""
    model: str = "simulation-local"
    temperature: float = Field(default=0.4, ge=0.0, le=1.5)
    max_tokens: int = Field(default=1600, ge=64, le=16384)
    timeout_seconds: int = Field(default=180, ge=30, le=600)
    system_prompt: str = ""
    override_base_prompt: bool = False
    enabled_skills: list[str] = Field(default_factory=list)
    enabled_mcps: list[str] = Field(default_factory=list)
    service_apis: list[ServiceApiBinding] = Field(default_factory=list)


class AgentConfigUpdate(BaseModel):
    config: AgentApiConfig
    api_key: str | None = None
    service_api_secrets: dict[str, str] | None = None


class AgentConfigView(BaseModel):
    profile: AgentProfile
    config: AgentApiConfig
    has_api_key: bool = False
    service_apis_has_secret: dict[str, bool] = Field(default_factory=dict)
    secret_storage_mode: Literal["keyring", "memory_only"] = "keyring"


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    is_estimated: bool = False


class LlmStreamEvent(BaseModel):
    delta: str = ""
    done: bool = False
    usage: TokenUsage | None = None


class ProjectBudget(BaseModel):
    max_project_tokens: int = Field(default=0, ge=0, le=10_000_000)
    used_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class MasterBriefPlan(BaseModel):
    project_summary: str = Field(min_length=1)
    agent_directives: dict[str, str] = Field(default_factory=dict)


class ArchitectContract(BaseModel):
    data_schema: str = Field(min_length=1)
    api_endpoints: list[str] = Field(min_length=1)
    auth_strategy: str = Field(min_length=1)
    target_stack: str = Field(min_length=1)


class ReviewIssue(BaseModel):
    id: str = Field(min_length=1)
    category: Literal["functional", "security"]
    severity: Literal["critical", "high", "medium", "low"]
    owner: IssueOwner
    description: str = Field(min_length=1)
    fix_hint: str = ""


class QASecurityReport(BaseModel):
    functional_qa_summary: str = Field(min_length=1)
    security_audit_summary: str = Field(min_length=1)
    verdict: QAVerdict
    issues: list[ReviewIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enforce_gate_invariants(self) -> "QASecurityReport":
        has_blocking = any(issue.severity in {"critical", "high"} for issue in self.issues)
        if has_blocking:
            self.verdict = QAVerdict.FAIL
        if self.verdict == QAVerdict.FAIL and not self.issues:
            self.issues.append(
                ReviewIssue(
                    id="QA-AUTO-1",
                    category="functional",
                    severity="high",
                    owner=IssueOwner.BOTH,
                    description=(
                        f"QA failed without itemized issues. "
                        f"Functional: {self.functional_qa_summary} | "
                        f"Security: {self.security_audit_summary}"
                    ),
                    fix_hint="Review both backend and frontend against QA/Security summaries.",
                )
            )
        return self


class Artifact(BaseModel):
    id: int | None = None
    project_id: str
    step_key: AgentId
    cycle: int = 0
    file_name: str
    content: str
    created_at: str = Field(default_factory=utc_now_iso)


class ChatEntry(BaseModel):
    id: int | None = None
    project_id: str
    sender: str
    color: str = "#94a3b8"
    text: str
    timestamp: str = Field(default_factory=utc_now_iso)


class InboxItem(BaseModel):
    project_id: str
    step_index: int
    agent_id: AgentId
    title: str
    reason: str
    created_at: str = Field(default_factory=utc_now_iso)


class ProjectInfo(BaseModel):
    id: str
    name: str
    project_brief: str = ""
    project_type: NormalizedProjectType = ProjectType.WEB
    status: ProjectStatus = ProjectStatus.IDLE
    current_step_index: int = 0
    rework_count: int = 0
    max_rework_cycles: int = 2
    auto_mode: bool = False
    total_tokens: int = 0
    max_project_tokens: int = 0
    workspace_dir: str = ""
    workspace_summary: str = ""
    pending_inbox: InboxItem | None = None
    created_at: str = Field(default_factory=utc_now_iso)


class NotificationConfig(BaseModel):
    telegram_enabled: bool = False
    telegram_chat_id: str = ""
    enable_voice_call: bool = False
    callmebot_lang: str = "vi-VN-Standard-A"
    notify_on_approval_needed: bool = False


class NotificationConfigUpdate(BaseModel):
    config: NotificationConfig
    telegram_bot_token: str | None = None
    callmebot_user: str | None = None
