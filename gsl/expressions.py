"""Evaluate dimensioned design expressions on the lowered source tree."""
import math

from .ast_nodes import FunctionValue, NumberValue, ReferenceValue
from .units import Length, LENGTH_UNITS

FUNCTIONS = {"calc", "min", "max", "clamp"}


def resolve_math(value, reference, viewport, fail):
    def evaluate(v):
        if isinstance(v, ReferenceValue):
            return reference(v), True
        if isinstance(v, NumberValue):
            if v.unit in LENGTH_UNITS:
                return Length.from_value(v.raw, v.unit).mm, True
            if v.unit in ("vw", "vh"):
                return viewport[int(v.unit == "vh")] * v.value / 100, True
            if v.unit is None or v.unit == "%":
                return v.value / (100 if v.unit else 1), False
        if not isinstance(v, FunctionValue):
            fail(v, "Expected a scalar, length or frame dimension")
        op = v.name
        args = [evaluate(a) for a in v.args]
        if not args or (op in ("calc", "()") and len(args) != 1) or (op == "clamp" and len(args) != 3):
            fail(v, f"Invalid argument count for {op}")
        numbers, kinds = zip(*args)
        a, length = args[0]
        if op == "*":
            if all(kinds):
                fail(v, "Cannot multiply two lengths")
            return a * numbers[1], any(kinds)
        if op == "/":
            if numbers[1] == 0 or (kinds[1] and not length):
                fail(v, "Division by zero or inverse length")
            return a / numbers[1], length and not kinds[1]
        if len(set(kinds)) != 1:
            fail(v, "Cannot mix lengths and scalars")
        if op in ("calc", "()"):
            return a, length
        if op == "+":
            return a + numbers[1], length
        if op == "-":
            return a - numbers[1], length
        if op in ("min", "max"):
            return (min if op == "min" else max)(numbers), length
        if op == "clamp":
            return max(a, min(numbers[1], numbers[2])), length
        fail(v, f"Unsupported math function {op}")

    if isinstance(value, FunctionValue) and value.name not in FUNCTIONS:
        value.args = [resolve_math(a, reference, viewport, fail) for a in value.args]
        return value
    if not (isinstance(value, FunctionValue) or
            isinstance(value, NumberValue) and value.unit in ("vw", "vh")):
        return value
    result, length = evaluate(value)
    if not math.isfinite(result):
        fail(value, "Non-finite expression result")
    return NumberValue(result, str(result), "mm" if length else None, value.span)
