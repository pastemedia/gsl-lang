"""Property registry loader for GSL v0.1."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

_REGISTRY_CACHE: Dict[str, Any] | None = None


def load_property_registry() -> Dict[str, Any]:
    global _REGISTRY_CACHE
    if _REGISTRY_CACHE is not None:
        return _REGISTRY_CACHE
    reg_path = Path(__file__).resolve().parent.parent / "spec" / "property_registry.json"
    _REGISTRY_CACHE = json.loads(reg_path.read_text(encoding="utf-8"))
    return _REGISTRY_CACHE
