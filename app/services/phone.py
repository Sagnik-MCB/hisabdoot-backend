"""HIS-73 (decision 06 Dec 2026): WhatsApp number rules.

Spaces, dashes, dots and brackets are dropped. A 10-digit number starting 6-9 is Indian
(+91); so is 0 + 10 digits and 91 + 10 digits. Other countries need a leading + and 8-15
digits. Numbers are stored as +<digits>.
"""
import re

_STRIP = re.compile(r"[\s\-().]")


def normalize_phone(raw: str) -> str:
    s = _STRIP.sub("", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    plus = s.startswith("+")
    d = s[1:] if plus else s
    if not d.isdigit():
        raise ValueError("invalid_phone")
    if plus:
        if d.startswith("91") and not re.fullmatch(r"91[6-9]\d{9}", d):
            raise ValueError("invalid_phone")
        if not 8 <= len(d) <= 15:
            raise ValueError("invalid_phone")
        return "+" + d
    if d.startswith("0"):
        d = d[1:]
    if re.fullmatch(r"[6-9]\d{9}", d):
        return "+91" + d
    if re.fullmatch(r"91[6-9]\d{9}", d):
        return "+" + d
    raise ValueError("invalid_phone")


def same_number(a: str, b: str) -> bool:
    """Compare stored numbers; older rows may predate normalising."""
    def n(x: str) -> str:
        try:
            return normalize_phone(x)
        except ValueError:
            return re.sub(r"\D", "", x or "")
    return n(a) == n(b)
