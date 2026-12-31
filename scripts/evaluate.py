"""Run all 30 labelled invoices through the pipeline and report measured results.

python scripts/evaluate.py            # uses whichever extractor is configured
EXTRACTOR=offline python scripts/evaluate.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import db
from src import config, decision_engine, pipeline
from src.normalise import to_number


def same(a, b):
    if isinstance(b, (int, float)):
        return to_number(a) is not None and abs(to_number(a) - to_number(b)) < to_number("0.01")
    return a == b


def run():
    truth = json.loads((config.DATA_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        path = db.reset(Path(tmp) / "eval.db")
        results = []
        for case in truth:
            record = pipeline.process(config.GENERATED_DIR / case["file"], case["file"], db_path=path)
            results.append((case, record))
    return results


def metrics(results):
    fields = ["invoice_number", "vendor_name", "invoice_total", "po_number", "vendor_gstin", "invoice_date"]
    hit = {f: [0, 0] for f in fields}
    lines = [0, 0]
    for case, record in results:
        got = json.loads(record["extracted_json"])
        for f in fields:
            hit[f][0] += same(got[f], case["fields"][f])
            hit[f][1] += 1
        want = case["fields"]["line_items"]
        lines[1] += len(want)
        lines[0] += sum(all(same(g[k], w[k]) for k in w) for g, w in zip(got["line_items"], want))
    correct = [(c, r) for c, r in results
               if r["status"] == c["expected_status"]
               and sorted(set(decision_engine.codes(json.loads(r["checks_json"])))) == c["expected_codes"]]
    dup_truth = {c["id"] for c, _ in results if any("DUPLICATE" in x for x in c["expected_codes"])}
    dup_found = {c["id"] for c, r in results
                 if any("DUPLICATE" in x for x in decision_engine.codes(json.loads(r["checks_json"])))}
    tp = len(dup_truth & dup_found)
    return {
        "extractor": sorted({r["extraction_method"] for _, r in results}),
        "cases": len(results), "decisions_correct": len(correct),
        "mismatches": [(c["id"], c["title"], r["status"], decision_engine.codes(json.loads(r["checks_json"])))
                       for c, r in results if (c, r) not in correct],
        "field_accuracy": {f: f"{a}/{b}" for f, (a, b) in hit.items()},
        "line_item_accuracy": f"{lines[0]}/{lines[1]}",
        "duplicate_precision": f"{tp}/{len(dup_found)}", "duplicate_recall": f"{tp}/{len(dup_truth)}",
        "po_matching_accuracy": f"{sum(r['po_id'] == c['expected_po'] for c, r in results)}/{len(results)}",
        "manual_review_share": f"{sum(r['status'] == config.HOLD for _, r in results)}/{len(results)}",
        "median_ms": sorted(r["processing_ms"] for _, r in results)[len(results) // 2],
        "max_ms": max(r["processing_ms"] for _, r in results),
    }


if __name__ == "__main__":
    print(json.dumps(metrics(run()), indent=2))
