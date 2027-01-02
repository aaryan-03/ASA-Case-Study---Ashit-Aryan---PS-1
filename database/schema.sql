PRAGMA foreign_keys = ON;

-- Money and quantities are stored as TEXT so they round-trip exactly as Python Decimal.
CREATE TABLE vendors (
    vendor_id TEXT PRIMARY KEY, vendor_name TEXT NOT NULL, gstin TEXT NOT NULL,
    status TEXT NOT NULL, address TEXT
);
CREATE TABLE purchase_orders (
    po_id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    po_date TEXT NOT NULL, po_amount TEXT NOT NULL, status TEXT NOT NULL,
    currency_code TEXT                       -- po_amount excludes GST
);
CREATE TABLE po_line_items (
    po_id TEXT NOT NULL REFERENCES purchase_orders(po_id), item_code TEXT NOT NULL,
    description TEXT, quantity TEXT NOT NULL, unit_price TEXT NOT NULL, tax_rate TEXT NOT NULL
);
CREATE TABLE invoices (
    invoice_id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_id TEXT, vendor_name TEXT, invoice_number TEXT, number_key TEXT, financial_year TEXT,
    invoice_date TEXT, po_id TEXT, currency_code TEXT, currency_symbol TEXT,
    currency_detection_method TEXT NOT NULL DEFAULT 'unresolved',
    currency_confidence TEXT, currency_status TEXT NOT NULL DEFAULT 'unknown',
    currency_evidence TEXT NOT NULL DEFAULT '[]', amount_currency_evidence TEXT NOT NULL DEFAULT '[]',
    original_total_text TEXT,
    taxable_total TEXT, total_amount TEXT,
    status TEXT NOT NULL, summary TEXT, next_action TEXT,
    file_name TEXT, file_path TEXT, file_hash TEXT, extraction_method TEXT,
    extracted_json TEXT, checks_json TEXT, processing_ms INTEGER, created_at TEXT NOT NULL,
    reviewed_by TEXT, review_note TEXT
);
CREATE TABLE invoice_line_items (
    invoice_id INTEGER NOT NULL REFERENCES invoices(invoice_id), item_code TEXT, description TEXT,
    currency_code TEXT, currency_symbol TEXT, currency_status TEXT NOT NULL DEFAULT 'unknown',
    currency_candidate_codes TEXT NOT NULL DEFAULT '[]', original_text TEXT,
    quantity TEXT, unit_price TEXT, tax_rate TEXT, taxable_value TEXT, po_item_code TEXT
);
CREATE TABLE audit_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER, event TEXT NOT NULL,
    details TEXT, timestamp TEXT NOT NULL
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX idx_inv_hash ON invoices(file_hash);
CREATE INDEX idx_inv_vendor ON invoices(vendor_id);
CREATE INDEX idx_inv_po ON invoices(po_id);
