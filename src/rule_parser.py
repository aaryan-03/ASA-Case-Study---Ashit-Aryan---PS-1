"""Offline extractor: label and table patterns. No network, no API key.

It understands the layouts shipped with this project and similar ones. Anything it
cannot read is left null, which the rules engine turns into a hold. It never guesses.
"""
import re

from src import currency as currency_detection, normalise
from src.config import BUYER_GSTIN
from src.models import Invoice

GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
MONEY_MARKER = r"(?:(?<![A-Z])[A-Z]{3}\b|US\$|CA\$|A\$|AU\$|NZ\$|C\$|R\$|MX\$|NT\$|" \
               r"[$€£¥₹₩₽฿₺₦₱₫₪৳]|Rs\.?|Rp\.?|RM)"
MONEY = rf"(\(?-?\s*{MONEY_MARKER}?\s*-?[\d,]+(?:[.,]\d+)?\)?)(?![\d,.]|%)"
NUMBER = r"[\d,]+(?:[.,]\d+)?"
MONEY_TOKEN = rf"-?\s*{MONEY_MARKER}\s*\(?-?{NUMBER}\)?|-?\s*\(?{NUMBER}\)?"
PERCENT = r"\d{1,2}(?:\.\d+)?\s*%"
UNIT = r"(?:nos?|pcs?|pieces?|units?|sets?|boxes?|kg|kgs?|g|grams?|l|ltr|litres?|m|meters?|hours?|hrs?)"
# <sno> <description> <ITEM-CODE> <qty> <rate> <gst%> <taxable>
ROW_RE = re.compile(
    r"^\s*\d{1,3}[.)|]?\s+(?P<desc>.+?)\s+(?P<code>[A-Z]{3}-\d{3,4}|-)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+"
    r"(?P<rate>[\d,]+\.\d{2})\s+(?P<tax>\d{1,2}(?:\.\d+)?)\s*%\s+(?P<value>[\d,]+\.\d{2})\s*$")
# compact layout: <ITEM-CODE> <description> <qty> Nos <rate> <taxable> <gst%>
ROW_ALT_RE = re.compile(
    r"^\s*(?P<code>[A-Z]{3}-\d{3,4})\s+(?P<desc>.+?)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+Nos\s+"
    r"(?P<rate>[\d,]+\.\d{2})\s+(?P<value>[\d,]+\.\d{2})\s+(?P<tax>\d{1,2}(?:\.\d+)?)\s*%\s*$")
ROW_FLEX_PATTERNS = (
    re.compile(rf"^\s*(?:\d{{1,3}}[.)|]?\s+)?(?P<body>.+?)\s+(?P<qty>{NUMBER})\s+"
               rf"(?:{UNIT}\s+)?(?P<rate>{MONEY_TOKEN})\s+(?P<tax>{PERCENT})\s+"
               rf"(?P<value>{MONEY_TOKEN})\s*$", re.IGNORECASE),
    re.compile(rf"^\s*(?:\d{{1,3}}[.)|]?\s+)?(?P<body>.+?)\s+(?P<qty>{NUMBER})\s+"
               rf"(?:{UNIT}\s+)?(?P<rate>{MONEY_TOKEN})\s+(?P<value>{MONEY_TOKEN})\s+"
               rf"(?P<tax>{PERCENT})\s*$", re.IGNORECASE),
    re.compile(rf"^\s*(?:\d{{1,3}}[.)|]?\s+)?(?P<body>.+?)\s+(?P<qty>{NUMBER})\s+"
               rf"(?:{UNIT}\s+)?(?P<rate>{MONEY_TOKEN})\s+(?P<value>{MONEY_TOKEN})\s*$",
               re.IGNORECASE),
)


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1).strip() if match else None


def currency_from_text(text: str) -> tuple[str | None, bool]:
    result = currency_detection.detect_currency(text)
    return result.currency_code, result.currency_status in ("ambiguous", "conflicting")


def _original_total_text(labels: str, text: str) -> str | None:
    label = re.compile(rf"^\W*(?:{labels})\b(?P<rest>.*)$", re.IGNORECASE)
    printed_amount = re.compile(
        r"(?:(?<![A-Z])[A-Z]{3}\b\s*|US\$|CA\$|A\$|AU\$|NZ\$|C\$|R\$|MX\$|NT\$|"
        r"[$€£¥₹₩₽฿₺₦₱₫₪৳]|Rs\.?|Rp\.?|RM)?\s*"
        r"-?[\d,]+(?:[.,]\d+)?\s*(?:[A-Z]{3}|[$€£¥₹₩₽฿₺₦₱₫₪৳])?",
        re.IGNORECASE)
    for line in text.splitlines():
        match = label.search(line)
        if match:
            amount = printed_amount.search(match["rest"])
            if amount:
                return amount.group().strip()
    return None


def _amount(labels: str, text: str) -> str | None:
    values = _amount_values(labels, text)
    return values[0] if values else None


def _amount_values(labels: str, text: str) -> list[str]:
    pattern = re.compile(rf"^\W*(?:{labels})\b(?P<rest>.*)$", re.IGNORECASE)
    label_only = re.compile(rf"^\W*(?:{labels})\b(?:\s+amount\b)?\s*[:=–—-]?\s*$", re.IGNORECASE)
    lines = text.splitlines()
    values = []
    for index, line in enumerate(lines):
        match = pattern.search(line)
        if match:
            found = _money_values(match["rest"])
            if found:
                values.append(found[0])
                continue
        if label_only.match(line) and index + 1 < len(lines):
            following = re.fullmatch(rf"\W*{MONEY}\W*", lines[index + 1].strip(), re.IGNORECASE)
            if following:
                values.append(following.group(1).strip())
    return list(dict.fromkeys(values))


def _date_values(text: str) -> list[str]:
    lines = text.splitlines()
    values = []
    for index, line in enumerate(lines):
        label = DATE_LABEL.search(line)
        if not label:
            continue
        candidates = [label.group(1)]
        if not candidates[0].strip() and index + 1 < len(lines):
            candidates.append(lines[index + 1])
        for candidate_text in candidates:
            for match in DATE_TOKEN.finditer(candidate_text):
                value = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", match.group())
                value = re.sub(r",(?=\s*\d{4}$)", "", value)
                if normalise.to_date(value):
                    values.append(match.group().strip())
    return list(dict.fromkeys(values))


def _money_values(text: str) -> list[str]:
    return [match.group(1).strip() for match in re.finditer(MONEY, text, re.IGNORECASE)]


def _gst_amount_values(component: str, text: str) -> list[str]:
    lines = text.splitlines()
    values = []
    for index, line in enumerate(lines):
        labels = list(GST_LABEL.finditer(line))
        for position, label in enumerate(labels):
            if label.lastgroup != component:
                continue
            boundary = labels[position + 1].start() if position + 1 < len(labels) else len(line)
            found = _money_values(line[label.end():boundary])
            if found:
                values.append(found[0])
            elif position == 0:
                found = _money_values(line[:label.start()])
                if found:
                    values.append(found[-1])
            if not found and len(labels) == 1 and index + 1 < len(lines) \
                    and not GST_LABEL.search(lines[index + 1]):
                found = _money_values(lines[index + 1])
                if len(found) == 1 and re.fullmatch(rf"\W*{MONEY}\W*", lines[index + 1].strip(),
                                                    re.IGNORECASE):
                    values.append(found[0])
    return list(dict.fromkeys(values))


def _gst_rate_values(component: str, text: str) -> list[str]:
    values = []
    for line in text.splitlines():
        for label in GST_LABEL.finditer(line):
            if label.lastgroup != component:
                continue
            before = line[:label.start()]
            after = line[label.end():]
            prefix = re.search(r"(\d{1,2}(?:\.\d+)?)\s*%\s*(?:@\s*)?$", before, re.IGNORECASE)
            suffix = re.match(r"\s*(?:@\s*|at\s+)?(\d{1,2}(?:\.\d+)?)\s*%", after, re.IGNORECASE)
            match = suffix or prefix
            if match:
                values.append(match.group(1))
    return list(dict.fromkeys(values))


def _has_conflicting_amounts(values: list[str]) -> bool:
    parsed = {normalise.to_number(value) for value in values}
    parsed.discard(None)
    return len(parsed) > 1


def _is_table_header(line: str) -> bool:
    description = re.search(r"\b(?:description|particulars|item|product|service)\b", line, re.IGNORECASE)
    quantity = re.search(r"\b(?:qty|quantity)\b", line, re.IGNORECASE)
    price = re.search(r"\b(?:rate|price|unit\s+cost)\b", line, re.IGNORECASE)
    amount = re.search(r"\b(?:amount|value|total|taxable)\b", line, re.IGNORECASE)
    return bool(description and quantity and price and amount)


def _looks_like_code(value: str) -> bool:
    return bool(re.fullmatch(r"(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9][A-Za-z0-9./_-]*", value))


def _line_item(line: str, code_column: bool, table_header: bool) -> dict | None:
    match = ROW_RE.match(line)
    if match:
        return {"description": match["desc"].strip(),
                "item_code": None if match["code"] == "-" else match["code"],
                "quantity": match["qty"], "unit_price": match["rate"],
                "tax_rate": match["tax"], "taxable_value": match["value"]}

    match = ROW_ALT_RE.match(line)
    if match:
        return {"description": match["desc"].strip(), "item_code": match["code"],
                "quantity": match["qty"], "unit_price": match["rate"],
                "tax_rate": match["tax"], "taxable_value": match["value"]}

    if not table_header:
        return None

    for pattern in ROW_FLEX_PATTERNS:
        match = pattern.match(line)
        if not match:
            continue
        body = match["body"].strip()
        code = None
        parts = body.split()
        if code_column and len(parts) > 1:
            if _looks_like_code(parts[0]):
                code, body = parts[0], " ".join(parts[1:])
            elif _looks_like_code(parts[-1]):
                code, body = parts[-1], " ".join(parts[:-1])
        tax = match.groupdict().get("tax")
        return {"description": body, "item_code": code, "quantity": match["qty"],
                "unit_price": match["rate"], "tax_rate": tax.replace("%", "").strip() if tax else None,
                "taxable_value": match["value"]}
    return None


def _invoice_numbers(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        match = re.search(NUMBER_PATTERN, line, re.IGNORECASE)
        if match:
            value = re.split(NUMBER_TRAILER, match.group(1), maxsplit=1, flags=re.IGNORECASE)[0]
            value = value.strip(" \t,;|")
            if value:
                found.append(value)
    return list(dict.fromkeys(found))


NUMBER_PATTERN = (
    r"^\s*(?:tax\s+)?(?:invoice\s*(?:number|no\.?|#|id)|bill\s*(?:number|no\.?|#)|"
    r"inv\.?\s*(?:number|no\.?|#|id))\s*[:=]?\s*(.+?)\s*$"
)
NUMBER_TRAILER = (r"\s+(?=(?:invoice\s+date|bill\s+date|dated|date|po\s*(?:number|no\.?|ref)|"
                  r"purchase\s+order|order\s+ref|gstin|currency)\b)")
FIELD_LABELS = {
    "taxable_total": "taxable value|taxable amount|total taxable(?: value| amount)?|subtotal|sub total",
    "cgst": r"cgst|central\s+gst|central\s+(?:goods\s+and\s+services\s+)?tax",
    "sgst": r"sgst|state\s+gst|state\s+(?:goods\s+and\s+services\s+)?tax",
    "igst": r"igst|integrated\s+gst|integrated\s+(?:goods\s+and\s+services\s+)?tax",
    "other_charges": "freight(?: charges)?|other charges|packing charges|handling charges|"
                     "transport(?:ation)? charges|delivery charges",
    "discount": "discount(?: amount)?|less discount",
    "invoice_total": "grand total|invoice total|total invoice value|total amount payable|"
                     "total payable|amount payable|payable amount|amount due|total due|net payable|"
                     "invoice value|bill amount|total",
}
DATE_LABEL = re.compile(
    r"\b(?:date\s+of\s+(?:invoice|supply)|invoice\s+(?:date|dt)|bill\s+(?:date|dt)|dated|date)\b"
    r"\s*(?:[:=#-]\s*)?(.*)",
    re.IGNORECASE)
DATE_TOKEN = re.compile(
    r"(?<![\w])(?:"
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|"
    r"\d{1,2}(?:st|nd|rd|th)?[-/. ]+(?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]+\d{4}|"
    r"[A-Za-z]{3,9}[. ]+\d{1,2}(?:st|nd|rd|th)?[,]?\s+\d{4}"
    r")(?!\w)",
    re.IGNORECASE)
GST_LABEL = re.compile(
    r"(?P<cgst>\bcgst\b|\bcentral\s+gst\b|\bcentral\s+(?:goods\s+and\s+services\s+)?tax\b)|"
    r"(?P<sgst>\bsgst\b|\bstate\s+gst\b|\bstate\s+(?:goods\s+and\s+services\s+)?tax\b)|"
    r"(?P<igst>\bigst\b|\bintegrated\s+gst\b|\bintegrated\s+(?:goods\s+and\s+services\s+)?tax\b)",
    re.IGNORECASE)


def parse(text: str) -> Invoice:
    return parse_with_raw(text)[0]


def parse_with_raw(text: str) -> tuple[Invoice, dict]:
    """Also return the values exactly as printed, before any normalisation."""
    text = re.sub(r"[|\[\]]", " ", text)          # table borders picked up by OCR
    text = re.sub(r"(?<=\d)[ \t]+[-_—~.]+[ \t]+(?=\d)", " ", text)   # OCR specks between two numbers
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    gstins = [g for g in GSTIN_RE.findall(text) if g != BUYER_GSTIN]

    table_header = any(_is_table_header(line) for line in lines)
    code_column = any(table_header and re.search(r"\b(?:item\s*code|product\s*code|sku|code)\b", line, re.I)
                      for line in lines)
    items = []
    for line in lines:
        item = _line_item(line, code_column, table_header)
        if item:
            detected = currency_detection.detect_currency(line)
            item.update(currency_code=detected.currency_code,
                        currency_symbol=detected.currency_symbol,
                        currency_status=detected.currency_status,
                        currency_candidate_codes=sorted({
                            candidate for amount in detected.amount_currency_evidence
                            for candidate in amount.candidate_codes}),
                        original_text=line)
            items.append(item)

    vendor = next((l for l in lines[:4] if not re.match(r"(?i)^(tax )?invoice\b|^bill of supply", l)), None)
    if vendor:
        vendor = re.split(r"(?i)\s{2,}|\s+(?:tax\s+)?invoice\b", vendor)[0].strip()

    invoice_numbers = _invoice_numbers(text)
    invoice_dates = _date_values(text)
    gst_amounts = {field: _gst_amount_values(field, text) for field in ("cgst", "sgst", "igst")}
    gst_rates = {field: _gst_rate_values(field, text) for field in ("cgst", "sgst", "igst")}
    invoice_totals = _amount_values(FIELD_LABELS["invoice_total"], text)
    currency_result = currency_detection.detect_currency(text)
    if currency_result.currency_status == "resolved":
        for item in items:
            if item["currency_status"] == "unknown":
                item["currency_code"] = currency_result.currency_code
                item["currency_symbol"] = currency_result.currency_symbol
                item["currency_status"] = "resolved"
                item["currency_candidate_codes"] = [currency_result.currency_code]
    data = {
        "vendor_name": vendor,
        "vendor_gstin": gstins[0] if gstins else None,
        "invoice_number": invoice_numbers[0] if invoice_numbers else None,
        "invoice_date": invoice_dates[0] if invoice_dates else None,
        "po_number": _first(r"(?:P\.?O\.?\s*(?:no|number|ref(?:erence)?)|purchase order|order ref(?:erence)?)\s*\.?\s*[:\-]\s*(PO-[A-Z0-9\-]+)", text),
        "currency_code": currency_result.currency_code,
        "currency_symbol": currency_result.currency_symbol,
        "currency_detection_method": currency_result.currency_detection_method,
        "currency_confidence": currency_result.currency_confidence,
        "currency_evidence": list(currency_result.currency_evidence),
        "currency_status": currency_result.currency_status,
        "amount_currency_evidence": [
            {"original_text": item.original_text, "currency_code": item.currency_code,
             "currency_symbol": item.currency_symbol, "candidate_codes": list(item.candidate_codes)}
            for item in currency_result.amount_currency_evidence],
        "original_total_text": _original_total_text(FIELD_LABELS["invoice_total"], text),
        "line_items": items,
        "taxable_total": _amount(FIELD_LABELS["taxable_total"], text),
        "cgst": gst_amounts["cgst"][0] if gst_amounts["cgst"] else None,
        "cgst_rate": gst_rates["cgst"][0] if gst_rates["cgst"] else None,
        "sgst": gst_amounts["sgst"][0] if gst_amounts["sgst"] else None,
        "sgst_rate": gst_rates["sgst"][0] if gst_rates["sgst"] else None,
        "igst": gst_amounts["igst"][0] if gst_amounts["igst"] else None,
        "igst_rate": gst_rates["igst"][0] if gst_rates["igst"] else None,
        "other_charges": _amount(FIELD_LABELS["other_charges"], text),
        "discount": _amount(FIELD_LABELS["discount"], text),
        "invoice_total": invoice_totals[0] if invoice_totals else None,
    }
    invoice = Invoice.model_validate(data)
    invoice.missing_fields = [f for f in ("vendor_name", "vendor_gstin", "invoice_number", "invoice_date",
                                          "po_number", "invoice_total") if getattr(invoice, f) is None]
    # Two different printed values for one field is ambiguity, not something to choose between.
    ambiguous = [field for field, values in (
        ("invoice_total", invoice_totals),
        *gst_amounts.items(),
        *((f"{field}_rate", values) for field, values in gst_rates.items()),
    ) if _has_conflicting_amounts(values)]
    if len(invoice_numbers) > 1:
        ambiguous.append("invoice_number")
    if currency_result.currency_status in ("ambiguous", "conflicting"):
        ambiguous.append("currency")
    parsed_dates = {normalise.to_date(value) for value in invoice_dates}
    parsed_dates.discard(None)
    if len(parsed_dates) > 1:
        ambiguous.append("invoice_date")
    for field in ambiguous:
        if field not in invoice.ambiguous_fields:
            invoice.ambiguous_fields.append(field)
    return invoice, data
