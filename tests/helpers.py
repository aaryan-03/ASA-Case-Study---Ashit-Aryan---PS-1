import json

from src import config, decision_engine, pipeline

TRUTH = {c["id"]: c for c in json.loads((config.DATA_DIR / "ground_truth.json").read_text(encoding="utf-8"))}


def run(case_id):
    name = TRUTH[case_id]["file"]
    record = pipeline.process(config.GENERATED_DIR / name, name)
    return record, set(decision_engine.codes(json.loads(record["checks_json"])))
