"""Safe project artifact exporter with Vietnamese slugification and Path Traversal protection."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from .models import Artifact, ProjectInfo
from .workspace import validate_workspace_dir


def slugify_project_name(name: str) -> str:
    """Normalize Vietnamese/Unicode project names into a safe filesystem slug."""
    replaced = name.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFKD", replaced)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", ascii_only).strip("-_")
    return slug or "agent-office-project"


WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def resolve_safe_export_dir(
    export_root: str | Path,
    project_name: str,
    requested_subdir: str | None = None,
) -> Path:
    """Resolve export directory strictly inside export_root, rejecting traversal attempts."""
    root = Path(export_root).resolve()
    root.mkdir(parents=True, exist_ok=True)

    if requested_subdir:
        if "\x00" in requested_subdir:
            raise ValueError("Invalid target_dir: null byte is not allowed.")
        req = Path(requested_subdir)
        if req.is_absolute() or ".." in req.parts:
            raise ValueError("Invalid target_dir: path traversal or absolute path is not allowed.")
        for part in req.parts:
            if part.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
                raise ValueError(f"Invalid target_dir: reserved device name '{part}'.")
        candidate = (root / req).resolve()
    else:
        slug = slugify_project_name(project_name)
        candidate = (root / slug).resolve()

    if not candidate.is_relative_to(root) or candidate == root:
        raise ValueError("Resolved export path escapes export_root.")
    return candidate


def export_project_artifacts(
    project: ProjectInfo,
    artifacts: list[Artifact],
    export_root: str | Path,
    requested_subdir: str | None = None,
    env_vars: list[str] | None = None,
) -> Path:
    """Write all project artifacts and a summary README.md into a safe export directory."""
    if not requested_subdir and project.workspace_dir:
        ws_root = validate_workspace_dir(project.workspace_dir)
        output_base = (ws_root / "agent-office-output").resolve()
        if not output_base.is_relative_to(ws_root):
            raise ValueError("Resolved workspace output path escapes workspace_dir.")
        target_dir = resolve_safe_export_dir(output_base, project.name, None)
    else:
        target_dir = resolve_safe_export_dir(export_root, project.name, requested_subdir)
    target_dir.mkdir(parents=True, exist_ok=True)

    # Group by step_key so the latest cycle writes to <file_name> and prior cycles to <stem>_cycle_<n><suffix>
    latest_cycle_by_step: dict[str, int] = {}
    for art in artifacts:
        key = art.step_key.value
        latest_cycle_by_step[key] = max(latest_cycle_by_step.get(key, 0), art.cycle)

    written_files: list[str] = []
    for art in artifacts:
        safe_name = Path(art.file_name).name
        if not safe_name or safe_name in {".", ".."}:
            continue
        is_latest = art.cycle == latest_cycle_by_step.get(art.step_key.value, 0)
        if not is_latest:
            p = Path(safe_name)
            safe_name = f"{p.stem}_cycle_{art.cycle}{p.suffix}"
        dest = (target_dir / safe_name).resolve()
        if not dest.is_relative_to(target_dir):
            raise ValueError(f"Unsafe artifact filename: {art.file_name}")
        dest.write_text(art.content, encoding="utf-8")
        written_files.append(safe_name)

    readme_lines = [
        f"# {project.name}",
        "",
        f"- **Project ID:** `{project.id}`",
        f"- **Type:** `{project.project_type.value}`",
        f"- **Status:** `{project.status.value}`",
        f"- **Total Tokens:** `{project.total_tokens}`",
        "",
        "## Generated Artifacts",
        *[f"- `{fname}`" for fname in written_files],
        "",
    ]
    (target_dir / "README.md").write_text("\n".join(readme_lines), encoding="utf-8")
    if env_vars:
        env_lines = [f"{name}=" for name in sorted(set(env_vars))]
        (target_dir / ".env.example").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    return target_dir
