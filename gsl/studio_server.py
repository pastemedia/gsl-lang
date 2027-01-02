"""Live local HTTP server for GSL Studio (`gsl studio`).

Serves studio/index.html and exposes JSON endpoints backed by the real GSL compiler:
  - POST /api/compile   -> compiles .gsl source to GIR JSON + SVG preview
  - POST /api/format    -> formats .gsl source canonically
  - POST /api/preflight -> runs press preflight checks
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from typing import Any, Dict, Tuple

from .diagnostics import GSLError
from .exporters.svg_exporter import export_svg_string
from .formatter import format_source
from .parser import parse_file, parse_source
from .preflight import run_preflight
from .semantics import SemanticCompiler

STUDIO_HTML = Path(__file__).resolve().parent / "resources" / "index.html"


def process_api_request(path: str, payload: Dict[str, Any], base_dir: Path | None = None) -> Tuple[int, Dict[str, Any]]:
    """Pure request handler for /api/compile, /api/format, /api/preflight (unit-testable)."""
    source = str(payload.get("source", ""))
    work_dir = (base_dir or Path.cwd()).resolve()

    if path == "/api/format":
        try:
            return 200, {"ok": True, "formatted": format_source(source)}
        except GSLError as err:
            return 400, {"ok": False, "diagnostics": [d.to_dict() for d in err.diagnostics]}

    if path == "/api/design":
        from .ai_design import generate_design_gsl
        try:
            res = generate_design_gsl(
                prompt=str(payload.get("prompt", "")),
                design_type=payload.get("type"),
                palette_name=payload.get("palette"),
                brand=str(payload.get("brand", "GSL STUDIO")),
                title=payload.get("title"),
                subtitle=payload.get("subtitle"),
                qr_url=payload.get("qr"),
                barcode_value=payload.get("barcode"),
            )
            mod = parse_source(res["source"], filename="ai_design.gsl")
            compiler = SemanticCompiler(base_dir=work_dir)
            gir = compiler.compile(mod, raw_source=res["source"])
            svg = export_svg_string(gir, page_index=0)
            return 200, {"ok": True, **res, "svg": svg, "document_id": gir.id}
        except GSLError as err:
            return 400, {"ok": False, "diagnostics": [d.to_dict() for d in err.diagnostics]}
        except Exception as exc:
            return 500, {"ok": False, "error": str(exc)}

    if path == "/api/patch":
        from .patch import apply_patches
        try:
            ops = payload.get("patches")
            if not isinstance(ops, list):
                return 400, {"ok": False, "error": "'patches' must be a list of patch operations"}
            patched_source = apply_patches(source, ops, filename="studio.gsl", base_dir=work_dir, project_root=work_dir, expected_revision=payload.get("expected_revision"))
            mod = parse_file(work_dir / "studio.gsl", source=patched_source, project_root=work_dir)
            compiler = SemanticCompiler(base_dir=work_dir)
            gir = compiler.compile(mod, raw_source=patched_source)
            svg = export_svg_string(gir, page_index=0)
            return 200, {
                "ok": True,
                "source": patched_source,
                "revision": gir.source_hash,
                "preflight": run_preflight(gir).to_dict(),
                "document_id": gir.id,
                "pages": len(gir.pages),
                "gir": gir.to_dict(),
                "svg": svg,
            }
        except GSLError as err:
            return 400, {"ok": False, "diagnostics": [d.to_dict() for d in err.diagnostics]}
        except Exception as exc:
            return 500, {"ok": False, "error": str(exc)}

    if path == "/api/critique":
        from .ai_design import critique_gir
        try:
            mod = parse_file(work_dir / "studio.gsl", source=source, project_root=work_dir)
            compiler = SemanticCompiler(base_dir=work_dir)
            gir = compiler.compile(mod, raw_source=source)
            report = critique_gir(gir)
            return 200, {"ok": True, "revision": gir.source_hash, "critique": report}
        except GSLError as err:
            return 400, {"ok": False, "diagnostics": [d.to_dict() for d in err.diagnostics]}
        except Exception as exc:
            return 500, {"ok": False, "error": str(exc)}

    if path in ("/api/compile", "/api/preflight"):
        try:
            mod = parse_file(work_dir / "studio.gsl", source=source, project_root=work_dir)
            variant = payload.get("variant") or None
            seconds = payload.get("time", 0)
            if (variant is not None and not isinstance(variant, str)) or not isinstance(seconds, (float, int)):
                return 400, {"ok": False, "error": "Expected variant name and numeric time"}
            compiler = SemanticCompiler(base_dir=work_dir, variant=variant, time_seconds=seconds)
            gir = compiler.compile(mod, raw_source=source)
            if path == "/api/preflight":
                report = run_preflight(gir)
                return 200, {"ok": True, "preflight": report.to_dict()}
            svg = export_svg_string(gir, page_index=0)
            return 200, {
                "ok": True,
                "document_id": gir.id,
                "pages": len(gir.pages),
                "gir": gir.to_dict(),
                "svg": svg,
                "revision": gir.source_hash,
                "warnings": [w.to_dict() for w in [d for d in compiler.diagnostics if d.severity == "warning"]],
            }
        except GSLError as err:
            return 400, {"ok": False, "diagnostics": [d.to_dict() for d in err.diagnostics]}
        except Exception as exc:
            return 500, {"ok": False, "error": str(exc)}

    return 404, {"ok": False, "error": f"Unknown endpoint: {path}"}


def run_studio_server(host: str = "127.0.0.1", port: int = 8765, base_dir: Path | None = None) -> None:
    work_dir = (base_dir or Path.cwd()).resolve()

    class StudioHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                if STUDIO_HTML.exists():
                    raw = STUDIO_HTML.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
            self.send_error(404, "Not Found")

        def do_POST(self) -> None:
            max_body_bytes = 5 * 1024 * 1024  # 5 MB safety limit
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length header"})
                return
            if length < 0:
                self._send_json(400, {"ok": False, "error": "Negative Content-Length header"})
                return
            if length > max_body_bytes:
                self._send_json(413, {"ok": False, "error": f"Request body exceeds {max_body_bytes} bytes limit"})
                return
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(body.decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "error": "Invalid JSON body"})
                return
            code, resp = process_api_request(self.path, payload, base_dir=work_dir)
            self._send_json(code, resp)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer((host, port), StudioHandler)
    print(f"GSL Studio live server running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
