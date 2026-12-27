"""The review pipeline. One call = one prior-auth request reviewed, criterion by criterion.

    request (patient, service, date)
      -> load FHIR record, keep only facts dated on/before the request (no peeking at the future)
      -> for each criterion of the service:
           1. retrieve policy clauses  (hybrid BM25 + dense, RRF, cross-encoder rerank)
           2. retrieve patient facts   (hybrid search + keyword safety net, most recent first)
           3. redact: aliases for ids, relative dates, scrub text, PHI guard on the outgoing text
           4. judge: met / not_met / insufficient, with cited fact ids and clause ids
           5. validate citations: unknown ids are dropped; a met/not_met verdict with no valid
              fact or clause citation is downgraded to insufficient (abstain, don't bluff)
      -> aggregate: any not_met -> likely_deny; all met -> likely_approve; else needs_more_info

The recommendation is advisory. A human reviewer always records the final decision.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

import numpy as np

from .config import settings
from .criteria import Criterion, criteria_for
from .fhir import Fact, PatientRecord, load_patient
from .llm import SYSTEM_PROMPT, Judge, JudgeInput, Verdict, get_judge, render_prompt
from .policies import Clause, edition_for_review, every_edition_clause, load_policies, version_of
from .redaction import RedactionContext, demographics_line
from .retrieval import HybridIndex, get_embedder, get_reranker

RECOMMENDATIONS = ("likely_approve", "needs_more_info", "likely_deny")


# --------------------------------------------------------------------------- policy index (built once)
@dataclass
class PolicyIndex:
    clauses: list[Clause]
    index: HybridIndex

    def search(self, service: str, query: str, k: int, version: str | None = None) -> list[tuple[Clause, dict]]:
        """Best clauses of one policy edition (default: the edition in force today)."""
        if version is None:
            version = str(load_policies()[service].get("document_version", ""))
        mask = np.array([c.service == service and c.version == version for c in self.clauses])
        hits = self.index.search(
            query,
            k=k,
            pool=12,
            mask=mask,
            reranker=get_reranker(),
            rerank_texts=[c.search_text for c in self.clauses],
            dense_ranking=self._pgvector_ranking(service, version, query, pool=12),
        )
        return [
            (
                self.clauses[h.index],
                {
                    "bm25_rank": h.bm25_rank,
                    "dense_rank": h.dense_rank,
                    "rrf": round(h.fused, 4),
                    "rerank": None if h.rerank is None else round(h.rerank, 3),
                },
            )
            for h in hits
        ]

    def _pgvector_ranking(self, service: str, version: str, query: str, pool: int) -> list[int] | None:
        """On Postgres, the dense half of policy search runs in the database (pgvector, cosine).
        Returns None on SQLite (or a non-384-dim embedder) and the numpy path is used instead."""
        if not dense_backend().startswith("pgvector"):
            return None
        from .store import get_engine, pg_dense_search, session_factory

        qv = get_embedder().embed([query])[0]
        with session_factory(get_engine())() as s:
            ids = pg_dense_search(s, qv, service, pool, version)
        pos = {c.clause_id: i for i, c in enumerate(self.clauses) if c.service == service and c.version == version}
        return [pos[i] for i in ids if i in pos]


def dense_backend() -> str:
    from .store import EMBED_DIM

    if settings.database_url.startswith("postgresql") and get_embedder().dim == EMBED_DIM:
        return "pgvector"
    return "numpy (in-process)"


@lru_cache(maxsize=1)
def policy_index() -> PolicyIndex:
    clauses = every_edition_clause()  # every edition: old requests are judged under old editions
    return PolicyIndex(clauses, HybridIndex([c.search_text for c in clauses], get_embedder()))


# --------------------------------------------------------------------------- patient facts
def _fact_name(f: Fact) -> str:
    return f.text.split(":")[0] if f.kind == "observation" else f.text


def condense_facts(facts: list[Fact], per_name: int = 3) -> list[Fact]:
    """A Synthea record has thousands of facts, mostly repeated vitals. Keep the most recent
    `per_name` facts for each distinct observation name / condition / procedure, so search is
    fast and the LLM sees current values, not a 2009 BMI."""
    by_name: dict[str, list[Fact]] = {}
    for f in sorted(facts, key=lambda f: f.when or date.min, reverse=True):
        lst = by_name.setdefault(f"{f.kind}|{_fact_name(f)}", [])
        if len(lst) < per_name:
            lst.append(f)
    return [f for lst in by_name.values() for f in lst]


_VECTOR_CACHE_MAX = 50_000  # fact texts; about 75 MB of 384-dim float32 vectors at most
_vector_cache: OrderedDict[str, np.ndarray] = OrderedDict()
_vector_lock = threading.Lock()


def _embed_cached(texts: list[str]) -> np.ndarray:
    """Embed fact texts, reusing vectors across requests (bounded LRU, safe across threads)."""
    emb = get_embedder()
    if not texts:
        return np.zeros((0, emb.dim))
    with _vector_lock:
        missing = [t for t in dict.fromkeys(texts) if t not in _vector_cache]
    new = dict(zip(missing, emb.embed(missing), strict=True)) if missing else {}
    with _vector_lock:
        _vector_cache.update(new)
        out = []
        for t in texts:
            v = _vector_cache.get(t)
            if v is None:  # evicted between the two locks; use the fresh vector
                v = new[t]
            else:
                _vector_cache.move_to_end(t)
            out.append(v)
        while len(_vector_cache) > _VECTOR_CACHE_MAX:
            _vector_cache.popitem(last=False)
    return np.array(out)


@dataclass
class PatientView:
    record: PatientRecord
    facts: list[Fact]
    index: HybridIndex


def patient_view(patient_id: str, request_date: date) -> PatientView:
    rec = load_patient(patient_id)
    facts = condense_facts([f for f in rec.facts if f.when is None or f.when <= request_date])
    texts = [f.text for f in facts]
    return PatientView(rec, facts, HybridIndex(texts, get_embedder(), vectors=_embed_cached(texts)))


def retrieve_facts(view: PatientView, crit: Criterion, k: int) -> list[Fact]:
    hits = view.index.search(f"{crit.question} {crit.evidence_query}", k=k, pool=max(20, k))
    chosen = [view.facts[h.index] for h in hits]
    # Safety net: facts that literally contain a criterion keyword are always included
    # (most recent first). Retrieval misses on exact clinical terms are the costliest kind.
    kw = [k_.lower() for k_ in crit.keywords]
    exact = sorted(
        (f for f in view.facts if any(x in f.text.lower() for x in kw)), key=lambda f: f.when or date.min, reverse=True
    )[:4]
    out: list[Fact] = []
    for f in exact + chosen:
        if f not in out:
            out.append(f)
    return out[: k + 4]


# --------------------------------------------------------------------------- one criterion
def check_criterion(
    crit: Criterion, view: PatientView, ctx: RedactionContext, judge: Judge, version: str | None = None
) -> dict:
    t0 = time.perf_counter()
    clause_hits = policy_index().search(
        crit.service, crit.policy_query, k=settings.clauses_per_criterion, version=version
    )
    facts = retrieve_facts(view, crit, settings.facts_per_criterion)

    clause_alias = {f"C{i + 1}": c for i, (c, _) in enumerate(clause_hits)}
    fact_lines = [demographics_line(view.record, ctx)] + [ctx.fact_line(f) for f in facts]
    fact_by_ref = {f.ref: f for f in facts}
    inp = JudgeInput(
        criterion_id=crit.id,
        question=crit.question,
        guidance=crit.guidance,
        clauses=[{"id": a, "label": c.label, "text": c.text} for a, c in clause_alias.items()],
        facts=fact_lines,
        extra={"keywords": list(crit.keywords), "numeric_check": crit.numeric_check},
    )
    prompt = render_prompt(inp)
    prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()  # the criterion prompt (judges add fixed wrappers)
    # The PHI guard runs here, for every judge, before any call. The judges run it again on the
    # exact text they send, but safety must not depend on each judge remembering to.
    ctx.assert_no_phi(SYSTEM_PROMPT + "\n" + prompt)
    verdict: Verdict = judge.judge(inp, guard=ctx.assert_no_phi)

    # ---- citation validation: map aliases back, drop anything we never showed the model.
    # Every patient fact has an alias, but only the ones in THIS prompt count as citable.
    shown = {line["id"] for line in fact_lines}
    valid_ev, valid_ev_alias, invalid = [], [], []
    for a in verdict.evidence_ids:
        ref = ctx.resolve(a) if a in shown else None
        (valid_ev if ref else invalid).append(ref or a)
        if ref:
            valid_ev_alias.append(a)
    valid_cl = [clause_alias[a] for a in verdict.clause_ids if a in clause_alias]
    invalid += [a for a in verdict.clause_ids if a not in clause_alias]
    status, note = verdict.status, ""
    if status in ("met", "not_met") and (not valid_ev or not valid_cl):
        status, note = "insufficient", "Downgraded: the model's verdict lacked a valid evidence or clause citation."

    demo = view.record

    def evidence_item(ref: str) -> dict:
        f = fact_by_ref.get(ref)
        if f is None and ref.startswith("Patient/"):
            age = demo.age_on(ctx.request_date)
            return {
                "ref": ref,
                "text": f"Patient age {age} years on the request date; sex {demo.patient.get('gender')}",
                "date": ctx.request_date.isoformat(),
            }
        return {"ref": ref, "text": f.text if f else "(unknown)", "date": f.when.isoformat() if f and f.when else None}

    return {
        "criterion_id": crit.id,
        "title": crit.title,
        "question": crit.question,
        "required": crit.required,
        "status": status,
        "model_status": verdict.status,
        "note": note,
        "rationale": verdict.rationale,
        "evidence": [evidence_item(r) for r in valid_ev],
        "evidence_aliases": valid_ev_alias,  # the E# ids the model cited (for grounding checks against what it saw)
        "clauses": [
            {"clause_id": c.clause_id, "label": c.label, "text": c.text, "section": c.section} for c in valid_cl
        ],
        "invalid_citations": invalid,
        "retrieved_clauses": [{"clause_id": c.clause_id, "label": c.label, **dbg} for c, dbg in clause_hits],
        "facts_shown": [{"alias": line["id"], "text": line["text"], "when": line["when"]} for line in fact_lines],
        "prompt_sha256": prompt_sha,
        "latency_ms": round((time.perf_counter() - t0) * 1000),
    }


def aggregate(results: list[dict]) -> str:
    required = [r for r in results if r["required"]]
    if any(r["status"] == "not_met" for r in required):
        return "likely_deny"
    if all(r["status"] == "met" for r in required):
        return "likely_approve"
    return "needs_more_info"


# --------------------------------------------------------------------------- one request
def review(
    patient_id: str, service: str, request_date: date, judge: Judge | None = None, service_date: date | None = None
) -> dict:
    """Review one request. Patient facts are cut off at `request_date`; the policy edition is the one
    in force on `service_date` (the planned date of service; defaults to the request date)."""
    if service not in load_policies():
        raise KeyError(f"unknown service {service}")
    service_date = service_date or request_date
    policy, in_force = edition_for_review(service, service_date)
    version = str(policy.get("document_version", ""))
    judge = judge or get_judge()
    t0 = time.perf_counter()
    view = patient_view(patient_id, request_date)
    ctx = RedactionContext.for_patient(view.record, request_date)
    crits = criteria_for(service)
    # Aliases must be deterministic (and the alias map must not be written from several threads),
    # so assign every alias up front, then let the network-bound judge calls run in parallel.
    ctx.alias(f"Patient/{patient_id}")
    for f in view.facts:
        ctx.alias(f.ref)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda c: check_criterion(c, view, ctx, judge, version), crits))
    return {
        "patient_id": patient_id,
        "service": service,
        "request_date": request_date.isoformat(),
        "service_date": service_date.isoformat(),
        "policy": {
            "id": policy["document_display_id"],
            "title": policy["title"],
            "url": policy["source_url"],
            **version_of(policy),
            # False: the date of service is older than every edition on file; the earliest was used
            "in_force_on_service_date": in_force,
        },
        "recommendation": aggregate(results),
        "criteria": results,
        "judge": judge.name,
        "embedder": get_embedder().name,
        "reranker": get_reranker().name,
        "dense_backend": dense_backend(),
        "facts_considered": len(view.facts),
        "latency_ms": round((time.perf_counter() - t0) * 1000),
        "disclaimer": "Decision support only. Synthetic data demo; not for clinical or coverage use. A human reviewer makes the final decision.",
    }
