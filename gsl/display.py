"""Resolve a page to ordered visible layers, retaining local group coordinate systems."""
from dataclasses import replace

from .gir import GIRLayer, GIRNode, GIRPage


def _commands(nodes: list[GIRNode], plate=None, overprint=False) -> list[GIRNode]:
    result = []
    for node in nodes:
        if not node.visible:
            continue
        ink = node.plate or plate
        op = node.overprint or overprint
        children = _commands(node.children, ink, op) if node.children else []
        result.append(replace(node, children=children, plate=ink, overprint=op,
                              opacity=max(0., min(1., node.opacity))))
    return result


def display_list(page: GIRPage) -> tuple[GIRLayer, ...]:
    return tuple(replace(layer, nodes=_commands(layer.nodes),
                         opacity=max(0., min(1., layer.opacity)))
                 for layer in page.layers if layer.visible)


def rotation_center(node: GIRNode) -> tuple[float, float]:
    """Pivot in the parent's local millimetres."""
    if node.kind in ("circle", "path", "line", "group"):
        return node.x_mm, node.y_mm
    return node.x_mm + node.w_mm / 2, node.y_mm + node.h_mm / 2
