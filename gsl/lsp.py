"""Zero-dependency JSON-RPC 2.0 Language Server Protocol (LSP) for GSL (`gsl lsp`).

Supports:
  - initialize / shutdown / exit
  - textDocument/didOpen & textDocument/didChange -> live textDocument/publishDiagnostics
  - textDocument/hover -> property docs from spec/property_registry.json
  - textDocument/completion -> keywords, properties, units, and colour constructors
  - textDocument/formatting -> canonical gsl.formatter.format_source
"""

from __future__ import annotations

from . import __version__

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .diagnostics import GSLError
from .formatter import format_source
from .parser import NODE_KINDS, parse_file
from .registry import load_property_registry
from .semantics import SemanticCompiler

KEYWORDS = sorted(NODE_KINDS) + [
    "@doc", "@page", "@master", "@layer", "@plate", "@style", "@template",
    "@var", "@import", "@output", "@preflight", "@version", "@palette", "@component", "@tokens",
]
COLOR_FUNCS = ["cmyk(", "rgb(", "rgba(", "lab(", "spot("]


class GSLServer:
    """In-process & stdio LSP server for GSL."""

    def __init__(self) -> None:
        self.documents: Dict[str, str] = {}
        raw_reg = load_property_registry()
        self.registry: Dict[str, Dict[str, Any]] = raw_reg.get("properties", raw_reg) if isinstance(raw_reg, dict) else {}
        self.shutdown_requested = False

    def analyze(self, uri: str, text: str) -> List[Dict[str, Any]]:
        diagnostics: List[Dict[str, Any]] = []
        source_path = Path.cwd() / "editor.gsl"
        if uri.startswith("file://"):
            try:
                from urllib.parse import unquote
                source_path = Path(unquote(uri[7:]))
            except Exception:
                pass
        try:
            mod = parse_file(source_path, source=text)
            compiler = SemanticCompiler(base_dir=source_path.parent)
            compiler.compile(mod, raw_source=text)
            for w in [d for d in compiler.diagnostics if d.severity == "warning"]:
                diagnostics.append(self._diag_to_lsp(w))
        except GSLError as err:
            for d in err.diagnostics:
                diagnostics.append(self._diag_to_lsp(d))
        except Exception as exc:
            diagnostics.append({
                "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
                "severity": 1,
                "code": "GSL-LSP-ERR",
                "source": "gsl",
                "message": str(exc),
            })
        return diagnostics

    @staticmethod
    def _diag_to_lsp(d: Any) -> Dict[str, Any]:
        line = max(0, (d.span.line - 1)) if getattr(d, "span", None) else 0
        col = max(0, (getattr(d.span, 'col', getattr(d.span, 'column', 1)) - 1)) if getattr(d, "span", None) else 0
        sev = 1 if getattr(d, "severity", "error") == "error" else 2
        return {
            "range": {
                "start": {"line": line, "character": col},
                "end": {"line": line, "character": col + 8},
            },
            "severity": sev,
            "code": getattr(d, "code", "GSL"),
            "source": "gsl",
            "message": getattr(d, "message", str(d)),
        }

    def hover(self, uri: str, line: int, character: int) -> Optional[Dict[str, Any]]:
        text = self.documents.get(uri, "")
        lines = text.splitlines()
        if line < 0 or line >= len(lines):
            return None
        ln = lines[line]
        # Extract identifier around cursor
        m_left = re.search(r"[@A-Za-z0-9_-]*$", ln[:character])
        m_right = re.match(r"[@A-Za-z0-9_-]*", ln[character:])
        word = (m_left.group(0) if m_left else "") + (m_right.group(0) if m_right else "")
        if not word:
            return None
        if word in self.registry:
            meta = self.registry[word]
            doc = f"**`{word}`** (`{meta.get('type', 'any')}`)\n\nApplies to: {', '.join(meta.get('applies_to', []))}"
            if "default" in meta:
                doc += f"\n\nDefault: `{meta['default']}`"
            return {"contents": {"kind": "markdown", "value": doc}}
        if word in KEYWORDS:
            return {"contents": {"kind": "markdown", "value": f"**GSL keyword `{word}`**"}}
        return None

    def complete(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for kw in KEYWORDS:
            items.append({"label": kw, "kind": 14, "detail": "GSL construct"})
        for prop, meta in sorted(self.registry.items()):
            items.append({
                "label": prop,
                "kind": 10,
                "detail": f"property ({meta.get('type', 'any')})",
            })
        for fn in COLOR_FUNCS:
            items.append({"label": fn, "kind": 3, "detail": "GSL colour constructor"})
        return items

    def format_document(self, uri: str) -> List[Dict[str, Any]]:
        text = self.documents.get(uri, "")
        if not text:
            return []
        try:
            formatted = format_source(text)
        except Exception:
            return []
        line_count = len(text.splitlines())
        return [{
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": line_count + 1, "character": 0},
            },
            "newText": formatted,
        }]

    def handle_message(self, msg: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Process a single JSON-RPC message and return outbound messages (responses/notifications)."""
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        outbound: List[Dict[str, Any]] = []

        if method == "initialize":
            outbound.append({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "capabilities": {
                        "textDocumentSync": 1,
                        "hoverProvider": True,
                        "completionProvider": {"triggerCharacters": ["@", ":", " "]},
                        "documentFormattingProvider": True,
                    },
                    "serverInfo": {"name": "gsl-lsp", "version": __version__},
                },
            })
        elif method == "shutdown":
            self.shutdown_requested = True
            outbound.append({"jsonrpc": "2.0", "id": req_id, "result": None})
        elif method == "textDocument/didOpen":
            td = params.get("textDocument") or {}
            uri = td.get("uri", "")
            text = td.get("text", "")
            self.documents[uri] = text
            outbound.append({
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": self.analyze(uri, text)},
            })
        elif method == "textDocument/didChange":
            td = params.get("textDocument") or {}
            uri = td.get("uri", "")
            changes = params.get("contentChanges") or []
            if changes:
                text = changes[-1].get("text", "")
                self.documents[uri] = text
                outbound.append({
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {"uri": uri, "diagnostics": self.analyze(uri, text)},
                })
        elif method == "textDocument/hover":
            td = params.get("textDocument") or {}
            pos = params.get("position") or {}
            res = self.hover(td.get("uri", ""), int(pos.get("line", 0)), int(pos.get("character", 0)))
            outbound.append({"jsonrpc": "2.0", "id": req_id, "result": res})
        elif method == "textDocument/completion":
            outbound.append({"jsonrpc": "2.0", "id": req_id, "result": self.complete()})
        elif method == "textDocument/formatting":
            td = params.get("textDocument") or {}
            outbound.append({"jsonrpc": "2.0", "id": req_id, "result": self.format_document(td.get("uri", ""))})
        elif req_id is not None:
            outbound.append({"jsonrpc": "2.0", "id": req_id, "result": None})

        return outbound


def _write_rpc(payload: Dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
    sys.stdout.buffer.write(header + raw)
    sys.stdout.buffer.flush()


def run_stdio_server() -> int:
    server = GSLServer()
    stdin = sys.stdin.buffer
    while True:
        content_length = 0
        while True:
            line = stdin.readline()
            if not line:
                return 0
            if line in (b"\r\n", b"\n"):
                break
            if line.lower().startswith(b"content-length:"):
                content_length = int(line.split(b":", 1)[1].strip())
        if content_length <= 0:
            continue
        body = stdin.read(content_length)
        if not body:
            return 0
        msg = json.loads(body.decode("utf-8"))
        if msg.get("method") == "exit":
            return 0 if server.shutdown_requested else 1
        for out in server.handle_message(msg):
            _write_rpc(out)
