"""Run the tests and the labelled evaluation, then write TEST_RESULTS.md."""
import json
import os
import platform
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import evaluate
from src import config, decision_engine

tests = subprocess.run([sys.executable, "-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, "COLUMNS": "150"})
results = evaluate.run()
m = evaluate.metrics(results)

lines = ["# Test results", "",
         f"Generated {date.today()} by `python scripts/make_report.py` on {platform.system()}, "
         f"Python {platform.python_version()}. Extractor: **{', '.join(m['extractor'])}**.", "",
         "> The invoices, labels, offline parser and OCR settings were developed together, and the parser and "
         "OCR were adjusted until these samples read correctly. These figures show the system behaves as "
         "designed on its own test set. They are **not** an estimate of accuracy on real invoices.", "",
         "## Ground-truth evaluation", "", "| Measure | Result |", "|---|---|",
         f"| Status and reason codes as labelled | {m['decisions_correct']}/{m['cases']} |"]
names = {"invoice_number": "Invoice number", "vendor_name": "Vendor name", "po_number": "PO number",
         "invoice_total": "Invoice total (as printed)", "vendor_gstin": "Vendor GSTIN", "invoice_date": "Invoice date"}
lines += [f"| {names[k]} exact match | {v} |" for k, v in m["field_accuracy"].items()]
lines += [f"| Line items exact match | {m['line_item_accuracy']} |",
          f"| PO matching | {m['po_matching_accuracy']} |",
          f"| Duplicate precision / recall | {m['duplicate_precision']} / {m['duplicate_recall']} |",
          f"| Sent to manual review | {m['manual_review_share']} |",
          f"| Processing time, median / slowest | {m['median_ms']} ms / {m['max_ms']} ms (offline, this machine) |",
          "", "## Each invoice", "", "| ID | Scenario | Expected | Actual | Reasons | ms |", "|---|---|---|---|---|---|"]
for case, record in results:
    codes = sorted(set(decision_engine.codes(json.loads(record["checks_json"]))))
    lines.append(f"| {case['id']} | {case['title']} | {config.LABELS[case['expected_status']]} | "
                 f"{config.LABELS[record['status']]} | {', '.join(codes) or '—'} | {record['processing_ms']} |")
lines += ["", "## Automated tests", "", "```", tests.stdout.strip(), "```", ""]
(ROOT / "TEST_RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
print(tests.stdout.strip().splitlines()[-1])
sys.exit(tests.returncode)
