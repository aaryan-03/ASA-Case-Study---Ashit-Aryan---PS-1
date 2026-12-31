"""Render data/invoice_specs.json into real PDFs, including image-only "scans".

python scripts/generate_invoice_pdfs.py
"""
import io
import json
import random
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src import config
from src.pdf_processor import render_page

STYLES = getSampleStyleSheet()


def money(x):
    return f"{x:,.2f}"


def long_date(iso):
    return date.fromisoformat(iso).strftime("%d-%b-%Y")


def totals_rows(d):
    rows = []
    if d["discount"]:
        rows.append(("Discount", d["discount"]))
    rows.append(("Taxable Value", d["taxable_total"]))
    if d["igst"]:
        rows.append(("IGST", d["igst"]))
    elif d["cgst"] is not None:
        rows += [("CGST", d["cgst"]), ("SGST", d["sgst"])]
    if d["other_charges"]:
        rows.append(("Freight Charges", d["other_charges"]))
    if d["invoice_total"] is not None:
        rows.append(("Grand Total", d["invoice_total"]))
    return rows


def grid(data, widths, header=colors.HexColor("#e8eef7"), **kw):
    table = Table(data, colWidths=widths, repeatRows=1, **kw)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), header),
                               ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                               ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    return table


def render(d, path, template):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=36, rightMargin=36,
                            topMargin=36, bottomMargin=36, invariant=1)
    p = lambda t, s="Normal": Paragraph(t, STYLES[s])
    story = [p(d["vendor_name"], "Title" if template != "F" else "Heading1"), p(d["address"])]
    if d["vendor_gstin"]:
        story.append(p(f"GSTIN: {d['vendor_gstin']}"))
    story += [p("TAX INVOICE", "Heading2")]
    meta = []
    compact = template == "F"
    if d["invoice_number"]:
        meta.append(f"{'Bill No' if compact else 'Invoice No'}: {d['invoice_number']}")
    if d["invoice_date"]:
        day = date.fromisoformat(d["invoice_date"])
        meta.append(f"Dated: {long_date(d['invoice_date'])}" if compact
                    else f"Invoice Date: {day.strftime('%d/%m/%Y')}")
    if d["po_number"]:
        meta.append(f"{'Order Ref' if compact else 'PO Number'}: {d['po_number']}")
    story += [p(m) for m in meta]
    story += [Spacer(1, 8), p(f"Bill To: {config.BUYER_NAME}, Chakan MIDC, Pune, Maharashtra"),
              p(f"Buyer GSTIN: {config.BUYER_GSTIN}"), Spacer(1, 10)]
    if compact:
        rows = [["Code", "Particulars", "Qty", "Unit", "Rate", "Amount", "GST"]] + [
            [i["code"] or "-", i["desc"], f"{i['qty']:g}", "Nos", money(i["price"]), money(i["value"]),
             f"{i['rate']}%"] for i in d["items"]]
        story.append(grid(rows, [62, 168, 40, 36, 72, 85, 42], header=colors.HexColor("#f3ead8")))
    else:
        rows = [["#", "Description", "Item Code", "Qty", "Rate", "GST", "Amount"]] + [
            [str(n), i["desc"], i["code"] or "-", f"{i['qty']:g}", money(i["price"]), f"{i['rate']}%",
             money(i["value"])] for n, i in enumerate(d["items"], 1)]
        story.append(grid(rows, [26, 185, 68, 42, 72, 38, 82]))
    story.append(Spacer(1, 12))
    totals = Table([[label, f"INR {money(value)}"] for label, value in totals_rows(d)],
                   colWidths=[130, 110], hAlign="RIGHT")
    totals.setStyle(TableStyle([("ALIGN", (1, 0), (1, -1), "RIGHT"), ("FONTSIZE", (0, 0), (-1, -1), 10)]))
    story += [totals, Spacer(1, 20), p("Synthetic document created for a software demonstration.", "Italic")]
    doc.build(story)


def scan(path, seed, skew):
    """Replace a digital PDF with an image-only, skewed and noisy copy."""
    pages = []
    with pymupdf.open(path) as pdf:
        count = pdf.page_count
    noise = random.Random(seed)
    for i in range(count):
        image = render_page(path, i, dpi=200).convert("L")
        image = image.rotate(skew, expand=False, fillcolor=255, resample=Image.BICUBIC)
        image = image.filter(ImageFilter.GaussianBlur(0.4))
        pixels = image.load()
        for _ in range(9000):
            x, y = noise.randrange(image.width), noise.randrange(image.height)
            pixels[x, y] = noise.randrange(90, 230)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=75)
        pages.append(buffer)
    out = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    for buffer in pages:
        buffer.seek(0)
        out.drawImage(ImageReader(buffer), 0, 0, width=A4[0], height=A4[1])
        out.showPage()
    out.save()


def main():
    specs = json.loads((config.DATA_DIR / "invoice_specs.json").read_text(encoding="utf-8"))
    shutil.rmtree(config.GENERATED_DIR, ignore_errors=True)
    config.GENERATED_DIR.mkdir(parents=True)
    files = {}
    for spec in specs:
        path = config.GENERATED_DIR / spec["file"]
        if spec["copy_of"]:
            shutil.copy(files[spec["copy_of"]], path)
        else:
            render(spec["data"], path, spec["template"])
            if spec["scanned"]:
                scan(path, int(spec["id"][1:]), spec["skew"])
        files[spec["id"]] = path
    print(f"{len(files)} invoice PDFs written to {config.GENERATED_DIR}")


if __name__ == "__main__":
    main()
