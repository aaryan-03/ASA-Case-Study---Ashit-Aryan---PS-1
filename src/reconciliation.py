"""All arithmetic is recomputed here. Nothing the extractor says is trusted on its own."""
from decimal import Decimal

from database.db import policy as load_policy
from src import po_matcher
from src.config import DEFAULT_POLICY, Policy
from src.models import Check, Invoice
from src.normalise import format_currency, money, qty
from src.vendor_validator import is_intra_state

STAGE = "Financial reconciliation"
ZERO = Decimal(0)


def computed_taxable(invoice: Invoice) -> Decimal | None:
    """Sum of line values less any header discount."""
    if invoice.currency_status != "resolved":
        return None
    values = [i.taxable_value if i.taxable_value is not None
              else (money(i.quantity * i.unit_price, invoice.currency_code)
                    if i.quantity is not None and i.unit_price is not None else None)
              for i in invoice.line_items]
    if not values or None in values:
        return invoice.taxable_total
    return money(sum(values, ZERO) - (invoice.discount or ZERO), invoice.currency_code)


def expected_tax(invoice: Invoice) -> Decimal | None:
    taxable = computed_taxable(invoice)
    if not invoice.line_items or taxable is None:
        return None
    if all(i.tax_rate is not None and i.taxable_value is not None for i in invoice.line_items):
        gross = sum((i.taxable_value for i in invoice.line_items), ZERO)
        if not gross:
            return None
        # Spread any header discount across lines in proportion to their value.
        return money(sum((i.taxable_value * taxable / gross * i.tax_rate / 100
                          for i in invoice.line_items), ZERO), invoice.currency_code)

    if invoice.igst_rate is not None and invoice.cgst_rate is None and invoice.sgst_rate is None:
        rate = invoice.igst_rate
    elif invoice.igst_rate is None and invoice.cgst_rate is not None and invoice.sgst_rate is not None:
        rate = invoice.cgst_rate + invoice.sgst_rate
    else:
        return None
    return money(taxable * rate / 100, invoice.currency_code)


def stated_tax(invoice: Invoice) -> Decimal | None:
    if invoice.currency_status != "resolved":
        return None
    parts = [v for v in (invoice.cgst, invoice.sgst, invoice.igst) if v is not None]
    return sum(parts, ZERO) if parts else None


def derived_total(invoice: Invoice, policy: Policy = DEFAULT_POLICY) -> Decimal | None:
    """A total for an invoice that prints none, only when every component is printed and agrees."""
    taxable, expected, stated = computed_taxable(invoice), expected_tax(invoice), stated_tax(invoice)
    if None in (taxable, expected, stated, invoice.taxable_total):
        return None
    lines_ok = all(None not in (i.quantity, i.unit_price, i.taxable_value)
                   and abs(i.quantity * i.unit_price - i.taxable_value) <= policy.rounding_tolerance
                   for i in invoice.line_items)
    if not lines_ok or abs(taxable - invoice.taxable_total) > policy.rounding_tolerance \
            or abs(expected - stated) > policy.rounding_tolerance:
        return None
    return money(taxable + stated + (invoice.other_charges or ZERO), invoice.currency_code)


def tax_summary(invoice: Invoice, vendor: dict | None) -> list[dict]:
    """Stated versus recomputed, for the investigation screen."""
    taxable, tax = computed_taxable(invoice), expected_tax(invoice)
    intra = is_intra_state(vendor) if vendor else None
    half = money(tax / 2, invoice.currency_code) if tax is not None else None
    expected = {"Taxable value": taxable,
                "CGST": None if intra is None or tax is None else (half if intra else ZERO),
                "SGST": None if intra is None or tax is None else (tax - half if intra else ZERO),
                "IGST": None if intra is None or tax is None else (ZERO if intra else tax),
                "Total GST": tax,
                "Invoice total": None if taxable is None or tax is None
                else money(taxable + tax + (invoice.other_charges or ZERO), invoice.currency_code)}
    stated = {"Taxable value": invoice.taxable_total, "CGST": invoice.cgst, "SGST": invoice.sgst,
              "IGST": invoice.igst, "Total GST": stated_tax(invoice), "Invoice total": invoice.invoice_total}
    text = lambda v: None if v is None else str(v)
    return [{"component": k, "stated": text(stated[k]), "expected": text(expected[k])} for k in expected]


def arithmetic(invoice: Invoice, vendor: dict | None, policy: Policy = DEFAULT_POLICY) -> list[Check]:
    """Checks that need only the invoice itself (and the vendor's state)."""
    if invoice.currency_status != "resolved":
        return [Check(STAGE, "Currency arithmetic", "skip",
                      "Financial comparisons were skipped because the invoice currency is not confirmed.")]
    checks: list[Check] = []
    tol = policy.rounding_tolerance

    def add(name, ok, good, bad, code, action="Ask the vendor for a corrected invoice."):
        checks.append(Check(STAGE, name, "pass" if ok else "hold", good if ok else bad,
                            "" if ok else code, "" if ok else action))

    wrong = [f"line {n}: {qty(i.quantity)} × {format_currency(i.unit_price, invoice.currency)} "
             f"≠ {format_currency(i.taxable_value, invoice.currency)}"
             for n, i in enumerate(invoice.line_items, 1)
             if None not in (i.quantity, i.unit_price, i.taxable_value)
             and abs(i.quantity * i.unit_price - i.taxable_value) > tol]
    incomplete = [str(n) for n, i in enumerate(invoice.line_items, 1) if None in (i.quantity, i.unit_price)]
    if not invoice.line_items:
        add("Line items", False, "", "No line items could be read.", "NO_LINE_ITEMS",
            "Read the line items from the document manually.")
    else:
        add("Line arithmetic", not wrong and not incomplete,
            f"Quantity × price agrees on all {len(invoice.line_items)} lines.",
            "; ".join(wrong) or f"Quantity or price missing on line(s) {', '.join(incomplete)}.", "LINE_MATH")

    taxable = computed_taxable(invoice)
    if invoice.taxable_total is not None and taxable is not None:
        add("Taxable value", abs(taxable - invoice.taxable_total) <= tol,
            f"Lines less discount give {format_currency(taxable, invoice.currency)}.",
            f"Lines less discount give {format_currency(taxable, invoice.currency)} but the invoice states "
            f"{format_currency(invoice.taxable_total, invoice.currency)}.",
            "SUBTOTAL_MISMATCH")

    stated, expected = stated_tax(invoice), expected_tax(invoice)
    if stated is None or expected is None:
        add("GST amount", False, "", "GST amount or tax rate is not printed, so tax cannot be reconciled.",
            "TAX_UNVERIFIABLE", "Ask for an invoice with a tax breakdown.")
    else:
        add("GST amount", abs(expected - stated) <= tol,
            f"GST of {format_currency(stated, invoice.currency)} matches the line rates.",
            f"GST should be {format_currency(expected, invoice.currency)} at the stated rates, but the invoice "
            f"charges {format_currency(stated, invoice.currency)}.",
            "TAX_MISMATCH")

    if vendor and stated is not None:
        cgst, sgst, igst = (v or ZERO for v in (invoice.cgst, invoice.sgst, invoice.igst))
        if is_intra_state(vendor):
            add("GST type", not igst and abs(cgst - sgst) <= tol, "Intra-state supply: CGST + SGST applied.",
                "Intra-state supply must show equal CGST and SGST, not IGST.", "WRONG_TAX_TYPE")
        else:
            add("GST type", not cgst and not sgst, "Inter-state supply: IGST applied.",
                "Inter-state supply must show IGST, not CGST/SGST.", "WRONG_TAX_TYPE")

    other = invoice.other_charges or ZERO
    if other:
        add("Other charges", other <= policy.max_other_charges,
            f"Other charges of {format_currency(other, invoice.currency)} are within the "
            f"{format_currency(policy.max_other_charges, invoice.currency)} limit.",
            f"Other charges of {format_currency(other, invoice.currency)} exceed the "
            f"{format_currency(policy.max_other_charges, invoice.currency)} limit.",
            "HIGH_OTHER_CHARGES", "Confirm the freight or packing terms with the buyer.")

    if invoice.invoice_total is None:
        total = derived_total(invoice, policy)
        if total is None:
            add("Invoice total", False, "", "No invoice total is printed and it cannot be established "
                "reliably from the lines and tax.", "MISSING_INVOICE_TOTAL",
                "Ask the vendor for an invoice that shows the total.")
        else:
            checks.append(Check(STAGE, "Invoice total", "warn",
                                f"No total is printed. {format_currency(total, invoice.currency)} was "
                                "derived from the printed lines, taxable value, GST and charges."))
    elif taxable is not None and stated is not None:
        expected_total = money(taxable + stated + other, invoice.currency_code)
        add("Invoice total", abs(expected_total - invoice.invoice_total) <= tol,
            f"Total {format_currency(invoice.invoice_total, invoice.currency)} = taxable value + GST + other charges.",
            f"Total should be {format_currency(expected_total, invoice.currency)} but the invoice states "
            f"{format_currency(invoice.invoice_total, invoice.currency)}.",
            "TOTAL_MISMATCH")
    return checks


def against_po(conn, invoice: Invoice, po: dict | None) -> tuple[list[Check], list[dict | None], dict | None]:
    """Cumulative balance, then item-level quantity, price and rate.
    Returns (checks, matched PO line per invoice line, PO position)."""
    if not po:
        return [Check(STAGE, "PO reconciliation", "skip", "No purchase order matched.")], [], None
    if invoice.currency_status != "resolved" or invoice.currency_code != po["currency_code"]:
        return [Check(STAGE, "PO currency", "hold",
                      "PO reconciliation was skipped because invoice and PO currencies do not match.",
                      "PO_CURRENCY_MISMATCH",
                      "Correct the invoice currency or verify the purchase order.")], [], None
    checks: list[Check] = []
    policy = load_policy(conn)
    tol = policy.rounding_tolerance

    def add(name, result, message, code="", action=""):
        checks.append(Check(STAGE, name, result, message, code, action))

    used = po_matcher.consumption(conn, po["po_id"])
    if not used["complete"]:
        return [Check(STAGE, "PO ledger currency", "hold",
                      "PO balance reconciliation was skipped because a prior invoice has unknown or incompatible currency.",
                      "PO_LEDGER_CURRENCY_UNCLEAR",
                      "Verify the currencies of existing invoices before reconciling this PO.")], [], None
    value = computed_taxable(invoice)
    remaining = money(po["po_amount"] - used["value"])
    position = {"po_id": po["po_id"], "po_amount": po["po_amount"], "previously_billed": used["value"],
                "earlier_invoices": used["count"], "remaining_before": remaining, "this_invoice": value}

    if value is not None:
        over = money(value - remaining)
        allowed = money(po["po_amount"] * policy.amount_tolerance)
        history = (f"{used['count']} earlier invoice(s) used "
                   f"{format_currency(used['value'], invoice.currency)} of "
                   f"{format_currency(po['po_amount'], invoice.currency)}")
        difference = money(used["value"] + value - po["po_amount"])
        position["variance"] = difference
        position["variance_percent"] = money(difference / po["po_amount"] * 100)
        compared = (f"Cumulative billing against the PO: {'+' if difference > 0 else '-'}"
                    f"{format_currency(abs(difference), invoice.currency)} "
                    f"({money(difference / po['po_amount'] * 100)}%); tolerance "
                    f"{money(policy.amount_tolerance * 100)}%.")
        if over <= tol:
            add("PO balance", "pass",
                f"{history}. {format_currency(value, invoice.currency)} fits the remaining "
                f"{format_currency(remaining, invoice.currency)}. {compared}")
        elif over <= allowed:
            add("PO balance", "warn",
                f"{history}. Over by {format_currency(over, invoice.currency)}: within tolerance. {compared}")
        else:
            add("PO balance", "hold",
                f"{history}. This invoice of {format_currency(value, invoice.currency)} exceeds the remaining "
                f"{format_currency(remaining, invoice.currency)} by {format_currency(over, invoice.currency)}: "
                f"outside tolerance. {compared}", "PO_BALANCE_EXCEEDED",
                "Ask the buyer to amend the PO, or ask the vendor to revise the invoice.")

    lines = po_matcher.po_lines(conn, po["po_id"])
    matched = [po_matcher.match_line(i, lines) for i in invoice.line_items]
    unmatched = [i.description or f"line {n}" for n, (i, m) in enumerate(zip(invoice.line_items, matched), 1) if not m]
    if unmatched:
        add("Item match", "hold", f"Cannot tie to a PO line: {'; '.join(unmatched)}. "
            "Quantity and price cannot be verified item by item.", "UNMATCHED_ITEMS",
            "Ask for an itemised invoice or confirm receipt of the bundled goods.")
    elif matched:
        add("Item match", "pass", f"All {len(matched)} lines tie to lines on {po['po_id']}.")

    price_issues, quantity_issues, rate_issues, billed = [], [], [], {}
    missing_tax_rate = False
    for item, line in zip(invoice.line_items, matched):
        if not line:
            continue
        code = line["item_code"]
        billed[code] = billed.get(code, ZERO) + (item.quantity or ZERO)
        if item.unit_price is not None and item.unit_price > line["unit_price"] * (1 + policy.price_tolerance):
            pct = (item.unit_price / line["unit_price"] - 1) * 100
            price_issues.append(f"{code}: {format_currency(item.unit_price, invoice.currency)} vs PO "
                                f"{format_currency(line['unit_price'], invoice.currency)} (+{pct:.1f}%)")
        if item.tax_rate is not None and abs(item.tax_rate - line["tax_rate"]) > Decimal("0.01"):
            rate_issues.append(f"{code}: {qty(item.tax_rate)}% vs PO {qty(line['tax_rate'])}%")
        elif item.tax_rate is None:
            missing_tax_rate = True
    for code, quantity in billed.items():
        ordered = sum((l["quantity"] for l in lines if l["item_code"] == code), ZERO)
        total = used["quantities"].get(code, ZERO) + quantity
        if total > ordered * (1 + policy.quantity_tolerance):
            quantity_issues.append(f"{code}: {qty(total)} billed in total vs {qty(ordered)} ordered")

    if billed:
        for name, issues, code, action in (
                ("Unit price", price_issues, "PRICE_VARIANCE", "Ask the buyer to confirm the agreed price."),
                ("Quantity", quantity_issues, "QUANTITY_VARIANCE", "Check the goods receipt note.")):
            if issues:
                add(name, "hold", "; ".join(issues), code, action)
            else:
                add(name, "pass", f"{name} within policy on every matched line.")
        if rate_issues:
            add("Tax rate", "hold", "; ".join(rate_issues), "TAX_RATE_MISMATCH",
                "Verify the applicable GST rate.")
        elif missing_tax_rate:
            add("Tax rate", "skip", "No per-line GST rate is printed; PO tax rates could not be compared.")
        else:
            add("Tax rate", "pass", "Tax rate within policy on every matched line.")
    return checks, matched, position
