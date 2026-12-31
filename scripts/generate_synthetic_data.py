"""Create the synthetic business: vendors, POs, history, inbox, invoice contents and ground truth.

Everything is fictional and deterministic. Run:  python scripts/generate_synthetic_data.py   (then generate_invoice_pdfs.py)
"""
import csv
import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config

rng = random.Random(2026)

# ---------------------------------------------------------------- vendors
VENDOR_NAMES = [
    "Meridian Circuits Pvt. Ltd.", "Shakti Electronics Pvt. Ltd.", "Shakti Electricals LLP",
    "Trinetra Automation Pvt. Ltd.", "Blue Harbour Packaging Ltd.", "Kaveri Industrial Tools Pvt. Ltd.",
    "Orion Maintenance Services LLP", "Saffron Polymers Pvt. Ltd.", "Deccan Sensors Pvt. Ltd.",
    "Vindhya Metal Works Ltd.", "Lotus Cable Systems Pvt. Ltd.", "Pinnacle Bearings Pvt. Ltd.",
    "Aravalli Safety Gear LLP", "Nimbus Power Controls Pvt. Ltd.", "Coromandel Fasteners Ltd.",
    "Sahyadri Lubricants Pvt. Ltd.", "Zenith Calibration Labs Pvt. Ltd.", "Indus Carton Company Pvt. Ltd.",
    "Gomti Pneumatics Pvt. Ltd.", "Palar Electro Components Pvt. Ltd."]
STATES = {"27": "Pune, Maharashtra", "24": "Vadodara, Gujarat", "29": "Peenya, Bengaluru, Karnataka",
          "33": "Ambattur, Chennai, Tamil Nadu", "07": "Okhla, New Delhi"}
STATE_CYCLE = ["27", "29", "27", "24", "27", "33", "27", "07"]
ITEMS = [("Microcontroller board", 640), ("Relay module 24V", 185), ("Proximity sensor", 920),
         ("Corrugated carton 5 ply", 48), ("Pneumatic cylinder", 2350), ("Control cable 4 core", 76),
         ("Deep groove ball bearing", 310), ("Safety helmet", 260), ("SMPS power supply", 1480),
         ("Hex bolt M10 box", 540), ("Hydraulic oil 20L", 3900), ("Stretch film roll", 420),
         ("Terminal block set", 155), ("Thermocouple probe", 780), ("Conveyor belt joint kit", 2650)]


def gstin(state: str, i: int) -> str:
    letter = "ABCDEFGHJKLMNPQRSTUVWXYZ"[i % 24]
    return f"{state}AAB{letter}{letter}{4100 + i * 7}{letter}1Z{(i * 3) % 9 + 1}"


VENDORS = []
for i, name in enumerate(VENDOR_NAMES):
    state = STATE_CYCLE[i % len(STATE_CYCLE)]
    VENDORS.append({"vendor_id": f"V{i + 1:03d}", "vendor_name": name, "gstin": gstin(state, i),
                    "status": "inactive" if i == 6 else "active",
                    "address": f"Plot {12 + i * 3}, Industrial Area, {STATES[state]}"})
V = {v["vendor_id"]: v for v in VENDORS}

# ---------------------------------------------------------------- purchase orders
POS: list[dict] = []
PO_LINES: list[dict] = []
_code = [100]


def make_po(vendor, lines=None, status="open", day=None):
    """lines = [(description, qty, price, rate)]; item codes are unique per PO."""
    po_id = f"PO-2026-{len(POS) + 1:03d}"
    if lines is None:
        lines = [(d, rng.choice([20, 40, 50, 100, 200]), p, rng.choice([18, 18, 18, 5]))
                 for d, p in rng.sample(ITEMS, rng.choice([2, 2, 3]))]
    out = []
    for desc, qty, price, rate in lines:
        _code[0] += 1
        out.append({"po_id": po_id, "item_code": f"ITM-{_code[0]}", "description": desc,
                    "quantity": qty, "unit_price": price, "tax_rate": rate})
    PO_LINES.extend(out)
    day = day or date(2026, 10, 1) + timedelta(days=rng.randrange(0, 40))
    POS.append({"po_id": po_id, "vendor_id": vendor, "po_date": day.isoformat(),
                "po_amount": sum(l["quantity"] * l["unit_price"] for l in out), "status": status})
    return po_id


def lines_of(po_id):
    return [l for l in PO_LINES if l["po_id"] == po_id]


def bill(po_id, fraction=1.0, **override):
    """Invoice lines copied from a PO, optionally a fraction of the quantity."""
    out = []
    for l in lines_of(po_id):
        item = {"desc": l["description"], "code": l["item_code"], "qty": round(l["quantity"] * fraction),
                "price": l["unit_price"], "rate": l["tax_rate"]}
        item.update(override)
        out.append(item)
    return out


HISTORY: list[dict] = []


def history(po_id, number, day, fraction):
    line = lines_of(po_id)[0]
    qty = round(line["quantity"] * fraction)
    taxable = qty * line["unit_price"]
    vendor = next(p["vendor_id"] for p in POS if p["po_id"] == po_id)
    HISTORY.append({"vendor_id": vendor, "invoice_number": number, "invoice_date": day, "po_id": po_id,
                    "item_code": line["item_code"], "quantity": qty, "taxable_total": taxable,
                    "total_amount": round(taxable * (1 + line["tax_rate"] / 100), 2)})


# ---------------------------------------------------------------- invoices
def build(number, vendor, items, day, po=None, *, discount=0, freight=0, tax_delta=0.0,
          wrong_type=False, total_delta=0.0, **shown):
    v = V[vendor] if isinstance(vendor, str) else vendor
    for it in items:
        it["value"] = round(it["qty"] * it["price"], 2)
    gross = sum(i["value"] for i in items)
    taxable = round(gross - discount, 2)
    tax = round(sum(i["value"] * (taxable / gross) * i["rate"] / 100 for i in items) + tax_delta, 2)
    intra = v["gstin"][:2] == config.BUYER_STATE_CODE
    if wrong_type:
        intra = not intra
    cgst = round(tax / 2, 2) if intra else 0
    sgst = round(tax - cgst, 2) if intra else 0
    igst = 0 if intra else tax
    data = {"vendor_name": v["vendor_name"], "vendor_gstin": v["gstin"], "address": v["address"],
            "invoice_number": number, "invoice_date": day, "po_number": po, "items": items,
            "taxable_total": taxable, "cgst": cgst, "sgst": sgst, "igst": igst, "discount": discount,
            "other_charges": freight,
            "invoice_total": round(taxable + cgst + sgst + igst + freight + total_delta, 2)}
    data.update(shown)          # e.g. invoice_total=None to omit it from the document
    return data


CASES: list[dict] = []


def case(title, template, data, status, codes=(), scanned=False, copy_of=None, po="same", skew=0.0):
    n = len(CASES) + 1
    slug = "".join(c if c.isalnum() else "_" for c in title.lower()).strip("_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    CASES.append({"id": f"T{n:02d}", "title": title, "template": template, "file": f"T{n:02d}_{slug}.pdf",
                  "data": data, "scanned": scanned, "copy_of": copy_of, "skew": skew,
                  "expected_po": data["po_number"] if po == "same" else po,
                  "expected_status": status, "expected_codes": sorted(codes)})


def scenarios():
    OK, HOLD, NO = config.APPROVAL_READY, config.HOLD, config.REJECTED

    po = make_po("V001", [("Microcontroller board", 100, 640, 18), ("Relay module 24V", 200, 185, 18)])
    first = build("MC/2611/041", "V001", bill(po), "2026-11-18", po)
    case("Clean invoice intra state", "A", first, OK)

    po = make_po("V002", [("Proximity sensor", 50, 920, 18), ("Terminal block set", 100, 155, 18)])
    second = build("SE-1187", "V002", bill(po), "2026-11-19", po)
    case("Clean invoice inter state IGST", "A", second, OK)

    po = make_po("V004", [("Thermocouple probe", 60, 780, 18), ("Control cable 4 core", 500, 76, 18)])
    case("Different layout and labels", "F", build("TA/26-27/308", "V004", bill(po), "2026-11-20", po), OK)

    po = make_po("V005", [("Corrugated carton 5 ply", 2000, 48, 5), ("Stretch film roll", 100, 420, 18)])
    case("Scanned invoice", "B", build("BHP/7741", "V005", bill(po), "2026-11-21", po), OK, scanned=True, skew=1.8)

    many = [(f"{d} grade {g}", 10 + (i * 5) % 40, p, 18)
            for i, (g, (d, p)) in enumerate((g, it) for g in ("A", "B", "C") for it in ITEMS[:12])]
    po = make_po("V006", many)
    case("Multi page invoice", "C", build("KIT-55021", "V006", bill(po), "2026-11-23", po), OK)

    po = make_po("V008", [("Stretch film roll", 300, 420, 18)])
    case("Discount and freight", "A", build("SP/0932", "V008", bill(po), "2026-11-24", po,
                                            discount=2000, freight=1500), OK)

    po = make_po("V009", [("Proximity sensor", 100, 5000, 18)])
    case("Price within tolerance", "A", build("DS-4410", "V009", bill(po, price=5030), "2026-11-25", po), OK)

    po = make_po("V010", [("Hex bolt M10 box", 75, 540, 18)])
    case("Invoice date missing", "E", build("VMW/2210", "V010", bill(po), "2026-11-26", po,
                                            invoice_date=None), HOLD, ["MISSING_INVOICE_DATE"])

    po = make_po("V011", [("Control cable 4 core", 900, 76, 18), ("SMPS power supply", 30, 1480, 18)])
    case("No PO reference one match", "E", build("LCS/811", "V011", bill(po), "2026-11-27"), OK, po=po)

    po = make_po("V012", [("Deep groove ball bearing", 400, 310, 18)])
    history(po, "PB-0871", "2026-11-05", 0.5)
    case("Second part billing on a PO", "F", build("PB-0944", "V012", bill(po, 0.25), "2026-11-28", po), OK)

    po = make_po("V013", [("Safety helmet", 200, 5000, 18)])          # PO value 10,00,000
    case("Split PO invoice 1 of 3", "A", build("ASG-101", "V013", bill(po, 0.40), "2026-12-01", po), OK)
    case("Split PO invoice 2 of 3", "A", build("ASG-109", "V013", bill(po, 0.35), "2026-12-09", po), OK)
    case("Split PO invoice 3 exceeds balance", "A", build("ASG-117", "V013", bill(po, 0.30), "2026-12-17", po),
         HOLD, ["PO_BALANCE_EXCEEDED", "QUANTITY_VARIANCE"])

    po = make_po("V014", [("SMPS power supply", 100, 5000, 18)])      # 5,00,000 billed at 5,25,000
    case("Price over tolerance", "A", build("NPC/3302", "V014", bill(po, price=5250), "2026-12-02", po),
         HOLD, ["PO_BALANCE_EXCEEDED", "PRICE_VARIANCE"])

    po = make_po("V015", [("Hex bolt M10 box", 100, 540, 18)])
    case("Quantity over order", "A", build("CF-7781", "V015", bill(po, qty=110), "2026-12-03", po),
         HOLD, ["PO_BALANCE_EXCEEDED", "QUANTITY_VARIANCE"])

    po = make_po("V016", [("Hydraulic oil 20L", 40, 3900, 18)])
    case("GST calculated wrongly", "A", build("SL/5520", "V016", bill(po), "2026-12-04", po, tax_delta=1400),
         HOLD, ["TAX_MISMATCH"])

    po = make_po("V017", [("Thermocouple probe", 45, 780, 18)])
    case("Wrong GST type", "A", build("ZCL-2290", "V017", bill(po), "2026-12-05", po, wrong_type=True),
         HOLD, ["WRONG_TAX_TYPE"])

    case("Same file submitted again", "A", first, NO, ["DUPLICATE_FILE"], copy_of="T01")
    case("Same invoice rescanned", "B", second, NO, ["DUPLICATE_INVOICE"], scanned=True, skew=-0.6)

    po = make_po("V018", [("Corrugated carton 5 ply", 4000, 48, 5)])
    history(po, "ICC/0410", "2026-11-10", 0.5)
    case("Look alike invoice number", "A", build("ICC/410", "V018", bill(po, 0.5), "2026-12-06", po),
         HOLD, ["POTENTIAL_DUPLICATE"])

    twin = [("Pneumatic cylinder", 20, 2350, 18)]
    make_po("V019", twin)
    second_po = make_po("V019", twin)
    # A vendor uses one item code across both orders: that is what makes it ambiguous.
    lines_of(second_po)[0]["item_code"] = lines_of(POS[-2]["po_id"])[0]["item_code"]
    case("No PO reference two matches", "E", build("GP/1204", "V019", bill(second_po), "2026-12-07"),
         HOLD, ["AMBIGUOUS_PO"], po=None)

    po = make_po("V007", [("Conveyor belt joint kit", 10, 2650, 18)])
    case("Inactive vendor", "A", build("OMS-663", "V007", bill(po), "2026-12-08", po), NO, ["INACTIVE_VENDOR"])

    stranger = {"vendor_name": "Nova Circuit Labs", "gstin": "27AAKCN9090K1Z5",
                "address": "Unit 4, Hinjawadi, Pune, Maharashtra"}
    items = [{"desc": "Relay module 24V", "code": "NCL-900", "qty": 100, "price": 190, "rate": 18}]
    case("Vendor not in master", "A", build("NCL-0007", stranger, items, "2026-12-10"), HOLD, ["UNKNOWN_VENDOR"], po=None)

    po = make_po("V020", [("Terminal block set", 500, 155, 18)])
    case("GSTIN does not match", "A", build("PEC-3391", "V020", bill(po), "2026-12-11", po,
                                            vendor_gstin="24AAQCP7788Q1Z2", cgst=0, sgst=0,
                                            igst=round(500 * 155 * 0.18, 2)),
         HOLD, ["GSTIN_MISMATCH"])
    # tax type is judged against the registered state, so keep it consistent with V020
    fix = CASES[-1]["data"]
    if V["V020"]["gstin"][:2] == config.BUYER_STATE_CODE:
        fix.update(cgst=round(fix["igst"] / 2, 2), sgst=round(fix["igst"] / 2, 2), igst=0)

    po = make_po("V001", [("Thermocouple probe", 25, 780, 18)])
    case("Invoice number missing", "E", build(None, "V001", bill(po), "2026-12-12", po),
         HOLD, ["MISSING_INVOICE_NUMBER"])

    po = make_po("V004", [("Relay module 24V", 120, 185, 18)])
    case("Total not printed but derivable", "E", build("TA/26-27/351", "V004", bill(po), "2026-12-13", po,
                                             invoice_total=None), OK)

    po = make_po("V008", [("Corrugated carton 5 ply", 1000, 48, 18), ("Stretch film roll", 50, 420, 18)])
    bundled = [{"desc": "Packaging material supply, consolidated", "code": None, "qty": 1,
                "price": 69000, "rate": 18}]
    case("Bundled line items", "D", build("SP/0977", "V008", bundled, "2026-12-14", po),
         HOLD, ["UNMATCHED_ITEMS"])

    po = make_po("V009", [("Proximity sensor", 30, 920, 18)], status="closed")
    case("Purchase order closed", "A", build("DS-4478", "V009", bill(po), "2026-12-15", po),
         HOLD, ["PO_NOT_OPEN"])

    po = make_po("V010", [("Hex bolt M10 box", 60, 540, 18)])
    case("Total and tax not printed", "E", build("VMW/2301", "V010", bill(po), "2026-12-16", po,
                                                 cgst=None, sgst=None, igst=None, invoice_total=None),
         HOLD, ["MISSING_INVOICE_TOTAL", "TAX_UNVERIFIABLE"])

    po = make_po("V012", [("Deep groove ball bearing", 250, 310, 18)])
    case("Scanned invoice with overcharge", "B", build("PB-1002", "V012", bill(po, price=345), "2026-12-18", po),
         HOLD, ["PO_BALANCE_EXCEEDED", "PRICE_VARIANCE"], scanned=True, skew=-2.2)

    # Background POs and history, so matching has realistic noise to ignore.
    while len(POS) < 50:
        make_po(f"V{rng.randrange(1, 21):03d}", status=rng.choice(["open", "open", "closed"]))
    for po_row in POS[-8:]:
        history(po_row["po_id"], f"H-{po_row['po_id'][-3:]}-01", "2026-11-15", 0.3)


def write_csv(name, records):
    config.DATA_DIR.mkdir(exist_ok=True)
    with open(config.DATA_DIR / name, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def inbox():
    """A simulated AP mailbox: one fictional email per test invoice."""
    start = datetime(2026, 12, 28, 9, 5)
    mails = []
    for n, c in enumerate(CASES):
        v = c["data"]
        domain = "".join(ch for ch in v["vendor_name"].split()[0].lower() if ch.isalnum()) + \
            "-" + v["vendor_name"].split()[1].lower().strip(".") + ".example"
        number = v["invoice_number"] or "our latest supply"
        subject = [f"Invoice {number} from {v['vendor_name']}", f"Payment request: {number}",
                   f"{v['vendor_name']} - tax invoice attached"][n % 3]
        mails.append({"email_id": f"M{n + 1:03d}", "received": (start + timedelta(minutes=47 * n)).isoformat(" "),
                      "sender": f"accounts@{domain}", "subject": subject, "file": c["file"], "case_id": c["id"]})
    return mails


def main():
    scenarios()
    write_csv("vendors.csv", VENDORS)
    write_csv("purchase_orders.csv", POS)
    write_csv("po_line_items.csv", PO_LINES)
    write_csv("historical_invoices.csv", HISTORY)
    write_csv("inbox.csv", inbox())
    specs = [{k: c[k] for k in ("id", "file", "template", "scanned", "skew", "copy_of", "data")} for c in CASES]
    (config.DATA_DIR / "invoice_specs.json").write_text(json.dumps(specs, indent=1), encoding="utf-8")
    truth = []
    for c in CASES:
        d = c["data"]
        truth.append({k: c[k] for k in ("id", "title", "template", "file", "scanned", "expected_status",
                                        "expected_codes", "expected_po")} | {"fields": {
            "vendor_name": d["vendor_name"], "vendor_gstin": d["vendor_gstin"],
            "invoice_number": d["invoice_number"], "invoice_date": d["invoice_date"],
            "po_number": d["po_number"], "invoice_total": d["invoice_total"],
            "line_items": [{"item_code": i["code"], "quantity": i["qty"], "unit_price": i["price"]}
                           for i in d["items"]]}})
    (config.DATA_DIR / "ground_truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    print(f"{len(VENDORS)} vendors, {len(POS)} POs, {len(PO_LINES)} PO lines, "
          f"{len(HISTORY)} historical invoices, {len(CASES)} labelled invoices and emails")


if __name__ == "__main__":
    main()
