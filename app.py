"""AP Intelligence: invoice PDF in, reasoned recommendation out."""
import csv
import json
import os
import re
import shutil
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from database import db
from src import ai_extractor, config, decision_engine, pdf_processor, pipeline, po_matcher
from src.normalise import display_currency_amount, format_currency, qty, to_number, totals_by_currency

st.set_page_config(page_title="AP Intelligence", page_icon="🧾", layout="wide")

try:    # keys set in Streamlit Cloud "secrets" become environment variables
    for key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_MODEL", "ANTHROPIC_MODEL",
                "OLLAMA_HOST_URL", "OLLAMA_MODEL", "COPILOT_MODEL", "EXTRACTOR", "ADMIN_PASSWORD"):
        if key in st.secrets:
            os.environ[key] = str(st.secrets[key])
except FileNotFoundError:
    pass

# Past runs shown on a fresh deployment. None of these is used by the edge-case scenarios.
SEED_CASES = ("T03", "T04", "T06", "T15", "T22", "T27")
INBOX, MONITOR, DASHBOARD, INVESTIGATE, AUDIT = SCREENS = (
    "1 · Inbox and upload", "2 · Processing monitor", "3 · Dashboard", "4 · Investigation", "5 · Audit history")
SCENARIOS = {
    "Edge case 1 · Split purchase order": (
        ["T11", "T12", "T13"], "Three invoices on one ₹10,00,000 PO: ₹4,00,000, ₹3,50,000, ₹3,00,000."),
    "Edge case 2 · Missing PO reference": (
        ["T09", "T21"], "Neither quotes a PO. One has a single fit, the other has two."),
    "Edge case 3 · Duplicate in a different PDF": (
        ["T02", "T19"], "The original, then an image scan of it under another file name."),
    "Edge case 4 · Amount discrepancy": (
        ["T07", "T14"], "One invoice 0.6% above the PO, one 5% above."),
}
BADGE = {config.APPROVAL_READY: ("🟢", "success"), config.HOLD: ("🟠", "warning"),
         config.REJECTED: ("🔴", "error"), config.APPROVED: ("✅", "success"),
         config.DECLINED: ("⛔", "error"), config.PAID: ("📁", "info")}
ICON = {"pass": "✅", "warn": "⚠️", "hold": "🟠", "reject": "🔴", "skip": "⚪", "running": "⏳", "waiting": "▫️"}


def cases():
    return {c["id"]: c for c in json.loads((config.DATA_DIR / "ground_truth.json").read_text(encoding="utf-8"))}


def emails():
    with open(config.DATA_DIR / "inbox.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@st.cache_resource(show_spinner="Preparing the demo ledger…")
def boot():
    """Free hosts wipe the disk on restart, so rebuild some genuine run history.
    Seeding uses the offline parser, to avoid spending API quota."""
    if config.DB_PATH.exists():
        return
    db.reset()
    chosen = os.environ.get("EXTRACTOR")
    os.environ["EXTRACTOR"] = "offline"
    try:
        known = cases()
        for case_id in SEED_CASES:
            pipeline.process(config.GENERATED_DIR / known[case_id]["file"], known[case_id]["file"])
    finally:
        if chosen is None:
            os.environ.pop("EXTRACTOR", None)
        else:
            os.environ["EXTRACTOR"] = chosen


def safe(text) -> str:
    """Text from a document must never be interpreted as Markdown or HTML."""
    return re.sub(r"([\\`*_{}\[\]<>()#+\-.!|~$:])", r"\\\1", str(text if text is not None else "—"))


def label(status):
    return f"{BADGE[status][0]} {config.LABELS[status]}"


def pretty(code):
    return code.replace("_", " ").capitalize().replace("Po ", "PO ").replace("Gstin", "GSTIN").replace("Ocr", "OCR")


def amount(value, currency, status=None, symbol=None, original_text=None):
    resolved_status = status or ("resolved" if currency else "unknown")
    return display_currency_amount(to_number(value), currency, resolved_status, symbol, original_text)


def total_label(records):
    totals = totals_by_currency(records)
    values = [format_currency(value, currency) for currency, value in sorted(totals.items())]
    unknown_count = sum(r.get("currency_status") != "resolved"
                        for r in records if r.get("total_amount") is not None)
    if unknown_count:
        values.append(f"Currency not confirmed: totals omitted ({unknown_count} invoice(s))")
    return " · ".join(values) or "—"


def load(sql, args=()):
    with db.connect() as conn:
        return db.rows(conn, sql, args)


def processed():
    return load("SELECT * FROM invoices WHERE status<>? ORDER BY invoice_id DESC", (config.PAID,))


def locked(key) -> bool:
    """True when an admin password is configured and has not been entered."""
    password = os.getenv("ADMIN_PASSWORD")
    if not password or st.text_input("Admin password", type="password", key=key) == password:
        return False
    st.caption("Locked, so a visitor cannot change or erase the shared demo.")
    return True


def go(screen):
    st.session_state.goto = screen
    st.rerun()


def banner(record):
    getattr(st, BADGE[record["status"]][1])(f"**{label(record['status'])}**\n\n{safe(record['summary'])}")
    if record.get("next_action"):
        st.markdown(f"**Recommended next action:** {safe(record['next_action'])}")


def preview(record, pages=4, width=None):
    path = Path(record["file_path"] or "")
    if not path.is_file():
        st.info("The original file is not available for this record.")
        return
    st.download_button("Download original PDF", path.read_bytes(), file_name=record["file_name"],
                       mime="application/pdf", key=f"dl-{record['invoice_id']}-{width}")
    try:
        document = pdf_processor.read(path)
    except pdf_processor.UnreadableDocument as exc:
        st.error(str(exc))
        return
    for page in range(min(document.pages, pages)):
        st.image(pdf_processor.render_page(path, page, dpi=90), caption=f"Page {page + 1} of {document.pages}",
                 width=width or "stretch")
    with st.expander("Text the system read"):
        st.text(document.text)


# ------------------------------------------------------------ 1. inbox and upload
def queue(jobs):
    if jobs:
        st.session_state.queue = jobs
        st.session_state.queue_provider = st.session_state.extraction_provider
        go(MONITOR)


def screen_inbox():
    st.header("AP inbox and invoice upload")
    st.caption("The mailbox is simulated: fictional senders, synthetic invoices. No real email account is connected.")
    known, mails = cases(), emails()
    latest = {r["file_name"]: r for r in reversed(processed())}
    by_case = {m["case_id"]: m for m in mails}
    job = lambda m: (str(config.GENERATED_DIR / m["file"]), m["file"])

    mail_tab, upload_tab, edge_tab = st.tabs(["Inbox", "Upload PDFs", "Edge-case scenarios"])
    with mail_tab:
        frame = pd.DataFrame([{
            "Status": label(latest[m["file"]]["status"]) if m["file"] in latest else "📩 New",
            "Received": m["received"][5:16], "Sender": m["sender"], "Subject": m["subject"],
            "Attachment": m["file"]} for m in mails])
        picked = st.dataframe(frame, hide_index=True, on_select="rerun", selection_mode="multi-row", height=330)
        by_label = {f"{m['email_id']} · {m['subject']} · {m['file']}": m for m in mails}
        chosen = st.multiselect("Or choose emails here (you can pick several)", list(by_label))
        selected = list({m["file"]: m for m in
                         [mails[i] for i in picked.selection.rows] + [by_label[c] for c in chosen]}.values())
        if st.button(f"Process {len(selected) or ''} selected attachment(s)", type="primary", disabled=not selected):
            queue([job(m) for m in sorted(selected, key=lambda m: m["email_id"])])
    with upload_tab:
        files = st.file_uploader("One or more vendor invoice PDFs", type="pdf", accept_multiple_files=True)
        st.caption(f"PDF only, up to {config.MAX_FILE_MB} MB and {config.MAX_PAGES} pages each.")
        if st.button("Process uploaded invoices", type="primary", disabled=not files):
            jobs = []
            for f in files:
                try:
                    jobs.append((str(pipeline.store_upload(f.getvalue())), f.name))
                except ValueError as exc:
                    st.error(f"{safe(f.name)}: {exc}")
            queue(jobs)
    with edge_tab:
        for name, (ids, description) in SCENARIOS.items():
            with st.container(border=True):
                st.markdown(f"**{name}**")
                st.write(description)
                done = [i for i in ids if known[i]["file"] in latest]
                if done:
                    st.caption(f"Already processed: {', '.join(done)}. These are not resubmitted. "
                               "Reset the ledger on the Dashboard to replay the scenario.")
                if st.button("Run scenario", key=name, disabled=len(done) == len(ids)):
                    queue([job(by_case[i]) for i in ids if i not in done])


# ------------------------------------------------------------ 2. processing monitor
def stage_line(slot, stage, state, detail=""):
    extra = f" · {safe(detail)}" if detail else (" · running…" if state == "running" else "")
    slot.markdown(f"{ICON[state]} **{stage}**{extra}")


def run_live(path, name, pace, extraction_provider):
    """Run the pipeline and redraw each stage as it really starts and finishes."""
    slots = {s: st.empty() for s in pipeline.STAGES}
    for stage, slot in slots.items():
        stage_line(slot, stage, "waiting")
    active = [pipeline.STAGES[0]]

    def on_stage(stage, state, detail):
        active[0] = stage
        stage_line(slots[stage], stage, state, detail)
        if pace and state != "running":
            time.sleep(0.4)

    try:
        record = pipeline.process(path, name, on_stage=on_stage, extraction_provider=extraction_provider)
    except Exception as exc:          # show the failure where it happened; never report success
        stage_line(slots[active[0]], active[0], "reject", f"Failed: {type(exc).__name__}")
        st.error("Processing stopped and nothing was saved. Try the file again.")
        return None
    banner(record)
    st.caption(f"Record #{record['invoice_id']} · {record['processing_ms']} ms · {record['extraction_method']}")
    return record["invoice_id"]


def screen_monitor():
    st.header("Processing monitor")
    pace = st.toggle("Slow the stages down for a presentation (adds 0.4 s per stage)")
    jobs = st.session_state.pop("queue", [])
    extraction_provider = st.session_state.pop(
        "queue_provider", st.session_state.get("extraction_provider", ai_extractor.provider()))
    if jobs:
        done = []
        bar = st.progress(0.0, text=f"0 of {len(jobs)} finished")
        for number, (path, name) in enumerate(jobs, 1):
            st.subheader(safe(name))
            record_id = run_live(path, name, pace, extraction_provider)
            if record_id:
                done.append(record_id)
                st.session_state.selected = record_id
            bar.progress(number / len(jobs), text=f"{number} of {len(jobs)} finished")
        st.session_state.last_run = done
    else:
        records = {r["invoice_id"]: r for r in processed()}
        shown = [i for i in st.session_state.get("last_run", []) if i in records]
        if not shown:
            st.info("Nothing is queued. Choose an email or upload a PDF on screen 1.")
            return
        st.caption("Stored results of your last run.")
        for record_id in shown:
            record = records[record_id]
            st.subheader(safe(record["file_name"]))
            events = load("SELECT event, details FROM audit_logs WHERE invoice_id=? ORDER BY log_id", (record_id,))
            for event in events:
                found = re.match(r"(.*) \[(\w+)\]$", event["event"])
                if found and found[1] in pipeline.STAGES:
                    stage_line(st.empty(), found[1], found[2], event["details"])
            banner(record)
    if st.button("Open in Investigation"):
        go(INVESTIGATE)


# ------------------------------------------------------------ 3. dashboard
def screen_dashboard():
    st.header("Accounts payable dashboard")
    overview, value_tab, rules_tab = st.tabs(["Overview", "Business value", "Rules and data"])
    with overview:
        dashboard_overview()
    with value_tab:
        business_value()
    with rules_tab:
        rules()


def dashboard_overview():
    records = processed()
    a, b, c, d = st.columns(4)
    statuses = a.multiselect("Status", sorted({r["status"] for r in records}), format_func=config.LABELS.get)
    vendors = b.multiselect("Vendor", sorted({r["vendor_name"] for r in records if r["vendor_name"]}))
    span = c.date_input("Invoice date range", value=[])
    pos = d.multiselect("PO number", sorted({r["po_id"] for r in records if r["po_id"]}))
    if statuses:
        records = [r for r in records if r["status"] in statuses]
    if vendors:
        records = [r for r in records if r["vendor_name"] in vendors]
    if pos:
        records = [r for r in records if r["po_id"] in pos]
    if len(span) == 2:
        records = [r for r in records if r["invoice_date"] and span[0] <= date.fromisoformat(r["invoice_date"]) <= span[1]]

    codes = {r["invoice_id"]: set(decision_engine.codes(json.loads(r["checks_json"]))) for r in records}
    count = lambda *s: sum(r["status"] in s for r in records)
    cols = st.columns(4)
    cols[0].metric("Invoices processed", len(records))
    cols[1].metric("Approval ready", count(config.APPROVAL_READY))
    cols[2].metric("On hold", count(config.HOLD))
    cols[3].metric("Rejected / declined", count(config.REJECTED, config.DECLINED))
    cols = st.columns(4)
    cols[0].metric("Duplicates and suspected", sum(any("DUPLICATE" in c for c in v) for v in codes.values()))
    cols[1].metric("Total value submitted by currency", total_label(records))
    cols[2].metric("Value on hold by currency", total_label([r for r in records
                                                             if r["status"] == config.HOLD]))
    cols[3].metric("Approved by a person", count(config.APPROVED))

    if records:
        left, right = st.columns(2)
        by_status = pd.Series([config.LABELS[r["status"]] for r in records]).value_counts()
        left.plotly_chart(px.bar(x=by_status.index, y=by_status.values, title="Invoices by status",
                                 labels={"x": "", "y": "Invoices"}))
        reasons = pd.Series([pretty(c) for v in codes.values() for c in v], dtype=str).value_counts()
        if len(reasons):
            right.plotly_chart(px.bar(x=reasons.values, y=reasons.index, orientation="h",
                                      title="Why invoices were stopped", labels={"x": "Invoices", "y": ""}))
        st.subheader("Run history")
        table = pd.DataFrame([{
            "Record": r["invoice_id"], "Status": label(r["status"]), "Vendor": r["vendor_name"] or "—",
            "Invoice no.": r["invoice_number"] or "—", "Invoice date": r["invoice_date"] or "—",
            "PO": r["po_id"] or "—",
            "Currency": r["currency_code"] or "Not confirmed",
            "Total": amount(r["total_amount"], r["currency_code"], r["currency_status"],
                            r["currency_symbol"], r["original_total_text"]), "Reason": r["summary"],
            "File": r["file_name"], "Processed": r["created_at"].replace("T", " ")} for r in records])
        st.dataframe(table, hide_index=True)
        export_button("Export CSV", table, "invoice_history.csv")
    else:
        st.info("No processed invoices match these filters.")

    st.subheader("Purchase order utilisation")
    wanted = set(pos)
    with db.connect() as conn:
        rows = []
        for po in db.rows(conn, "SELECT p.*, v.vendor_name FROM purchase_orders p JOIN vendors v USING(vendor_id)"):
            consumed = po_matcher.consumption(conn, po["po_id"])
            used = consumed["value"]
            if not consumed["complete"]:
                if not wanted or po["po_id"] in wanted:
                    rows.append({"PO": po["po_id"], "Vendor": po["vendor_name"],
                                 "Currency": po["currency_code"] or "Not confirmed",
                                 "PO value (excl. GST)": format_currency(po["po_amount"], po["currency_code"])
                                 if po["currency_code"] else "Not confirmed",
                                 "Committed": "Currency review required",
                                 "Remaining": "Not calculated", "Used %": None})
                continue
            if used and (not wanted or po["po_id"] in wanted) and (not vendors or po["vendor_name"] in vendors):
                rows.append({"PO": po["po_id"], "Vendor": po["vendor_name"],
                             "Currency": po["currency_code"] or "Not confirmed",
                             "PO value (excl. GST)": format_currency(po["po_amount"], po["currency_code"]),
                             "Committed": format_currency(used, po["currency_code"]),
                             "Remaining": format_currency(po["po_amount"] - used, po["currency_code"]),
                             "Used %": float(round(used / po["po_amount"] * 100, 1))})
    if rows:
        frame = pd.DataFrame(rows)
        figure = px.bar(frame, x="Used %", y="PO", orientation="h", hover_data=["Vendor", "Committed", "Remaining"])
        figure.add_vline(x=100, line_dash="dash")
        figure.update_layout(height=120 + 24 * len(frame), yaxis={"autorange": "reversed"})
        st.plotly_chart(figure)
        st.dataframe(frame, hide_index=True)
    st.caption("Committed = approval-ready, approved and paid invoices. Held invoices are not counted.")

    with st.expander("Demo controls"):
        if not locked("admin-reset"):
            a, b = st.columns(2)
            if a.button("Reset and run all 30 test invoices"):
                db.reset()
                bar, known = st.progress(0.0), list(cases().values())
                for i, case in enumerate(known, 1):
                    pipeline.process(config.GENERATED_DIR / case["file"], case["file"])
                    bar.progress(i / len(known), text=case["title"])
                st.rerun()
            if b.button("Reset to a clean ledger"):
                db.reset()
                for key in ("selected", "last_run"):
                    st.session_state.pop(key, None)
                st.rerun()


def export_button(text, table, name):
    # Neutralise spreadsheet formulas that could arrive inside a vendor's PDF.
    cleaned = table.map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v)
    st.download_button(text, cleaned.to_csv(index=False).encode("utf-8-sig"), name, "text/csv")


def business_value():
    st.warning("**Hypothetical estimate.** These are your assumptions multiplied out, not savings measured "
               "at any company.")
    a, b, c = st.columns(3)
    volume = a.number_input("Invoices per month", 1, 100000, 500, step=50)
    manual = b.number_input("Manual minutes per invoice today", 0.0, 240.0, 12.0, step=1.0)
    review = c.number_input("Average human minutes per invoice with this tool", 0.0, 240.0, 4.0, step=0.5)
    saved = volume * (manual - review) / 60
    x, y, z = st.columns(3)
    x.metric("Manual hours per month", f"{volume * manual / 60:,.0f}")
    y.metric("Review hours per month", f"{volume * review / 60:,.0f}")
    z.metric("Estimated hours saved per month", f"{saved:,.0f}")
    st.markdown("""
**Where the value could come from:** less re-typing, faster investigation because the reason is stated,
the same rules applied to every invoice, earlier sight of duplicates and over-billing, and a record of who
decided what. A person still approves every payment, and these checks do not guarantee fraud prevention.""")


def rules():
    with db.connect() as conn:
        policy = db.policy(conn)
    st.write("Simulated company policy for a fictional company. These are not universal accounting standards.")
    percent = {"amount_tolerance": "Amount tolerance against the PO (%)",
               "price_tolerance": "Unit price tolerance (%)", "quantity_tolerance": "Quantity tolerance (%)"}
    with st.form("policy"):
        cols = st.columns(3)
        values = {field: cols[i].number_input(text, 0.0, 25.0, float(getattr(policy, field) * 100), step=0.5)
                  for i, (field, text) in enumerate(percent.items())}
        cols = st.columns(3)
        rounding = cols[0].number_input("Rounding tolerance (invoice currency units)", 0.0, 100.0,
                                        float(policy.rounding_tolerance))
        charges = cols[1].number_input("Other charges limit (invoice currency units)", 0.0, 1000000.0,
                                       float(policy.max_other_charges))
        ocr = cols[2].number_input("Minimum OCR confidence (%)", 0, 100, policy.min_ocr_confidence)
        inactive = st.selectbox("Invoice from an inactive vendor", ["reject", "hold"],
                                index=["reject", "hold"].index(policy.inactive_vendor_action))
        password = os.getenv("ADMIN_PASSWORD")
        entered = st.text_input("Admin password", type="password") if password else None
        if st.form_submit_button("Save policy"):
            if password and entered != password:
                st.error("Wrong password; nothing changed.")
            else:
                db.save_policy({**{k: str(to_number(v) / 100) for k, v in values.items()},
                                "rounding_tolerance": str(rounding), "max_other_charges": str(charges),
                                "min_ocr_confidence": ocr, "inactive_vendor_action": inactive})
                st.success("Saved. It applies to invoices processed from now on; a ledger reset restores defaults.")
    for title, table in (("Vendor master", "vendors"), ("Purchase orders", "purchase_orders"),
                         ("PO line items", "po_line_items")):
        with st.expander(title):
            st.dataframe(pd.DataFrame(load(f"SELECT * FROM {table}")).astype(str), hide_index=True)


# ------------------------------------------------------------ 4. investigation
def screen_investigate():
    st.header("Invoice investigation")
    records = processed()
    if not records:
        st.info("Process an invoice first.")
        return
    by_id = {r["invoice_id"]: r for r in records}
    ids = list(by_id)
    current = st.session_state.get("selected")
    chosen = st.selectbox("Invoice", ids, index=ids.index(current) if current in by_id else 0,
                          format_func=lambda i: f"#{i} · {by_id[i]['invoice_number'] or 'no number'} · "
                                                f"{by_id[i]['vendor_name'] or 'unknown vendor'} · "
                                                f"{config.LABELS[by_id[i]['status']]}")
    st.session_state.selected = chosen
    record = by_id[chosen]
    data, checks = json.loads(record["extracted_json"]), json.loads(record["checks_json"])
    banner(record)
    if record["reviewed_by"]:
        st.markdown(f"**Reviewed by {safe(record['reviewed_by'])}:** {safe(record['review_note'])}")

    tabs = st.tabs(["Checks", "Invoice", "Vendor and PO", "Tax", "Duplicates", "Document", "Audit trail"])
    with tabs[0]:
        groups = (("Failed checks", ("reject", "hold")), ("Warnings", ("warn",)), ("Passed checks", ("pass",)),
                  ("Not applicable", ("skip",)))
        for title, results in groups:
            found = [c for c in checks if c["result"] in results]
            st.markdown(f"**{title} ({len(found)})**")
            for c in found:
                st.markdown(f"{ICON[c['result']]} {safe(c['stage'])} › {safe(c['name'])}: {safe(c['message'])}")
    with tabs[1]:
        st.caption(f"Extracted by {record['extraction_method']}. Page numbers are found by searching the page text.")
        pages, raw = data.get("field_pages", {}), data.get("as_extracted", {})
        rows = []
        amount_fields = {"taxable_total", "cgst", "sgst", "igst", "other_charges", "discount", "invoice_total"}
        for key, title in (("vendor_name", "Vendor"), ("vendor_gstin", "GSTIN"), ("invoice_number", "Invoice number"),
                           ("invoice_date", "Invoice date"), ("po_number", "PO on invoice"),
                           ("currency_code", "Currency code"),
                           ("taxable_total", "Taxable amount"), ("cgst", "CGST"), ("sgst", "SGST"), ("igst", "IGST"),
                           ("other_charges", "Other charges"), ("discount", "Discount"),
                           ("invoice_total", "Invoice total")):
            value = data.get(key)
            if key in amount_fields:
                value = amount(value, data.get("currency_code"), data.get("currency_status"),
                               data.get("currency_symbol"),
                               data.get("original_total_text") if key == "invoice_total" else None)
            elif key == "currency_code" and data.get("currency_status") != "resolved":
                value = "Currency not confirmed"
            printed = data.get("original_total_text") if key == "invoice_total" else raw.get(key)
            rows.append({"Field": title, "Value": str(value if value is not None else "not found"),
                         "As printed / returned": str(printed if printed is not None else "—"),
                         "Page": str(pages.get(key, "—"))})
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption(
            f"Currency status: {data.get('currency_status', 'unknown')} · "
            f"Detection method: {data.get('currency_detection_method', 'unresolved')} · "
            f"Confidence: {data.get('currency_confidence') or 'not scored'}")
        if data.get("currency_evidence"):
            st.caption("Currency evidence: " + "; ".join(safe(item) for item in data["currency_evidence"]))
        if data.get("derived_total"):
            st.info(f"No total is printed. Derived total used for checks: "
                    f"{amount(data['derived_total'], data.get('currency_code'), data.get('currency_status'), data.get('currency_symbol'))}")
        items = load("SELECT * FROM invoice_line_items WHERE invoice_id=?", (chosen,))
        st.markdown("**Line items**")
        st.dataframe(pd.DataFrame([{
            "Description": i["description"], "Item code": i["item_code"] or "—", "Quantity": qty(i["quantity"]),
            "Unit price": amount(i["unit_price"], i["currency_code"], i["currency_status"], i["currency_symbol"]),
            "GST %": qty(i["tax_rate"]),
            "Taxable value": amount(i["taxable_value"], i["currency_code"], i["currency_status"], i["currency_symbol"])}
            for i in items]),
            hide_index=True)
    with tabs[2]:
        vendor = load("SELECT * FROM vendors WHERE vendor_id=?", (record["vendor_id"],))
        st.markdown("**Vendor master record**")
        if vendor:
            st.dataframe(pd.DataFrame(vendor), hide_index=True)
        else:
            st.info("No approved vendor identified.")
        po = load("SELECT * FROM purchase_orders WHERE po_id=?", (record["po_id"],))
        st.markdown("**Matched purchase order**")
        if not po:
            st.info("No purchase order was matched.")
        else:
            st.dataframe(pd.DataFrame(po).astype(str), hide_index=True)
            for c in checks:
                if c["name"] in ("PO reference", "PO inference"):
                    st.markdown(f"**Why this PO:** {safe(c['message'])}")
            position = data.get("po_position")
            if position:
                cols = st.columns(4)
                cols[0].metric("Billed by earlier invoices", amount(position["previously_billed"], data["currency_code"], data["currency_status"], data["currency_symbol"]))
                cols[1].metric("Remaining before this one", amount(position["remaining_before"], data["currency_code"], data["currency_status"], data["currency_symbol"]))
                cols[2].metric("This invoice (excl. GST)", amount(position["this_invoice"], data["currency_code"], data["currency_status"], data["currency_symbol"]))
                if "variance" in position:
                    cols[3].metric("Cumulative variance to PO", amount(position["variance"], data["currency_code"], data["currency_status"], data["currency_symbol"]),
                                   f"{position['variance_percent']}%", delta_color="off")
            st.markdown("**Invoice versus PO, line by line**")
            lines = {l["item_code"]: l for l in load("SELECT * FROM po_line_items WHERE po_id=?", (record["po_id"],))}
            comparison = []
            for i in load("SELECT * FROM invoice_line_items WHERE invoice_id=?", (chosen,)):
                line = lines.get(i["po_item_code"], {})
                comparison.append({"Item": i["description"], "Qty": qty(i["quantity"]),
                                   "PO qty": qty(line.get("quantity")),
                                   "Price": amount(i["unit_price"], i["currency_code"], i["currency_status"], i["currency_symbol"]),
                                   "PO price": format_currency(line.get("unit_price"), po[0]["currency_code"]),
                                   "GST %": qty(i["tax_rate"]),
                                   "PO GST %": qty(line.get("tax_rate"))})
            st.dataframe(pd.DataFrame(comparison), hide_index=True)
    with tabs[3]:
        st.markdown("**Tax reconciliation: stated on the invoice versus recomputed in Python**")
        st.dataframe(pd.DataFrame([{"Component": t["component"],
                                    "Stated": amount(t["stated"], data.get("currency_code"), data.get("currency_status"),
                                                     data.get("currency_symbol")),
                                    "Expected": amount(t["expected"], data.get("currency_code"), data.get("currency_status"),
                                                       data.get("currency_symbol"))}
                                   for t in data.get("tax_summary", [])]),
                     hide_index=True)
    with tabs[4]:
        found = [c for c in checks if c["stage"] == "Duplicate detection"]
        for c in found:
            st.markdown(f"{ICON[c['result']]} {safe(c['name'])}: {safe(c['message'])}")
        related = next((c["related"] for c in found if c.get("related")), None)
        earlier = load("SELECT * FROM invoices WHERE invoice_id=?", (related,)) if related else []
        if earlier:
            left, right = st.columns(2)
            for column, title, row in ((left, "This submission", record), (right, "Previously processed", earlier[0])):
                with column:
                    st.markdown(f"**{title}: record #{row['invoice_id']}**")
                    st.dataframe(pd.DataFrame([("Invoice number", row["invoice_number"]), ("Date", row["invoice_date"]),
                                           ("Currency", row["currency_code"] or "Not confirmed"),
                                           ("Total", amount(row["total_amount"], row["currency_code"],
                                                            row["currency_status"], row["currency_symbol"],
                                                            row["original_total_text"])),
                                           ("File", row["file_name"]),
                                           ("Status", config.LABELS[row["status"]])],
                                          columns=["Field", "Value"]).astype(str), hide_index=True)
                    preview(row, pages=1)
    with tabs[5]:
        preview(record, width=700)
    with tabs[6]:
        st.dataframe(pd.DataFrame(load("SELECT timestamp, event, details FROM audit_logs WHERE invoice_id=? "
                                       "ORDER BY log_id", (chosen,))), hide_index=True)

    if record["status"] in (config.APPROVAL_READY, config.HOLD):
        st.subheader("Your decision")
        st.caption("The system only recommends. Recording a decision here does not move any money.")
        with st.form(f"review-{chosen}", clear_on_submit=True):
            reviewer = st.text_input("Your name")
            note = st.text_area("Reason for your decision")
            a, b = st.columns(2)
            approve = a.form_submit_button("Approve", type="primary")
            decline = b.form_submit_button("Decline")
        if approve or decline:
            try:
                pipeline.review(chosen, approve, reviewer, note)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


# ------------------------------------------------------------ 5. audit
def screen_audit():
    st.header("Audit history")
    if not locked("admin-clear-audit"):
        if st.button("Delete generated history"):
            st.session_state.confirm_clear_audit = True
        if st.session_state.get("confirm_clear_audit"):
            st.warning("This deletes processed invoices and their audit events and line items. "
                       "Seeded paid history, vendor and PO data, and policy settings are preserved.")
            confirm, cancel = st.columns(2)
            if confirm.button("Confirm deletion", type="primary"):
                deleted = db.clear_generated_history()
                st.session_state.confirm_clear_audit = False
                st.session_state.pop("selected", None)
                st.session_state.pop("last_run", None)
                st.success(f"Deleted {deleted} generated invoice record(s) and their related history.")
            if cancel.button("Cancel"):
                st.session_state.confirm_clear_audit = False
    records = processed()
    if not records:
        st.info("No events yet.")
        return
    rows = []
    for r in records:
        checks = json.loads(r["checks_json"])

        def outcome(stage):
            found = [c for c in checks if c["stage"] == stage]
            worst = max((c["result"] for c in found), key=["skip", "pass", "warn", "hold", "reject"].index,
                        default="skip")
            return f"{ICON[worst]} {worst}"

        rows.append({"Invoice ID": r["invoice_id"], "Uploaded": r["created_at"].replace("T", " "),
                     "File": r["file_name"], "Extraction": f"{outcome('AI field extraction')} · {r['extraction_method']}",
                     "Vendor match": outcome("Vendor verification"), "PO match": outcome("PO matching"),
                     "Reconciliation": outcome("Financial reconciliation"),
                     "Exceptions": ", ".join(pretty(c) for c in decision_engine.codes(checks)) or "none",
                     "Decision": config.LABELS[r["status"]], "Explanation": r["summary"]})
    frame = pd.DataFrame(rows)
    st.subheader("One line per invoice")
    st.dataframe(frame, hide_index=True)
    export_button("Export summary CSV", frame, "audit_summary.csv")
    st.subheader("Processing events")
    query = st.text_input("Search events").lower()
    logs = load("SELECT a.timestamp, a.invoice_id, i.invoice_number, a.event, a.details "
                "FROM audit_logs a JOIN invoices i USING(invoice_id) ORDER BY a.log_id DESC")
    st.dataframe(pd.DataFrame([l for l in logs if query in " ".join(map(str, l.values())).lower()]), hide_index=True)


boot()
db.ensure()
if "goto" in st.session_state:          # set before the radio is drawn
    st.session_state.screen = st.session_state.pop("goto")

with st.sidebar:
    st.title("🧾 AP Intelligence")
    st.caption(f"{config.BUYER_NAME} is fictional. All records are synthetic.")
    screen = st.radio("Screen", SCREENS, key="screen", label_visibility="collapsed")
    st.divider()
    extraction_methods = {
        "Offline rules": "offline",
        "Google Gemini": "gemini",
        "Anthropic Claude": "anthropic",
        "Ollama (local)": "ollama",
        "GitHub Copilot CLI": "copilot",
    }
    configured_provider = ai_extractor.provider()
    provider_names = list(extraction_methods.values())
    st.selectbox("Extraction method", provider_names,
                 index=provider_names.index(configured_provider) if configured_provider in provider_names else 0,
                 format_func=lambda value: next(label for label, name in extraction_methods.items()
                                                if name == value),
                 key="extraction_provider")
    name = st.session_state.extraction_provider
    missing_setup = {
        "gemini": not os.getenv("GEMINI_API_KEY"),
        "anthropic": not os.getenv("ANTHROPIC_API_KEY"),
        "copilot": not shutil.which("copilot"),
    }
    if name == "offline":
        st.info("Extraction uses the offline rule parser. AI providers can be selected here when configured.")
    elif missing_setup.get(name):
        setup = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
                 "copilot": "the GitHub Copilot CLI"}[name]
        if name == "gemini":
            st.warning(
                "GEMINI_API_KEY is not available. On Streamlit Community Cloud, open this app's "
                "Settings → Secrets, add `GEMINI_API_KEY = \"your-key\"`, save, and reload the app. "
                "Until then, extraction falls back to offline rules."
            )
        else:
            st.warning(f"{setup} is not available. Extraction will fall back to offline rules.")
    else:
        st.success(f"Selected extraction: **{ai_extractor.model_name(name) or name}**")
    if name == "ollama":
        st.caption("Ollama must be running at the configured local endpoint; failures fall back to offline rules.")

{INBOX: screen_inbox, MONITOR: screen_monitor, DASHBOARD: screen_dashboard,
 INVESTIGATE: screen_investigate, AUDIT: screen_audit}[screen]()
