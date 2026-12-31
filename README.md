# AP Intelligence — Invoice Processing and Reconciliation

Invoice PDF in, reasoned recommendation out, with every step visible. Built for case study PS-1
(Finance / Accounts Payable).

> **All company, vendor, invoice and purchase-order records are synthetic.** Asteron Industrial
> Components Pvt. Ltd. and every vendor and GSTIN are fictional. No client implementation or
> measured saving is claimed.

## Business problem

A mid-size company gets hundreds of PDF invoices by email each month. Someone opens each one, finds
the purchase order in a spreadsheet, checks the numbers and decides what to do. It is slow, and
duplicates and over-billing slip through, especially when one PO is billed in parts.

## Proposed solution

**AI reads the invoice, Python verifies the money, the application explains the decision, and a
person keeps approval authority.** The result is Approval ready, Hold for review or Rejected, with
every check, the reason and a recommended next action.

## Architecture

    Simulated inbox / upload
      -> PyMuPDF text layer, or deskew + Tesseract for image pages
      -> field extraction (LLM, or offline rules) -> Pydantic schema
      -> vendor -> PO match -> duplicates -> Decimal reconciliation
      -> decision -> SQLite + audit log -> person approves or declines

| Part | Files |
|---|---|
| Document reading | `src/pdf_processor.py`, `src/ocr_engine.py` |
| Extraction | `src/ai_extractor.py`, `src/rule_parser.py`, `src/models.py` |
| Business rules | `src/vendor_validator.py`, `po_matcher.py`, `duplicate_detector.py`, `reconciliation.py` |
| Decision and orchestration | `src/decision_engine.py`, `src/pipeline.py`, `src/audit_logger.py` |
| Interface | `app.py`: inbox, processing monitor, dashboard, investigation, audit |
| Data | `scripts/`, `database/`, `data/`, `documents/generated_invoices/` |

**Stack:** Python, Streamlit, PyMuPDF, Tesseract, Pydantic, SQLite, Pandas, Plotly, Decimal,
SHA-256, Pytest. PyMuPDF is AGPL-licensed, which matters if this ever became a commercial product.

## How to run (Windows 11)

1. Install Python 3.11 or newer from python.org (tick *Add to PATH*).
2. Install Tesseract with the UB Mannheim Windows installer, in its default folder.
3. In PowerShell, inside this folder:

       python -m venv .venv
       .venv\Scripts\python -m pip install -r requirements.txt
       .venv\Scripts\python -m streamlit run app.py

macOS / Linux: install `tesseract` with your package manager, then use `.venv/bin/python`.
The database is created on first start. To rebuild it: `python database/seed_database.py`.

## AI usage

The model only turns a document into JSON. It never approves, rejects or calculates. Its output is
validated against a schema, key values are checked against the page text, and any failure falls back
to the offline parser with a visible warning.

| Choice | Set | Notes |
|---|---|---|
| Google Gemini | `GEMINI_API_KEY` | Free tier with rate limits; check yours in Google AI Studio |
| Ollama, local | `EXTRACTOR=ollama` | Free, private. Install Ollama, then `ollama pull qwen2.5:7b`. Sees text only |
| Anthropic | `ANTHROPIC_API_KEY` | Paid, optional |
| None | nothing | Offline rules. **Not AI**; reads the shipped layouts only |

PowerShell: `$env:GEMINI_API_KEY="..."` before starting. Model names change; override them with
`GEMINI_MODEL`, `OLLAMA_MODEL` or `ANTHROPIC_MODEL`. On Gemini's free tier Google may use what you
send to improve its products, so send synthetic documents only.

**None of the three providers has been run against a live model yet.** Tests fake the response.

## Business rules (simulated company policy, not accounting standards)

| Rule | Default |
|---|---|
| Cumulative billed value against the PO | up to 1% over (excl. GST) |
| Unit price / cumulative quantity | up to 1% / 2% over |
| Rounding / freight and other charges | ₹1 / ₹5,000 |
| Same file, or same vendor and invoice number as an accepted invoice | Rejected |
| Same number as an invoice never accepted; similar vendor, amount and date or number | Held |
| Inactive vendor | Rejected |
| Missing number or date; unverifiable tax; ambiguous or absent PO | Held |
| Missing total | Derived only if lines, taxable value and GST all agree, else held |
| Unreadable document or doubtful OCR | Held, never rejected |

Tolerances can be changed under Dashboard › Rules and data. Invoice total = taxable value (already
net of discount) + GST + other charges. Only approval-ready, approved and paid invoices consume a PO.

## Edge cases

Split PO, missing PO reference, duplicate in a different PDF, and amount discrepancy. Each has a
button under Inbox › Edge-case scenarios. Details in `REQUIREMENTS.md`.

## Dataset generation

    python scripts/generate_synthetic_data.py   # 20 vendors, 50 POs, 123 lines, 10 history, 30 invoices, labels
    python scripts/generate_invoice_pdfs.py     # six layouts, including skewed noisy scans

A fixed seed (2026) makes the data reproducible. GST rates used are 5% and 18%.

## Testing

    pytest
    python scripts/make_report.py               # rewrites TEST_RESULTS.md

Each invoice has labelled fields, PO and decision. See `TEST_RESULTS.md`, including why the figures
are not a measure of real-world accuracy.

## Deploy (Streamlit Community Cloud) to get the live link

1. Create a GitHub repository and upload the **contents** of this folder, so `app.py` is at the top level.
   On github.com use *Add file → Upload files* and drag everything in.
2. Sign in at share.streamlit.io with GitHub, choose *Create app*, pick the repository and `app.py`.
3. Under *Advanced settings → Secrets* paste:

       GEMINI_API_KEY = "your-key"
       ADMIN_PASSWORD = "choose-one"

4. Deploy. `packages.txt` installs Tesseract. Open the link in a private window and upload a PDF.

A fresh or restarted app shows six past runs, produced by really running six samples. Runs added
later are lost when the host restarts the app. Open the link shortly before a demo, since idle
apps go to sleep.

The demo has no login. Anyone with the link can upload, review and use your API quota; only reset
is password-protected. Upload only synthetic invoices: with a key set, the PDF goes to that provider.

## Limitations

* Two-way match only: no goods receipt, so delivery is not verified.
* The offline parser understands the shipped layouts. Others are held, not guessed.
* GSTINs are compared with the vendor master, not verified with a government service.
* Freight is added after tax as a simplification; real GST often taxes it with the supply.
* Page numbers are found by searching page text.
* Simulated inbox only; no email, ERP or payment connection. INR only.
* No user accounts. The reviewer's name is typed, not authenticated.
* These checks do not eliminate human approval or guarantee fraud prevention.
