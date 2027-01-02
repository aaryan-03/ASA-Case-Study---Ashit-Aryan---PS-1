import json
from decimal import Decimal

import pytest
from reportlab.pdfgen import canvas

from database import db
from helpers import TRUTH, run
from src import config, decision_engine, pipeline, pdf_processor
from src.models import Invoice


def test_all_thirty_labelled_invoices_reach_the_expected_outcome():
    wrong = []
    for case_id, case in TRUTH.items():
        record, codes = run(case_id)
        if record["status"] != case["expected_status"] or codes != set(case["expected_codes"]):
            wrong.append((case_id, record["status"], codes))
    assert not wrong


def test_unfamiliar_layout_is_held_not_guessed(tmp_path):
    path = tmp_path / "odd.pdf"
    c = canvas.Canvas(str(path))
    c.drawString(72, 720, "Hello from a vendor. You owe us about five lakh rupees, pay soon please.")
    c.save()
    assert pipeline.process(path)["status"] == config.HOLD


def test_corrupt_file_is_held_with_one_clear_reason(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4 not really")
    record = pipeline.process(path)
    assert record["status"] == config.HOLD
    assert decision_engine.codes(json.loads(record["checks_json"])) == ["UNREADABLE_DOCUMENT"]


def test_non_pdf_upload_is_refused():
    with pytest.raises(ValueError):
        pipeline.store_upload(b"MZ definitely not a pdf")


def test_human_review_is_required_and_audited():
    record, _ = run("T14")
    with pytest.raises(ValueError):
        pipeline.review(record["invoice_id"], True, "", "")
    pipeline.review(record["invoice_id"], True, "Asha", "PO amendment approved by buyer")
    with db.connect() as conn:
        assert conn.execute("SELECT status FROM invoices WHERE invoice_id=?",
                            (record["invoice_id"],)).fetchone()[0] == config.APPROVED
        log = conn.execute("SELECT details FROM audit_logs ORDER BY log_id DESC").fetchone()[0]
    assert "Override" in log


def test_rejected_invoice_cannot_be_approved():
    run("T01")
    record, _ = run("T18")
    with pytest.raises(ValueError):
        pipeline.review(record["invoice_id"], True, "Asha", "please")


def test_valid_invoice_is_approval_ready():
    record, codes = run("T01")
    assert record["status"] == config.APPROVAL_READY and not codes


def test_missing_invoice_number_is_held():
    record, codes = run("T25")
    assert record["status"] == config.HOLD and codes == {"MISSING_INVOICE_NUMBER"}


def test_missing_invoice_date_is_held():
    record, codes = run("T08")
    assert record["status"] == config.HOLD and codes == {"MISSING_INVOICE_DATE"}


def test_currency_must_be_explicit_and_supported():
    document = pdf_processor.Document("Currency: JPY", 1, "text", None)
    checks = decision_engine.readability(
        document, Invoice(currency_code="JPY", currency_status="resolved"), "offline rules", "")
    currency_check = next(check for check in checks if check.name == "Currency")
    assert currency_check.result == "pass"

    missing = decision_engine.readability(
        pdf_processor.Document("Invoice total 100", 1, "text", None), Invoice(), "offline rules", "")
    missing_currency = next(check for check in missing if check.name == "Currency")
    assert missing_currency.code == "MISSING_CURRENCY"


def test_missing_total_is_derived_only_when_everything_agrees():
    record, _ = run("T26")
    data = json.loads(record["extracted_json"])
    assert data["invoice_total"] is None and Decimal(data["derived_total"]) == record["total_amount"]
    assert record["status"] == config.APPROVAL_READY
    record, codes = run("T29")
    assert record["status"] == config.HOLD and "MISSING_INVOICE_TOTAL" in codes and record["total_amount"] is None


def test_tax_mismatch_is_held():
    record, codes = run("T16")
    assert record["status"] == config.HOLD and codes == {"TAX_MISMATCH"}


def test_inactive_vendor_is_rejected_and_policy_can_change_it():
    assert run("T22")[0]["status"] == config.REJECTED
    db.reset()
    db.save_policy({"inactive_vendor_action": "hold"})
    assert run("T22")[0]["status"] == config.HOLD


def test_amount_tolerance_is_configurable():
    db.save_policy({"amount_tolerance": "0.06", "price_tolerance": "0.06"})
    assert run("T14")[0]["status"] == config.APPROVAL_READY
