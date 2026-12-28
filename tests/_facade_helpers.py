"""Shared AST helpers for acyclic module-DAG and facade parity tests."""

from __future__ import annotations

import ast
from pathlib import Path


def follow_me_imports(path: Path) -> set[str]:
    """Return every `follow_me.*` module imported anywhere in `path`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "follow_me" or alias.name.startswith("follow_me."):
                    mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    mods.add(f"follow_me.{node.module}")
                else:
                    for alias in node.names:
                        mods.add(f"follow_me.{alias.name}")
            elif node.module == "follow_me":
                for alias in node.names:
                    mods.add(f"follow_me.{alias.name}")
            elif node.module and node.module.startswith("follow_me."):
                mods.add(node.module)
    return mods


def top_level_defs(path: Path) -> set[str]:
    """Return top-level function and class names defined directly in `path`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


def ast_all(path: Path) -> tuple[str, ...]:
    """Parse and validate a literal public `__all__` tuple/list in `path`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    val = ast.literal_eval(node.value)
                    assert isinstance(val, (tuple, list)) and val
                    assert all(isinstance(x, str) and not x.startswith("_") for x in val)
                    assert len(val) == len(set(val))
                    return tuple(val)
    raise AssertionError(f"missing literal __all__ in {path.name}")


_follow_me_imports = follow_me_imports
_top_level_defs = top_level_defs
_ast_all = ast_all
