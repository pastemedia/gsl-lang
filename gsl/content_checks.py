"""Editorial checks for dates, business details and advertised offers."""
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


def _domain(host):
    """Public DNS name, in ASCII or punycode. No lookup or reachability claim."""
    labels = host.split(".")
    return (len(host) <= 253 and len(labels) >= 2 and len(labels[-1]) >= 2
            and not labels[-1].isdigit()
            and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                    for label in labels))


def _contact(kind, text):
    if not text.isascii() or not text.isprintable():
        return False
    if kind == "email":
        local, _, host = text.partition("@")
        return (len(text) <= 254 and 0 < len(local) <= 64 and not local.startswith(".")
                and not local.endswith(".") and ".." not in local
                and re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
                and _domain(host))
    if kind == "phone":
        return (re.fullmatch(r"\+[1-9][0-9]*(?:[ -][0-9]+)*", text)
                and 7 <= sum(c.isdigit() for c in text) <= 15)
    if kind == "web":
        from urllib.parse import urlsplit
        if (not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:[/?#][^\s\\<>\"{}|^`]*)?", text)
                or re.search(r"%(?![0-9a-fA-F]{2})", text)):
            return False
        try:
            url = urlsplit(text)
            return _domain(url.hostname or "") and url.port != 0
        except ValueError:
            return False
    return False


def approved_field(field, reject):
    from .ast_nodes import IdentValue, StringValue
    v = field.values
    price = field.name == "approved-price"
    if (len(v) != (2 if price else 3) or not isinstance(v[0], IdentValue)
            or not isinstance(v[-1], StringValue) or (not price and not isinstance(v[1], IdentValue))):
        reject('Expected an ID, a contact type unless pricing, and one quoted value', field)
    kind = "price" if price else v[1].name
    value = v[-1].value
    if price:
        try:
            if not value.isprintable() or value != value.strip() or not parse_price(value)[1]:
                raise ValueError("Include a currency in the approved price")
        except ValueError as exc:
            reject(str(exc), field)
    elif not _contact(kind, value):
        reject("Expected an email address, web URL or international phone number matching email, web or phone", field)
    return v[0].name, kind, value


def verify_approved(rule, visible):
    name, kind, value = rule
    matches = visible.get(name, [])
    node = matches[0] if len(matches) == 1 else None
    if node is None:
        problem = f"Expected exactly one visible text frame for approved {kind}"
    elif node.content != value:
        problem = f"Restore the approved {kind} in {name}"
    elif node.overflowed or len(node.wrapped_lines) != 1:
        problem = f"Keep the approved {kind} in {name} on one line"
    elif node.link_page or node.line_links or node.href != (value if kind == "web" else ""):
        problem = f"Check the link destination for approved {kind} in {name}"
    else:
        return
    yield Diagnostic("GSL-COPY-005", "error", problem, node.source_span if node else None, name,
                     "Use the exact approved value and matching web link")


def contact_issues(node, mode):
    """Conservative checks on standalone addresses, never on running prose."""
    if mode == "off":
        return
    text = node.content.strip()
    if not text.isascii() or not text:
        return
    problem = None
    if re.match(r"https?:/{1,}", text, re.I) and not any(c.isspace() for c in text):
        if not _contact("web", text):
            problem = "Check the format of the displayed web address"
        elif node.href and node.href != text:
            problem = "The displayed web address differs from its link destination"
    elif re.fullmatch(r"[^\s@<>]+@[^\s<>]*", text) and not _contact("email", text):
        problem = "Check the format of the displayed email address"
    if problem:
        yield Diagnostic("GSL-COPY-006", "error" if mode == "strict" else "warning", problem,
                         node.source_span, node.id, "Confirm the contact details against the approved source")
