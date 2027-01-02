"""AI-first deterministic AST patch engine for GSL (`gsl patch`, Section 9).

Allows design agents and tools to modify a named node, property, or palette token
without regenerating the entire GSL document.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List, Union

from .ast_nodes import Declaration, Directive, IdentValue, Module, Node, Rule
from .diagnostics import Diagnostic, ExitCode, GSLError
from .formatter import format_module
from .parser import parse_file, parse_source


def _parse_single_declaration(prop: str, value_str: str) -> Declaration:
    mod = parse_source(f"{prop}: {value_str};", filename="<patch>")
    if len(mod.items) != 1 or not isinstance(mod.items[0], Declaration) or mod.items[0].name != prop:
        raise GSLError(
            [Diagnostic("GSL-PATCH-001", "error", f"Invalid declaration value '{value_str}' for '{prop}'")],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )
    return mod.items[0]


FIELDS = {
    "set-prop": ("node_id", "property", "value"),
    "set-token": ("palette", "token", "value"),
    "add-node": ("parent_id", "source"),
    "remove-node": ("node_id",),
}


def reject(message):
    raise GSLError([Diagnostic("GSL-PATCH-011", "error", message)])


def matches(items, name):
    for item in items:
        if isinstance(item, Node) and item.name == name:
            yield item
        if isinstance(item, (Node, Directive)) and item.body:
            yield from matches(item.body, name)


def _find_node(items, node_id):
    found = list(matches(items, node_id))
    if len(found) > 1:
        reject(f"Ambiguous patch target '{node_id}'")
    return found[0] if found else None


def _remove_node(items: List[Any], node_id: str) -> bool:
    for idx, item in enumerate(items):
        if isinstance(item, Node):
            if item.name == node_id:
                del items[idx]
                return True
            if _remove_node(item.body, node_id):
                return True
        elif isinstance(item, Directive) and item.body:
            if _remove_node(item.body, node_id):
                return True
    return False


def apply_patches(source: str, ops: List[Dict[str, Any]], filename: str = "<memory>", *, expected_revision=None, base_dir=None, strict=False, project_root=None) -> str:
    """Apply a list of structured JSON patch operations to a GSL source string."""
    if expected_revision is not None and expected_revision != sha256(source.encode()).hexdigest():
        reject("Stale source revision")
    if not isinstance(ops, list):
        reject("Expected an array of patch operations")
    mod: Module = parse_source(source, filename=filename)

    for idx, op in enumerate(ops):
        if not isinstance(op, dict) or not isinstance(op.get("op"), str):
            reject(f"Invalid patch #{idx}")
        kind = op["op"]
        keys = FIELDS.get(kind, ())
        if set(op) != {"op", *keys} or any(not isinstance(op[k], str) or not op[k] for k in keys):
            reject(f"Invalid fields for patch #{idx} ({kind})")
        if kind == "set-prop":
            node_id = op.get("node_id")
            prop = op.get("property")
            val = op.get("value")
            if not node_id or not prop or val is None:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-002", "error", f"Patch #{idx} 'set-prop' requires node_id, property, value")],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            target = _find_node(mod.items, str(node_id))
            if target is None:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-003", "error", f"Patch #{idx}: node '{node_id}' not found")],
                    ExitCode.RESOURCE_ERROR,
                )
            new_decl = _parse_single_declaration(str(prop), str(val))
            replaced = False
            for bi, item in enumerate(target.body):
                if isinstance(item, Declaration) and item.name == prop:
                    target.body[bi] = new_decl
                    replaced = True
                    break
            if not replaced:
                target.body.insert(0, new_decl)

        elif kind == "set-token":
            pal_name = op.get("palette")
            tok_name = op.get("token")
            val = op.get("value")
            if not pal_name or not tok_name or val is None:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-004", "error", f"Patch #{idx} 'set-token' requires palette, token, value")],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            found_pal = None
            for item in mod.items:
                if (
                    isinstance(item, Directive)
                    and item.name in ("palette", "tokens")
                    and item.args
                    and isinstance(item.args[0], IdentValue)
                    and item.args[0].name == pal_name
                    and item.body is not None
                ):
                    if found_pal is not None:
                        reject("Ambiguous token namespace")
                    found_pal = item
            if found_pal is None:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-005", "error", f"Patch #{idx}: palette '{pal_name}' not found")],
                    ExitCode.RESOURCE_ERROR,
                )
            new_decl = _parse_single_declaration(str(tok_name), str(val))
            replaced = False
            for bi, item in enumerate(found_pal.body):
                if isinstance(item, Declaration) and item.name == tok_name:
                    found_pal.body[bi] = new_decl
                    replaced = True
                    break
            if not replaced:
                found_pal.body.append(new_decl)

        elif kind == "add-node":
            parent_id = op.get("parent_id")
            node_src = op.get("source")
            if not parent_id or not node_src:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-006", "error", f"Patch #{idx} 'add-node' requires parent_id and source")],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            parent = _find_node(mod.items, str(parent_id))
            if parent is None:
                raise GSLError(
                    [Diagnostic("GSL-PATCH-007", "error", f"Patch #{idx}: parent node '{parent_id}' not found")],
                    ExitCode.RESOURCE_ERROR,
                )
            sub_mod = parse_source(str(node_src), filename="<patch-node>")
            if len(sub_mod.items) != 1 or not isinstance(sub_mod.items[0], Node):
                raise GSLError(
                    [Diagnostic("GSL-PATCH-008", "error", f"Patch #{idx} 'add-node' source must be a single GSL node")],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            parent.body.append(sub_mod.items[0])

        elif kind == "remove-node":
            node_id = op.get("node_id")
            if not _find_node(mod.items, node_id) or not _remove_node(mod.items, str(node_id)):
                raise GSLError(
                    [Diagnostic("GSL-PATCH-009", "error", f"Patch #{idx}: node '{node_id}' not found for removal")],
                    ExitCode.RESOURCE_ERROR,
                )
        else:
            raise GSLError(
                [Diagnostic("GSL-PATCH-010", "error", f"Unsupported patch op '{kind}'")],
                ExitCode.UNSUPPORTED_OUTPUT,
            )

    from .semantics import SemanticCompiler
    from .preflight import enforce_output
    result = format_module(mod)
    compiler = SemanticCompiler(base_dir=base_dir or Path(filename).parent, strict=strict)
    gir = compiler.compile(parse_file(Path(compiler.base_dir) / Path(filename).name, source=result, project_root=project_root), raw_source=result)
    if strict:
        enforce_output(gir, strict=True)
    return result
