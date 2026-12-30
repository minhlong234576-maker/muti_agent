import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.events import CoreEvent, StartProjectCommand, UiCommand
from app.core.models import (
    AgentApiConfig,
    ArchitectContract,
    IssueOwner,
    ProjectInfo,
    ProjectStatus,
    ProjectType,
    QASecurityReport,
    QAVerdict,
    ReviewIssue,
)


def test_agent_config_validation():
    cfg = AgentApiConfig(temperature=0.7, max_tokens=2048, timeout_seconds=180)
    assert cfg.timeout_seconds == 180

    with pytest.raises(ValidationError):
        AgentApiConfig(temperature=2.0)

    with pytest.raises(ValidationError):
        AgentApiConfig(timeout_seconds=10)


def test_qa_security_report_invariants_and_architect_contract():
    # Critical/high issue forces verdict=FAIL even if LLM claimed PASS
    report = QASecurityReport(
        functional_qa_summary="Flows look ok.",
        security_audit_summary="Found SQLi.",
        verdict=QAVerdict.PASS,
        issues=[
            ReviewIssue(
                id="SEC-1",
                category="security",
                severity="critical",
                owner=IssueOwner.BACKEND,
                description="SQL injection risk",
            )
        ],
    )
    assert report.verdict == QAVerdict.FAIL

    # FAIL with empty issues synthesizes a fallback BOTH issue
    empty_fail = QASecurityReport(
        functional_qa_summary="Broken checkout",
        security_audit_summary="OK",
        verdict=QAVerdict.FAIL,
        issues=[],
    )
    assert len(empty_fail.issues) == 1
    assert empty_fail.issues[0].owner == IssueOwner.BOTH

    # Missing functional_qa_summary or security_audit_summary fails validation
    with pytest.raises(ValidationError):
        QASecurityReport(
            functional_qa_summary="",
            security_audit_summary="OK",
            verdict=QAVerdict.PASS,
        )

    contract = ArchitectContract(
        data_schema="USER ||--o{ PROJECT",
        api_endpoints=["GET /api/health"],
        auth_strategy="JWT",
        target_stack="FastAPI",
    )
    assert contract.target_stack == "FastAPI"
    assert ProjectStatus.NEEDS_HUMAN_REVIEW.value == "needs_human_review"


def test_event_and_command_unions():
    cmd_adapter = TypeAdapter(UiCommand)
    cmd = cmd_adapter.validate_json('{"type": "start_project", "name": "Demo App", "auto_mode": true}')
    assert cmd.type == "start_project"

    ev_adapter = TypeAdapter(CoreEvent)
    ev = ev_adapter.validate_json('{"type": "run_finished", "project_id": "p1", "status": "budget_exceeded"}')
    assert ev.status == ProjectStatus.BUDGET_EXCEEDED


def test_project_type_normalization_and_validation():
    assert StartProjectCommand(name="Default").project_type == ProjectType.WEB
    assert ProjectInfo(id="p1", name="Legacy").project_type == ProjectType.WEB

    for legacy in ("both", "BOTH", "webapp", "WebApp", "", None):
        cmd = StartProjectCommand(name="Legacy", project_type=legacy)
        assert cmd.project_type == ProjectType.WEB
        proj = ProjectInfo(id="p2", name="Legacy", project_type=legacy)
        assert proj.project_type == ProjectType.WEB

    assert StartProjectCommand(name="Mobile", project_type="app").project_type == ProjectType.APP

    for bad in (123, ["web"], "desktop"):
        with pytest.raises(ValidationError):
            StartProjectCommand(name="Bad", project_type=bad)
