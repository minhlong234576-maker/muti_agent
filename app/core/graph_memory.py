"""GraphCode Agent Memory: AST/symbol code graph + episodic decision/issue graph in SQLite."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from .models import AgentId, ArchitectContract, ReviewIssue
from .storage import OfficeStorage
from .workspace import IGNORED_DIRS, _is_sensitive_name

_JS_IMPORT_RE = re.compile(r"""import\s+.*?\s+from\s+['"]([^'"]+)['"]""")
_JS_FUNC_RE = re.compile(r"""(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)|class\s+([A-Za-z_]\w*)""")


class GraphCodeMemory:
    """Builds and queries a persistent code & decision knowledge graph for agents."""

    def __init__(self, storage: OfficeStorage) -> None:
        self.storage = storage

    async def index_workspace(
        self,
        scope_id: str,
        workspace_path: Path,
        max_files: int = 120,
        max_file_bytes: int = 128_000,
    ) -> dict[str, int]:
        """Parse Python AST & JS/TS symbols/imports into graph_nodes and graph_edges."""
        root = workspace_path.resolve()
        nodes_added = 0
        edges_added = 0
        files_scanned = 0

        for path in sorted(root.rglob("*")):
            if files_scanned >= max_files:
                break
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root)
            if any(part in IGNORED_DIRS for part in rel.parts):
                continue
            if _is_sensitive_name(path.name):
                continue
            if path.suffix.lower() not in {".py", ".js", ".ts", ".jsx", ".tsx"}:
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            try:
                if resolved.stat().st_size > max_file_bytes:
                    continue
                source = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            files_scanned += 1
            rel_posix = rel.as_posix()
            file_node_id = f"file:{rel_posix}"
            await self.storage.upsert_graph_node(
                scope_id, file_node_id, "file", rel_posix, {"path": rel_posix, "ext": path.suffix}
            )
            nodes_added += 1

            if path.suffix.lower() == ".py":
                n, e = await self._index_python_ast(scope_id, file_node_id, rel_posix, source)
            else:
                n, e = await self._index_js_symbols(scope_id, file_node_id, rel_posix, source)
            nodes_added += n
            edges_added += e

        return {"files": files_scanned, "nodes": nodes_added, "edges": edges_added}

    async def _index_python_ast(
        self, scope_id: str, file_node_id: str, rel_posix: str, source: str
    ) -> tuple[int, int]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return 0, 0

        nodes = 0
        edges = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                cid = f"class:{rel_posix}:{node.name}"
                await self.storage.upsert_graph_node(
                    scope_id, cid, "class", node.name, {"file": rel_posix, "line": node.lineno}
                )
                await self.storage.upsert_graph_edge(scope_id, file_node_id, cid, "DEFINES")
                nodes += 1
                edges += 1
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fid = f"func:{rel_posix}:{node.name}"
                await self.storage.upsert_graph_node(
                    scope_id, fid, "function", node.name, {"file": rel_posix, "line": node.lineno}
                )
                await self.storage.upsert_graph_edge(scope_id, file_node_id, fid, "DEFINES")
                nodes += 1
                edges += 1
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    mid = f"module:{alias.name}"
                    await self.storage.upsert_graph_node(scope_id, mid, "module", alias.name, {})
                    await self.storage.upsert_graph_edge(scope_id, file_node_id, mid, "IMPORTS")
                    nodes += 1
                    edges += 1
            elif isinstance(node, ast.ImportFrom) and node.module:
                mid = f"module:{node.module}"
                await self.storage.upsert_graph_node(scope_id, mid, "module", node.module, {})
                await self.storage.upsert_graph_edge(scope_id, file_node_id, mid, "IMPORTS")
                nodes += 1
                edges += 1
        return nodes, edges

    async def _index_js_symbols(
        self, scope_id: str, file_node_id: str, rel_posix: str, source: str
    ) -> tuple[int, int]:
        nodes = 0
        edges = 0
        for imp in _JS_IMPORT_RE.findall(source):
            mid = f"module:{imp}"
            await self.storage.upsert_graph_node(scope_id, mid, "module", imp, {})
            await self.storage.upsert_graph_edge(scope_id, file_node_id, mid, "IMPORTS")
            nodes += 1
            edges += 1
        for fn_name, cls_name in _JS_FUNC_RE.findall(source):
            sym = fn_name or cls_name
            kind = "function" if fn_name else "class"
            sid = f"{kind}:{rel_posix}:{sym}"
            await self.storage.upsert_graph_node(scope_id, sid, kind, sym, {"file": rel_posix})
            await self.storage.upsert_graph_edge(scope_id, file_node_id, sid, "DEFINES")
            nodes += 1
            edges += 1
        return nodes, edges

    async def record_architect_contract(self, scope_id: str, contract: ArchitectContract) -> None:
        arch_id = "decision:architect_contract"
        await self.storage.upsert_graph_node(
            scope_id,
            arch_id,
            "decision",
            f"Stack: {contract.target_stack} | Auth: {contract.auth_strategy}",
            contract.model_dump(),
        )
        for ep in contract.api_endpoints[:20]:
            ep_id = f"endpoint:{ep}"
            await self.storage.upsert_graph_node(scope_id, ep_id, "endpoint", ep, {})
            await self.storage.upsert_graph_edge(scope_id, arch_id, ep_id, "SPECIFIES")

    async def record_qa_issues(self, scope_id: str, cycle: int, issues: list[ReviewIssue]) -> None:
        for issue in issues:
            issue_node = f"issue:{cycle}:{issue.id}"
            await self.storage.upsert_graph_node(
                scope_id,
                issue_node,
                "issue",
                f"[{issue.severity}] {issue.owner.value}: {issue.description}",
                issue.model_dump(),
            )
            owner_node = f"agent:{issue.owner.value}"
            await self.storage.upsert_graph_node(scope_id, owner_node, "agent", issue.owner.value, {})
            await self.storage.upsert_graph_edge(scope_id, issue_node, owner_node, "ASSIGNED_TO")

    async def query_memory_context(
        self, scope_id: str, agent_id: AgentId, max_chars: int = 2400
    ) -> str:
        """Retrieve relevant graph nodes & edges as compact structured memory for an agent."""
        nodes = await self.storage.get_graph_nodes(scope_id, limit=250)
        edges = await self.storage.get_graph_edges(scope_id, limit=400)
        if not nodes:
            return ""

        files = [n for n in nodes if n["kind"] == "file"]
        symbols = [n for n in nodes if n["kind"] in {"class", "function"}]
        decisions = [n for n in nodes if n["kind"] in {"decision", "endpoint"}]
        issues = [n for n in nodes if n["kind"] == "issue"]

        lines: list[str] = [
            f"GraphCode Memory ({len(nodes)} nodes, {len(edges)} edges) for {agent_id.value}:"
        ]
        if decisions:
            lines.append("Architectural Decisions:")
            for d in decisions[:10]:
                lines.append(f"- {d['label']}")
        if issues:
            lines.append("Prior QA/Security Lessons:")
            for iss in issues[-8:]:
                lines.append(f"- {iss['label']}")
        if files:
            lines.append("Indexed Code Graph Files & Key Symbols:")
            by_file: dict[str, list[str]] = {}
            for sym in symbols:
                meta = json.loads(sym["meta_json"] or "{}")
                fpath = meta.get("file", "")
                if fpath:
                    by_file.setdefault(fpath, []).append(sym["label"])
            for f in files[:20]:
                syms = by_file.get(f["label"], [])
                sym_str = f" -> [{', '.join(syms[:6])}]" if syms else ""
                lines.append(f"- {f['label']}{sym_str}")

        out = "\n".join(lines)
        return out[:max_chars] if len(out) > max_chars else out
