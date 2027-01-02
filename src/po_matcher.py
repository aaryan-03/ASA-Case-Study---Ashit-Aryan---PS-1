"""Match an invoice to a purchase order and compute what is already billed against it."""
from decimal import Decimal

from database.db import policy as load_policy, rows
from src import config, normalise
from src.config import CONSUMING
from src.normalise import format_currency
from src.models import Check, Invoice, LineItem

STAGE = "PO matching"


def po_lines(conn, po_id: str) -> list[dict]:
    return rows(conn, "SELECT * FROM po_line_items WHERE po_id=?", (po_id,))


def consumption(conn, po_id: str, exclude: int | None = None) -> dict:
    """Currency-compatible value and quantities committed against a PO."""
    marks = ",".join("?" * len(CONSUMING))
    args = [po_id, *CONSUMING, exclude or -1]
    where = f"po_id=? AND status IN ({marks}) AND invoice_id<>?"
    po_rows = rows(conn, "SELECT currency_code FROM purchase_orders WHERE po_id=?", (po_id,))
    po_currency = po_rows[0]["currency_code"] if po_rows else None
    billed = rows(conn, f"SELECT invoice_id, taxable_total, currency_code, currency_status FROM invoices WHERE {where}",
                  args)
    compatible = [r for r in billed if po_currency and r["currency_status"] == "resolved"
                  and r["currency_code"] == po_currency]
    unresolved_count = len(billed) - len(compatible)
    value = sum((r["taxable_total"] or Decimal(0) for r in compatible), Decimal(0))
    count = len(compatible)
    quantities: dict[str, Decimal] = {}
    compatible_ids = {r["invoice_id"] for r in compatible}
    for r in rows(conn, f"SELECT invoice_id, po_item_code, quantity FROM invoice_line_items WHERE invoice_id IN "
                        f"(SELECT invoice_id FROM invoices WHERE {where})", args):
        if r["invoice_id"] not in compatible_ids:
            continue
        if r["po_item_code"]:
            quantities[r["po_item_code"]] = quantities.get(r["po_item_code"], Decimal(0)) + (r["quantity"] or 0)
    return {"value": value, "count": count, "quantities": quantities,
            "complete": unresolved_count == 0 and bool(po_currency), "unresolved_count": unresolved_count}


def match_line(item: LineItem, lines: list[dict]) -> dict | None:
    """Item code first; otherwise an unambiguous, very close description."""
    if item.item_code:
        hit = next((l for l in lines if l["item_code"].upper() == item.item_code.upper()), None)
        if hit:
            return hit
        return None
    wanted = normalise.name_key(item.description)
    close = [l for l in lines if wanted and normalise.similarity(wanted, normalise.name_key(l["description"])) >= 0.85]
    return close[0] if len(close) == 1 else None


def _candidates(conn, invoice: Invoice, vendor: dict, value: float) -> list[dict]:
    """Open POs that could explain an invoice with no reference: every line must
    be on the PO, the PO must predate the invoice and have enough balance."""
    policy = load_policy(conn)
    found = []
    day = invoice.invoice_date
    for po in rows(conn, "SELECT * FROM purchase_orders WHERE vendor_id=? AND status='open' ORDER BY po_id",
                   (vendor["vendor_id"],)):
        if po["currency_code"] != invoice.currency_code:
            continue
        if day and po["po_date"] > day:
            continue
        lines = po_lines(conn, po["po_id"])
        if not invoice.line_items or not all(
                (m := match_line(i, lines)) and i.unit_price is not None
                and abs(i.unit_price - m["unit_price"]) <= m["unit_price"] * policy.price_tolerance
                for i in invoice.line_items):
            continue
        consumed = consumption(conn, po["po_id"])
        if not consumed["complete"]:
            continue
        remaining = po["po_amount"] - consumed["value"]
        if value <= remaining + po["po_amount"] * policy.amount_tolerance:
            why = (f"all {len(invoice.line_items)} item(s) and prices match; PO dated {po['po_date']}; "
                   f"PO value {format_currency(po['po_amount'], po['currency_code'])}, "
                   f"remaining {format_currency(remaining, po['currency_code'])}")
            found.append({**po, "why": why})
    return found


def match(conn, invoice: Invoice, vendor: dict | None, value: float | None) -> tuple[dict | None, list[Check]]:
    checks: list[Check] = []
    add = lambda *a, **k: checks.append(Check(STAGE, *a, **k))
    if not vendor:
        add("PO reference", "skip", "Vendor not identified, so no purchase order can be matched.")
        return None, checks
    if invoice.currency_status != "resolved" or invoice.currency_code not in config.SUPPORTED_CURRENCIES:
        add("Currency compatibility", "skip",
            "PO matching was not run because the invoice currency is missing or unsupported.")
        return None, checks

    po = None
    if invoice.po_number:
        found = rows(conn, "SELECT * FROM purchase_orders WHERE po_id=?", (invoice.po_number.upper(),))
        if not found:
            add("PO reference", "hold", f"{invoice.po_number} does not exist in the procurement system.",
                "PO_NOT_FOUND", "Ask the requester or vendor for the correct PO number.")
        elif found[0]["vendor_id"] != vendor["vendor_id"]:
            add("PO reference", "hold", f"{invoice.po_number} was raised for a different vendor.",
                "PO_VENDOR_MISMATCH", "Check the PO number with the vendor.")
        else:
            po = found[0]
            add("PO reference", "pass", f"Invoice quotes {po['po_id']}, which belongs to this vendor.")
            if po["currency_code"] != invoice.currency_code:
                add("PO currency", "hold",
                    f"Invoice currency {invoice.currency_code} does not match PO currency "
                    f"{po['currency_code'] or 'not recorded'}.",
                    "PO_CURRENCY_MISMATCH", "Correct the invoice or ask procurement to verify the PO currency.")
                return None, checks
    else:
        candidates = _candidates(conn, invoice, vendor, value or 0)
        if len(candidates) == 1:
            po = candidates[0]
            add("PO inference", "warn",
                f"No PO on the invoice. Only {po['po_id']} fits this vendor: {po['why']}.")
        elif candidates:
            ids = "; ".join(f"{c['po_id']} ({c['why']})" for c in candidates)
            add("PO inference", "hold", f"No PO on the invoice and {len(candidates)} POs fit: {ids}.",
                "AMBIGUOUS_PO", "Ask the requester which PO this belongs to. The system will not pick one.")
        else:
            add("PO inference", "hold", "No PO on the invoice and no open PO matches its items and amount.",
                "NO_PO_MATCH", "Ask the vendor for the PO number.")

    if po:
        if po["status"] == "open":
            add("PO status", "pass", "PO is open for invoicing.")
        else:
            add("PO status", "hold", f"{po['po_id']} is {po['status']}, so it cannot take new invoices.",
                "PO_NOT_OPEN", "Ask procurement whether the PO should be reopened.")
        if invoice.invoice_date and invoice.invoice_date < po["po_date"]:
            add("PO date", "hold", f"Invoice is dated {invoice.invoice_date}, before the PO ({po['po_date']}).",
                "INVOICE_BEFORE_PO", "Check whether goods were supplied without an approved order.")
    return po, checks
