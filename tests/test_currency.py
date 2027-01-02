import json
from decimal import Decimal

import pytest
from reportlab.pdfgen import canvas

from src import ai_extractor, currency, normalise, pipeline, rule_parser


@pytest.mark.parametrize(("text", "expected"), [
    ("₹1,500", "INR"),
    ("€250.00", "EUR"),
    ("£99.99", "GBP"),
    ("USD 100.00", "USD"),
    ("INR 500", "INR"),
    ("US$100", "USD"),
    ("CA$100", "CAD"),
    ("A$100", "AUD"),
    ("Indian Rupees 500", "INR"),
])
def test_currency_codes_names_and_unambiguous_symbols(text, expected):
    result = currency.detect_currency(text)
    assert result.currency_code == expected
    assert result.currency_status == "resolved"


@pytest.mark.parametrize(("supplier", "expected"), [
    ("Supplier address: Austin, United States", "USD"),
    ("Supplier address: Toronto, Canada", "CAD"),
    ("Supplier address: Sydney, Australia", "AUD"),
])
def test_ambiguous_dollar_symbol_uses_supplier_context(supplier, expected):
    result = currency.detect_currency("$100", supplier_context=supplier)
    assert result.currency_code == expected
    assert result.currency_detection_method == "symbol_and_context"


def test_customer_country_can_support_an_ambiguous_currency_symbol():
    result = currency.detect_currency("Total $100\nBill To: Asteron, United States")
    assert result.currency_code == "USD"
    assert any("Customer context" in item for item in result.currency_evidence)


def test_ambiguous_and_conflicting_evidence_never_falls_back_to_inr():
    yen = currency.detect_currency("¥1000")
    dollar = currency.detect_currency("Total $100")
    conflict = currency.detect_currency("Currency: USD\nSubtotal $85.00\nTotal €93.50")
    unknown = currency.detect_currency("Invoice number INV-3337\nTotal 93.50")

    assert yen.currency_status == "ambiguous" and yen.currency_code is None
    assert dollar.currency_status == "ambiguous" and dollar.currency_symbol == "$"
    assert conflict.currency_status == "conflicting" and conflict.currency_code is None
    assert unknown.currency_status == "unknown" and unknown.currency_code is None


def test_amount_suffix_and_non_monetary_symbol_text():
    suffix = currency.detect_currency("100€")
    ordinary = currency.detect_currency("The currency symbol $ is printed beside the logo.")
    assert suffix.currency_code == "EUR"
    assert ordinary.currency_status == "unknown"


def test_decimal_parsing_and_currency_precision_are_source_safe():
    assert normalise.to_number("1,50,000.00") == Decimal("150000.00")
    assert normalise.to_number("1.234,56") == Decimal("1234.56")
    assert normalise.to_number("(€250,00)") == Decimal("-250.00")
    assert normalise.money(Decimal("93.50"), "JPY") == Decimal("94")
    assert normalise.money(Decimal("93.125"), "KWD") == Decimal("93.125")


def test_display_uses_currency_metadata_and_does_not_label_unknown_as_inr():
    assert normalise.format_currency(Decimal("93.50"), "USD") == "$93.50"
    assert normalise.format_currency(Decimal("93.50"), "INR") == "₹93.50"
    assert normalise.format_currency(Decimal("93.50"), "EUR") == "€93.50"
    assert normalise.format_currency(Decimal("93.50"), "GBP") == "£93.50"
    assert normalise.format_currency(Decimal("93"), "JPY") == "¥93"
    assert normalise.display_currency_amount(
        Decimal("93.50"), None, "ambiguous", "$", "$93.50") == "$93.50 (Currency not confirmed)"


def test_currency_totals_are_grouped_and_unresolved_values_are_excluded():
    records = [
        {"currency_code": "USD", "currency_status": "resolved", "total_amount": Decimal("100")},
        {"currency_code": "INR", "currency_status": "resolved", "total_amount": Decimal("5000")},
        {"currency_code": "EUR", "currency_status": "resolved", "total_amount": Decimal("200")},
        {"currency_code": None, "currency_status": "ambiguous", "total_amount": Decimal("93.50")},
    ]
    assert normalise.totals_by_currency(records) == {
        "USD": Decimal("100"), "INR": Decimal("5000"), "EUR": Decimal("200")}


@pytest.mark.parametrize(("text", "expected_status"), [
        ("Invoice Number AI-1\nTotal $93.50", "ambiguous"),
        ("Currency: EUR\nTotal €93.50", "conflicting"),
])
def test_llm_currency_claims_are_checked_against_document(text, expected_status, tmp_path, monkeypatch):
        pdf_path = tmp_path / "source.pdf"
        pdf_path.write_bytes(b"%PDF-1.4 test fixture")
        monkeypatch.setattr(ai_extractor, "_gemini", lambda *_: json.dumps({
            "currency_code": "USD", "currency_symbol": "$", "invoice_total": "93.50"}))

        invoice, method, _, _ = ai_extractor.extract(pdf_path, text, provider_name="gemini")

        assert method.startswith("AI:")
        assert invoice.currency_status == expected_status
        assert invoice.currency_code is None
        assert invoice.currency_symbol in ("$", "€")


def test_parser_and_pipeline_preserve_detected_currency_and_original_total(tmp_path):
    invoice = rule_parser.parse("Invoice Number CUR-1\nCurrency: USD\nTotal USD 93.50")
    assert invoice.currency_code == "USD"
    assert invoice.original_total_text == "USD 93.50"

    path = tmp_path / "usd-invoice.pdf"
    document = canvas.Canvas(str(path))
    for line_number, line in enumerate([
        "Example Parts Ltd.", "Invoice Number: CUR-1", "Invoice Date: 2026-11-18",
        "Currency: USD", "Subtotal USD 85.00", "Tax USD 8.50", "Total USD 93.50",
    ]):
        document.drawString(72, 750 - 20 * line_number, line)
    document.save()

    record = pipeline.process(path, "usd-invoice.pdf")
    assert record["currency_code"] == "USD"
    assert record["currency_status"] == "resolved"
    assert record["currency_symbol"] == "$"
    assert record["total_amount"] == Decimal("93.50")
    assert record["original_total_text"] == "USD 93.50"
    extracted = json.loads(record["extracted_json"])
    assert extracted["currency_code"] == "USD"
