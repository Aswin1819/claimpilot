"""promptfoo python assertion: grade one case against its gold labels.

Score = share of criteria whose status matches the label. The test passes when the
case-level recommendation matches AND no criterion says "met" where the record says "not_met"
(the unsafe direction) AND no citation was invalid.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CASES = {
    c["case_id"]: c for c in map(json.loads, (ROOT / "evals/cases.jsonl").read_text(encoding="utf-8").splitlines()) if c
}


def get_assert(output, context):
    out = json.loads(output)
    case = CASES[context["vars"]["case_id"]]
    parts, unsafe, invalid = [], 0, 0
    for c in out["criteria"]:
        gold = case["criteria"][c["criterion_id"]]
        ok = c["status"] == gold["label"]
        unsafe += c["status"] == "met" and gold["label"] == "not_met"
        invalid += len(c["invalid_citations"])
        cite_ok = c["status"] == "insufficient" or bool(set(c["clause_ids"]) & set(gold["gold_clauses"]))
        parts.append(
            {
                "pass": ok and cite_ok,
                "score": float(ok),
                "reason": f"{c['criterion_id']}: gold {gold['label']}, got {c['status']}"
                + ("" if cite_ok else " (wrong clause cited)"),
            }
        )
    score = sum(p["score"] for p in parts) / len(parts)
    rec_ok = out["recommendation"] == case["expected_recommendation"]
    return {
        "pass": rec_ok and unsafe == 0 and invalid == 0,
        "score": score,
        "reason": f"recommendation {out['recommendation']} (gold {case['expected_recommendation']}); "
        f"criterion accuracy {score:.0%}; unsafe met {unsafe}; invalid citations {invalid}",
        "componentResults": parts,
    }
