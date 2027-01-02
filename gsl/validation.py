"""GIR interchange validation shared with the native reader."""
from functools import lru_cache
import json
from pathlib import Path

from .diagnostics import Diagnostic, GSLError


@lru_cache(maxsize=1)
def _validator():
    from jsonschema import Draft202012Validator

    schema = Path(__file__).parent / "resources" / "gir.schema.json"
    return Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))


def validate_gir(data):
    issue = next(_validator().iter_errors(data), None)
    if issue:
        raise GSLError([Diagnostic("GSL-GIR-001", "error", f"{issue.json_path} {issue.message}")])
