from database import db
from helpers import run
from src import config


def test_clear_generated_history_preserves_paid_records_and_master_data():
    db.save_policy({"amount_tolerance": "0.02"})
    with db.connect() as conn:
        historical_count = conn.execute("SELECT COUNT(*) FROM invoices WHERE status=?",
                                        (config.PAID,)).fetchone()[0]
        vendor_count = conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    record, _ = run("T01")
    deleted = db.clear_generated_history()

    assert deleted == 1
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE status<>?", (config.PAID,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_logs WHERE invoice_id=?",
                            (record["invoice_id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM invoice_line_items WHERE invoice_id=?",
                            (record["invoice_id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE status=?",
                            (config.PAID,)).fetchone()[0] == historical_count
        assert conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == vendor_count
        assert conn.execute("SELECT value FROM settings WHERE key='amount_tolerance'").fetchone()[0] == "0.02"
