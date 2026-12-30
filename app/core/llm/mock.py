"""Offline Mock LLM provider for testing the 7-step SDLC workflow without API tokens."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from ..models import LlmStreamEvent, TokenUsage
from .base import LlmProvider, estimate_tokens


class MockLlmProvider(LlmProvider):
    """Generates realistic Markdown/code/YAML artifacts with simulated streaming."""

    def __init__(self, chunk_delay: float = 0.03, timeout_seconds: int = 180) -> None:
        super().__init__(timeout_seconds=timeout_seconds)
        self.chunk_delay = chunk_delay

    def _detect_step(self, system_prompt: str, user_prompt: str) -> str:
        low_sys = system_prompt.lower()
        if "ping" in user_prompt.lower():
            return "ping"
        if "apex" in low_sys or "executive_brief" in low_sys:
            return "boss"
        if "atlas" in low_sys or "prd_backlog" in low_sys:
            return "pm"
        if "pixel" in low_sys or "ui_spec_flows" in low_sys:
            return "ux"
        if "nova" in low_sys or "architecture_erd" in low_sys:
            return "arch"
        if "cipher" in low_sys or "backend_api_setup" in low_sys:
            return "be"
        if "lyra" in low_sys or "client_structure" in low_sys:
            return "fe"
        if "vega" in low_sys or "qa_security_report" in low_sys:
            return "qa"
        if "orion" in low_sys or "deploy_pipeline" in low_sys:
            return "devops"
        return "pm"

    def _render_mock_output(self, step: str, user_prompt: str) -> str:
        low_prompt = user_prompt.lower()
        is_mobile = "project type: app" in low_prompt

        if step == "ping":
            return "MOCK_OK: Simulation provider ready."

        if step == "boss":
            plan = {
                "project_summary": "Orchestrate full SDLC delivery from the user's single brief.",
                "agent_directives": {
                    "pm": "Define MVP scope, user personas, and prioritized P0/P1 backlog.",
                    "ux": "Design clean responsive screens and accessible user flows.",
                    "arch": "Establish ERD, API contracts, and auth strategy.",
                    "be": "Implement secure REST endpoints and database persistence.",
                    "fe": "Build client UI strictly matching backend API contracts.",
                    "qa": "Audit functional flows and OWASP Top 10 security controls.",
                    "devops": "Configure CI/CD pipeline, containerization, and release checklist.",
                },
            }
            return (
                "# Executive Brief (Apex — Sếp Tổng)\n\n"
                "## Master Plan\n"
                f"{plan['project_summary']}\n\n"
                "## Agent Directives\n"
                f"```json\n{json.dumps(plan, indent=2)}\n```\n"
            )

        if step == "pm":
            proj_name = "Application"
            for line in user_prompt.splitlines():
                if line.startswith("Project Name:"):
                    proj_name = line.split(":", 1)[1].strip()
                    break
            return (
                f"# PRD & Product Backlog — {proj_name}\n\n"
                "## 1. Vision & Scope\n"
                f"Build **{proj_name}** tailored to the project brief.\n\n"
                "## 2. Prioritized Backlog\n"
                "- **P0-1:** User Authentication & Session Security\n"
                "- **P0-2:** Core Workspace & Real-time Updates\n"
                "- **P1-1:** Analytics & Export Pipeline\n"
            )
        if step == "ux":
            return (
                "# UI Spec & User Flows\n\n"
                "## Design Tokens\n"
                "- `--bg-primary`: `#0f172a`\n"
                "- `--accent`: `#38bdf8`\n\n"
                "## Core Flows\n"
                "1. Onboarding -> Dashboard -> Action Modal -> Confirmation Toast\n"
            )
        if step == "arch":
            contract = {
                "data_schema": "USER(id, email) 1--N PROJECT(id, name, owner_id)",
                "api_endpoints": [
                    "GET /api/health",
                    "POST /api/projects",
                    "GET /api/projects/{id}",
                ],
                "auth_strategy": "JWT Bearer + Secure Cookie" if not is_mobile else "OAuth2 PKCE + Secure Enclave",
                "target_stack": "FastAPI + React Native" if is_mobile else "FastAPI + Web ES Modules",
            }
            return (
                "# System Architecture & ERD\n\n"
                "```mermaid\n"
                "erDiagram\n"
                "    USER ||--o{ PROJECT : owns\n"
                "    PROJECT ||--o{ TASK : contains\n"
                "```\n\n"
                "## Architect Contract\n"
                f"```json\n{json.dumps(contract, indent=2)}\n```\n"
            )
        if step == "be":
            return (
                "// backend_api_setup.ts\n"
                "import express from 'express';\n\n"
                "const app = express();\n"
                "app.use(express.json());\n\n"
                "app.get('/api/health', (_req, res) => res.json({ ok: true }));\n"
                "app.post('/api/projects', (req, res) => res.status(201).json({ id: 'prj_1', ...req.body }));\n"
                "export default app;\n"
            )
        if step == "fe":
            if is_mobile:
                return (
                    "# Mobile Client Structure\n\n"
                    "- `src/navigation/AppNavigator.tsx`: Stack & Tab navigation\n"
                    "- `src/storage/secureToken.ts`: Keychain/Keystore encrypted token storage\n"
                    "- `src/offline/syncQueue.ts`: Offline request queue & permissions\n"
                )
            return (
                "# Web Client Structure\n\n"
                "- `src/api/client.ts`: Typed wrapper for `/api/health` & `/api/projects`\n"
                "- `src/pages/Dashboard.tsx`: Responsive Web workspace view\n"
                "- `src/state/store.ts`: Predictable state container with CORS-safe auth\n"
            )
        if step == "qa":
            is_cycle_zero = "rework_cycle: 0" in low_prompt
            always_fail = "[simulate-always-fail]" in low_prompt
            be_bug = "[simulate-bug]" in low_prompt and is_cycle_zero
            fe_bug = "[simulate-fe-bug]" in low_prompt and is_cycle_zero
            both_bug = "[simulate-both-bug]" in low_prompt and is_cycle_zero

            issues: list[dict] = []
            if always_fail or be_bug or both_bug:
                issues.append(
                    {
                        "id": "SEC-001",
                        "category": "security",
                        "severity": "critical",
                        "owner": "backend",
                        "description": "Missing rate-limiting & input validation on POST /api/projects.",
                        "fix_hint": "Add Pydantic/Zod validation and rate-limiter middleware.",
                    }
                )
            if fe_bug or both_bug:
                issues.append(
                    {
                        "id": "FUNC-002",
                        "category": "functional",
                        "severity": "high",
                        "owner": "frontend",
                        "description": "Client form fails to surface validation errors to the user.",
                        "fix_hint": "Render inline error banner when API returns 422.",
                    }
                )

            report = {
                "functional_qa_summary": "Verified core user flows and error states."
                if not (fe_bug or both_bug)
                else "Found client error-handling defect.",
                "security_audit_summary": "OWASP Top 10 checks passed."
                if not (always_fail or be_bug or both_bug)
                else "Critical backend input validation/rate-limit gap detected.",
                "verdict": "fail" if issues else "pass",
                "issues": issues,
            }
            return (
                "# QA & Security Report\n\n"
                "## Functional QA Summary\n"
                f"{report['functional_qa_summary']}\n\n"
                "## Security Audit Summary\n"
                f"{report['security_audit_summary']}\n\n"
                "## Structured Report\n"
                f"```json\n{json.dumps(report, indent=2)}\n```\n"
            )

        if is_mobile:
            return (
                "name: mobile-release-pipeline\n"
                "on:\n"
                "  push:\n"
                "    branches: [main]\n"
                "jobs:\n"
                "  build-mobile:\n"
                "    runs-on: ubuntu-latest\n"
                "    steps:\n"
                "      - uses: actions/checkout@v4\n"
                "      - run: echo 'Build Android/iOS bundle & verify signing checklist'\n"
            )
        return (
            "name: web-deploy-pipeline\n"
            "on:\n"
            "  push:\n"
            "    branches: [main]\n"
            "jobs:\n"
            "  test-and-deploy:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - run: pytest -v\n"
        )

    async def stream_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        max_tokens: int = 1600,
    ) -> AsyncIterator[LlmStreamEvent]:
        step = self._detect_step(system_prompt, user_prompt)
        full_text = self._render_mock_output(step, user_prompt)
        chunk_size = 48
        for i in range(0, len(full_text), chunk_size):
            if self.chunk_delay > 0:
                await asyncio.sleep(self.chunk_delay)
            yield LlmStreamEvent(delta=full_text[i : i + chunk_size], done=False)

        p_toks = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        c_toks = estimate_tokens(full_text)
        yield LlmStreamEvent(
            delta="",
            done=True,
            usage=TokenUsage(
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
                total_tokens=p_toks + c_toks,
                is_estimated=False,
            ),
        )
