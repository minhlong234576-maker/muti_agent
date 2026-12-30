import pytest

from app.core.exporter import export_project_artifacts, resolve_safe_export_dir, slugify_project_name
from app.core.models import AgentId, Artifact, ProjectInfo


def test_slugify_vietnamese_and_special_chars():
    assert slugify_project_name("Ứng Dụng Quản Lý Công Việc!") == "ung-dung-quan-ly-cong-viec"
    assert slugify_project_name("Đặt Đồ Ăn @ 24/7") == "dat-do-an-24-7"
    assert slugify_project_name("$$$") == "agent-office-project"


def test_path_traversal_blocked(tmp_path):
    with pytest.raises(ValueError):
        resolve_safe_export_dir(tmp_path, "Demo", requested_subdir="../outside")

    with pytest.raises(ValueError):
        resolve_safe_export_dir(tmp_path, "Demo", requested_subdir="C:/Windows/System32")


def test_export_project_artifacts(tmp_path):
    proj = ProjectInfo(id="prj_1", name="Quản Lý Kho Đỏ")
    arts = [
        Artifact(project_id="prj_1", step_key=AgentId.PM, file_name="PRD_Backlog.md", content="# PRD"),
        Artifact(project_id="prj_1", step_key=AgentId.DEVOPS, file_name="deploy_pipeline.yml", content="name: ci"),
    ]
    out_dir = export_project_artifacts(proj, arts, tmp_path)
    assert out_dir.name == "quan-ly-kho-do"
    assert (out_dir / "PRD_Backlog.md").read_text(encoding="utf-8") == "# PRD"
    assert (out_dir / "deploy_pipeline.yml").read_text(encoding="utf-8") == "name: ci"
    assert (out_dir / "README.md").exists()
