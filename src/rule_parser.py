"""Offline extractor: label and table patterns. No network, no API key.

It understands the layouts shipped with this project and similar ones. Anything it
cannot read is left null, which the rules engine turns into a hold. It never guesses.
"""
import re

from src import normalise
from src.config import BUYER_GSTIN
from src.models import Invoice

GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
MONEY = r"(?:Rs\.?|INR)?\s*(-?[\d,]+\.\d{2})"
DATE = r"(\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ]\d{4}|\d{4}-\d{2}-\d{2})"
# <sno> <description> <ITEM-CODE> <qty> <rate> <gst%> <taxable>
ROW_RE = re.compile(
    r"^\s*\d{1,3}[.)|]?\s+(?P<desc>.+?)\s+(?P<code>[A-Z]{3}-\d{3,4}|-)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+"
    r"(?P<rate>[\d,]+\.\d{2})\s+(?P<tax>\d{1,2}(?:\.\d+)?)\s*%\s+(?P<value>[\d,]+\.\d{2})\s*$")
# compact layout: <ITEM-CODE> <description> <qty> Nos <rate> <taxable> <gst%>
ROW_ALT_RE = re.compile(
    r"^\s*(?P<code>[A-Z]{3}-\d{3,4})\s+(?P<desc>.+?)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+Nos\s+"
    r"(?P<rate>[\d,]+\.\d{2})\s+(?P<value>[\d,]+\.\d{2})\s+(?P<tax>\d{1,2}(?:\.\d+)?)\s*%\s*$")


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1).strip() if match else None


def _amount(labels: str, text: str) -> str | None:
    # The label must start the line, so "Total" never matches "Sub Total".
    return _first(rf"^\W*(?:{labels})\b(?:\s*@\s*[\d.]+\s*%)?\s*[:\-]?\s*{MONEY}", text)   # as printed


def _distinct(pattern: str, text: str) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in re.findall(pattern, text, re.IGNORECASE | re.MULTILINE)))


NUMBER_PATTERN = r"(?:invoice\s*(?:no|number|#)|bill\s*no|inv\s*#)\s*\.?\s*[:\-]\s*([A-Z0-9][A-Z0-9/\-]{2,})"
TOTAL_LABELS = "grand total|invoice total|total amount payable|amount payable|net payable"


def parse(text: str) -> Invoice:
    return parse_with_raw(text)[0]


def parse_with_raw(text: str) -> tuple[Invoice, dict]:
    """Also return the values exactly as printed, before any normalisation."""
    text = re.sub(r"[|\[\]]", " ", text)          # table borders picked up by OCR
    text = re.sub(r"(?<=\d)[ \t]+[-_—~.]+[ \t]+(?=\d)", " ", text)   # OCR specks between two numbers
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    gstins = [g for g in GSTIN_RE.findall(text) if g != BUYER_GSTIN]

    items = []
    for line in lines:
        m = ROW_RE.match(line) or ROW_ALT_RE.match(line)
        if m:
            items.append({"description": m["desc"].strip(), "item_code": None if m["code"] == "-" else m["code"],
                          "quantity": m["qty"], "unit_price": m["rate"], "tax_rate": m["tax"],
                          "taxable_value": m["value"]})

    vendor = next((l for l in lines[:4] if not re.match(r"(?i)^(tax )?invoice\b|^bill of supply", l)), None)
    if vendor:
        vendor = re.split(r"(?i)\s{2,}|\s+(?:tax\s+)?invoice\b", vendor)[0].strip()

    data = {
        "vendor_name": vendor,
        "vendor_gstin": gstins[0] if gstins else None,
        "invoice_number": _first(NUMBER_PATTERN, text),
        "invoice_date": _first(rf"(?:invoice date|bill date|dated|^date)\s*[:\-]\s*{DATE}", text),
        "po_number": _first(r"(?:P\.?O\.?\s*(?:no|number|ref(?:erence)?)|purchase order|order ref(?:erence)?)\s*\.?\s*[:\-]\s*(PO-[A-Z0-9\-]+)", text),
        "currency": _first(r"currency\s*[:\-]\s*([A-Z]{3})", text) or "INR",
        "line_items": items,
        "taxable_total": _amount("taxable value|taxable amount|total taxable", text),
        "cgst": _amount("cgst", text),
        "sgst": _amount("sgst", text),
        "igst": _amount("igst", text),
        "other_charges": _amount("freight(?: charges)?|other charges|packing charges", text),
        "discount": _amount("discount|less discount", text),
        "invoice_total": _amount(TOTAL_LABELS, text),
    }
    invoice = Invoice.model_validate(data)
    invoice.missing_fields = [f for f in ("vendor_name", "vendor_gstin", "invoice_number", "invoice_date",
                                          "po_number", "invoice_total") if getattr(invoice, f) is None]
    # Two different printed values for one field is ambiguity, not something to choose between.
    for field, pattern in (("invoice_number", NUMBER_PATTERN),
                           ("invoice_total", rf"^\W*(?:{TOTAL_LABELS})\b\s*[:\-]?\s*{MONEY}")):
        if len(_distinct(pattern, text)) > 1:
            invoice.ambiguous_fields.append(field)
    return invoice, data
