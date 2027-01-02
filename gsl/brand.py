"""Share one brand profile across preflight, design review and GSL authoring."""
import json
from pathlib import Path

from .ast_nodes import ColorHexValue, Declaration, Directive, IdentValue, NumberValue, StringValue
from .diagnostics import Diagnostic, GSLError
from .parser import parse_source
from .preflight import _brand_set


def _reject(message, item=None):
    raise GSLError([Diagnostic("GSL-PRE-BRAND", "error", message, getattr(item, "span", None))])


def _unique_pairs(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            _reject(f"Duplicate profile field {key}")
        fields[key] = value
    return fields


def _tokens(source, path):
    items = parse_source(source, str(path)).items
    if (len(items) != 1 or not isinstance(items[0], Directive) or items[0].name != "tokens"
            or len(items[0].args) != 1 or not isinstance(items[0].args[0], IdentValue) or not items[0].body):
        _reject("Expected a single named @tokens block in the brand file")
    block = items[0]
    profile = {"name": block.args[0].name, "tokens": {}}
    seen = set()
    for decl in block.body:
        if not isinstance(decl, Declaration) or len(decl.values) != 1 or decl.name in seen:
            _reject("Expected a unique brand token with one value", decl)
        seen.add(decl.name)
        value = decl.values[0]
        reference = f"{block.args[0].name}.{decl.name}"
        if decl.name in ("minimum-effective-ppi", "max-total-ink-coverage"):
            unit = "ppi" if decl.name == "minimum-effective-ppi" else "%"
            if not isinstance(value, NumberValue) or value.unit != unit:
                _reject(f"Expected {decl.name} in {unit}", decl)
            profile[decl.name.replace("-", "_")] = value.value
        elif decl.name == "require-cmyk":
            if not isinstance(value, IdentValue) or value.name not in ("true", "false"):
                _reject("Expected true or false for require-cmyk", decl)
            profile["require_cmyk"] = value.name == "true"
        elif isinstance(value, ColorHexValue):
            profile["tokens"][reference] = value.raw
            profile.setdefault("allowed_colors", []).append(value.raw)
        elif isinstance(value, StringValue):
            profile["tokens"][reference] = value.value
            profile.setdefault("allowed_fonts", []).append(value.value)
        else:
            _reject("Expected a hex color, quoted font family or print requirement", decl)
    return profile


def read_profile(path):
    """Load explicitly selected profiles without resolving imports or opening assets."""
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
        data = (_tokens(raw, path) if path.suffix.lower() == ".gslbrand"
                else json.loads(raw, object_pairs_hook=_unique_pairs))
    except (OSError, ValueError, RecursionError) as exc:
        _reject(f"Cannot read profile {path}: {exc}")
    if not isinstance(data, dict):
        _reject("Expected a JSON profile object")
    unknown = data.keys() - {"name", "allowed_colors", "allowed_fonts", "minimum_effective_ppi",
                             "max_total_ink_coverage", "require_cmyk"}
    if path.suffix.lower() == ".gslbrand":
        unknown.discard("tokens")
    if unknown:
        _reject(f"Unknown profile field {sorted(unknown)[0]}")
    name = data.get("name", path.stem)
    if not isinstance(name, str) or not name.strip():
        _reject("Expected a nonempty profile name")
    if not isinstance(data.get("require_cmyk", False), bool):
        _reject("Expected a boolean require_cmyk")
    for key in ("allowed_colors", "allowed_fonts"):
        if key in data:
            if data[key] is None:
                _reject(f"Invalid {key} list")
            _brand_set(data[key], key)
    for key in ("minimum_effective_ppi", "max_total_ink_coverage"):
        if key in data:
            value = data[key]
            if (type(value) not in (int, float) or not 0 < value < float("inf")
                    or (key == "max_total_ink_coverage" and value > 400)):
                _reject(f"Invalid {key} value")
    data["name"] = name
    return data


def preflight_options(profile):
    options = dict(profile)
    options.pop("tokens", None)
    options["profile_name"] = options.pop("name")
    if "minimum_effective_ppi" in options:
        options["min_effective_ppi"] = options.pop("minimum_effective_ppi")
    return options
