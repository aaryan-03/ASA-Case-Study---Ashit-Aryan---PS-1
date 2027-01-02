"""Normalisation helpers. Deterministic, no AI."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher

from src import currency as currency_metadata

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
        raw = re.sub(r"(?i)\b(?:rs|rp|fr)\.\s*", "", str(value).strip())
        negative = raw.startswith("(") and raw.endswith(")")
        text = re.sub(r"[^\d,.'’+-]", "", raw).replace("’", "").replace("'", "")
        if "," in text and "." in text:
            decimal_separator = "," if text.rfind(",") > text.rfind(".") else "."
            grouping_separator = "." if decimal_separator == "," else ","
            text = text.replace(grouping_separator, "")
            if decimal_separator == ",":
                text = text.replace(",", ".")
        elif "," in text:
            parts = text.split(",")
            grouped = len(parts) > 1 and len(parts[0]) in (1, 2, 3) \
                and (all(len(part) == 3 for part in parts[1:])
                     or len(parts) > 2 and len(parts[-1]) == 3
                     and all(len(part) == 2 for part in parts[1:-1]))
            if grouped:
                text = "".join(parts)
            else:
                text = "".join(parts[:-1]) + "." + parts[-1]
        elif text.count(".") > 1:
            parts = text.split(".")
            grouped = len(parts[0]) in (1, 2, 3) and all(len(part) == 3 for part in parts[1:])
            if grouped:
                text = "".join(parts)
            else:
                text = "".join(parts[:-1]) + "." + parts[-1]
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
        if negative:
            number = -abs(number)
    return number if number.is_finite() else None


def money(value: Decimal, currency: str | None = None) -> Decimal:
    precision = currency_metadata.currency_precision(currency)
    quantum = Decimal(1).scaleb(-precision)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def qty(value) -> str:
    return "—" if value is None else format(Decimal(value).normalize(), "f")


def inr(amount) -> str:
    """Indian digit grouping: 525000 -> ₹5,25,000.00"""
    if amount is None:
        return "—"
    value = to_number(amount)
    return "—" if value is None else currency_metadata.format_currency(money(value, "INR"), "INR")


def format_currency(amount, currency: str | None, symbol: str | None = None) -> str:
    """Format an amount with an explicit currency code; never imply conversion."""
    if amount is None:
        return "—"
    value = to_number(amount)
    if value is None or not currency_metadata.is_valid_currency(currency):
        return "—"
    return currency_metadata.format_currency(money(value, currency), currency, symbol=symbol)


def display_currency_amount(value, currency: str | None, status: str | None,
                            symbol: str | None = None, original_text: str | None = None) -> str:
    """Keep unresolved source text visible without suggesting a currency or conversion."""
    if value is None:
        return "—"
    if status == "resolved" and currency_metadata.is_valid_currency(currency):
        return format_currency(value, currency, symbol)
    printed = (original_text or "").strip()
    if not printed:
        number = str(value)
        printed = f"{symbol}{number}" if symbol else number
    return f"{printed} (Currency not confirmed)"


def totals_by_currency(records: list[dict]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for record in records:
        currency, amount = record.get("currency_code"), record.get("total_amount")
        if record.get("currency_status") == "resolved" and currency_metadata.is_valid_currency(currency) \
                and amount is not None:
            totals[currency] = totals.get(currency, Decimal(0)) + Decimal(str(amount))
    return totals
