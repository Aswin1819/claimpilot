"""promptfoo custom provider: runs one ClaimPilot review per test case.

promptfoo calls call_api() once per test; `vars.case_id` selects the labelled case.
The judge is whatever CLAIMPILOT_LLM_PROVIDER says. It defaults to the offline fake here, because the
full set is 151 model calls: run real models through `run_evals.py --subset` instead.
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("CLAIMPILOT_LLM_PROVIDER", "fake")
sys.path.insert(0, str(ROOT / "backend"))

from claimpilot.engine import review  # noqa: E402

CASES = {
    c["case_id"]: c for c in map(json.loads, (ROOT / "evals/cases.jsonl").read_text(encoding="utf-8").splitlines()) if c
}


def call_api(prompt, options, context):
    case = CASES[context["vars"]["case_id"]]
    out = review(case["patient_id"], case["service"], date.fromisoformat(case["request_date"]))
    slim = {
        "recommendation": out["recommendation"],
        "judge": out["judge"],
        "criteria": [
            {k: c[k] for k in ("criterion_id", "status", "rationale", "invalid_citations")}
            | {"clause_ids": [x["clause_id"] for x in c["clauses"]], "evidence_refs": [x["ref"] for x in c["evidence"]]}
            for c in out["criteria"]
        ],
    }
    return {"output": json.dumps(slim)}
