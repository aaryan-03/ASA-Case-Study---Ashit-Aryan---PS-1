"""Normalisation helpers. Deterministic, no AI."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher

_SUFFIXES = {"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "india", "the"}


def name_key(name: str | None) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower().replace("&", " and ")).split()
    return " ".join(w for w in words if w not in _SUFFIXES)


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def invoice_key(number: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (number or "").upper())


def confusable_key(number: str | None) -> str:
    """Collapse characters that OCR or a re-typed invoice commonly swaps."""
    key = invoice_key(number).translate(str.maketrans("OILSB", "01158"))
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", key)


def financial_year(iso_date: str | None) -> str | None:
    d = to_date(iso_date)
    if not d:
        return None
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y",
                "%d %B %Y", "%d-%B-%Y", "%d %b, %Y", "%d %B, %Y",
                "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y")


def to_date(value) -> date | None:
    """Indian day-first dates. Returns None rather than guessing."""
    if not value:
        return None
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", str(value).strip(), flags=re.IGNORECASE)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def to_number(value) -> Decimal | None:
    """Exact decimal value of a printed number. Floats go through str() first."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        number = value
    else:
        text = re.sub(r"(?i)rs\.?|inr|₹|,|\s|%", "", str(value))
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
    return number if number.is_finite() else None


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def qty(value) -> str:
    return "—" if value is None else format(Decimal(value).normalize(), "f")


def inr(amount) -> str:
    """Indian digit grouping: 525000 -> ₹5,25,000.00"""
    if amount is None:
        return "—"
    amount = money(to_number(amount))
    sign = "-" if amount < 0 else ""
    whole, frac = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
        whole = f"{head},{tail}"
    return f"{sign}₹{whole}.{frac}"
