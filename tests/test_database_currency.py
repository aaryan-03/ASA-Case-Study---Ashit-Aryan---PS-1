import sqlite3

from database import db


def test_legacy_inr_is_not_inferred_but_non_inr_currency_is_preserved(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE invoices (invoice_id INTEGER PRIMARY KEY, currency TEXT);"
        "CREATE TABLE purchase_orders (po_id TEXT PRIMARY KEY, currency TEXT);"
        "INSERT INTO invoices(currency) VALUES ('INR'), ('USD');"
        "INSERT INTO purchase_orders VALUES ('PO-OLD', 'INR');"
    )
    conn.close()

    db.ensure(path)

    with db.connect(path) as migrated:
        invoices = migrated.execute(
            "SELECT currency_code, currency_status FROM invoices ORDER BY invoice_id").fetchall()
        po = migrated.execute("SELECT currency_code FROM purchase_orders").fetchone()
        assert [(row["currency_code"], row["currency_status"]) for row in invoices] == [
            (None, "unknown"), ("USD", "resolved")]
        assert po["currency_code"] is None
