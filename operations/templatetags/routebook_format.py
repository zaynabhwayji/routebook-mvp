"""
Display helpers for templates.

Money is stored as integer cents (TDD D-03) and shown in USD; signed values
use a real minus sign so a shortage is easy to read ("−$5.00", "−1").
"""

from django import template

register = template.Library()

MINUS = "\u2212"


def _cents_to_usd(cents):
    cents = int(cents)
    sign = MINUS if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rest:02d}"


@register.filter
def usd(cents):
    """500 -> "$5.00", -500 -> "−$5.00". Empty input shows a dash."""
    if cents is None or cents == "":
        return "—"
    return _cents_to_usd(cents)


@register.filter
def signed_usd(cents):
    """Like usd, but positive values get a plus sign: 2500 -> "+$25.00"."""
    if cents is None or cents == "":
        return "—"
    cents = int(cents)
    return ("+" if cents > 0 else "") + _cents_to_usd(cents)


@register.filter
def signed(value):
    """6 -> "+6", -1 -> "−1", 0 -> "0"."""
    if value is None or value == "":
        return "—"
    value = int(value)
    if value > 0:
        return f"+{value}"
    if value < 0:
        return f"{MINUS}{abs(value)}"
    return "0"


@register.filter
def cents_to_amount(cents):
    """500 -> "5.00", used to pre-fill USD form inputs."""
    if cents is None or cents == "":
        return ""
    cents = int(cents)
    return f"{cents // 100}.{cents % 100:02d}"


@register.filter
def variance_label(value, unit):
    """Plain-language label for a signed variance: "short by 1 unit", "over by $5.00"."""
    value = int(value)
    if value == 0:
        return "matches"
    word = "short by" if value < 0 else "over by"
    amount = abs(value)
    if unit == "cash":
        return f"{word} {_cents_to_usd(amount)}"
    return f"{word} {amount} unit{'s' if amount != 1 else ''}"
