"""One invoice, start to finish. `on_stage` receives each stage as it actually runs."""
import hashlib
import json
import time
from pathlib import Path

from database import db
from src import (ai_extractor, audit_logger, config, decision_engine, duplicate_detector, normalise,
                 pdf_processor, po_matcher, reconciliation, vendor_validator)
from src.models import Check, Invoice

STAGES = ["Invoice received", "PDF text extraction / OCR", "AI field extraction", "Vendor verification",
          "PO matching", "Duplicate detection", "Financial reconciliation", "Decision generated"]
_ORDER = ["skip", "pass", "warn", "hold", "reject"]


def _worst(checks: list[Check]) -> str:
    return max((c.result for c in checks), key=_ORDER.index, default="skip")


def store_upload(data: bytes) -> Path:
    """Save under the content hash, so a user-supplied name never touches the filesystem."""
    if len(data) > config.MAX_FILE_MB * 1024 * 1024:
        raise ValueError(f"File is larger than {config.MAX_FILE_MB} MB.")
    if not data.startswith(b"%PDF"):
        raise ValueError("That file is not a PDF.")
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = config.UPLOAD_DIR / f"{hashlib.sha256(data).hexdigest()}.pdf"
    path.write_bytes(data)
    return path


def process(pdf_path, file_name: str | None = None, on_stage=None, db_path=None,
            extraction_provider: str | None = None) -> dict:
    """Run every stage, store the result and return the stored record."""
    started = time.perf_counter()
    pdf_path = Path(pdf_path)
    events: list[tuple] = []

    def stage(name, state, detail):
        events.append((name, state, detail, db.now()))
        if on_stage:
            on_stage(name, state, detail)

    def running(name):
        if on_stage:
            on_stage(name, "running", "")

    def finish(name, group):
        problems = [c.message for c in group if c.result in ("hold", "reject", "warn")]
        passed = sum(c.result == "pass" for c in group)
        skipped = " ".join(c.message for c in group if c.result == "skip")
        stage(name, _worst(group), " ".join(problems) or (f"{passed} check(s) passed." if passed else skipped))

    file_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    stage(STAGES[0], "pass", f"{file_name or pdf_path.name} · SHA-256 {file_hash[:12]}…")

    with db.connect(db_path) as conn:
        policy = db.policy(conn)

    checks: list[Check] = []
    running(STAGES[1])
    try:
        document = pdf_processor.read(pdf_path)
    except pdf_processor.UnreadableDocument as exc:
        document = pdf_processor.Document("", 0, "none", None)
        checks.append(Check(decision_engine.STAGE, "Document", "hold", str(exc), "UNREADABLE_DOCUMENT",
                            "Request a new copy of the invoice."))
    readable = bool(document.text.strip())
    ocr_note = f", OCR confidence {document.ocr_confidence:.0f}%" if document.ocr_confidence is not None else ""
    how = {"text": "native text layer, OCR not needed", "ocr": "OCR", "mixed": "text layer and OCR",
           "none": "nothing"}[document.method]
    stage(STAGES[1], "pass" if readable else "hold",
          f"{document.pages} page(s) read using {how}{ocr_note}. {' '.join(document.notes)}".strip()
          if document.pages else checks[0].message)

    running(STAGES[2])
    if readable:
        invoice, method, note, raw = ai_extractor.extract(pdf_path, document.text, extraction_provider)
    else:
        invoice, method, note, raw = Invoice(), "none", "", {}
        if not checks:
            checks.append(Check(decision_engine.STAGE, "Document", "hold",
                                "No text could be read from the document.", "UNREADABLE_DOCUMENT",
                                "Request a clearer copy of the invoice."))
    if readable:
        checks += decision_engine.readability(document, invoice, method, note, policy)
    problems = [c.message for c in checks if c.result in ("hold", "warn")]
    used = "no AI model configured, offline rule parser used" if method == "offline rules" else method
    stage(STAGES[2], _worst(checks) if readable else "skip",
          f"{used}: {len(invoice.line_items)} line item(s), invoice "
          f"{invoice.invoice_number or 'number not found'}. {' '.join(problems)}".strip()
          if readable else "Nothing to extract from an unreadable document.")

    # Everything that reads or changes the ledger happens under one write lock.
    with db.connect(db_path, write=True) as conn:
        vendors = db.rows(conn, "SELECT * FROM vendors")

        if readable:
            running(STAGES[3])
            vendor, vendor_checks = vendor_validator.validate(invoice, vendors, policy)
            checks += vendor_checks
            finish(STAGES[3], vendor_checks)

            running(STAGES[4])
            po, po_checks = po_matcher.match(conn, invoice, vendor, reconciliation.computed_taxable(invoice))
            checks += po_checks
            finish(STAGES[4], po_checks)

            running(STAGES[5])
            total = invoice.invoice_total
            if total is None:
                total = reconciliation.derived_total(invoice, policy)
            duplicates = duplicate_detector.check(conn, invoice, vendor, file_hash, total)
            checks += duplicates
            finish(STAGES[5], duplicates)

            running(STAGES[6])
            money = reconciliation.arithmetic(invoice, vendor, policy)
            if any(c.result == "reject" for c in duplicates):
                # The original already sits on the PO ledger; counting it again would mislead.
                ledger = [Check(reconciliation.STAGE, "PO reconciliation", "skip",
                                "Not re-checked against the PO: this is a duplicate submission.")]
                matched, position = [], None
            else:
                ledger, matched, position = reconciliation.against_po(conn, invoice, po)
            checks += money + ledger
            finish(STAGES[6], money + ledger)
        else:      # the file hash is still checked; nothing else can honestly be judged
            vendor, po, matched, position, total = None, None, [], None, None
            duplicates = duplicate_detector.check(conn, invoice, None, file_hash)[:1]
            for name in STAGES[3:7]:
                if name == STAGES[5]:
                    checks += duplicates
                    finish(name, duplicates)
                else:
                    stage(name, "skip", "Not run: the document could not be read.")

        unreliable = any(c.stage == decision_engine.STAGE and c.result == "hold" for c in checks)
        status, reason, action = decision_engine.decide(checks, unreliable)
        stage(STAGES[7], {config.APPROVAL_READY: "pass", config.HOLD: "hold", config.REJECTED: "reject"}[status],
              f"{config.LABELS[status]}: {reason}")

        extracted = {**invoice.model_dump(mode="json"), "po_position": position,
                     "derived_total": str(total) if invoice.invoice_total is None and total is not None else None,
                     "field_pages": ai_extractor.field_pages(invoice, document.page_texts),
                     "as_extracted": raw, "tax_summary": reconciliation.tax_summary(invoice, vendor),
                     "policy": policy.as_text()}
        record = {
            "vendor_id": vendor["vendor_id"] if vendor else None,
            "vendor_name": vendor["vendor_name"] if vendor else invoice.vendor_name,
            "invoice_number": invoice.invoice_number,
            "number_key": normalise.invoice_key(invoice.invoice_number) or None,
            "financial_year": normalise.financial_year(invoice.invoice_date),
            "invoice_date": invoice.invoice_date, "po_id": po["po_id"] if po else None,
            "currency_code": invoice.currency_code,
            "currency_symbol": invoice.currency_symbol,
            "currency_detection_method": invoice.currency_detection_method,
            "currency_confidence": invoice.currency_confidence,
            "currency_status": invoice.currency_status,
            "currency_evidence": json.dumps(invoice.currency_evidence),
            "amount_currency_evidence": json.dumps(
                [item.model_dump(mode="json") for item in invoice.amount_currency_evidence]),
            "original_total_text": invoice.original_total_text,
            "taxable_total": reconciliation.computed_taxable(invoice), "total_amount": total,
            "status": status, "summary": reason, "next_action": action,
            "file_name": file_name or pdf_path.name, "file_path": str(pdf_path), "file_hash": file_hash,
            "extraction_method": method, "extracted_json": json.dumps(extracted, default=str),
            "checks_json": json.dumps([c.as_dict() for c in checks]),
            "processing_ms": int((time.perf_counter() - started) * 1000), "created_at": db.now()}
        invoice_columns = {row["name"] for row in conn.execute("PRAGMA table_info(invoices)")}
        if "currency" in invoice_columns:
            record["currency"] = invoice.currency_code or "UNKNOWN"
        invoice_id = db._insert(conn, "invoices", record)
        for index, item in enumerate(invoice.line_items):
            line = matched[index] if index < len(matched) else None
            line_record = item.model_dump()
            line_record["currency_candidate_codes"] = json.dumps(line_record["currency_candidate_codes"])
            db._insert(conn, "invoice_line_items", {
                "invoice_id": invoice_id, **line_record,
                "po_item_code": line["item_code"] if line else None})
        for name, state, detail, timestamp in events:
            audit_logger.log(conn, invoice_id, f"{name} [{state}]", detail, timestamp)
    return {**record, "invoice_id": invoice_id}


def review(invoice_id: int, approve: bool, reviewer: str, note: str, db_path=None) -> None:
    """A person's decision on a recommendation. Nothing is paid by this system."""
    reviewer, note = reviewer.strip(), note.strip()
    if not reviewer or not note:
        raise ValueError("Enter your name and the reason for your decision.")
    with db.connect(db_path, write=True) as conn:
        found = db.rows(conn, "SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,))
        row = found[0] if found else None
        if not row or row["status"] not in (config.APPROVAL_READY, config.HOLD):
            raise ValueError("This invoice is not waiting for a decision.")
        overrun = ""
        if approve and row["currency_status"] != "resolved":
            raise ValueError("Confirm the invoice currency before approving it.")
        if approve and row["po_id"]:
            policy = db.policy(conn)
            po = db.rows(conn, "SELECT * FROM purchase_orders WHERE po_id=?", (row["po_id"],))[0]
            consumption = po_matcher.consumption(conn, row["po_id"], exclude=invoice_id)
            if not consumption["complete"]:
                raise ValueError("Verify the currency of prior PO invoices before approving this invoice.")
            used = consumption["value"]
            excess = used + (row["taxable_total"] or 0) - po["po_amount"] * (1 + policy.amount_tolerance)
            if excess > policy.rounding_tolerance:
                overrun = f" Override: {row['po_id']} goes beyond its tolerance."
        status = config.APPROVED if approve else config.DECLINED
        conn.execute("UPDATE invoices SET status=?, reviewed_by=?, review_note=? WHERE invoice_id=?",
                     (status, reviewer, note, invoice_id))
        audit_logger.log(conn, invoice_id, f"Human review [{status}]", f"{reviewer}: {note}{overrun}")
