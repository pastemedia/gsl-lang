"""Non-destructive editorial checks for dated copy and advertised offers."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re

from .diagnostics import Diagnostic

_WEEK = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
_MONTH = "January February March April May June July August September October November December".split()
_MONTHS = {s.lower(): i for i, name in enumerate(_MONTH, 1) for s in (name, name[:3])}
_MONTHS["sept"] = 9
_M = "(?:" + "|".join(_MONTHS) + ")"
_DAY = "(?:" + "|".join(_WEEK + [d[:3] for d in _WEEK]) + ")"
_DATE = re.compile(
    rf"(?<![\w-])(?:(?P<weekday>{_DAY})\.?[,]?\s+)?"
    rf"(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|"
    rf"(?:(?P<day>\d{{1,2}})\s+(?P<month>{_M})\.?|(?P<first>{_M})\.?\s+(?P<num>\d{{1,2}}))"
    rf",?\s+(?P<year>\d{{4}}))(?![\w-])", re.IGNORECASE | re.ASCII)
_PRICE = re.compile(r"(?:was|now|mrp|price|sale)?\s*:?\s*(?P<unit>[$€£₹]|USD|EUR|GBP|INR)?\s*"
                    r"(?P<value>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}|[0-9]+)"
                    r"(?:\.[0-9]{1,2})?)", re.I)
_OFFER = re.compile(r"(?:(?:save|get)\s+)?([0-9]{1,3}(?:\.[0-9]{1,2})?)\s*%(?:\s+off)?", re.I)


def date_issues(node, mode):
    if mode == "off":
        return
    for match in _DATE.finditer(node.content):
        try:
            if match["iso"]:
                event = date.fromisoformat(match["iso"])
            else:
                month = _MONTHS[(match["month"] or match["first"]).lower()]
                event = date(int(match["year"]), month, int(match["day"] or match["num"]))
            weekday = _WEEK[event.weekday()]
            if not match["weekday"] or match["weekday"][:3].lower() == weekday[:3].lower():
                continue
            problem = f"{event.isoformat()} falls on {weekday}, found {match['weekday']}"
        except ValueError:
            problem = f"Invalid calendar date {match[0]!r}"
        yield Diagnostic("GSL-COPY-001", "error" if mode == "strict" else "warning",
                         problem, node.source_span, node.id,
                         "Confirm the intended date and wording with the content owner")


def parse_price(text):
    match = _PRICE.fullmatch(text.strip())
    if not match or len(match["value"]) > 22:
        raise ValueError("Expected a price with up to two decimal places")
    unit = (match["unit"] or "").upper()
    currency = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}.get(unit, unit)
    return Decimal(match["value"].replace(",", "")), currency


def verify_discount(rule, visible):
    original, sale, offer = rule
    try:
        if any(len(visible.get(key, [])) != 1 for key in rule):
            raise ValueError("Discount checks need three uniquely identified visible text frames")
        before, currency = parse_price(visible[original][0].content)
        after, other = parse_price(visible[sale][0].content)
        percent = _OFFER.fullmatch(visible[offer][0].content.strip())
        if currency != other or before <= 0 or after > before or not percent:
            raise ValueError("Check price order, currency and advertised percentage")
        rate = Decimal(percent[1])
        if rate > 100:
            raise ValueError("Discount exceeds 100%")
        expected = (before * (100-rate)/100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if after != expected:
            raise ValueError(f"{rate}% off {before} implies {expected}, found {after}")
    except ValueError as exc:
        target = visible.get(offer)
        yield Diagnostic("GSL-COPY-002", "error", str(exc), target[0].source_span if target else None,
                         offer, "Verify the source prices and offer. No supplied copy was changed.")
