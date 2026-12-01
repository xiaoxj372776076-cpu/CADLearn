"""A transparent source-policy check, not a Python security sandbox."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path


ALLOWED_IMPORTS = {"__future__", "cadquery", "math", "sys", "typing", "dataclasses"}
ALLOWED_OCP_IMPORTS = {"OCP.BRepOffsetAPI"}
FORBIDDEN_NAMES = {"open", "eval", "exec", "compile", "__import__", "input"}
FORBIDDEN_ATTRIBUTES = {
    "importers", "importStep", "importBrep", "importBRep", "importStl", "importShape",
    "read", "read_text", "read_bytes", "readline", "Read", "Read_s", "ReadFile",
    "deserialize", "loads", "load", "frombuffer", "fromfile",
}


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def audit_program(path: Path) -> dict:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    failures = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS and alias.name not in ALLOWED_OCP_IMPORTS:
                    failures.append(f"line {node.lineno}: disallowed import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or (module.split(".")[0] not in ALLOWED_IMPORTS and module not in ALLOWED_OCP_IMPORTS):
                failures.append(f"line {node.lineno}: disallowed import from {node.module}")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
            failures.append(f"line {node.lineno}: reference/file API {node.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_NAMES:
            failures.append(f"line {node.lineno}: dynamic/file call {node.func.id}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "CASCADE Topology" in node.value or "DBRep_DrawableShape" in node.value:
                failures.append(f"line {node.lineno}: serialized BREP payload")
    builders = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "build"]
    if len(builders) != 1:
        failures.append("exactly one top-level build() function is required")
    if failures:
        raise ValueError("Reconstruction source-policy check failed: " + "; ".join(failures))
    return {
        "passed": True,
        "sha256": digest_file(path),
        "line_count": len(source.splitlines()),
        "scope": "Static source audit and trusted independent reconstruction; not an adversarial sandbox.",
    }
