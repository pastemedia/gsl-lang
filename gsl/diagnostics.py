"""Structured diagnostics, source spans, and stable CLI exit codes for GSL."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from enum import IntEnum
from typing import Any, Dict, List, Optional


class ExitCode(IntEnum):
    SUCCESS = 0
    SYNTAX_OR_TYPE_ERROR = 2
    RESOURCE_ERROR = 3
    UNSUPPORTED_OUTPUT = 4
    PREFLIGHT_FAILURE = 5
    IO_OR_SECURITY_ERROR = 6


@dataclass(frozen=True)
class SourceSpan:
    file: str = "<memory>"
    line: int = 1
    col: int = 1
    end_line: int = 1
    end_col: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.col}"


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: str  # "error" | "warning" | "info"
    message: str
    span: Optional[SourceSpan] = None
    node_id: Optional[str] = None
    hint: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.span is not None:
            data["span"] = self.span.to_dict()
        if self.node_id is not None:
            data["node_id"] = self.node_id
        if self.hint is not None:
            data["hint"] = self.hint
        return data

    def format_human(self) -> str:
        loc = f"{self.span}: " if self.span else ""
        node = f" [{self.node_id}]" if self.node_id else ""
        hint = f" (hint: {self.hint})" if self.hint else ""
        return f"{loc}{self.severity.upper()} {self.code}{node}: {self.message}{hint}"


class GSLError(Exception):
    """Base exception carrying one or more structured diagnostics."""

    def __init__(self, diagnostics: List[Diagnostic], exit_code: ExitCode = ExitCode.SYNTAX_OR_TYPE_ERROR):
        self.diagnostics = diagnostics
        self.exit_code = exit_code
        summary = "; ".join(d.format_human() for d in diagnostics)
        super().__init__(summary)
