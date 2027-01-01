"""Typed AST dataclasses for GSL v0.7."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Union

from .diagnostics import SourceSpan


@dataclass
class NumberValue:
    value: float
    raw: str
    unit: Optional[str]
    span: SourceSpan


@dataclass
class StringValue:
    value: str
    span: SourceSpan


@dataclass
class ColorHexValue:
    raw: str
    span: SourceSpan


@dataclass
class IdentValue:
    name: str
    span: SourceSpan


@dataclass
class ReferenceValue:
    namespace: str
    member: str
    span: SourceSpan


@dataclass
class FunctionValue:
    name: str
    args: List["ValueExpr"]
    span: SourceSpan


ValueExpr = Union[
    NumberValue,
    StringValue,
    ColorHexValue,
    IdentValue,
    ReferenceValue,
    FunctionValue,
]


@dataclass
class Declaration:
    name: str
    values: List[ValueExpr]
    span: SourceSpan


@dataclass
class Directive:
    name: str
    args: List[ValueExpr]
    body: Optional[List[Union[Declaration, "Node", "Rule"]]]
    span: SourceSpan


@dataclass
class Node:
    kind: str
    name: str
    body: List[Union[Declaration, "Node", "Rule"]] = field(default_factory=list)
    span: SourceSpan = field(default_factory=SourceSpan)


@dataclass
class Rule:
    selector: str  # e.g. "#poster", ".heading", "h1"
    selector_kind: str  # "id" | "class" | "type"
    body: List[Declaration] = field(default_factory=list)
    span: SourceSpan = field(default_factory=SourceSpan)


@dataclass
class Module:
    file: str
    items: List[Union[Directive, Declaration, Node, Rule]] = field(default_factory=list)
