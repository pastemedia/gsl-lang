"""Canonical deterministic formatter for GSL v0.7 (`gsl fmt`)."""

from __future__ import annotations

from typing import List, Union

from .ast_nodes import (
    ColorHexValue,
    Declaration,
    Directive,
    FunctionValue,
    IdentValue,
    Module,
    Node,
    NumberValue,
    ReferenceValue,
    Rule,
    StringValue,
    ValueExpr,
)
from .parser import parse_source


def _escape_string(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )


def _fmt_value(v: ValueExpr) -> str:
    if isinstance(v, NumberValue):
        unit = v.unit or ""
        return f"{v.raw}{unit}"
    if isinstance(v, StringValue):
        return f'"{_escape_string(v.value)}"'
    if isinstance(v, ColorHexValue):
        return v.raw.lower()
    if isinstance(v, IdentValue):
        return v.name
    if isinstance(v, ReferenceValue):
        return f"{v.namespace}.{v.member}"
    if isinstance(v, FunctionValue):
        if v.name in ("+", "-", "*", "/"):
            return f"{_fmt_value(v.args[0])} {v.name} {_fmt_value(v.args[1])}"
        if v.name == "()":
            return f"({_fmt_value(v.args[0])})"
        args_str = ", ".join(_fmt_value(a) for a in v.args)
        return f"{v.name}({args_str})"
    return str(v)


def _fmt_item(item: Union[Directive, Declaration, Node, Rule], indent: int = 0) -> List[str]:
    pad = "  " * indent
    lines: List[str] = []

    if isinstance(item, Declaration):
        vals = " ".join(_fmt_value(v) for v in item.values)
        lines.append(f"{pad}{item.name}: {vals};")
        return lines

    if isinstance(item, Directive):
        args_str = (" " + " ".join(_fmt_value(a) for a in item.args)) if item.args else ""
        if item.body is None:
            lines.append(f"{pad}@{item.name}{args_str};")
        else:
            lines.append(f"{pad}@{item.name}{args_str} {{")
            for child in item.body:
                lines.extend(_fmt_item(child, indent + 1))
            lines.append(f"{pad}}}")
        return lines

    if isinstance(item, Rule):
        lines.append(f"{pad}{item.selector} {{")
        for decl in item.body:
            lines.extend(_fmt_item(decl, indent + 1))
        lines.append(f"{pad}}}")
        return lines

    if isinstance(item, Node):
        lines.append(f"{pad}{item.kind} {item.name} {{")
        for idx, child in enumerate(item.body):
            if idx > 0 and isinstance(child, Node) and isinstance(item.body[idx - 1], Declaration):
                lines.append("")
            lines.extend(_fmt_item(child, indent + 1))
        lines.append(f"{pad}}}")
        return lines

    return lines


def format_module(mod: Module) -> str:
    out: List[str] = []
    for idx, item in enumerate(mod.items):
        if idx > 0 and isinstance(item, (Node, Rule)):
            out.append("")
        out.extend(_fmt_item(item, 0))
    return "\n".join(out) + "\n"


def format_source(source: str, filename: str = "<memory>") -> str:
    mod = parse_source(source, filename=filename)
    return format_module(mod)
