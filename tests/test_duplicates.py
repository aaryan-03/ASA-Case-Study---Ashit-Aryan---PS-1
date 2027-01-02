import json

from database import db
from helpers import run
from src import config, duplicate_detector
from src.models import Invoice


def test_same_file_is_rejected():
    run("T01")
    record, codes = run("T18")
    assert record["status"] == config.REJECTED and codes == {"DUPLICATE_FILE"}


def test_rescan_of_same_invoice_is_rejected():
    run("T02")
    record, codes = run("T19")
    assert record["status"] == config.REJECTED and codes == {"DUPLICATE_INVOICE"}


def test_lookalike_number_is_reviewed_not_rejected():
    record, codes = run("T20")
    assert record["status"] == config.HOLD and codes == {"POTENTIAL_DUPLICATE"}


def test_duplicate_record_points_to_the_original():
    original, _ = run("T02")
    record, _ = run("T19")
    related = [c.get("related") for c in json.loads(record["checks_json"])]
    assert original["invoice_id"] in related


def test_same_number_with_a_changed_amount_is_still_a_duplicate():
    run("T01")
    invoice = Invoice(invoice_number="mc 2611 041", invoice_date="2026-11-18", invoice_total="999")
    with db.connect() as conn:
        checks = duplicate_detector.check(conn, invoice, {"vendor_id": "V001",
                                          "vendor_name": "Meridian Circuits Pvt. Ltd."}, "other-hash")
    assert checks[-1].code == "DUPLICATE_INVOICE"


def test_similar_vendor_spelling_is_flagged_not_rejected():
    original, _ = run("T01")
    invoice = Invoice(vendor_name="Meridian Circuit Pvt Ltd", invoice_number="MC-2611-041",
                      currency_code="INR", currency_status="resolved",
                      invoice_date="2026-11-19", invoice_total=str(original["total_amount"]))
    with db.connect() as conn:
        checks = duplicate_detector.check(conn, invoice, None, "other-hash")
    assert checks[-1].code == "POTENTIAL_DUPLICATE" and checks[-1].result == "hold"
