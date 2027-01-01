"""Resolve source-only declarations on a copy, preserving the editable AST."""
from copy import deepcopy

from .ast_nodes import (Declaration, Directive, FunctionValue, IdentValue, Node,
                        NumberValue, ReferenceValue, Rule)
from .diagnostics import Diagnostic, ExitCode, GSLError

SUPPORTED = frozenset(f"0.{minor}" for minor in range(1, 8))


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


def lower(module, compiler):
    items = deepcopy(module.items)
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
                compiler._warn("GSL-VERSION-001", "Unsupported GSL version (expected 0.1–0.7)", item.span)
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
        return v

    remaining = 50000

    def expand(body, env, stack=()):
        nonlocal remaining
        for item in body:
            if isinstance(item, Declaration):
                item.values = [resolve(v, env) for v in item.values]
            elif isinstance(item, Node) and item.kind == "instance":
                fields = {d.name: d for d in item.body if isinstance(d, Declaration)}
                if len(fields) != len(item.body) or "component" not in fields:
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
                expand(children, args, stack + (key,))
                names = {n.name: item.name + "__" + n.name for n in nodes(children)}
                for child in nodes(children):
                    child.name = names[child.name]
                    for d in child.body:
                        if isinstance(d, Declaration):
                            for v in d.values:
                                if isinstance(v, ReferenceValue) and v.namespace in names:
                                    v.namespace = names[v.namespace]
                if at:
                    expand([at], env)
                item.kind, item.body = "group", ([at] if at else []) + children
            elif isinstance(item, (Node, Rule, Directive)) and item.body:
                expand(item.body, env, stack)
        constraints(body, compiler)

    result = [i for i in items if not (isinstance(i, Directive) and i.name in ("tokens", "component"))]
    unique(result)
    for block in tokens.values():
        for value in block.values():
            resolve(deepcopy(value), {})
    expand(result, {})
    unique(result, global_ids=getattr(version, "raw", None) == "0.7")
    return result


def constraints(body, compiler):
    """Resolve explicit sibling frames in local coordinates, including forward edges."""
    fields = {n.name: {d.name: d for d in n.body if isinstance(d, Declaration)}
              for n in body if isinstance(n, Node)}
    axes = {"at": ("left", "top"), "size": ("width", "height")}
    active, cache = set(), {}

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
                value = get(first.namespace, first.member, first)
                if len(vals) == 2:
                    value += compiler.eval_length_mm(vals[1], name)
            else:
                value = compiler.eval_length_mm(first, name)
        else:
            pair = next((p for p, keys in axes.items() if axis in keys), None)
            if not pair or (pair == "size" and pair not in f):
                fail(origin, f"Undefined frame dimension {name}.{axis}")
            if pair in f and len(f[pair].values) != 2:
                fail(origin, "Expected two frame dimensions")
            value = compiler.eval_length_mm(f[pair].values[axes[pair].index(axis)], name) if pair in f else 0
        active.remove(key)
        cache[key] = value
        return value

    for n in body:
        if not isinstance(n, Node):
            continue
        f = fields[n.name]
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
            n.body.append(Declaration(pair, [NumberValue(v, f"{v:.12f}", "mm", n.span) for v in values], n.span))
