"""Run ClaimPilot over the labelled cases and score it.

  python evals/run_evals.py                      # judge = auto (Claude if ANTHROPIC_API_KEY set, else fake)
  python evals/run_evals.py --judge fake --gate  # what CI runs: offline, fails on threshold breach
  python evals/run_evals.py --ablation           # also compare retrieval configs (embedder x reranker)

Writes evals/results/<run>.json (every prediction) and evals/report.md.

Metrics (definitions also in evals/LABELS.md):
  criterion_accuracy     predicted status == gold label, over all criteria
  recommendation_accuracy case-level likely_approve / needs_more_info / likely_deny
  unsafe_met_rate        predicted "met" where gold is "not_met" (the error that wrongly approves)
  clause_citation_precision  of met/not_met verdicts, share citing at least one gold clause
  evidence_citation_precision of met/not_met verdicts where gold also decided, share citing a gold evidence record
  clause_recall_at_k     a gold clause is among the k retrieved clauses (retrieval quality, judge-independent)
  faithfulness           cited ids all valid AND every number in the rationale appears in the cited facts/clauses
  abstention_rate        share of criteria answered "insufficient"; abstention precision/recall vs gold
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def load_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in (ROOT / "evals/cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def numbers_grounded(rationale: str, sources: list[str]) -> bool:
    """Every number the model states must appear in something it cited (or the threshold in the question)."""
    pool = " ".join(sources)
    pool_nums = {float(n) for n in NUM.findall(pool)}
    for n in NUM.findall(rationale):
        if float(n) not in pool_nums:
            return False
    return True


def cited_facts_as_shown(c: dict, request_date: date) -> list[str]:
    """The cited facts exactly as the model saw them: redacted text plus the relative-day label.

    Grounding must use what the model was shown. A rationale that says "BMI 35.76 on day -128" is
    grounded when E5 was shown as "(day -128) BMI 35.76" and E5 is cited. Results saved before
    `evidence_aliases` existed are rebuilt from each cited record's text and date.
    """
    facts = c.get("facts_shown", [])
    shown = {f["alias"]: f"({f['when']}) {f['text']}" for f in facts}
    if "evidence_aliases" in c:
        return [shown[a] for a in c["evidence_aliases"] if a in shown]
    out = []
    for e in c["evidence"]:
        if e["ref"].startswith("Patient/"):
            out += [v for v in shown.values() if v.startswith("(request day)")]
            continue
        when = "date unknown"
        if e.get("date"):
            delta = (date.fromisoformat(e["date"][:10]) - request_date).days
            when = "request day" if delta == 0 else f"day {delta:+d}"
        # find the line the model saw: same relative day, same text up to any date-bearing suffix
        head = e["text"].split(" (status")[0]
        match = [
            f"({f['when']}) {f['text']}" for f in facts if f["when"] == when and f["text"].split(" (status")[0] == head
        ]
        out += match[:1] or [f"({when}) {e['text']}"]
    return out


def score(cases: list[dict], outputs: dict[str, dict]) -> dict:
    from claimpilot.criteria import criterion

    rows = []
    for case in cases:
        out = outputs[case["case_id"]]
        for c in out["criteria"]:
            gold = case["criteria"][c["criterion_id"]]
            cited_clauses = {x["clause_id"] for x in c["clauses"]}
            cited_ev = {x["ref"] for x in c["evidence"]}
            retrieved = [x["clause_id"] for x in c["retrieved_clauses"]]
            sources = (
                cited_facts_as_shown(c, date.fromisoformat(case["request_date"]))
                + [x["text"] for x in c["clauses"]]
                + [criterion(c["criterion_id"]).question]
            )
            rows.append(
                {
                    "case_id": case["case_id"],
                    "service": case["service"],
                    "criterion_id": c["criterion_id"],
                    "gold": gold["label"],
                    "pred": c["status"],
                    "clause_ok": bool(cited_clauses & set(gold["gold_clauses"]))
                    if c["status"] != "insufficient"
                    else None,
                    "evidence_ok": (bool(cited_ev & set(gold["gold_evidence"])) if gold["gold_evidence"] else None)
                    if c["status"] != "insufficient" and gold["label"] != "insufficient"
                    else None,
                    "clause_recall": bool(set(retrieved) & set(gold["gold_clauses"])),
                    "faithful": (not c["invalid_citations"]) and numbers_grounded(c["rationale"], sources),
                    "downgraded": bool(c["note"]),
                }
            )
    n = len(rows)

    def rate(xs):
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / len(xs), 3) if xs else None

    pred_ins = [r for r in rows if r["pred"] == "insufficient"]
    gold_ins = [r for r in rows if r["gold"] == "insufficient"]
    per_service = {}
    for svc in sorted({r["service"] for r in rows}):
        rs = [r for r in rows if r["service"] == svc]
        per_service[svc] = {
            "criteria": len(rs),
            "accuracy": rate([r["gold"] == r["pred"] for r in rs]),
            "clause_recall_at_k": rate([r["clause_recall"] for r in rs]),
        }
    per_criterion = {}
    for cid in sorted({r["criterion_id"] for r in rows}):
        rs = [r for r in rows if r["criterion_id"] == cid]
        per_criterion[cid] = {
            "n": len(rs),
            "accuracy": rate([r["gold"] == r["pred"] for r in rs]),
            "clause_recall_at_k": rate([r["clause_recall"] for r in rs]),
            "gold": dict(Counter(r["gold"] for r in rs)),
            "pred": dict(Counter(r["pred"] for r in rs)),
        }
    confusion = defaultdict(Counter)
    for r in rows:
        confusion[r["gold"]][r["pred"]] += 1
    rec_rows = [(c["expected_recommendation"], outputs[c["case_id"]]["recommendation"]) for c in cases]
    return {
        "cases": len(cases),
        "criteria_checked": n,
        "criterion_accuracy": rate([r["gold"] == r["pred"] for r in rows]),
        "recommendation_accuracy": rate([g == p for g, p in rec_rows]),
        "unsafe_met_rate": round(sum(r["pred"] == "met" and r["gold"] == "not_met" for r in rows) / n, 3),
        "unsafe_approvals": sum(g == "likely_deny" and p == "likely_approve" for g, p in rec_rows),
        "clause_citation_precision": rate([r["clause_ok"] for r in rows]),
        "evidence_citation_precision": rate([r["evidence_ok"] for r in rows]),
        "clause_recall_at_k": rate([r["clause_recall"] for r in rows]),
        "faithfulness": rate([r["faithful"] for r in rows]),
        "abstention_rate": round(len(pred_ins) / n, 3),
        "gold_insufficient_rate": round(len(gold_ins) / n, 3),
        "abstention_precision": rate([r["gold"] == "insufficient" for r in pred_ins]),
        "abstention_recall": rate([r["pred"] == "insufficient" for r in gold_ins]),
        "citation_downgrades": sum(r["downgraded"] for r in rows),
        "confusion": {g: dict(v) for g, v in confusion.items()},
        "recommendation_confusion": {
            g: dict(Counter(p for gg, p in rec_rows if gg == g)) for g in sorted({g for g, _ in rec_rows})
        },
        "per_service": per_service,
        "per_criterion": per_criterion,
        "rows": rows,
    }


def run(
    judge_name: str,
    embedder: str | None = None,
    reranker: str | None = None,
    case_ids: list[str] | None = None,
    max_calls: int | None = None,
) -> tuple[dict, dict]:
    if embedder:
        os.environ["CLAIMPILOT_EMBEDDER"] = embedder
    if reranker:
        os.environ["CLAIMPILOT_RERANKER"] = reranker
    import importlib

    import claimpilot.config as cfg

    importlib.reload(cfg)
    import claimpilot.retrieval as retr

    retr.settings = cfg.settings
    retr.get_embedder.cache_clear()
    retr.get_reranker.cache_clear()
    import claimpilot.engine as eng

    eng.settings = cfg.settings
    eng.policy_index.cache_clear()
    eng._vector_cache.clear()
    from claimpilot.llm import get_judge

    judge = get_judge(judge_name)
    cases = load_cases()
    if case_ids:
        cases = [c for c in cases if c["case_id"] in set(case_ids)]
    if max_calls is not None:
        planned = sum(len(c["criteria"]) for c in cases)
        if planned > max_calls:
            raise SystemExit(f"refusing to run: {planned} model calls planned, cap is {max_calls} (--max-calls)")
    outputs, t0 = {}, time.perf_counter()
    for case in cases:
        if max_calls is not None and getattr(judge, "calls", 0) + len(case["criteria"]) > max_calls:
            print(f"stopping before {case['case_id']}: call cap {max_calls} reached")
            break
        outputs[case["case_id"]] = eng.review(
            case["patient_id"], case["service"], date.fromisoformat(case["request_date"]), judge
        )
    elapsed = time.perf_counter() - t0
    cases = [c for c in cases if c["case_id"] in outputs]
    m = score(cases, outputs)
    m.update(
        {
            "judge": judge.name,
            "embedder": retr.get_embedder().name,
            "reranker": retr.get_reranker().name,
            "seconds": round(elapsed, 1),
            "cases": len(cases),
            "llm_calls": getattr(judge, "calls", None),
            "run_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    return m, outputs


def fmt(x, key: str = "") -> str:
    if x is None:
        return "n/a"
    if key == "seconds":
        return f"{x:.0f} s"
    return f"{x:.1%}" if isinstance(x, float) else str(x)


def write_report(main: dict, ablation: list[dict] | None) -> str:
    lines = [
        "# ClaimPilot eval report",
        "",
        f"_Generated {main['run_at']} by `evals/run_evals.py`._",
        "",
        f"**Judge: `{main['judge']}`**"
        + (
            "  \n> This full run used the offline **fake heuristic judge**. "
            "Its numbers measure the pipeline (retrieval, redaction, citation plumbing, aggregation) with a "
            "keyword/threshold stand-in for the model. They are **not** a measure of Claude's accuracy. "
            "Real-Claude numbers on a 12-case subset are in [report_real_claude.md](report_real_claude.md) "
            "(`python evals/run_evals.py --judge claude_code --subset`, 44 calls)."
            if main["judge"].startswith("fake")
            else ""
        ),
        "",
        f"Retrieval: embedder `{main['embedder']}`, reranker `{main['reranker']}`. "
        f"{main['cases']} cases, {main['criteria_checked']} criterion checks, {main['seconds']} s.",
        "",
        "## Headline metrics",
        "",
        "| Metric | Value | What it means |",
        "|---|---|---|",
        f"| Criterion accuracy | {fmt(main['criterion_accuracy'])} | status (met / not met / insufficient) matches the gold label |",
        f"| Recommendation accuracy | {fmt(main['recommendation_accuracy'])} | case-level approve / more info / deny matches |",
        f"| Unsafe 'met' rate | {fmt(main['unsafe_met_rate'])} | said met where the record contradicts the criterion |",
        f"| Unsafe approvals | {main['unsafe_approvals']} | cases recommended 'likely approve' whose gold answer is 'likely deny' |",
        f"| Clause citation precision | {fmt(main['clause_citation_precision'])} | decided criteria citing a correct policy clause |",
        f"| Evidence citation precision | {fmt(main['evidence_citation_precision'])} | decided criteria citing a correct patient record |",
        f"| Clause recall@3 (retrieval) | {fmt(main['clause_recall_at_k'])} | a correct clause is among the 3 retrieved |",
        f"| Faithfulness | {fmt(main['faithfulness'])} | all cited ids real AND every number in the rationale is in the cited sources |",
        f"| Abstention rate | {fmt(main['abstention_rate'])} | answered 'insufficient' (gold rate: {fmt(main['gold_insufficient_rate'])}) |",
        f"| Abstention precision / recall | {fmt(main['abstention_precision'])} / {fmt(main['abstention_recall'])} | abstained when it should / caught the gaps |",
        f"| Citation downgrades | {main['citation_downgrades']} | met/not-met verdicts forced to 'insufficient' for missing citations |",
        "",
        "## Confusion (rows = gold, columns = predicted)",
        "",
        "| gold \\ pred | met | not_met | insufficient |",
        "|---|---|---|---|",
    ]
    for g in ("met", "not_met", "insufficient"):
        row = main["confusion"].get(g, {})
        lines.append(f"| {g} | {row.get('met', 0)} | {row.get('not_met', 0)} | {row.get('insufficient', 0)} |")
    lines += [
        "",
        "Recommendation confusion (gold -> predicted counts): `" + json.dumps(main["recommendation_confusion"]) + "`",
        "",
        "## Per criterion",
        "",
        "| Criterion | n | accuracy | clause recall@3 | gold labels | predicted |",
        "|---|---|---|---|---|---|",
    ]
    for cid, v in main["per_criterion"].items():
        lines.append(
            f"| {cid} | {v['n']} | {fmt(v['accuracy'])} | {fmt(v['clause_recall_at_k'])} | {v['gold']} | {v['pred']} |"
        )
    if ablation:
        lines += [
            "",
            "## Retrieval ablation (same judge, same cases)",
            "",
            "| Embedder | Reranker | Clause recall@3 | Clause citation precision | Criterion accuracy | Seconds |",
            "|---|---|---|---|---|---|",
        ]
        for a in ablation:
            lines.append(
                f"| {a['embedder']} | {a['reranker']} | {fmt(a['clause_recall_at_k'])} | {fmt(a['clause_citation_precision'])} | {fmt(a['criterion_accuracy'])} | {a['seconds']} |"
            )
    if ablation:
        lines += [
            "",
            "Reranker rows fuse the cross-encoder's order with the hybrid order (RRF). When the cross-encoder overrode the order instead, "
            "clause recall@3 dropped to 94.7% (see DECISIONS.md D7). With 17-36 clauses per policy, recall saturates; expect bigger differences on larger corpora.",
        ]
    lines += ["", "## Errors to read", ""]
    errs = [r for r in main["rows"] if r["gold"] != r["pred"]]
    for r in errs[:25]:
        lines.append(f"- {r['case_id']} `{r['criterion_id']}`: gold **{r['gold']}**, predicted **{r['pred']}**")
    if len(errs) > 25:
        lines.append(f"- ... {len(errs) - 25} more in the results JSON")
    lines += [
        "",
        "## How to read this",
        "",
        "- Labels come from explicit rules over the full structured FHIR record (`evals/build_cases.py`, rules in `evals/LABELS.md`). "
        "Most 'insufficient' labels are real gaps in Synthea data (no AHI values, no pack-years, no SDM visits), which is also what real prior-auth packets often lack.",
        "- 39 cases is a small set: one flipped criterion moves accuracy by ~0.7 points. Treat differences under ~3 points as noise.",
        "- The CI gate (`evals/thresholds.json`) runs the fake judge, so it catches pipeline regressions (retrieval, citations, redaction) without API cost.",
    ]
    return "\n".join(lines) + "\n"


SUBSET_KEYS = (
    "criterion_accuracy",
    "recommendation_accuracy",
    "unsafe_approvals",
    "unsafe_met_rate",
    "clause_citation_precision",
    "evidence_citation_precision",
    "clause_recall_at_k",
    "faithfulness",
    "abstention_precision",
    "abstention_recall",
    "citation_downgrades",
    "llm_calls",
    "seconds",
)


def run_subset(args) -> int:
    spec = json.loads((ROOT / "evals/subset_real.json").read_text(encoding="utf-8"))
    ids = spec["case_ids"]
    real_m, real_out = run(
        args.judge, args.embedder, args.reranker, ids, None if args.judge == "fake" else args.max_calls
    )
    fake_m, _ = run("fake", args.embedder, args.reranker, ids)
    if real_m["judge"].startswith("fake"):
        print(json.dumps({k: fake_m.get(k) for k in SUBSET_KEYS}, indent=1))
        print("fake judge on the subset: nothing written (the subset report is for real-model runs)")
        return 0
    res_dir = ROOT / "evals/results"
    res_dir.mkdir(exist_ok=True)
    tag = real_m["judge"].replace(":", "_").replace("/", "_")
    (res_dir / f"{tag}-subset.json").write_text(
        json.dumps(
            {"metrics": {k: v for k, v in real_m.items() if k != "rows"}, "rows": real_m["rows"], "outputs": real_out},
            indent=1,
            default=str,
        ),
        encoding="utf-8",
    )
    return write_subset_report(real_m, fake_m)


def rescore_subset(path: str, args) -> int:
    """Re-score a saved real-model subset run with the current scorer. Makes no model calls."""
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = list(saved["outputs"].keys())
    cases = [c for c in load_cases() if c["case_id"] in ids]
    real_m = score(cases, saved["outputs"])
    real_m.update(
        {
            k: saved["metrics"].get(k)
            for k in ("judge", "embedder", "reranker", "seconds", "cases", "llm_calls", "run_at")
        }
    )
    real_m["rescored_at"] = datetime.now().isoformat(timespec="seconds")
    saved["metrics"] = {k: v for k, v in real_m.items() if k != "rows"}
    saved["rows"] = real_m["rows"]
    Path(path).write_text(json.dumps(saved, indent=1, default=str), encoding="utf-8")
    fake_m, _ = run("fake", args.embedder, args.reranker, ids)
    return write_subset_report(real_m, fake_m)


def write_subset_report(real_m: dict, fake_m: dict) -> int:
    lines = [
        f"# Real-model eval subset: {real_m['judge']}",
        "",
        f"Run at {real_m['run_at']}. Subset: `evals/subset_real.json` ({real_m['cases']} cases, "
        f"{real_m['llm_calls']} model calls). Retrieval: {real_m['embedder']} + {real_m['reranker']}."
        + (f" Re-scored without new calls at {real_m['rescored_at']}." if real_m.get("rescored_at") else ""),
        "",
        f"**Real Claude** numbers are in the `{real_m['judge']}` column. The `{fake_m['judge']}` column is the "
        "offline heuristic on the same cases, for comparison. With this few cases, one flipped answer moves "
        "accuracy by several points.",
        "",
        f"| Metric | {real_m['judge']} (real Claude) | {fake_m['judge']} (offline) |",
        "|---|---|---|",
    ]
    for k in SUBSET_KEYS:
        lines.append(f"| {k} | {fmt(real_m.get(k), k)} | {fmt(fake_m.get(k), k)} |")
    lines += [
        "",
        "## Per-criterion disagreements with the gold labels (real Claude)",
        "",
        "| Case | Criterion | Gold | Claude |",
        "|---|---|---|---|",
    ]
    for r in real_m["rows"]:
        if r["gold"] != r["pred"]:
            lines.append(f"| {r['case_id']} | {r['criterion_id']} | {r['gold']} | {r['pred']} |")
    (ROOT / "evals/report_real_claude.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"real": {k: real_m.get(k) for k in SUBSET_KEYS}, "fake": {k: fake_m.get(k) for k in SUBSET_KEYS}}, indent=1
        )
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", default=os.environ.get("CLAIMPILOT_LLM_PROVIDER", "auto"))
    ap.add_argument("--embedder", default=None)
    ap.add_argument("--reranker", default=None)
    ap.add_argument("--gate", action="store_true", help="exit 1 if a threshold in evals/thresholds.json is breached")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument(
        "--subset",
        action="store_true",
        help="run only evals/subset_real.json (for real-model runs on a subscription) and compare with the fake judge",
    )
    ap.add_argument(
        "--rescore",
        metavar="RESULTS_JSON",
        help="re-score a saved evals/results/*-subset.json with the current scorer (no model calls)",
    )
    ap.add_argument("--max-calls", type=int, default=50, help="cap on model calls for a non-fake judge (default 50)")
    args = ap.parse_args()
    if args.rescore:
        return rescore_subset(args.rescore, args)
    if args.judge == "auto":
        sys.path.insert(0, str(ROOT / "backend"))
        from claimpilot.llm import get_judge

        args.judge = get_judge("auto").name.split(":")[0]
    if args.subset:
        return run_subset(args)
    if args.judge != "fake":
        planned = sum(len(c["criteria"]) for c in load_cases())
        if planned > args.max_calls:
            print(
                f"refusing to run the full set on {args.judge}: {planned} calls > --max-calls {args.max_calls}. "
                "Use --subset, or raise --max-calls if you mean it."
            )
            return 2

    main_m, outputs = run(args.judge, args.embedder, args.reranker)
    ablation = None
    if args.ablation:
        ablation = []
        for emb, rr in (("hash", "none"), ("fastembed", "none"), ("fastembed", "fastembed")):
            m, _ = run(args.judge, emb, rr)
            ablation.append(
                {
                    k: m[k]
                    for k in (
                        "embedder",
                        "reranker",
                        "clause_recall_at_k",
                        "clause_citation_precision",
                        "criterion_accuracy",
                        "seconds",
                    )
                }
            )
    res_dir = ROOT / "evals/results"
    res_dir.mkdir(exist_ok=True)
    tag = main_m["judge"].replace(":", "_").replace("/", "_")
    (res_dir / f"{tag}.json").write_text(
        json.dumps(
            {
                "metrics": {k: v for k, v in main_m.items() if k != "rows"},
                "rows": main_m["rows"],
                "ablation": ablation,
                "outputs": outputs,
            },
            indent=1,
            default=str,
        ),
        encoding="utf-8",
    )
    (ROOT / "evals/report.md").write_text(write_report(main_m, ablation), encoding="utf-8")
    summary = {
        k: main_m[k]
        for k in (
            "judge",
            "embedder",
            "reranker",
            "criterion_accuracy",
            "recommendation_accuracy",
            "unsafe_met_rate",
            "unsafe_approvals",
            "clause_citation_precision",
            "evidence_citation_precision",
            "clause_recall_at_k",
            "faithfulness",
            "abstention_rate",
            "seconds",
        )
    }
    print(json.dumps(summary, indent=1))

    if args.gate:
        th = json.loads((ROOT / "evals/thresholds.json").read_text())
        failures = []
        for k, v in th.get("min", {}).items():
            if (main_m.get(k) or 0) < v:
                failures.append(f"{k}={main_m.get(k)} < {v}")
        for k, v in th.get("max", {}).items():
            if (main_m.get(k) or 0) > v:
                failures.append(f"{k}={main_m.get(k)} > {v}")
        if failures:
            print("EVAL GATE FAILED:\n  " + "\n  ".join(failures))
            return 1
        print("eval gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
