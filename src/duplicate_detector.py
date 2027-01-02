"""Exact duplicates are blocked when conclusive; potential duplicates are reviewed."""
from database.db import policy as load_policy, rows
from src import normalise
from src.config import CONSUMING, LABELS, REJECTED, SUPPORTED_CURRENCIES
from src.models import Check, Invoice

STAGE = "Duplicate detection"


def _ref(r: dict) -> str:
    return f"record #{r['invoice_id']} ({r['invoice_number'] or 'no number'}, {LABELS.get(r['status'], r['status'])})"


def _similar_vendor(record: dict, vendor: dict | None, invoice: Invoice, vendors: list[dict]) -> bool:
    name = normalise.name_key(vendor["vendor_name"] if vendor else invoice.vendor_name)
    if vendor and record["vendor_id"] == vendor["vendor_id"]:
        return True
    other = normalise.name_key(record["vendor_name"])
    return bool(name and other and normalise.similarity(name, other) >= 0.85)


def check(conn, invoice: Invoice, vendor: dict | None, file_hash: str, total=None) -> list[Check]:
    policy = load_policy(conn)
    total = invoice.invoice_total if total is None else total
    same_file = rows(conn, "SELECT * FROM invoices WHERE file_hash=? ORDER BY invoice_id LIMIT 1", (file_hash,))
    if same_file:
        return [Check(STAGE, "Exact file", "reject",
                      f"This exact file (same SHA-256) was already submitted as {_ref(same_file[0])}.",
                      "DUPLICATE_FILE", "No action needed; work on the original record.",
                      same_file[0]["invoice_id"])]
    checks = [Check(STAGE, "Exact file", "pass", "This file has not been submitted before.")]

    previous = rows(conn, "SELECT * FROM invoices ORDER BY invoice_id")
    key = normalise.invoice_key(invoice.invoice_number)
    year = normalise.financial_year(invoice.invoice_date)

    if vendor and key:
        # Invoice numbers are unique per vendor per financial year.
        same = [r for r in previous if r["vendor_id"] == vendor["vendor_id"] and r["number_key"] == key
                and (not year or not r["financial_year"] or r["financial_year"] == year)]
        accepted = next((r for r in same if r["status"] in CONSUMING), None)
        if accepted:
            if invoice.currency_status != "resolved" or invoice.currency not in SUPPORTED_CURRENCIES:
                amounts = "an unverified amount because the currency is unknown or unsupported"
            elif accepted["currency_status"] != "resolved" or accepted["currency_code"] != invoice.currency:
                amounts = f"a different or unverified currency ({accepted['currency_code']} vs {invoice.currency})"
            else:
                amounts = "the same amount" if total is not None and accepted["total_amount"] is not None \
                    and abs(accepted["total_amount"] - total) <= policy.rounding_tolerance else "a different amount"
            checks.append(Check(STAGE, "Invoice number", "reject",
                                f"Same vendor and invoice number as {_ref(accepted)}, with {amounts}. "
                                "Identified by the invoice's own identity, not its file name.",
                                "DUPLICATE_INVOICE", "Block payment and tell the vendor it was already received.",
                                accepted["invoice_id"]))
            return checks
        if same:
            checks.append(Check(STAGE, "Invoice number", "hold",
                                f"Invoice number already seen on {_ref(same[-1])}, which was never accepted.",
                                "DUPLICATE_NUMBER_REVIEW", "Decide which of the two submissions is valid.",
                                same[-1]["invoice_id"]))
            return checks
        checks.append(Check(STAGE, "Invoice number", "pass", "Invoice number is new for this vendor."))
    else:
        checks.append(Check(STAGE, "Invoice number", "skip",
                            "Number-based check not possible: vendor or invoice number is unknown."))

    day = normalise.to_date(invoice.invoice_date)
    lookalike_key = normalise.confusable_key(invoice.invoice_number)
    for r in previous:
        if r["status"] == REJECTED or invoice.currency_status != "resolved" \
                or invoice.currency not in SUPPORTED_CURRENCIES or r["currency_status"] != "resolved" \
                or r["currency_code"] != invoice.currency \
                or total is None or r["total_amount"] is None:
            continue
        if abs(r["total_amount"] - total) > total * policy.duplicate_amount_window:
            continue
        if not _similar_vendor(r, vendor, invoice, []):
            continue
        other = normalise.to_date(r["invoice_date"])
        close_date = bool(day and other and abs((day - other).days) <= policy.near_duplicate_days)
        other_key = normalise.confusable_key(r["invoice_number"])
        lookalike = bool(lookalike_key and other_key
                         and (lookalike_key == other_key or normalise.similarity(lookalike_key, other_key) >= 0.9))
        if close_date or lookalike:
            why = "a look-alike invoice number" if lookalike else \
                f"a date within {policy.near_duplicate_days} days"
            checks.append(Check(STAGE, "Potential duplicate", "hold",
                                f"Similar vendor and amount to {_ref(r)}, with {why}.", "POTENTIAL_DUPLICATE",
                                "Confirm with the vendor that these are two separate supplies.", r["invoice_id"]))
            return checks
    checks.append(Check(STAGE, "Potential duplicate", "pass", "No similar invoice found."))
    return checks
