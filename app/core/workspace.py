"""Workspace folder validation, bounded context scanning, and subprocess native folder picker."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ssh",
    ".aws",
    ".gnupg",
    "dist",
    "build",
}

SENSITIVE_FILE_PREFIXES = (".env", "secrets.")
SENSITIVE_FILE_NAMES = {"credentials.json", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc"}
SENSITIVE_SUFFIXES = (".key", ".pem", ".pfx", ".p12", ".ovpn")

FORBIDDEN_SYSTEM_PATHS = [
    Path("C:/Windows"),
    Path("C:/Program Files"),
    Path("C:/Program Files (x86)"),
    Path("C:/ProgramData"),
    Path.home() / ".ssh",
    Path.home() / ".aws",
    Path.home() / ".gnupg",
    Path.home() / "AppData" / "Roaming",
    Path("/etc"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/System"),
]


def _is_sensitive_name(name: str) -> bool:
    low = name.lower()
    return (
        low in SENSITIVE_FILE_NAMES
        or low.startswith(SENSITIVE_FILE_PREFIXES)
        or low.endswith(SENSITIVE_SUFFIXES)
    )


def validate_workspace_dir(path_str: str) -> Path:
    """Validate that path_str is an existing non-system, non-root, non-home directory."""
    cleaned = path_str.strip()
    if not cleaned or "\x00" in cleaned:
        raise ValueError("Workspace path cannot be empty or contain null bytes.")

    candidate = Path(cleaned).expanduser()
    if candidate.is_symlink():
        raise ValueError("Workspace directory cannot be a symlink.")

    resolved = candidate.resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError(f"Directory does not exist: {resolved}")

    # Block drive roots (e.g. C:\, V:\, /)
    if resolved.parent == resolved:
        raise ValueError("Cannot use a drive root as workspace directory.")

    # Block user home root (e.g. C:\Users\<user>)
    home_resolved = Path.home().resolve()
    if resolved == home_resolved:
        raise ValueError("Cannot use user home directory directly as workspace.")

    for sys_path in FORBIDDEN_SYSTEM_PATHS:
        try:
            sys_res = sys_path.resolve()
            if resolved == sys_res or resolved.is_relative_to(sys_res):
                raise ValueError(f"System directory is forbidden: {resolved}")
        except OSError:
            continue

    return resolved


def _safe_read_text(file_path: Path, root: Path, limit: int) -> str | None:
    if file_path.is_symlink() or not file_path.is_file():
        return None
    resolved = file_path.resolve()
    if not resolved.is_relative_to(root):
        return None
    try:
        return resolved.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return None


def scan_workspace_summary(
    workspace_path: Path,
    max_entries: int = 60,
    max_chars: int = 3500,
) -> str:
    """Scan up to 2 directory levels safely and return a bounded summary string."""
    root = workspace_path.resolve()
    tree_lines: list[str] = []
    count = 0

    def _walk(current: Path, depth: int, prefix: str) -> None:
        nonlocal count
        if depth > 2 or count >= max_entries:
            return
        try:
            entries = sorted(current.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return

        for entry in entries:
            if count >= max_entries:
                break
            if entry.is_symlink():
                continue
            name = entry.name
            if entry.is_dir():
                if name in IGNORED_DIRS:
                    continue
                tree_lines.append(f"{prefix}{name}/")
                count += 1
                _walk(entry, depth + 1, prefix + "  ")
            else:
                if _is_sensitive_name(name):
                    continue
                tree_lines.append(f"{prefix}{name}")
                count += 1

    _walk(root, 1, "- ")
    sections: list[str] = [f"Workspace Root: {root}", "Directory Tree:"]
    sections.append("\n".join(tree_lines) if tree_lines else "(empty directory)")

    # Extract concise metadata from package.json / pyproject.toml / README.md
    pkg_text = _safe_read_text(root / "package.json", root, 4000)
    if pkg_text:
        try:
            pkg = json.loads(pkg_text)
            brief = {
                k: pkg[k]
                for k in ("name", "scripts", "dependencies", "devDependencies")
                if k in pkg
            }
            sections.append("package.json (summary):\n" + json.dumps(brief, indent=2)[:1000])
        except json.JSONDecodeError:
            pass

    py_text = _safe_read_text(root / "pyproject.toml", root, 1000)
    if py_text:
        sections.append("pyproject.toml (head):\n" + py_text)

    readme_text = _safe_read_text(root / "README.md", root, 1500)
    if readme_text:
        sections.append("README.md (excerpt):\n" + readme_text)

    combined = "\n\n".join(sections)
    if len(combined) > max_chars:
        return combined[: max_chars - 20] + "\n... [truncated]"
    return combined


_PICKER_SCRIPT = (
    "import sys, tkinter as tk; from tkinter import filedialog; "
    "sys.stdout.reconfigure(encoding='utf-8'); "
    "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update(); "
    "p = filedialog.askdirectory(title='Select Project Workspace Folder', parent=r); "
    "r.destroy(); print(p or '', end='')"
)


async def pick_folder_subprocess(timeout_seconds: int = 120) -> str | None:
    """Open native folder picker in an isolated subprocess with UTF-8 and topmost focus."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PICKER_SCRIPT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError(f"Folder picker timed out after {timeout_seconds}s.")

    if proc.returncode != 0:
        err = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Folder picker failed: {err or f'exit {proc.returncode}'}")

    selected = stdout_bytes.decode("utf-8", errors="replace").strip()
    return selected or None
