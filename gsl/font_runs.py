"""Inspect the families actually selected for shaped text, including fallback."""
from collections import Counter
import json
from threading import Lock

from .diagnostics import Diagnostic, GSLError
from .typography import layout

_lock = Lock()


def _output(line, p):
    # Pango exposes the resolved font of each run through its public layout
    # serializer. pangocffi declares GBytes but omits these GLib accessors.
    with _lock:
        if not hasattr(p.glib, "g_bytes_get_data"):
            p.ffi.cdef("const void *g_bytes_get_data(GBytes *, size_t *); void g_bytes_unref(GBytes *);")
    blob = p.pango.pango_layout_serialize(line.pointer, p.pango.PANGO_LAYOUT_SERIALIZE_OUTPUT)
    if blob == p.ffi.NULL:
        raise ValueError("Pango returned no font data")
    try:
        size = p.ffi.new("size_t *")
        data = p.glib.g_bytes_get_data(blob, size)
        return json.loads(p.ffi.buffer(data, size[0])[:])["output"]
    finally:
        p.glib.g_bytes_unref(blob)


def inspect_fonts(node, lines):
    """Shape each exported line separately, preserving first-use family order."""
    families = {}
    missing = 0
    for text, count in Counter(lines).items():
        if not text.strip():
            continue
        _, line, p, _ = layout(node, text)
        missing += count * p.pango.pango_layout_get_unknown_glyphs_count(line.pointer)
        try:
            for row in _output(line, p)["lines"]:
                for run in row["runs"]:
                    if not run["text"].strip():
                        continue
                    description = run["font"]["description"].encode()
                    font = p.pango.pango_font_description_from_string(description)
                    if font == p.ffi.NULL:
                        raise ValueError("Missing font description")
                    try:
                        ptr = p.pango.pango_font_description_get_family(font)
                        if ptr == p.ffi.NULL:
                            raise ValueError("Missing font family")
                        family = p.ffi.string(ptr).decode()
                        families.setdefault(family.casefold(), family)
                    finally:
                        p.pango.pango_font_description_free(font)
        except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
            raise GSLError([Diagnostic("GSL-TEXT-012", "error",
                f"Cannot inspect shaped fonts (requires Pango 1.50 or newer): {exc}",
                node.source_span, node.id)]) from exc
    return list(families.values()), missing
