import json
import threading
from decimal import Decimal

from database import db
from helpers import run
from src import config, normalise, po_matcher, reconciliation
from src.models import Invoice


def test_split_po_third_invoice_exceeds_balance_by_50000():
    assert run("T11")[0]["status"] == config.APPROVAL_READY
    assert run("T12")[0]["status"] == config.APPROVAL_READY
    record, codes = run("T13")
    assert record["status"] == config.HOLD and "PO_BALANCE_EXCEEDED" in codes
    position = json.loads(record["extracted_json"])["po_position"]
    assert Decimal(position["this_invoice"]) - Decimal(position["remaining_before"]) == 50000


def test_held_invoices_do_not_consume_po_balance():
    run("T11"), run("T12")
    record, _ = run("T13")
    with db.connect() as conn:
        used = po_matcher.consumption(conn, record["po_id"])
    assert used["value"] == 750000 and used["count"] == 2


def test_transposed_total_is_caught():
    """5,52,000 read as 5,25,000 no longer adds up."""
    invoice = Invoice(currency_code="INR", currency_status="resolved",
                      line_items=[{"quantity": 100, "unit_price": 5520, "taxable_value": 552000, "tax_rate": 18}],
                      taxable_total=552000, igst=99360, invoice_total=625000)
    codes = {c.code for c in reconciliation.arithmetic(invoice, None)}
    assert "TOTAL_MISMATCH" in codes


def test_indian_number_and_name_normalisation():
    assert normalise.inr(1000000) == "₹10,00,000.00"
    assert normalise.format_currency(1000, "USD") == "$1,000.00"
    assert normalise.totals_by_currency([
        {"currency_code": "USD", "currency_status": "resolved", "total_amount": Decimal("12.50")},
        {"currency_code": "INR", "currency_status": "resolved", "total_amount": Decimal("100")},
        {"currency_code": "USD", "currency_status": "resolved", "total_amount": Decimal("0.50")},
        {"currency_code": None, "currency_status": "unknown", "total_amount": Decimal("999")},
    ]) == {"USD": Decimal("13.00"), "INR": Decimal("100")}
    assert normalise.name_key("Meridian Circuits Pvt. Ltd.") == normalise.name_key("MERIDIAN CIRCUITS PRIVATE LIMITED")
    assert normalise.financial_year("2027-03-31") == "2026-27"


def test_money_arithmetic_is_exact():
    lines = [{"quantity": "3", "unit_price": "0.10", "taxable_value": "0.30", "tax_rate": "18"}]
    total = reconciliation.computed_taxable(
        Invoice(currency_code="INR", currency_status="resolved", line_items=lines * 3))
    assert total == Decimal("0.90") and isinstance(total, Decimal)


def test_rounding_difference_is_tolerated():
    invoice = Invoice(currency_code="INR", currency_status="resolved",
                      line_items=[{"quantity": 75, "unit_price": 540, "taxable_value": 40500, "tax_rate": 18}],
                      taxable_total=40500, cgst=3645, sgst=3645, invoice_total="47790.50")
    assert all(c.result == "pass" for c in reconciliation.arithmetic(invoice, None))


def test_aggregate_gst_fallback_requires_a_complete_tax_type():
    invoice = Invoice(currency_code="INR", currency_status="resolved",
                      line_items=[{"taxable_value": 1000}], taxable_total=1000,
                      cgst=90, cgst_rate=9)
    assert reconciliation.expected_tax(invoice) is None

    invoice.sgst_rate = Decimal("9")
    invoice.igst_rate = Decimal("18")
    assert reconciliation.expected_tax(invoice) is None


def test_missing_line_gst_rate_is_not_reported_as_a_po_rate_pass():
    invoice = Invoice(po_number="PO-2026-001", currency_code="INR", currency_status="resolved", line_items=[
        {"item_code": "ITM-101", "quantity": 100, "unit_price": 640, "taxable_value": 64000}
    ])
    with db.connect() as conn:
        po = db.rows(conn, "SELECT * FROM purchase_orders WHERE po_id=?", (invoice.po_number,))[0]
        checks, _, _ = reconciliation.against_po(conn, invoice, po)

    rate_check = next(check for check in checks if check.name == "Tax rate")
    assert rate_check.result == "skip"
    assert "No per-line GST rate is printed" in rate_check.message


def test_concurrent_invoices_cannot_consume_the_same_balance():
    results = []
    threads = [threading.Thread(target=lambda c=c: results.append(run(c)[0]["status"]))
               for c in ("T11", "T12", "T13")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == sorted([config.APPROVAL_READY, config.APPROVAL_READY, config.HOLD])
