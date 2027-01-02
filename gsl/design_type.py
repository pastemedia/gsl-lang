"""Resolve per-frame language, base direction and font stacks for semantic artwork."""
import re
import unicodedata

from .ast_nodes import IdentValue, StringValue
from .font_runs import inspect_fonts
from .gir import GIRNode
from .typography import is_rtl, rtl_language


def locale_field(field, options, fail):
    key, v = field.name, field.values
    if len(v) not in (1, 2) or (len(v) == 2 and not isinstance(v[0], IdentValue)):
        fail(f"Expected an optional text ID and one {key} value", field)
    target = v[0].name if len(v) == 2 else None
    table = options.setdefault(key, {})
    if target in table:
        fail(f"Duplicate {key} setting", field)
    if key == "language":
        if not isinstance(v[-1], StringValue) or not re.fullmatch(r"[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*", v[-1].value):
            fail('Expected a quoted language tag such as "ar" or "fr-CA"', field)
        table[target] = v[-1].value
    else:
        if not isinstance(v[-1], IdentValue) or v[-1].name not in ("auto", "rtl", "ltr"):
            fail("Expected direction auto, rtl or ltr", field)
        table[target] = v[-1].name


def _direction(value, language, direction):
    if direction != "auto":
        return direction
    if is_rtl("auto", value):
        return "rtl"
    # A numeric date or price alone has no strong character. Use the language
    # only for this neutral case. Mixed paragraphs follow their first strong run.
    if language and rtl_language(language) and not any(
            unicodedata.bidirectional(c) in ("L", "R", "AL") for c in value):
        return "rtl"
    return "auto"


def plan_type(items, options, style, brand, text_roles):
    result = {}
    languages, directions = options.get("language", {}), options.get("direction", {})
    approved = brand.get("allowed_fonts", [])
    allowed = {f.casefold() for f in approved}
    for e in items:
        if e.role not in text_roles:
            continue
        language = languages.get(e.name, languages.get(None))
        requested = directions.get(e.name, directions.get(None, "auto"))
        direction = _direction(e.value, language, requested)
        bold = text_roles[e.role][0] > 1
        primary = style["display" if bold else "body"]
        families = [primary]
        if approved or language or not e.value.isascii() or direction != "auto":
            probe = GIRNode(e.name, "text", content=e.value, font_family=primary, font_features="kern=1",
                            direction=direction, language=language, font_weight=700 if bold else 400)
            used, missing = inspect_fonts(probe, [e.value])
            if approved and (missing or any(f.casefold() not in allowed for f in used)):
                # Give approved families priority over system-wide substitutions.
                probe.font_family = ", ".join(dict.fromkeys([primary, *approved]))
                used, _ = inspect_fonts(probe, [e.value])
            for font in used:
                if (font.casefold() != primary.casefold() and (not approved or font.casefold() in allowed)
                        and "," not in font):
                    families.append(font)
        result[e.name] = dict(language=language, direction=direction, families=families)
    return result


def report_type(nodes, planned):
    result = {}
    for key, settings in planned.items():
        node = nodes[key]
        used, missing = inspect_fonts(node, node.wrapped_lines or [node.content])
        result[key] = {**settings, "direction": "rtl" if is_rtl(node.direction, node.content) else "ltr",
                       "resolved_families": used, "missing_glyphs": missing}
    return result
