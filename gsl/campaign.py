"""Compile one semantic campaign into independently verified print and screen jobs."""
from dataclasses import replace
from json import dumps
from math import isfinite
from tempfile import TemporaryDirectory
from pathlib import Path

from .ast_nodes import Declaration, Directive, IdentValue, NumberValue
from .autonomous import _create, fail, parse_design
from .formatter import format_module
from .design_formats import PHYSICAL
from .design_style import shape


def _outputs(module):
    block = module.items[-1]
    if not isinstance(block, Directive) or block.name != "campaign":
        fail("Expected a final @campaign block")
    common, targets = [], {}
    for field in block.body or []:
        if not isinstance(field, Declaration) or field.name in ("size", "bleed"):
            fail("Use output declarations for campaign sizes and bleed", field)
        if field.name != "output":
            common.append(field)
            continue
        values = field.values
        if len(values) not in (3, 4) or not isinstance(values[0], IdentValue):
            fail("Expected output: name width height [bleed]", field)
        name = values[0].name
        if name.casefold() in targets:
            fail("Each campaign output needs a unique name", field)
        w, h = values[1:3]
        if (not all(isinstance(n, NumberValue) and isfinite(n.value) and n.value > 0 for n in (w, h))
                or w.unit != h.unit or w.unit not in (*PHYSICAL, "px")):
            fail("Use two positive dimensions in matching physical units or px", field)
        if w.unit == "px" and len(values) != 3:
            fail("Screen outputs cannot have bleed", field)
        fields = [replace(field, name="size", values=[w, h])]
        if len(values) == 4:
            fields.append(replace(field, name="bleed", values=[values[3]]))
        targets[name.casefold()] = (name, fields)
    if not 1 <= len(targets) <= 16:
        fail("Specify one to sixteen campaign outputs", block)
    for name, fields in targets.values():
        design = replace(block, name="design", body=fields + common)
        source = format_module(replace(module, items=[*module.items[:-1], design]))
        _, options, _, spec = parse_design(source, module.file)
        if "prefer" not in options:
            choice = {"landscape": "split", "portrait": "feature", "square": "stack"}[shape(spec.width, spec.height)]
            source = source.rstrip()[:-1] + f"  prefer: {choice};\n}}\n"
        yield name, source, options.get("pixels")


def campaign(module, path, out, profile, critic, regions=None, generated=None):
    outputs = list(_outputs(module))
    reports = {}
    with TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp) / "campaign"
        root.mkdir()
        for name, source, pixels in outputs:
            target = root / name
            report = _create(source, path, target, profile, critic, regions, generated)
            if report["passed"]:
                (target / "source.gsldesign").write_text(source, encoding="utf-8")
                report["deliverable"] = f"{name}/design." + ("png" if pixels else "pdf")
            reports[name] = report
        summary = {"passed": all(r["passed"] for r in reports.values()), "outputs": reports}
        if summary["passed"]:
            (root / "campaign.json").write_text(dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            root.rename(out)
        return summary
