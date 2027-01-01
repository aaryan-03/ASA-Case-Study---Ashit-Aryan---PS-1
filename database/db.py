"""SQLite access. The database is rebuilt from the CSV files in data/."""
import csv
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from src import config, normalise


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect(path: Path | None = None, write: bool = False):
    """write=True takes the write lock up front, so two uploads cannot both
    pass the duplicate or PO-balance checks at the same time."""
    conn = sqlite3.connect(path or config.DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


DECIMAL_COLUMNS = {"po_amount", "quantity", "unit_price", "tax_rate", "taxable_total",
                   "total_amount", "taxable_value"}


def rows(conn, sql, args=()) -> list[dict]:
    return [{k: Decimal(v) if k in DECIMAL_COLUMNS and v is not None else v for k, v in dict(r).items()}
            for r in conn.execute(sql, args).fetchall()]


def policy(conn) -> config.Policy:
    return config.policy_from(dict(conn.execute("SELECT key, value FROM settings").fetchall()))


def save_policy(values: dict, path: Path | None = None) -> None:
    config.policy_from(values)          # raises on a value of the wrong type
    with connect(path, write=True) as conn:
        for key, value in values.items():
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, str(value)))


def _read_csv(name: str) -> list[dict]:
    with open(config.DATA_DIR / name, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _insert(conn, table: str, record: dict) -> int:
    cols = ",".join(record)
    marks = ",".join("?" * len(record))
    return conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [str(v) if isinstance(v, Decimal) else v for v in record.values()]).lastrowid


def reset(path: Path | None = None) -> Path:
    """Drop everything and reload master data plus historical invoices."""
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(config.SCHEMA_PATH.read_text(encoding="utf-8"))
    for name, table in (("vendors.csv", "vendors"), ("purchase_orders.csv", "purchase_orders"),
                        ("po_line_items.csv", "po_line_items")):
        for record in _read_csv(name):
            _insert(conn, table, record)
    names = {v["vendor_id"]: v["vendor_name"] for v in _read_csv("vendors.csv")}
    po_lines = _read_csv("po_line_items.csv")
    for h in _read_csv("historical_invoices.csv"):
        line = next(l for l in po_lines if l["po_id"] == h["po_id"] and l["item_code"] == h["item_code"])
        invoice_id = _insert(conn, "invoices", {
            "vendor_id": h["vendor_id"], "vendor_name": names[h["vendor_id"]],
            "invoice_number": h["invoice_number"], "number_key": normalise.invoice_key(h["invoice_number"]),
            "financial_year": normalise.financial_year(h["invoice_date"]),
            "invoice_date": h["invoice_date"], "po_id": h["po_id"],
            "taxable_total": h["taxable_total"], "total_amount": h["total_amount"],
            "status": config.PAID, "summary": "Historical record loaded at start-up.",
            "extraction_method": "history", "created_at": h["invoice_date"] + "T10:00:00"})
        _insert(conn, "invoice_line_items", {
            "invoice_id": invoice_id, "item_code": h["item_code"], "description": line["description"],
            "quantity": h["quantity"], "unit_price": line["unit_price"],
            "tax_rate": line["tax_rate"], "taxable_value": h["taxable_total"],
            "po_item_code": h["item_code"]})
    conn.commit()
    conn.close()
    return path


def clear_generated_history(path: Path | None = None) -> int:
    """Delete processed invoices and events while retaining paid history and master data."""
    with connect(path, write=True) as conn:
        conn.execute("DELETE FROM audit_logs WHERE invoice_id IN "
                     "(SELECT invoice_id FROM invoices WHERE status<>?)", (config.PAID,))
        conn.execute("DELETE FROM invoice_line_items WHERE invoice_id IN "
                     "(SELECT invoice_id FROM invoices WHERE status<>?)", (config.PAID,))
        deleted = conn.execute("DELETE FROM invoices WHERE status<>?", (config.PAID,)).rowcount
    return deleted


def ensure(path: Path | None = None) -> None:
    if not Path(path or config.DB_PATH).exists():
        reset(path)
