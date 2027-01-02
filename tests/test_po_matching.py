import json

from database import db
from helpers import TRUTH, run
from src import config, po_matcher
from src.models import Invoice


def test_missing_po_with_one_fit_is_matched_and_explained():
    record, codes = run("T09")
    assert record["status"] == config.APPROVAL_READY and record["po_id"] == TRUTH["T09"]["expected_po"]
    message = next(c["message"] for c in json.loads(record["checks_json"]) if c["name"] == "PO inference")
    assert record["po_id"] in message and "remaining" in message


def test_ambiguous_match_is_held_and_nothing_is_picked():
    record, codes = run("T21")
    assert record["status"] == config.HOLD and codes == {"AMBIGUOUS_PO"} and record["po_id"] is None


def test_unknown_and_foreign_po_numbers_are_held():
    with db.connect() as conn:
        vendor = db.rows(conn, "SELECT * FROM vendors WHERE vendor_id='V011'")[0]
        foreign = db.rows(conn, "SELECT po_id FROM purchase_orders WHERE vendor_id<>'V011' LIMIT 1")[0]["po_id"]
        for number, code in (("PO-2026-999", "PO_NOT_FOUND"), (foreign, "PO_VENDOR_MISMATCH")):
            po, checks = po_matcher.match(
                conn, Invoice(po_number=number, currency_code="INR", currency_status="resolved"), vendor, None)
            assert po is None and checks[0].code == code


def test_invoice_and_po_currency_must_match():
    with db.connect(write=True) as conn:
        conn.execute("UPDATE purchase_orders SET currency_code='EUR' WHERE po_id='PO-2026-001'")
        vendor = db.rows(conn, "SELECT * FROM vendors WHERE vendor_id='V001'")[0]
        invoice = Invoice(po_number="PO-2026-001", currency_code="USD", currency_status="resolved")
        po, checks = po_matcher.match(conn, invoice, vendor, None)

    assert po is None
    assert any(check.code == "PO_CURRENCY_MISMATCH" for check in checks)
