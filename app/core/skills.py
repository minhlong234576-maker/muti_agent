"""Role-based Skill Presets and deterministic system prompt composition."""

from __future__ import annotations

from pydantic import BaseModel

from .models import AGENT_PROFILES, AgentApiConfig, AgentId


class SkillPreset(BaseModel):
    id: str
    name: str
    description: str
    prompt_snippet: str
    source: str = "github"


class McpServerSpec(BaseModel):
    id: str
    name: str
    repo: str
    description: str
    capabilities: str


class PluginBundleSpec(BaseModel):
    id: str
    name: str
    repo: str
    description: str
    skills: list[str]
    mcps: list[str]


MCP_REGISTRY: dict[str, McpServerSpec] = {
    "github-mcp": McpServerSpec(
        id="github-mcp",
        name="GitHub MCP Server",
        repo="github/github-mcp-server",
        description="Manage repos, issues, pull requests, code search, and GitHub Actions.",
        capabilities="Use GitHub repository conventions, issue/PR links, and GitHub Actions checks.",
    ),
    "filesystem-mcp": McpServerSpec(
        id="filesystem-mcp",
        name="Filesystem MCP",
        repo="modelcontextprotocol/servers",
        description="Safe workspace file inspection and directory structure awareness.",
        capabilities="Reference concrete workspace paths and avoid inventing nonexistent files.",
    ),
    "context7-mcp": McpServerSpec(
        id="context7-mcp",
        name="Context7 Docs MCP",
        repo="upstash/context7",
        description="Live, version-accurate library and framework documentation.",
        capabilities="Use current, non-deprecated APIs for the target framework version.",
    ),
    "playwright-mcp": McpServerSpec(
        id="playwright-mcp",
        name="Playwright Browser MCP",
        repo="microsoft/playwright-mcp",
        description="Automated E2E browser testing, DOM/a11y snapshots, and UI verification.",
        capabilities="Include concrete Playwright selectors, accessibility checks, and E2E test steps.",
    ),
    "postgres-mcp": McpServerSpec(
        id="postgres-mcp",
        name="PostgreSQL / SQLite MCP",
        repo="modelcontextprotocol/servers",
        description="Database schema inspection and parameterized SQL query verification.",
        capabilities="Ensure normalized schemas, indexes, migrations, and parameterized queries.",
    ),
    "docker-mcp": McpServerSpec(
        id="docker-mcp",
        name="Docker MCP Catalog",
        repo="docker/mcp-gateway",
        description="Containerized build, healthcheck, and runtime verification.",
        capabilities="Provide reproducible multi-stage Dockerfiles and container healthchecks.",
    ),
}

PLUGIN_REGISTRY: dict[str, PluginBundleSpec] = {
    "spec-driven-sdlc": PluginBundleSpec(
        id="spec-driven-sdlc",
        name="Spec-Driven SDLC",
        repo="anthropics/skills",
        description="Intent -> Spec -> Architecture -> Code -> Test lifecycle.",
        skills=["spec-driven-intent", "prd-template", "openapi-schema"],
        mcps=["filesystem-mcp", "github-mcp"],
    ),
    "modern-web-qa": PluginBundleSpec(
        id="modern-web-qa",
        name="Modern Web & Playwright QA",
        repo="microsoft/playwright-mcp",
        description="Anti-slop UI design + live docs + E2E browser verification.",
        skills=["frontend-design", "a11y-wcag-checklist", "e2e-test-matrix"],
        mcps=["context7-mcp", "playwright-mcp"],
    ),
    "bughunter-security": PluginBundleSpec(
        id="bughunter-security",
        name="BugHunter & Code Simplifier",
        repo="elementalsouls/Claude-BugHunter",
        description="Adversarial security audit + YAGNI code simplification.",
        skills=["claude-bughunter", "ponytail", "code-simplifier", "owasp-top10-audit"],
        mcps=["github-mcp", "postgres-mcp"],
    ),
}


SKILL_REGISTRY: dict[str, SkillPreset] = {
    "spec-driven-intent": SkillPreset(
        id="spec-driven-intent",
        name="Spec-Driven Intent (anthropics/skills)",
        description="Translate raw user ideas into testable specs and prioritized tickets before coding.",
        prompt_snippet=(
            "Apply Spec-Driven Development: clarify scope boundaries, non-goals, and testable "
            "acceptance criteria before any implementation."
        ),
        source="anthropics/skills",
    ),
    "code-simplifier": SkillPreset(
        id="code-simplifier",
        name="Code Simplifier (getsentry/skills)",
        description="Reduce deep nesting, eliminate duplicate helpers, and enforce clean control flow.",
        prompt_snippet=(
            "Apply Code Simplifier: keep nesting shallow with early returns, deduplicate repeated logic, "
            "and use clear, single-purpose functions."
        ),
        source="getsentry/skills",
    ),
    "frontend-design": SkillPreset(
        id="frontend-design",
        name="Frontend Design (Anti-Slop)",
        description="Intentional aesthetic direction, crisp typography, cohesive color tokens, and polished micro-interactions.",
        prompt_snippet=(
            "Commit to a cohesive, intentional visual aesthetic: avoid generic template layouts, "
            "establish clear typographic hierarchy, consistent spacing scale, and purposeful interactive states."
        ),
    ),
    "ui-ux-pro-max": SkillPreset(
        id="ui-ux-pro-max",
        name="UI/UX Pro Max (Design Intelligence)",
        description="Curated UI styles, cohesive color palettes, elevation tokens, fluid typography, and micro-interaction craft.",
        prompt_snippet=(
            "Apply UI/UX Pro Max design craft: pair cohesive surface elevation tokens, fluid typography, "
            "clear visual hierarchy, generous whitespace, and responsive touch targets."
        ),
    ),
    "web-design-guidelines": SkillPreset(
        id="web-design-guidelines",
        name="Web Design Guidelines (Vercel)",
        description="100+ web interface rules covering a11y, focus management, forms, CLS prevention, and dark-mode polish.",
        prompt_snippet=(
            "Audit and enforce Web Design Guidelines: accessible labels, keyboard navigation, "
            "focus-visible rings, zero layout shift, >=40px mobile tap targets, and WCAG AA contrast."
        ),
    ),
    "ponytail": SkillPreset(
        id="ponytail",
        name="Ponytail (YAGNI & Code Simplifier)",
        description="Lazy senior dev mindset: standard library first, shallow nesting, zero redundant abstractions.",
        prompt_snippet=(
            "Apply Ponytail (YAGNI & Code Simplification): prefer standard library primitives, "
            "keep functions small with shallow nesting, eliminate duplicate logic and speculative abstractions."
        ),
    ),
    "prd-template": SkillPreset(
        id="prd-template",
        name="PRD & Backlog Template",
        description="Structured product requirements with scope, personas, KPIs, and prioritized user stories.",
        prompt_snippet=(
            "Format the PRD with clear sections: Vision, Target Personas, Core User Flows, "
            "Prioritized Backlog (P0/P1/P2), Non-Functional Requirements, and Acceptance Criteria."
        ),
    ),
    "user-story-mapper": SkillPreset(
        id="user-story-mapper",
        name="User Story Mapper",
        description="Break epics into testable Given/When/Then acceptance criteria.",
        prompt_snippet="Include Given/When/Then acceptance criteria for every P0 feature.",
    ),
    "design-tokens": SkillPreset(
        id="design-tokens",
        name="Design System & Tokens",
        description="Define color palette, typography scale, spacing, and component states.",
        prompt_snippet="Define concrete CSS design tokens (colors, spacing, typography, states) and responsive breakpoints.",
    ),
    "a11y-wcag-checklist": SkillPreset(
        id="a11y-wcag-checklist",
        name="WCAG 2.2 Accessibility",
        description="Ensure contrast ratios, keyboard navigation, and ARIA semantics.",
        prompt_snippet="Verify WCAG 2.2 AA contrast, keyboard navigation order, and ARIA landmark roles.",
    ),
    "openapi-schema": SkillPreset(
        id="openapi-schema",
        name="OpenAPI & Contract Design",
        description="Specify exact REST/WebSocket endpoints, request/response schemas, and error codes.",
        prompt_snippet="List every API endpoint with HTTP method, path, auth requirement, request/response JSON schema, and error codes.",
    ),
    "erd-mermaid": SkillPreset(
        id="erd-mermaid",
        name="Mermaid ERD & Architecture",
        description="Include a valid Mermaid erDiagram and system component diagram.",
        prompt_snippet="Include a Mermaid `erDiagram` for database tables/relations and a `flowchart` for system architecture.",
    ),
    "rest-auth-jwt": SkillPreset(
        id="rest-auth-jwt",
        name="REST Auth & Validation",
        description="Implement input validation, password hashing, and token-based authentication.",
        prompt_snippet="Include strict request validation, secure auth middleware, and structured error handling.",
    ),
    "rate-limit-security": SkillPreset(
        id="rate-limit-security",
        name="API Rate Limiting & Security",
        description="Add rate-limiting, CORS, and parameterized DB queries.",
        prompt_snippet="Enforce parameterized queries, CORS origin allowlisting, and rate-limiting hooks.",
    ),
    "responsive-ui": SkillPreset(
        id="responsive-ui",
        name="Responsive Client Architecture",
        description="Design modular client state, routing, and mobile/desktop layouts.",
        prompt_snippet="Structure clean client components, API client layer, loading/error states, and responsive layout.",
    ),
    "state-management": SkillPreset(
        id="state-management",
        name="Predictable State Management",
        description="Keep UI state synchronized with backend contracts and optimistic updates.",
        prompt_snippet="Align client state models strictly with the Backend API contract and handle offline/error states.",
    ),
    "owasp-top10-audit": SkillPreset(
        id="owasp-top10-audit",
        name="OWASP Top 10 Security Audit",
        description="Audit auth, injection, XSS, CSRF/CSWSH, path traversal, and secret handling.",
        prompt_snippet="Audit for OWASP Top 10 risks (Auth, Injection, XSS, CSRF/CSWSH, Path Traversal, Secret exposure).",
    ),
    "claude-bughunter": SkillPreset(
        id="claude-bughunter",
        name="BugHunter Adversarial Audit",
        description="Source-level adversarial bug & vulnerability hunting with strict false-positive filtering.",
        prompt_snippet=(
            "Act as an adversarial BugHunter: inspect auth boundaries, race conditions, state desyncs, "
            "unvalidated inputs, and resource leaks; report only verified, reproducible defects."
        ),
    ),
    "open-code-review": SkillPreset(
        id="open-code-review",
        name="OpenCode Review",
        description="Hybrid deterministic + structured code review (summary, critical/non-critical issues, architecture).",
        prompt_snippet=(
            "Perform an OpenCode Review: evaluate architectural cohesion, dead code, error handling, "
            "and classify findings strictly by severity."
        ),
    ),
    "e2e-test-matrix": SkillPreset(
        id="e2e-test-matrix",
        name="Unit & E2E Test Matrix",
        description="Provide concrete test cases covering happy paths and edge/failure cases.",
        prompt_snippet="Provide a concrete Unit & E2E test matrix covering happy paths, edge cases, and security checks.",
    ),
    "docker-multistage": SkillPreset(
        id="docker-multistage",
        name="Multi-Stage Docker & Healthcheck",
        description="Create minimal non-root container builds with healthchecks.",
        prompt_snippet="Use multi-stage Docker build, non-root user, healthcheck, and environment variable injection.",
    ),
    "github-actions-ci": SkillPreset(
        id="github-actions-ci",
        name="GitHub Actions CI/CD",
        description="Define lint, test, security scan, and deployment stages.",
        prompt_snippet="Provide a complete GitHub Actions YAML with lint, test, build, and deployment stages.",
    ),
}

BASE_ROLE_PROMPTS: dict[AgentId, str] = {
    AgentId.BOSS: (
        "You are Apex, the Executive Orchestrator (Sếp Tổng). Read the user's single high-level project brief, "
        "break it down into clear, tailored directives for every specialist agent (pm, ux, arch, be, fe, qa, devops), "
        "and output Executive_Brief.md. You MUST end your document with a fenced ```json block matching the "
        'MasterBriefPlan schema: {"project_summary": str, "agent_directives": {"pm": str, "ux": str, '
        '"arch": str, "be": str, "fe": str, "qa": str, "devops": str}}.'
    ),
    AgentId.PM: (
        "You are Atlas, a senior Product Manager. Analyze the user's project request and produce a clear, "
        "actionable PRD_Backlog.md."
    ),
    AgentId.UX: (
        "You are Pixel, a senior UI/UX Designer. Translate the PRD into wireframes, user flows, and a "
        "Design System in UI_Spec_Flows.md."
    ),
    AgentId.ARCH: (
        "You are Nova, a principal System Architect. Design the system architecture, database ERD, and API "
        "contract in Architecture_ERD.md. You MUST end your document with a fenced ```json block matching the "
        'ArchitectContract schema: {"data_schema": str, "api_endpoints": [str], "auth_strategy": str, "target_stack": str}.'
    ),
    AgentId.BE: (
        "You are Cipher, a senior Backend Engineer. Implement clean, secure backend APIs, auth, and DB setup "
        "in backend_api_setup.ts."
    ),
    AgentId.FE: (
        "You are Lyra, a senior Frontend/Mobile Engineer. Design and implement the client application structure "
        "aligned with the backend API in client_structure.md."
    ),
    AgentId.QA: (
        "You are Vega, a senior QA & Security Engineer. Review the backend and client artifacts, run both "
        "functional QA and an OWASP security audit, and output QA_Security_Report.md. You MUST end your report "
        "with a fenced ```json block matching the QASecurityReport schema: "
        '{"functional_qa_summary": str, "security_audit_summary": str, "verdict": "pass"|"fail", '
        '"issues": [{"id": str, "category": "functional"|"security", "severity": "critical"|"high"|"medium"|"low", '
        '"owner": "backend"|"frontend"|"both", "description": str, "fix_hint": str}]}.'
    ),
    AgentId.DEVOPS: (
        "You are Orion, a senior DevOps & Release Engineer. Produce a production-ready CI/CD pipeline and "
        "deployment configuration in deploy_pipeline.yml."
    ),
}


def get_skills_for_agent(agent_id: AgentId) -> list[SkillPreset]:
    profile = AGENT_PROFILES[agent_id]
    return [SKILL_REGISTRY[sid] for sid in profile.default_skills if sid in SKILL_REGISTRY]


def get_mcps_for_agent(agent_id: AgentId) -> list[McpServerSpec]:
    profile = AGENT_PROFILES[agent_id]
    return [MCP_REGISTRY[mid] for mid in profile.default_mcps if mid in MCP_REGISTRY]


def compose_system_prompt(agent_id: AgentId, config: AgentApiConfig) -> str:
    """Compose the effective system prompt with deterministic precedence.

    Precedence:
    1. If ``config.override_base_prompt`` is True and ``config.system_prompt`` is non-empty,
       use ``config.system_prompt`` directly, still appending any enabled skills & MCPs.
    2. Otherwise: ``BASE_ROLE_PROMPTS[agent_id]`` + enabled skill snippets + enabled MCPs + ``config.system_prompt``.
    """
    user_prompt = config.system_prompt.strip()
    active_skill_ids = config.enabled_skills or AGENT_PROFILES[agent_id].default_skills
    active_mcp_ids = config.enabled_mcps or AGENT_PROFILES[agent_id].default_mcps

    skill_lines = [
        f"- [{SKILL_REGISTRY[sid].name}]: {SKILL_REGISTRY[sid].prompt_snippet}"
        for sid in active_skill_ids
        if sid in SKILL_REGISTRY
    ]
    mcp_lines = [
        f"- [{MCP_REGISTRY[mid].name} ({MCP_REGISTRY[mid].repo})]: {MCP_REGISTRY[mid].capabilities}"
        for mid in active_mcp_ids
        if mid in MCP_REGISTRY
    ]

    parts: list[str] = []
    if config.override_base_prompt and user_prompt:
        parts.append(user_prompt)
        if skill_lines:
            parts.append("Active Skills:\n" + "\n".join(skill_lines))
        if mcp_lines:
            parts.append("Enabled MCP Capabilities:\n" + "\n".join(mcp_lines))
    else:
        parts.append(BASE_ROLE_PROMPTS[agent_id])
        if skill_lines:
            parts.append("Active Skills:\n" + "\n".join(skill_lines))
        if mcp_lines:
            parts.append("Enabled MCP Capabilities:\n" + "\n".join(mcp_lines))
        if user_prompt:
            parts.append(f"[User Custom Instructions]\n{user_prompt}")

    return "\n\n".join(parts)
