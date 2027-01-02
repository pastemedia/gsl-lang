"""Resolve source-only declarations on a copy, preserving the editable AST."""
from copy import deepcopy

from .ast_nodes import (Declaration, Directive, FunctionValue, IdentValue, Node,
                        NumberValue, ReferenceValue, Rule, StringValue)
from .expressions import resolve_math
from .diagnostics import Diagnostic, ExitCode, GSLError

SUPPORTED = frozenset(f"0.{minor}" for minor in range(1, 9))


def fail(item, message):
    raise GSLError([Diagnostic("GSL-STATIC-001", "error", message, item.span)],
                   ExitCode.SYNTAX_OR_TYPE_ERROR)


def nodes(items):
    for item in items:
        if isinstance(item, Node):
            yield item
            yield from nodes(item.body)


def unique(items, *, global_ids=False):
    seen = set()

    def visit(body):
        for node in body:
            if not isinstance(node, Node):
                continue
            if node.kind != "use":
                if node.name in seen:
                    fail(node, f"Duplicate node ID '{node.name}'")
                seen.add(node.name)
            if node.kind == "page" and not global_ids:
                unique(node.body)
            else:
                visit(node.body)
    visit(items)


def select_variant(items, selected):
    variants = {}
    for entry in items:
        if not isinstance(entry, Directive) or entry.name != "variant":
            continue
        if len(entry.args) != 1 or not isinstance(entry.args[0], IdentValue) or not entry.body:
            fail(entry, "Expected a named variant block")
        key = entry.args[0].name
        if key in variants:
            fail(entry, f"Duplicate variant {key}")
        variants[key] = entry
    if selected and selected not in variants:
        raise GSLError([Diagnostic("GSL-VARIANT-001", "error", f"Unknown variant {selected}")])
    if selected:
        document = next((n for n in items if isinstance(n, Node) and n.kind == "document"), None)
        if not document:
            fail(variants[selected], "Variant requires a document")
        targets = {n.name: n for n in nodes([document])}
        for item in variants[selected].body:
            if isinstance(item, Declaration):
                target, overrides = document, [item]
            elif isinstance(item, Rule) and item.selector_kind == "id" and item.selector[1:] in targets:
                target, overrides = targets[item.selector[1:]], item.body
            else:
                fail(item, "Expected document properties or an existing #id selector")
            names = {d.name for d in overrides}
            target.body = [d for d in target.body if not isinstance(d, Declaration) or d.name not in names] + overrides
    return [i for i in items if not (isinstance(i, Directive) and i.name == "variant")]


def lower(module, compiler):
    items = select_variant(deepcopy(module.items), compiler.variant)
    tokens, components = {}, {}
    version = None
    for item in items:
        if not isinstance(item, Directive):
            continue
        if item.name == "version":
            if version or len(item.args) != 1 or item.body is not None:
                fail(item, "Expected one @version number")
            version = item.args[0]
            if not isinstance(version, NumberValue) or version.unit or version.raw not in SUPPORTED:
                compiler._warn("GSL-VERSION-001", "Unsupported GSL version (expected 0.1–0.8)", item.span)
        if item.name in ("template", "master", "component"):
            unique(item.body or [])
        if item.name not in ("component", "tokens"):
            continue
        expected = FunctionValue if item.name == "component" else IdentValue
        if len(item.args) != 1 or not isinstance(item.args[0], expected) or not item.body:
            fail(item, f"Invalid @{item.name} definition")
        head = item.args[0]
        if item.name == "tokens":
            if head.name in tokens:
                fail(item, "Duplicate token namespace")
            block = tokens[head.name] = {}
            for decl in item.body:
                if not isinstance(decl, Declaration) or len(decl.values) != 1 or decl.name in block:
                    fail(decl, "Expected a unique single-value token")
                block[decl.name] = decl.values[0]
        else:
            if head.name in components or any(not isinstance(a, IdentValue) for a in head.args):
                fail(item, "Invalid component name or parameters")
            params = {a.name for a in head.args}
            if len(params) != len(head.args) or params.intersection({"at", "component"}):
                fail(item, "Duplicate or reserved component parameter")
            components[head.name] = params, item.body

    def resolve(v, env, trail=()):
        if isinstance(v, IdentValue) and v.name in env:
            return deepcopy(env[v.name])
        if isinstance(v, ReferenceValue) and v.namespace in tokens:
            key = (v.namespace, v.member)
            if key in trail or v.member not in tokens[v.namespace]:
                fail(v, f"Cyclic or unknown token {v.namespace}.{v.member}")
            return resolve(deepcopy(tokens[v.namespace][v.member]), {}, trail + (key,))
        if isinstance(v, FunctionValue):
            v.args = [resolve(arg, env, trail) for arg in v.args]
            if v.name == "tween":
                from .timeline import tween
                return tween(v, compiler.time_seconds, fail)
        return v

    remaining = 50000

    def expand(body, env, stack=()):
        nonlocal remaining
        for item in body:
            if isinstance(item, Declaration):
                item.values = [resolve(v, env) for v in item.values]
            elif isinstance(item, Node) and item.kind == "instance":
                fields = {d.name: d for d in item.body if isinstance(d, Declaration)}
                slots = {n.name: n for n in item.body if isinstance(n, Node) and n.kind == "slot"}
                if len(fields) + len(slots) != len(item.body) or "component" not in fields:
                    fail(item, "Expected component and named arguments")
                name = fields.pop("component").values
                if len(name) != 1 or not isinstance(name[0], IdentValue) or name[0].name not in components:
                    fail(item, "Unknown component")
                key = name[0].name
                params, template = components[key]
                at = fields.pop("at", None)
                if key in stack or fields.keys() != params or any(len(d.values) != 1 for d in fields.values()):
                    fail(item, f"Recursive instance or invalid arguments for {key}")
                if len(stack) >= 32:
                    fail(item, "Component nesting limit exceeded")
                args = {k: resolve(d.values[0], env) for k, d in fields.items()}
                remaining -= sum(1 for _ in nodes(template))
                if remaining < 0:
                    fail(item, "Component expansion exceeds 50000 nodes")
                children = deepcopy(template)
                for slot in nodes(children):
                    if slot.kind != "slot":
                        continue
                    slot.kind = "group"
                    if slot.name in slots:
                        slot.body = slots.pop(slot.name).body
                if slots:
                    fail(item, f"Unknown component slot {next(iter(slots))}")
                expand(children, args, stack + (key,))
                names = {n.name: item.name + "__" + n.name for n in nodes(children)}
                for child in nodes(children):
                    child.name = names[child.name]
                    for d in child.body:
                        if isinstance(d, Declaration):
                            if d.name in ("next-frame", "page-ref", "title-ref") and isinstance(d.values[0], IdentValue):
                                d.values[0].name = names.get(d.values[0].name, d.values[0].name)
                            if d.name == "href" and isinstance(d.values[0], StringValue):
                                target = d.values[0].value
                                if target.startswith("#") and target[1:] in names:
                                    d.values[0].value = "#" + names[target[1:]]
                            pending = list(d.values)
                            while pending:
                                v = pending.pop()
                                if isinstance(v, FunctionValue):
                                    pending.extend(v.args)
                                if isinstance(v, ReferenceValue) and v.namespace in names:
                                    v.namespace = names[v.namespace]
                if at:
                    expand([at], env)
                item.kind, item.body = "group", ([at] if at else []) + children
            elif isinstance(item, Node) and item.kind == "slot":
                fail(item, "Slots require a component or instance")
            elif isinstance(item, (Node, Rule, Directive)) and item.body:
                expand(item.body, env, stack)


    result = [i for i in items if not (isinstance(i, Directive) and i.name in ("tokens", "component"))]
    for block in tokens.values():
        for value in block.values():
            resolve(deepcopy(value), {})
    expand(result, {})
    unique(result, global_ids=getattr(version, "raw", None) in ("0.7", "0.8"))
    constraints(result, compiler)
    return result


def constraints(body, compiler, parent=None, viewport=(210., 297.)):
    """Resolve explicit sibling frames in local coordinates, including forward edges."""
    fields = {n.name: {d.name: d for d in n.body if isinstance(d, Declaration)}
              for n in body if isinstance(n, Node)}
    axes = {"at": ("left", "top"), "size": ("width", "height")}
    active, cache = set(), {}

    def reference(v):
        if v.namespace == "parent" and v.member in ("width", "height") and "parent" not in fields:
            if parent is None:
                fail(v, "Parent frame requires explicit dimensions")
            return parent[int(v.member == "height")]
        return get(v.namespace, v.member, v)

    def math_value(v):
        return resolve_math(v, reference, viewport, fail)

    def get(name, axis, origin):
        key = name, axis
        if key in cache:
            return cache[key]
        if name not in fields or key in active:
            fail(origin, f"Unknown sibling or cyclic constraint {name}.{axis}")
        active.add(key)
        f = fields[name]
        if axis in ("right", "bottom"):
            a, b = ("left", "width") if axis == "right" else ("top", "height")
            value = get(name, a, origin) + get(name, b, origin)
        elif axis in f and axis in ("left", "top", "width", "height"):
            vals = f[axis].values
            first = vals[0]
            if len(vals) > 2 or (len(vals) == 2 and not isinstance(first, ReferenceValue)):
                fail(origin, "Expected one length or a frame reference with optional offset")
            if isinstance(first, ReferenceValue):
                value = reference(first)
                if len(vals) == 2:
                    value += compiler.eval_length_mm(vals[1], name)
            else:
                value = compiler.eval_length_mm(math_value(first), name)
        else:
            pair = next((p for p, keys in axes.items() if axis in keys), None)
            if not pair or (pair == "size" and pair not in f):
                fail(origin, f"Undefined frame dimension {name}.{axis}")
            if pair in f and len(f[pair].values) != 2:
                fail(origin, "Expected two frame dimensions")
            value = 0
            if pair in f:
                expr = f[pair].values[axes[pair].index(axis)]
                value = reference(expr) if isinstance(expr, ReferenceValue) else compiler.eval_length_mm(math_value(expr), name)
        active.remove(key)
        cache[key] = value
        return value

    for n in body:
        if not isinstance(n, Node):
            if isinstance(n, (Rule, Directive)) and n.body:
                constraints(n.body, compiler, parent, viewport)
            elif isinstance(n, Declaration):
                n.values = [math_value(v) for v in n.values]
            continue
        f = fields[n.name]
        for d in f.values():
            d.values = [math_value(v) for v in d.values]
            if d.name in axes:
                for i, value in enumerate(d.values):
                    if isinstance(value, ReferenceValue):
                        x = reference(value)
                        d.values[i] = NumberValue(x, str(x), "mm", value.span)
        if "size" in f and any(isinstance(v, NumberValue) and v.value < 0 for v in f["size"].values):
            fail(f["size"], "Negative frame dimension")
        if (n.kind == "text" and "height" in f and len(f["height"].values) == 1
                and getattr(f["height"].values[0], "name", "") == "auto"):
            if "size" in f:
                fail(n, "Conflicting size and auto height")
            d = f["height"]
            n.body.remove(d)
            del f["height"]
            n.body.append(Declaration("auto-height", [IdentValue("true", d.span)], d.span))
        for pair, keys in axes.items():
            if not (f.keys() & set(keys)):
                continue
            if n.kind not in ("rect", "group", "image", "text"):
                fail(n, f"Frame constraints unsupported on {n.kind}")
            if pair in f:
                fail(n, f"Conflicting {pair} and individual frame constraints")
            values = [0 if n.kind == "text" and k == "height" and k not in f else get(n.name, k, n)
                      for k in keys]
            if pair == "size" and min(values) < 0:
                fail(n, "Negative frame dimension")
            n.body = [d for d in n.body if not isinstance(d, Declaration) or d.name not in keys]
            f[pair] = Declaration(pair, [NumberValue(v, f"{v:.12f}", "mm", n.span) for v in values], n.span)
            n.body.append(f[pair])

        frame = parent
        if n.kind in ("document", "page", "group"):
            if "size" in f and len(f["size"].values) == 2:
                frame = tuple(compiler.eval_length_mm(v, n.name) for v in f["size"].values)
            elif n.kind == "group":
                frame = None
            elif n.kind == "document":
                frame = viewport
        children = [i for i in n.body if not isinstance(i, Declaration)]
        if children:
            constraints(children, compiler, frame, frame if n.kind in ("document", "page") else viewport)
