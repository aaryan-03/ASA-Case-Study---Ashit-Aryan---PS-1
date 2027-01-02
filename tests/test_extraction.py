import json
from decimal import Decimal

import pytest

from helpers import TRUTH, run
from src import ai_extractor, config, pdf_processor, pipeline, reconciliation, rule_parser


def test_gemini_defaults_to_available_flash_lite(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    assert ai_extractor.model_name("gemini") == "gemini-3.5-flash-lite"


@pytest.mark.parametrize("case_id", ["T01", "T03", "T04", "T05"])
def test_layouts_are_read(case_id):
    fields = TRUTH[case_id]["fields"]
    got = json.loads(run(case_id)[0]["extracted_json"])
    for key in ("invoice_number", "po_number", "vendor_gstin", "invoice_date"):
        assert got[key] == fields[key], key
    assert Decimal(got["invoice_total"]) == Decimal(str(fields["invoice_total"]))
    assert len(got["line_items"]) == len(fields["line_items"])


def test_scan_goes_through_ocr_and_multipage_through_text():
    scan = pdf_processor.read(config.GENERATED_DIR / TRUTH["T04"]["file"])
    multi = pdf_processor.read(config.GENERATED_DIR / TRUTH["T05"]["file"])
    assert scan.method == "ocr" and multi.method == "text" and multi.pages >= 2


def test_ai_value_not_in_document_is_flagged():
    invoice = ai_extractor.parse_json('```json\n{"invoice_number":"A-1","invoice_total":"5,25,000"}\n```')
    assert ai_extractor.ungrounded_fields(invoice, "Invoice A-1 total 5,52,000.00") == ["invoice_total"]


def test_ai_currency_is_reconciled_to_document_evidence(tmp_path, monkeypatch):
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(ai_extractor, "_gemini", lambda *_: '{"currency":"USD"}')
    invoice, _, _, _ = ai_extractor.extract(pdf, "Currency: USD", "gemini")
    assert invoice.currency == "USD"

    monkeypatch.setattr(ai_extractor, "_gemini", lambda *_: '{"currency":"USD"}')
    invoice, _, _, _ = ai_extractor.extract(pdf, "Total payable $100.00", "gemini")
    assert invoice.currency is None and "currency" in invoice.ambiguous_fields


@pytest.mark.parametrize("label,value", [
    ("Invoice Number", "A-1"),
    ("Tax Invoice No.", "2027/004.2"),
    ("Bill #", "#X 7"),
    ("Inv ID", "123"),
])
def test_offline_invoice_number_is_captured_without_format_assumptions(label, value):
    invoice = rule_parser.parse(f"{label}: {value}\nInvoice Date: 01-Jan-2027")
    assert invoice.invoice_number == value


def test_offline_tax_and_total_aliases_extract_amount_not_rate():
    invoice = rule_parser.parse(
        "Invoice No: GST-1\n"
        "Taxable Amount: INR 1,000\n"
        "Central Goods and Services Tax 9%: ₹90.00\n"
        "State GST (9%) Rs. 90\n"
        "Integrated GST: 180.00\n"
        "Transportation Charges: 25.00\n"
        "Total Invoice Value: ₹1,385.00\n"
        "CGST 9%\n"
    )
    assert invoice.taxable_total == Decimal("1000")
    assert invoice.cgst == Decimal("90.00")
    assert invoice.sgst == Decimal("90")
    assert invoice.igst == Decimal("180.00")
    assert invoice.other_charges == Decimal("25.00")
    assert invoice.invoice_total == Decimal("1385.00")


def test_offline_column_table_and_summary_tax_rates_reconcile():
    invoice = rule_parser.parse(
        "ABC Components Private Limited\n"
        "Invoice Number ABC-2026-101 Invoice Date 28-12-2026\n"
        "Purchase Order PO-2041 Currency INR\n"
        "Item Code Description Qty Unit Unit Price (INR) Taxable (INR)\n"
        "IC-001 Industrial control module 300 Nos 1,000.00 300,000.00\n"
        "IC-002 Power interface unit 200 Nos 1,000.00 200,000.00\n"
        "Taxable Value I 500,000.00\n"
        "CGST @ 9% I 45,000.00\n"
        "SGST @ 9% I 45,000.00\n"
        "GRAND TOTAL I 590,000.00\n"
    )

    assert len(invoice.line_items) == 2
    assert [item.item_code for item in invoice.line_items] == ["IC-001", "IC-002"]
    assert [item.taxable_value for item in invoice.line_items] == [
        Decimal("300000.00"), Decimal("200000.00")]
    assert invoice.taxable_total == Decimal("500000.00")
    assert invoice.invoice_total == Decimal("590000.00")
    assert (invoice.cgst_rate, invoice.sgst_rate) == (Decimal("9"), Decimal("9"))
    assert reconciliation.expected_tax(invoice) == Decimal("90000.00")
    checks = reconciliation.arithmetic(invoice, None)
    gst_check = next(check for check in checks if check.name == "GST amount")
    assert gst_check.result == "pass"


def test_offline_currency_requires_clear_document_evidence():
    assert rule_parser.parse("Currency: USD\nInvoice total USD 120.00").currency == "USD"
    assert rule_parser.parse("Currency: JPY\nInvoice total 120").currency == "JPY"

    missing = rule_parser.parse("Invoice total 120.00")
    ambiguous = rule_parser.parse("Invoice total $120.00")
    assert missing.currency is None
    assert ambiguous.currency is None and "currency" in ambiguous.ambiguous_fields


@pytest.mark.parametrize(("label", "value", "expected"), [
    ("Date of Invoice", "July 1, 2027", "2027-07-01"),
    ("Invoice Dt", "1st July 2027", "2027-07-01"),
    ("Bill Date", "2027-07-01", "2027-07-01"),
])
def test_offline_date_labels_and_formats(label, value, expected):
    invoice = rule_parser.parse(f"{label} {value}")
    assert invoice.invoice_date == expected


def test_offline_line_items_support_variable_codes_units_and_tax_columns():
    invoice = rule_parser.parse(
        "Example Supplier\n"
        "Invoice No: FLEX-1\n"
        "Date: 01-Jul-2027\n"
        "Description | Product Code | Quantity | Unit | Unit Price | GST % | Line Amount\n"
        "1 Adjustable wrench P-77 2 pcs ₹50.00 18% ₹100.00\n"
        "2 Service visit 1 hour 250 250.00\n"
        "SENSOR9 Wireless sensor 4 Nos 25.00 100.00 18%\n"
    )
    assert len(invoice.line_items) == 3
    assert invoice.line_items[0].item_code == "P-77"
    assert invoice.line_items[0].description == "Adjustable wrench"
    assert invoice.line_items[0].quantity == Decimal("2")
    assert invoice.line_items[0].taxable_value == Decimal("100.00")
    assert invoice.line_items[1].item_code is None
    assert invoice.line_items[1].tax_rate is None
    assert invoice.line_items[2].item_code == "SENSOR9"
    assert invoice.line_items[2].tax_rate == Decimal("18")


def test_offline_gst_formats_preserve_unprinted_components_and_flag_conflicts():
    invoice = rule_parser.parse(
        "Invoice No: GST-VARIANTS\n"
        "9% CGST = ₹90.00\n"
        "SGST Rs. 90.00 @9%\n"
        "IGST 18%: 180.00\n"
        "Grand Total\n"
        "₹1,270.00\n"
    )
    assert invoice.cgst == Decimal("90.00")
    assert invoice.sgst == Decimal("90.00")
    assert invoice.igst == Decimal("180.00")
    assert invoice.invoice_total == Decimal("1270.00")

    missing = rule_parser.parse("Invoice No: GST-NULL\nIGST: 180.00")
    assert missing.cgst is None and missing.sgst is None

    conflicting = rule_parser.parse("Invoice No: GST-CONFLICT\nCGST: 90.00\nCGST: 100.00")
    assert conflicting.cgst == Decimal("90.00")
    assert "cgst" in conflicting.ambiguous_fields

    conflicting_total = rule_parser.parse("Invoice No: TOTAL-CONFLICT\nGrand Total: 100.00\nAmount Due: 110.00")
    assert conflicting_total.invoice_total == Decimal("100.00")
    assert "invoice_total" in conflicting_total.ambiguous_fields


@pytest.mark.parametrize(("case_id", "field", "expected"), [
    ("T01", "cgst", Decimal("9090.00")),
    ("T01", "sgst", Decimal("9090.00")),
    ("T02", "igst", Decimal("11070.00")),
    ("T03", "igst", Decimal("15264.00")),
])
def test_printed_gst_components_match_generated_invoice(case_id, field, expected):
    data = json.loads(run(case_id)[0]["extracted_json"])
    assert Decimal(data[field]) == expected


def test_scanned_invoice_text_is_parsed_when_ocr_is_available(monkeypatch):
    ocr_text = (
        "Blue Harbour Packaging Ltd.\n"
        "Tax Invoice\n"
        "Bill No: BHP/7741\n"
        "Dated: 21-Nov-2026\n"
        "Description | Item Code | Qty | Rate | GST | Amount\n"
        "1 Corrugated carton B-107 2000 48.00 5% 96,000.00\n"
        "Taxable Value INR 138,000.00\n"
        "CGST INR 6,180.00\n"
        "SGST INR 6,180.00\n"
        "Grand Total INR 150,360.00\n"
    )
    monkeypatch.setattr(pdf_processor.ocr_engine, "available", lambda: True)
    monkeypatch.setattr(pdf_processor, "render_page", lambda *args, **kwargs: object())
    monkeypatch.setattr(pdf_processor.ocr_engine, "ocr", lambda image: (ocr_text, 96.0, 0.0))
    document = pdf_processor.read(config.GENERATED_DIR / TRUTH["T04"]["file"])
    invoice = rule_parser.parse(document.text)
    assert document.method == "ocr"
    assert invoice.invoice_number == "BHP/7741"
    assert invoice.invoice_date == "2026-11-21"
    assert invoice.cgst == Decimal("6180.00")
    assert invoice.invoice_total == Decimal("150360.00")


def test_ai_path_and_fallback(monkeypatch):
    """The provider call is faked: this checks the wiring, not any real model."""
    monkeypatch.setenv("EXTRACTOR", "gemini")
    monkeypatch.setattr(ai_extractor, "_gemini", lambda pdf, text: json.dumps(
        {**TRUTH["T01"]["fields"], "currency": "INR", "invoice_total": 1.0, "line_items": []}))
    record, codes = run("T01")
    assert record["extraction_method"].startswith("AI") and "UNGROUNDED_EXTRACTION" in codes

    def boom(pdf, text):
        raise TimeoutError
    monkeypatch.setattr(ai_extractor, "_gemini", boom)
    record, _ = run("T02")
    assert record["extraction_method"] == "offline rules (AI fallback)"


def test_selected_extractor_overrides_environment(monkeypatch):
    monkeypatch.setenv("EXTRACTOR", "offline")
    monkeypatch.setattr(ai_extractor, "_gemini", lambda pdf, text: json.dumps(
        {**TRUTH["T01"]["fields"], "currency": "INR", "invoice_total": 1.0, "line_items": []}))
    name = TRUTH["T01"]["file"]
    record = pipeline.process(config.GENERATED_DIR / name, name, extraction_provider="gemini")
    assert record["extraction_method"].startswith("AI:")


def test_malformed_model_output_falls_back(monkeypatch):
    monkeypatch.setenv("EXTRACTOR", "gemini")
    monkeypatch.setattr(ai_extractor, "_gemini", lambda pdf, text: "Sorry, I cannot do that {not json")
    record, _ = run("T01")
    assert record["extraction_method"] == "offline rules (AI fallback)"


def test_local_model_path_is_wired(monkeypatch):
    monkeypatch.setenv("EXTRACTOR", "ollama")
    monkeypatch.setattr(ai_extractor, "_ollama", lambda pdf, text: '{"invoice_number":"MC/2611/041"}')
    assert run("T01")[0]["extraction_method"].startswith("AI:")


def test_copilot_model_path_is_wired(monkeypatch):
    monkeypatch.setenv("EXTRACTOR", "copilot")
    monkeypatch.setattr(ai_extractor, "_copilot", lambda pdf, text: '{"invoice_number":"MC/2611/041"}')
    assert run("T01")[0]["extraction_method"].startswith("AI:")


def test_skewed_scan_is_straightened_and_pages_are_recorded():
    scan = pdf_processor.read(config.GENERATED_DIR / TRUTH["T30"]["file"])
    assert any("straightened" in n for n in scan.notes)
    data = json.loads(run("T05")[0]["extracted_json"])
    assert data["field_pages"]["invoice_number"] == 1 and data["field_pages"]["invoice_total"] >= 2
