"""Physical production and reading-distance policies for semantic GSL designs."""
from math import ceil, isfinite, radians, tan

from .ast_nodes import IdentValue, NumberValue
from .units import Length

# Default trim in mm, inset in mm, minimum point size, preferred layout.
FORMATS = {
    "flex-banner": ((3657.6, 1828.8), 50, 36, "split"),
    "billboard": (None, 60, 48, "split"),
    "poster": ((297, 420), 12, 14, "feature"),
    "invitation": ((127, 177.8), 10, 10, "stack"),
    "leaflet": ((148, 210), 7, 10, "stack"),
    "business-card": ((90, 55), 4, 8, "split"),
    "certificate": ((297, 210), 14, 12, "stack"),
}
PHYSICAL = ("mm", "cm", "m", "in", "ft")


def format_field(field, options, fail):
    key, values = field.name, field.values
    if key not in ("type", "finishing", "viewing-distance", "finishing-inset"):
        return False
    if key in options or len(values) != 1:
        fail(f"Expected one {key}", field)
    v = values[0]
    if key in ("type", "finishing"):
        allowed = FORMATS if key == "type" else ("eyelets", "hem")
        if not isinstance(v, IdentValue) or v.name not in allowed:
            fail(f"Expected {key} from {', '.join(allowed)}", field)
        options[key] = v.name
    else:
        if not isinstance(v, NumberValue) or v.unit not in PHYSICAL or not isfinite(v.value) or v.value <= 0:
            fail(f"Expected a positive physical length for {key}", field)
        options[key] = Length.from_value(v.raw, v.unit).mm
    return True


def defaults(options, rules, fail):
    kind = options.get("type")
    size, inset, floor, layout = FORMATS.get(kind, (None, 5, 9, None))
    if layout:
        options.setdefault("prefer", layout)
    if size and not any(rule.startswith("size:") for rule in rules):
        rules.append(f"size: {size[0]}mm {size[1]}mm;")
    if "pixels" in options and any(k in options for k in ("viewing-distance", "finishing", "finishing-inset")):
        fail("Viewing distance and physical finishing require a print design")
    if "finishing" in options:
        options.setdefault("finishing-inset", 50 if options["finishing"] == "eyelets" else 25)
    for key, value in (("min-font-size", f"{floor}pt"), ("contrast-all", "4.5"), ("safe-inset", f"{inset}mm")):
        if not any(rule.startswith(key + ":") for rule in rules):
            rules.append(f"{key}: {value};")


def constraints(options, spec, rules):
    # Estimate a 16 arcminute cap height with a cap-to-em ratio of 0.7.
    distance = options.get("viewing-distance", 0)
    floor = ceil(distance * tan(radians(16/60)) * 72 / (25.4 * .7))
    inset = options.get("finishing-inset", 0)
    for i, rule in enumerate(rules):
        if rule.startswith("min-font-size:") and floor > spec.minimum:
            rules[i] = f"min-font-size: {floor}pt;"
        if rule.startswith("safe-inset:") and inset > spec.inset:
            rules[i] = f"safe-inset: {inset:.9f}mm;"


def design_policy(options, spec):
    return {"type": options.get("type", "custom"), "viewing_distance_mm": options.get("viewing-distance"),
            "finishing": options.get("finishing"), "finishing_inset_mm": options.get("finishing-inset"),
            "safe_inset_mm": spec.inset, "minimum_pt": spec.minimum,
            "trim_mm": [spec.width, spec.height], "preferred_layout": options.get("prefer")}
