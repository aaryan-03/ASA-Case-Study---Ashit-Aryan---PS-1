from database.db import now


def log(conn, invoice_id: int, event: str, details: str = "", timestamp: str | None = None) -> None:
    conn.execute("INSERT INTO audit_logs (invoice_id, event, details, timestamp) VALUES (?,?,?,?)",
                 (invoice_id, event, details, timestamp or now()))
