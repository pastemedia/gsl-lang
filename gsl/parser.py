"""Recursive descent parser for GSL v0.7 with local @import cycle detection."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Set, Union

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
from .diagnostics import Diagnostic, ExitCode, GSLError, SourceSpan
from .lexer import Token, tokenize

NODE_KINDS = frozenset(
    {
        "document",
        "page",
        "layer",
        "group",
        "rect",
        "circle",
        "ellipse",
        "line",
        "path",
        "text",
        "image",
        "mask",
        "qrcode",
        "barcode",
        "table",
        "polygon",
        "star",
        "output",
        "use",
        "instance",
        "slot",
        "span",
    }
)


class Parser:
    def __init__(self, tokens: List[Token], filename: str = "<memory>"):
        self.tokens = tokens
        self.filename = filename
        self.pos = 0

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def expect(self, kind: str, msg: Optional[str] = None) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            raise GSLError(
                [
                    Diagnostic(
                        "GSL-PARSE-001",
                        "error",
                        msg or f"Expected {kind}, got {tok.kind} ('{tok.value}')",
                        tok.span,
                    )
                ],
                ExitCode.SYNTAX_OR_TYPE_ERROR,
            )
        return self.advance()

    def parse_module(self) -> Module:
        items: List[Union[Directive, Declaration, Node, Rule]] = []
        while self.peek().kind != "EOF":
            items.append(self.parse_item(allow_directive=True))
        return Module(file=self.filename, items=items)

    def parse_item(self, allow_directive: bool = False) -> Union[Directive, Declaration, Node, Rule]:
        tok = self.peek()

        if tok.kind == "AT":
            if not allow_directive:
                raise GSLError(
                    [Diagnostic("GSL-PARSE-002", "error", "Directives are only valid at module top level", tok.span)],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            return self.parse_directive()

        # Selector rule: #id { ... } or .class { ... }
        if tok.kind in ("HASH_IDENT", "DOT_IDENT"):
            return self.parse_rule()

        if tok.kind == "IDENT":
            nxt = self.peek(1)
            # Declaration: ident : value-list ;
            if nxt.kind == "COLON":
                return self.parse_declaration()
            # Node: kind ident { ... }
            if tok.value in NODE_KINDS and nxt.kind == "IDENT" and self.peek(2).kind == "LBRACE":
                return self.parse_node()
            # Type selector rule: ident { ... }
            if nxt.kind == "LBRACE":
                return self.parse_rule()
            raise GSLError(
                [
                    Diagnostic(
                        "GSL-PARSE-003",
                        "error",
                        f"Unexpected token sequence starting at '{tok.value}' followed by '{nxt.value}'",
                        tok.span,
                    )
                ],
                ExitCode.SYNTAX_OR_TYPE_ERROR,
            )

        raise GSLError(
            [Diagnostic("GSL-PARSE-004", "error", f"Unexpected token '{tok.value}' ({tok.kind})", tok.span)],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )

    def parse_directive(self) -> Directive:
        at_tok = self.expect("AT")
        name_tok = self.expect("IDENT", "Expected directive name after '@'")
        args: List[ValueExpr] = []
        while self.peek().kind not in ("SEMI", "LBRACE", "EOF"):
            args.append(self.parse_value())
            if self.peek().kind == "COMMA":
                self.advance()

        body = None
        if self.peek().kind == "LBRACE":
            body = self.parse_block()
            end_span = self.tokens[self.pos - 1].span
        else:
            semi = self.expect("SEMI", f"Expected ';' or '{{' after directive '@{name_tok.value}'")
            end_span = semi.span

        span = SourceSpan(self.filename, at_tok.span.line, at_tok.span.col, end_span.end_line, end_span.end_col)
        return Directive(name=name_tok.value, args=args, body=body, span=span)

    def parse_node(self) -> Node:
        kind_tok = self.expect("IDENT")
        name_tok = self.expect("IDENT", f"Expected node identifier after '{kind_tok.value}'")
        body = self.parse_block()
        end_span = self.tokens[self.pos - 1].span
        span = SourceSpan(self.filename, kind_tok.span.line, kind_tok.span.col, end_span.end_line, end_span.end_col)
        return Node(kind=kind_tok.value, name=name_tok.value, body=body, span=span)

    def parse_rule(self) -> Rule:
        sel_tok = self.advance()
        if sel_tok.kind == "HASH_IDENT":
            sel_kind = "id"
        elif sel_tok.kind == "DOT_IDENT":
            sel_kind = "class"
        else:
            sel_kind = "type"

        self.expect("LBRACE", f"Expected '{{' after selector '{sel_tok.value}'")
        decls: List[Declaration] = []
        while self.peek().kind not in ("RBRACE", "EOF"):
            decls.append(self.parse_declaration())
        rbrace = self.expect("RBRACE", "Expected '}' to close style rule")
        span = SourceSpan(self.filename, sel_tok.span.line, sel_tok.span.col, rbrace.span.end_line, rbrace.span.end_col)
        return Rule(selector=sel_tok.value, selector_kind=sel_kind, body=decls, span=span)

    def parse_block(self) -> List[Union[Declaration, Node, Rule]]:
        self.expect("LBRACE")
        items: List[Union[Declaration, Node, Rule]] = []
        while self.peek().kind not in ("RBRACE", "EOF"):
            items.append(self.parse_item(allow_directive=False))
        self.expect("RBRACE", "Expected '}' to close block")
        return items

    def parse_declaration(self) -> Declaration:
        name_tok = self.expect("IDENT", "Expected property name")
        self.expect("COLON", f"Expected ':' after property '{name_tok.value}'")
        values: List[ValueExpr] = []
        while self.peek().kind not in ("SEMI", "RBRACE", "EOF"):
            if self.peek().kind == "OFFSET" and len(values) == 1 and isinstance(values[0], ReferenceValue):
                sign = self.advance().value
                offset = self.parse_value()
                if not isinstance(offset, NumberValue) or offset.raw.startswith(("+", "-")):
                    raise GSLError([Diagnostic("GSL-PARSE-008", "error", "Expected unsigned offset", offset.span)], ExitCode.SYNTAX_OR_TYPE_ERROR)
                offset.raw = sign + offset.raw
                offset.value = float(offset.raw)
                values.append(offset)
                continue
            values.append(self.parse_value())
            if self.peek().kind == "COMMA":
                self.advance()
        if not values:
            raise GSLError(
                [Diagnostic("GSL-PARSE-005", "error", f"Property '{name_tok.value}' requires a value", name_tok.span)],
                ExitCode.SYNTAX_OR_TYPE_ERROR,
            )
        semi = self.expect("SEMI", f"Expected ';' after declaration '{name_tok.value}'")
        span = SourceSpan(self.filename, name_tok.span.line, name_tok.span.col, semi.span.end_line, semi.span.end_col)
        return Declaration(name=name_tok.value, values=values, span=span)

    def parse_math(self, precedence: int = 0) -> ValueExpr:
        if self.peek().kind == "LPAREN":
            start = self.advance()
            left = FunctionValue("()", [self.parse_math()], start.span)
            self.expect("RPAREN")
        else:
            left = self.parse_value()
        while self.peek().kind in ("OFFSET", "OP"):
            level = 1 if self.peek().kind == "OFFSET" else 2
            if level <= precedence:
                break
            op = self.advance()
            left = FunctionValue(op.value, [left, self.parse_math(level)], op.span)
        return left

    def parse_value(self) -> ValueExpr:
        tok = self.peek()

        if tok.kind == "NUMBER":
            self.advance()
            unit: Optional[str] = None
            end_span = tok.span
            if self.peek().kind == "UNIT":
                u_tok = self.advance()
                unit = u_tok.value
                end_span = u_tok.span
            span = SourceSpan(self.filename, tok.span.line, tok.span.col, end_span.end_line, end_span.end_col)
            return NumberValue(value=float(tok.value), raw=tok.value, unit=unit, span=span)

        if tok.kind == "STRING":
            self.advance()
            return StringValue(value=tok.value, span=tok.span)

        if tok.kind == "COLOR_HEX":
            self.advance()
            return ColorHexValue(raw=tok.value, span=tok.span)

        if tok.kind == "IDENT":
            self.advance()
            if self.peek().kind == "LPAREN":
                self.advance()
                args: List[ValueExpr] = []
                while self.peek().kind not in ("RPAREN", "EOF"):
                    if tok.value in ("calc", "min", "max", "clamp"):
                        args.append(self.parse_math())
                        if self.peek().kind != "COMMA":
                            break
                    else:
                        args.append(self.parse_value())
                    if self.peek().kind == "COMMA":
                        self.advance()
                rparen = self.expect("RPAREN", f"Expected ')' after arguments to '{tok.value}()'")
                span = SourceSpan(self.filename, tok.span.line, tok.span.col, rparen.span.end_line, rparen.span.end_col)
                return FunctionValue(name=tok.value, args=args, span=span)

            if self.peek().kind == "DOT":
                self.advance()
                member_tok = self.expect("IDENT", f"Expected member name after '{tok.value}.'")
                span = SourceSpan(
                    self.filename, tok.span.line, tok.span.col, member_tok.span.end_line, member_tok.span.end_col
                )
                return ReferenceValue(namespace=tok.value, member=member_tok.value, span=span)

            return IdentValue(name=tok.value, span=tok.span)

        raise GSLError(
            [Diagnostic("GSL-PARSE-006", "error", f"Expected value expression, got '{tok.value}' ({tok.kind})", tok.span)],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )


def parse_source(source: str, filename: str = "<memory>") -> Module:
    tokens = tokenize(source, filename=filename)
    return Parser(tokens, filename=filename).parse_module()


def parse_file(path: str | Path, _visited: Optional[Set[Path]] = None, *,
               source: Optional[str] = None, dependencies: Optional[Set[Path]] = None,
               project_root: Optional[Path] = None) -> Module:
    """Parse a .gsl file and resolve local @import directives with cycle detection."""
    resolved = Path(path).resolve()
    if source is None and not resolved.exists():
        raise GSLError(
            [Diagnostic("GSL-IO-001", "error", f"Source file not found: {path}")],
            ExitCode.RESOURCE_ERROR,
        )
    visited = set() if _visited is None else set(_visited)
    if resolved in visited:
        raise GSLError(
            [Diagnostic("GSL-IMPORT-001", "error", f"Circular @import detected involving '{resolved.name}'")],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )
    visited.add(resolved)

    text = source if source is not None else resolved.read_text(encoding="utf-8")
    mod = parse_source(text, filename=str(resolved))

    expanded_items: List[Union[Directive, Declaration, Node, Rule]] = []
    for item in mod.items:
        if isinstance(item, Directive) and item.name == "import":
            if len(item.args) != 1 or not isinstance(item.args[0], StringValue):
                raise GSLError(
                    [Diagnostic("GSL-IMPORT-002", "error", "@import requires a single relative string path", item.span)],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            rel = item.args[0].value
            if rel.startswith(("http://", "https://", "file://")) or Path(rel).is_absolute():
                raise GSLError(
                    [Diagnostic("GSL-IMPORT-003", "error", f"Remote or absolute @import forbidden: '{rel}'", item.span)],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )
            imp_path = (resolved.parent / rel).resolve()
            if project_root is not None and not imp_path.is_relative_to(project_root):
                raise GSLError([Diagnostic("GSL-IMPORT-003", "error",
                    f"Import outside project directory: {rel}", item.span)], ExitCode.IO_OR_SECURITY_ERROR)
            if not imp_path.is_file():
                raise GSLError(
                    [Diagnostic("GSL-IMPORT-004", "error", f"Imported file not found: '{rel}'", item.span)],
                    ExitCode.RESOURCE_ERROR,
                )
            if dependencies is not None:
                dependencies.add(imp_path)
            imp_mod = parse_file(imp_path, _visited=visited, dependencies=dependencies, project_root=project_root)
            for sub in imp_mod.items:
                if isinstance(sub, Directive) and sub.name == "version":
                    continue
                expanded_items.append(sub)
        else:
            expanded_items.append(item)

    return Module(file=str(resolved), items=expanded_items)
