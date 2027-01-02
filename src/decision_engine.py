"""Rule priority: readability, duplicates, vendor, PO, reconciliation, decision."""
from src import config
from src.ai_extractor import ungrounded_fields
from src.models import Check, Invoice
from src.pdf_processor import Document

STAGE = "AI field extraction"


def readability(document: Document, invoice: Invoice, method: str, note: str,
                policy: config.Policy = config.DEFAULT_POLICY) -> list[Check]:
    checks: list[Check] = []

    def add(name, ok, good, bad, code, action):
        checks.append(Check(STAGE, name, "pass" if ok else "hold", good if ok else bad,
                            "" if ok else code, "" if ok else action))

    manual = "Open the document and check the extracted fields by hand."
    if document.ocr_confidence is not None:
        add("OCR quality", document.ocr_confidence >= policy.min_ocr_confidence,
            f"OCR confidence {document.ocr_confidence:.0f}%.",
            f"OCR confidence only {document.ocr_confidence:.0f}%, below {policy.min_ocr_confidence:.0f}%.",
            "LOW_OCR_CONFIDENCE", "Request a clearer copy or verify the fields by hand.")
    required = {"vendor_name": "vendor name", "invoice_number": "invoice number",
                "invoice_date": "invoice date"}      # a missing total is judged in reconciliation
    for field, label in required.items():
        value = getattr(invoice, field)
        add(label.capitalize(), value not in (None, ""), f"Read: {value}", f"No {label} found on the invoice.",
            f"MISSING_{field.upper()}", f"Ask the vendor for an invoice that shows the {label}."
            + (" Duplicate checking is unreliable without it." if field == "invoice_number" else "")
            + (" Verify the date manually." if field == "invoice_date" else ""))
    if invoice.currency_status != "resolved" or invoice.currency_code not in config.SUPPORTED_CURRENCIES:
        if invoice.currency_status == "conflicting":
            code, message = "CURRENCY_CONFLICT", "Conflicting currency evidence was found on the invoice."
        elif invoice.currency_status == "ambiguous":
            code, message = "CURRENCY_AMBIGUOUS", "Currency evidence is ambiguous and needs human confirmation."
        else:
            code, message = "MISSING_CURRENCY", "Currency could not be determined from the invoice."
        add("Currency", False, "", message, code, "Verify the currency on the invoice.")
    else:
        add("Currency", True, f"Currency is {invoice.currency_code}.", "", "", "")
    if method.startswith("AI"):
        loose = ungrounded_fields(invoice, document.text)
        add("AI grounding", not loose, "Key extracted values appear in the document text.",
            f"Extracted values not found in the document text: {', '.join(loose)}.",
            "UNGROUNDED_EXTRACTION", manual)
    if invoice.ambiguous_fields:
        add("Ambiguity", False, "", f"Extractor flagged as unclear: {', '.join(invoice.ambiguous_fields)}.",
            "AMBIGUOUS_FIELDS", manual)
    if note:
        checks.append(Check(STAGE, "Extractor", "warn", note))
    return checks


def decide(checks: list[Check], unreliable: bool) -> tuple[str, str, str]:
    """Return (status, reason, next action)."""
    rejects = [c for c in checks if c.result == "reject"]
    holds = [c for c in checks if c.result == "hold"]
    # A doubtful read is never grounds for rejection. An identical file is certain.
    if unreliable and rejects and not any(c.code == "DUPLICATE_FILE" for c in rejects):
        holds, rejects = rejects + holds, []
    if rejects:
        status, causes = config.REJECTED, rejects
    elif holds:
        status, causes = config.HOLD, holds
    else:
        passed = sum(c.result in ("pass", "warn") for c in checks)
        notes = " ".join(c.message for c in checks if c.result == "warn")
        reason = f"All {passed} applicable checks passed. An authorised person must still approve payment."
        return config.APPROVAL_READY, f"{reason} {notes}".strip(), "Send to the authorised approver."
    reason = causes[0].message
    if len(causes) > 1:
        reason += f" (+{len(causes) - 1} more issue{'s' if len(causes) > 2 else ''})"
    actions = list(dict.fromkeys(c.action for c in causes if c.action))
    return status, reason, " ".join(actions)


def codes(checks: list[dict]) -> list[str]:
    return [c["code"] for c in checks if c["result"] in ("hold", "reject") and c["code"]]
