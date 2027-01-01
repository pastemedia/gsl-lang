"""HTML + GSL interoperability adapter (ADR-001).

Translates a documented subset of semantic HTML (article, section, div, h1-h6, p, img, table)
combined with a GSL stylesheet into the exact same AST/GIR scene graph as standalone GSL.
No JavaScript is ever executed; unsupported tags produce structured diagnostics.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple, Union
from bs4 import BeautifulSoup, Tag

from ..ast_nodes import (
    Declaration,
    Directive,
    FunctionValue,
    Module,
    Node,
    Rule,
    StringValue,
)
from ..diagnostics import Diagnostic, SourceSpan
from ..gir import GIRDocument
from ..parser import parse_source
from ..semantics import SemanticCompiler

SUPPORTED_CONTAINER_TAGS = frozenset({"article", "section", "div", "main", "header", "footer"})
SUPPORTED_TEXT_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "p", "span", "td", "th"})
FORBIDDEN_TAGS = frozenset({"script", "iframe", "object", "embed"})


def compile_html_with_gsl(
    html_source: str,
    gsl_style_source: str,
    base_dir: str | Path = ".",
    html_filename: str = "<html-input>",
    style_filename: str = "<style-input>",
    strict: bool = False,
) -> Tuple[GIRDocument, List[Diagnostic]]:
    """Compile an HTML document + GSL stylesheet into a unified GIRDocument."""
    diagnostics: List[Diagnostic] = []
    style_mod = parse_source(gsl_style_source, filename=style_filename)

    soup = BeautifulSoup(html_source, "html.parser")
    span = SourceSpan(html_filename, 1, 1, 1, 1)

    # Check for forbidden tags like <script>
    for bad in soup.find_all(list(FORBIDDEN_TAGS)):
        diagnostics.append(
            Diagnostic(
                "GSL-HTML-001",
                "warning" if not strict else "error",
                f"Unsupported or disallowed HTML element '<{bad.name}>' ignored (no JS execution).",
                span=span,
            )
        )
        bad.decompose()

    # Locate root container (first article/section/div or body)
    root_el = soup.find(["article", "section", "div"]) or soup.body or soup
    doc_id = (root_el.get("id") if isinstance(root_el, Tag) else None) or "html_document"

    graphic_nodes: List[Node] = []
    counter = 0

    def walk(el: Tag) -> None:
        nonlocal counter
        for child in el.children:
            if not isinstance(child, Tag):
                continue
            tag = child.name.lower()
            if tag in FORBIDDEN_TAGS:
                continue

            counter += 1
            el_id = child.get("id") or f"{tag}_{counter}"
            classes = child.get("class") or []
            class_str = " ".join(classes) if isinstance(classes, list) else str(classes)

            decls: List[Declaration] = []
            if class_str:
                decls.append(Declaration("class", [StringValue(class_str, span)], span))

            if tag in SUPPORTED_TEXT_TAGS:
                txt = child.get_text(" ", strip=True)
                decls.append(Declaration("content", [StringValue(txt, span)], span))
                graphic_nodes.append(Node(kind="text", name=str(el_id), body=decls, span=span))
            elif tag == "img":
                src = child.get("src") or ""
                decls.append(
                    Declaration(
                        "src",
                        [FunctionValue("asset", [StringValue(str(src), span)], span)],
                        span,
                    )
                )
                graphic_nodes.append(Node(kind="image", name=str(el_id), body=decls, span=span))
            elif tag in SUPPORTED_CONTAINER_TAGS or tag in ("table", "tbody", "thead", "tr"):
                walk(child)
            else:
                diagnostics.append(
                    Diagnostic(
                        "GSL-HTML-002",
                        "warning",
                        f"Unsupported HTML element '<{tag}>' skipped during HTML adapter import.",
                        span=span,
                    )
                )

    if isinstance(root_el, Tag):
        walk(root_el)

    # Construct synthetic GSL Module combining style rules/directives + translated document node
    page_node = Node(
        kind="page",
        name="front",
        body=[Node(kind="layer", name="html_content", body=graphic_nodes, span=span)],
        span=span,
    )
    doc_node = Node(kind="document", name=str(doc_id), body=[page_node], span=span)

    combined_items: List[Union[Directive, Declaration, Node, Rule]] = list(style_mod.items)
    combined_items.append(doc_node)
    mod = Module(file=html_filename, items=combined_items)

    compiler = SemanticCompiler(base_dir=base_dir, strict=strict)
    gir = compiler.compile(mod, raw_source=html_source + "\n" + gsl_style_source)
    diagnostics.extend(compiler.diagnostics)
    return gir, diagnostics
