import asyncio
import pytest

from app.core.events import CoreEvent
from app.core.models import AgentId, ProjectInfo, ProjectStatus, ProjectType
from app.core.storage import OfficeStorage, SecretStore
from app.core.workflow import OfficeWorkflowEngine


@pytest.mark.asyncio
async def test_auto_workflow_7_steps_and_qa_loop(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "wf.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        # [simulate-bug] triggers QA bounce back to BE -> FE -> QA
        proj = await engine.start_project(name="Demo [simulate-bug]", auto_mode=True)
        assert engine._active_task is not None
        await engine._active_task

        finished = [e for e in events if e.type == "run_finished"]
        assert len(finished) == 1
        assert finished[0].status == ProjectStatus.COMPLETED

        reworks = [e for e in events if e.type == "rework_triggered"]
        assert len(reworks) == 1
        assert reworks[0].cycle == 1

        # Verify all 7 steps completed + cycle 1 artifacts preserved for BE & QA
        arts = await storage.get_artifacts(proj.id)
        assert {a.step_key for a in arts} == set(AgentId)
        qa_arts = [a for a in arts if a.step_key == AgentId.QA]
        assert len(qa_arts) == 2
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_rework_loop_circuit_breaker_needs_human_review(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "cb.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports", max_rework_cycles=2)
    try:
        proj = await engine.start_project(name="Broken App [simulate-always-fail]", auto_mode=True)
        await engine._active_task

        finished = [e for e in events if e.type == "run_finished"]
        assert finished[-1].status == ProjectStatus.NEEDS_HUMAN_REVIEW

        human_events = [e for e in events if e.type == "human_review_required"]
        assert len(human_events) == 1
        assert len(human_events[0].remaining_issues) >= 1

        # Orion (devops) must NOT have been executed
        arts = await storage.get_artifacts(proj.id)
        assert all(a.step_key != AgentId.DEVOPS for a in arts)
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_rework_frontend_only_and_mobile_context(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "fe.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        proj = await engine.start_project(
            name="Mobile App [simulate-fe-bug]",
            project_type=ProjectType.APP,
            auto_mode=True,
        )
        await engine._active_task

        reworks = [e for e in events if e.type == "rework_triggered"]
        assert len(reworks) == 1
        assert [o.value for o in reworks[0].owners] == ["frontend"]

        arts = await storage.get_artifacts(proj.id)
        fe_arts = [a for a in arts if a.step_key == AgentId.FE]
        assert len(fe_arts) == 2
        assert "Mobile Client Structure" in fe_arts[-1].content
        # BE was NOT re-run in frontend-only rework
        be_arts = [a for a in arts if a.step_key == AgentId.BE]
        assert len(be_arts) == 1
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_token_budget_guard(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "budget.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        # Force small budget so it stops after step 1
        await engine.start_project(name="Tiny Budget", auto_mode=True, max_project_tokens=100)
        await engine._active_task
        finished = [e for e in events if e.type == "run_finished"]
        assert finished[-1].status == ProjectStatus.BUDGET_EXCEEDED

        # max_project_tokens=0 means unlimited -> completes all 7 steps
        events.clear()
        await engine.start_project(name="Unlimited Budget", auto_mode=True, max_project_tokens=0)
        await engine._active_task
        finished_unlim = [e for e in events if e.type == "run_finished"]
        assert finished_unlim[-1].status == ProjectStatus.COMPLETED
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_cold_resume_waiting_approval_approve_and_rework(tmp_path):
    """Simulate server restart while project is waiting_approval (no Future in RAM)."""
    db_file = tmp_path / "cold.db"
    storage = OfficeStorage(db_path=db_file, secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    try:
        # 1. Seed a project stuck in waiting_approval at step 6 (qa)
        proj = ProjectInfo(
            id="prj_cold_1",
            name="Cold Resume App",
            status=ProjectStatus.WAITING_APPROVAL,
            current_step_index=6,
            auto_mode=False,
        )
        await storage.create_project(proj)

        # Fresh engine instance (no _approval_future in RAM)
        engine1 = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
        assert engine1._approval_future is None

        # Test Cold-Resume with request_rework -> re-runs step 6 (qa) and pauses again at step 6
        await engine1.request_rework(note="Add extra OWASP check", project_id="prj_cold_1")
        for _ in range(50):
            p = await storage.get_project("prj_cold_1")
            if p and p.status == ProjectStatus.WAITING_APPROVAL and engine1._approval_future is not None:
                break
            await asyncio.sleep(0.05)

        p_after_rework = await storage.get_project("prj_cold_1")
        assert p_after_rework.status == ProjectStatus.WAITING_APPROVAL
        assert p_after_rework.current_step_index == 6
        await engine1.cancel_run()

        # 2. Fresh engine instance again -> test Cold-Resume with approve_step (advances from step 6 -> 7 and finishes)
        await storage.update_project_state("prj_cold_1", status=ProjectStatus.WAITING_APPROVAL, current_step_index=6)
        engine2 = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
        await engine2.approve_step(project_id="prj_cold_1")

        # Wait until step 7 (devops) pauses for approval, then approve it to complete
        for _ in range(50):
            p = await storage.get_project("prj_cold_1")
            if p and p.current_step_index == 7 and engine2._approval_future is not None:
                break
            await asyncio.sleep(0.05)

        await engine2.approve_step(project_id="prj_cold_1")
        if engine2._active_task:
            await engine2._active_task

        final_p = await storage.get_project("prj_cold_1")
        assert final_p.status == ProjectStatus.COMPLETED
        arts = await storage.get_artifacts("prj_cold_1")
        assert any(a.step_key == AgentId.DEVOPS for a in arts)
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_workflow_with_web_and_app_project_types(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "types.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        p_web = await engine.start_project(name="Web Portal", project_type=ProjectType.WEB, auto_mode=True)
        assert p_web.project_type == ProjectType.WEB
        await engine._active_task

        p_app = await engine.start_project(name="Mobile App", project_type=ProjectType.APP, auto_mode=True)
        assert p_app.project_type == ProjectType.APP
        await engine._active_task
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_boss_directives_both_owner_rework_and_single_run_lock(tmp_path):
    storage = OfficeStorage(db_path=tmp_path / "both.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        proj = await engine.start_project(
            name="E-Commerce [simulate-both-bug]",
            project_brief="Build fashion store with FastAPI and Supabase",
            auto_mode=True,
        )
        # Single Active Run Lock must block concurrent start_project
        with pytest.raises(RuntimeError, match="already running"):
            await engine.start_project(name="Second Concurrent", auto_mode=True)

        await engine._active_task

        reworks = [e for e in events if e.type == "rework_triggered"]
        assert len(reworks) == 1
        assert set(o.value for o in reworks[0].owners) == {"backend", "frontend"}

        arts = await storage.get_artifacts(proj.id)
        assert any(a.step_key == AgentId.BOSS for a in arts)
        assert len([a for a in arts if a.step_key == AgentId.BE]) == 2
        assert len([a for a in arts if a.step_key == AgentId.FE]) == 2
        assert len([a for a in arts if a.step_key == AgentId.DEVOPS]) == 1
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_malformed_json_repair_retry_halts_to_needs_human_review(tmp_path, monkeypatch):
    """If Nova returns invalid JSON even after 1 repair retry, engine must halt to NEEDS_HUMAN_REVIEW."""
    from app.core.llm.base import LlmProvider
    from app.core.models import LlmStreamEvent, TokenUsage
    import app.core.workflow as wf_mod

    class BrokenJsonProvider(LlmProvider):
        async def stream_complete(self, system_prompt, user_prompt, temperature=0.4, max_tokens=1600):
            if "nova" in system_prompt.lower() or "architectcontract" in user_prompt.lower():
                yield LlmStreamEvent(delta="Not valid JSON at all!", done=False)
                yield LlmStreamEvent(delta="", done=True, usage=TokenUsage(total_tokens=10))
                return
            from app.core.llm.mock import MockLlmProvider

            async for ev in MockLlmProvider(chunk_delay=0.0).stream_complete(
                system_prompt, user_prompt, temperature, max_tokens
            ):
                yield ev

    monkeypatch.setattr(wf_mod, "create_provider", lambda cfg, api_key=None, client=None: BrokenJsonProvider())

    storage = OfficeStorage(db_path=tmp_path / "broken.db", secret_store=SecretStore(use_keyring=False))
    await storage.connect()
    events: list[CoreEvent] = []

    async def emit(ev: CoreEvent) -> None:
        events.append(ev)

    engine = OfficeWorkflowEngine(storage=storage, emit=emit, export_root=tmp_path / "exports")
    try:
        proj = await engine.start_project(name="Broken Architect JSON", auto_mode=True)
        await engine._active_task

        finished = [e for e in events if e.type == "run_finished"]
        assert finished[-1].status == ProjectStatus.NEEDS_HUMAN_REVIEW
        arts = await storage.get_artifacts(proj.id)
        assert all(a.step_key != AgentId.BE for a in arts)
        assert all(a.step_key != AgentId.DEVOPS for a in arts)
    finally:
        await storage.close()
