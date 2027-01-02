"""Lexer / tokenizer for GSL v0.7 with Unicode escapes, explicit units, and source spans."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .diagnostics import Diagnostic, ExitCode, GSLError, SourceSpan
from .units import ALL_UNITS

HEX_CHARS = frozenset("0123456789abcdefABCDEF")


@dataclass(frozen=True)
class Token:
    kind: str  # AT, IDENT, HASH_IDENT, DOT_IDENT, COLOR_HEX, NUMBER, UNIT, STRING, LBRACE, RBRACE, LPAREN, RPAREN, COLON, SEMI, COMMA, DOT, EOF
    value: str
    span: SourceSpan


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch == "_"


def _is_ident_cont(ch: str) -> bool:
    return ch.isalnum() or ch in ("_", "-")


def tokenize(source: str, filename: str = "<memory>") -> List[Token]:
    tokens: List[Token] = []
    n = len(source)
    i = 0
    line = 1
    col = 1

    def advance(count: int = 1) -> None:
        nonlocal i, line, col
        for _ in range(count):
            if i < n:
                if source[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                i += 1

    def make_span(s_line: int, s_col: int) -> SourceSpan:
        return SourceSpan(filename, s_line, s_col, line, col)

    while i < n:
        ch = source[i]

        # Whitespace
        if ch in " \t\r\n":
            advance()
            continue

        # Line comment //
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                advance()
            continue

        # Block comment /* ... */
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            s_line, s_col = line, col
            advance(2)
            closed = False
            while i + 1 < n:
                if source[i] == "*" and source[i + 1] == "/":
                    advance(2)
                    closed = True
                    break
                advance()
            if not closed:
                raise GSLError(
                    [Diagnostic("GSL-LEX-001", "error", "Unterminated block comment", make_span(s_line, s_col))],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            continue

        s_line, s_col = line, col

        if ch in "*/":
            advance()
            tokens.append(Token("OP", ch, make_span(s_line, s_col)))
            continue

        # Single-char punctuation
        if ch == "@":
            advance()
            tokens.append(Token("AT", "@", make_span(s_line, s_col)))
            continue
        if ch == "{":
            advance()
            tokens.append(Token("LBRACE", "{", make_span(s_line, s_col)))
            continue
        if ch == "}":
            advance()
            tokens.append(Token("RBRACE", "}", make_span(s_line, s_col)))
            continue
        if ch == "(":
            advance()
            tokens.append(Token("LPAREN", "(", make_span(s_line, s_col)))
            continue
        if ch == ")":
            advance()
            tokens.append(Token("RPAREN", ")", make_span(s_line, s_col)))
            continue
        if ch == ":":
            advance()
            tokens.append(Token("COLON", ":", make_span(s_line, s_col)))
            continue
        if ch == ";":
            advance()
            tokens.append(Token("SEMI", ";", make_span(s_line, s_col)))
            continue
        if ch == ",":
            advance()
            tokens.append(Token("COMMA", ",", make_span(s_line, s_col)))
            continue

        # String literal with Unicode escapes
        if ch == '"':
            advance()
            chars: List[str] = []
            closed = False
            while i < n:
                c = source[i]
                if c == '"':
                    advance()
                    closed = True
                    break
                if c == "\\":
                    advance()
                    if i >= n:
                        break
                    esc = source[i]
                    if esc == "n":
                        chars.append("\n")
                        advance()
                    elif esc == "t":
                        chars.append("\t")
                        advance()
                    elif esc == "r":
                        chars.append("\r")
                        advance()
                    elif esc == '"':
                        chars.append('"')
                        advance()
                    elif esc == "\\":
                        chars.append("\\")
                        advance()
                    elif esc == "u":
                        advance()
                        hex_buf = source[i : i + 4]
                        if len(hex_buf) == 4 and all(hc in HEX_CHARS for hc in hex_buf):
                            chars.append(chr(int(hex_buf, 16)))
                            advance(4)
                        else:
                            raise GSLError(
                                [Diagnostic("GSL-LEX-002", "error", f"Invalid Unicode escape \\u{hex_buf}", make_span(s_line, s_col))],
                                ExitCode.SYNTAX_OR_TYPE_ERROR,
                            )
                    else:
                        chars.append(esc)
                        advance()
                else:
                    chars.append(c)
                    advance()
            if not closed:
                raise GSLError(
                    [Diagnostic("GSL-LEX-003", "error", "Unterminated string literal", make_span(s_line, s_col))],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            tokens.append(Token("STRING", "".join(chars), make_span(s_line, s_col)))
            continue

        # Hash: either #hex color or #id selector
        if ch == "#":
            advance()
            start = i
            while i < n and _is_ident_cont(source[i]):
                advance()
            body = source[start:i]
            if not body:
                raise GSLError(
                    [Diagnostic("GSL-LEX-004", "error", "Empty '#' token", make_span(s_line, s_col))],
                    ExitCode.SYNTAX_OR_TYPE_ERROR,
                )
            # Determine if this is a hex colour literal vs ID selector.
            # Peek next non-space char: if '{', it's definitely a selector (#id { ... }).
            j = i
            while j < n and source[j] in " \t\r\n":
                j += 1
            if j < n and source[j] == "{":
                tokens.append(Token("HASH_IDENT", "#" + body, make_span(s_line, s_col)))
            elif len(body) in (3, 4, 6, 8) and all(c in HEX_CHARS for c in body):
                tokens.append(Token("COLOR_HEX", "#" + body, make_span(s_line, s_col)))
            else:
                tokens.append(Token("HASH_IDENT", "#" + body, make_span(s_line, s_col)))
            continue

        # Dot: either member reference '.' or class selector '.name'
        if ch == ".":
            # Check if previous token was IDENT without space (brand.ink)
            if tokens and tokens[-1].kind == "IDENT" and tokens[-1].span.end_col == col and tokens[-1].span.end_line == line:
                advance()
                tokens.append(Token("DOT", ".", make_span(s_line, s_col)))
                continue
            if i + 1 < n and _is_ident_start(source[i + 1]):
                advance()
                start = i
                while i < n and _is_ident_cont(source[i]):
                    advance()
                tokens.append(Token("DOT_IDENT", "." + source[start:i], make_span(s_line, s_col)))
                continue
            advance()
            tokens.append(Token("DOT", ".", make_span(s_line, s_col)))
            continue

        if ch in "+-" and i + 1 < n and source[i + 1].isspace():
            advance()
            tokens.append(Token("OFFSET", ch, make_span(s_line, s_col)))
            continue

        # Number (optional leading - or + followed by digit)
        if ch.isdigit() or (ch in "-+" and i + 1 < n and source[i + 1].isdigit()):
            start = i
            if ch in "-+":
                advance()
            while i < n and source[i].isdigit():
                advance()
            if i < n and source[i] == "." and i + 1 < n and source[i + 1].isdigit():
                advance()
                while i < n and source[i].isdigit():
                    advance()
            num_raw = source[start:i]
            tokens.append(Token("NUMBER", num_raw, make_span(s_line, s_col)))

            # Immediately attached unit token (no whitespace)
            if i < n and (source[i] == "%" or source[i].isalpha()):
                u_line, u_col = line, col
                if source[i] == "%":
                    advance()
                    tokens.append(Token("UNIT", "%", make_span(u_line, u_col)))
                else:
                    u_start = i
                    while i < n and source[i].isalpha():
                        advance()
                    u_raw = source[u_start:i]
                    if u_raw not in ALL_UNITS:
                        raise GSLError(
                            [Diagnostic("GSL-LEX-005", "error", f"Unknown unit '{u_raw}'", make_span(u_line, u_col))],
                            ExitCode.SYNTAX_OR_TYPE_ERROR,
                        )
                    tokens.append(Token("UNIT", u_raw, make_span(u_line, u_col)))
            continue

        # Identifier (also allows single '/' followed by alnum for tokens like PDF/X-4)
        if _is_ident_start(ch):
            start = i
            advance()
            while i < n:
                if _is_ident_cont(source[i]):
                    advance()
                elif source[i] == "/" and i + 1 < n and source[i + 1].isalpha():
                    advance()
                else:
                    break
            tokens.append(Token("IDENT", source[start:i], make_span(s_line, s_col)))
            continue

        raise GSLError(
            [Diagnostic("GSL-LEX-006", "error", f"Unexpected character '{ch}'", make_span(s_line, s_col))],
            ExitCode.SYNTAX_OR_TYPE_ERROR,
        )

    tokens.append(Token("EOF", "", SourceSpan(filename, line, col, line, col)))
    return tokens
