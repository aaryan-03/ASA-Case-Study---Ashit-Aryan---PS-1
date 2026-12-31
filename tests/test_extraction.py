import json
from decimal import Decimal

import pytest

from helpers import TRUTH, run
from src import ai_extractor, config, pdf_processor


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
