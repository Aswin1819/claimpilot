"""Verify the Postgres + pgvector path WITHOUT Docker.

Uses `pgserver` (pip package that bundles PostgreSQL binaries and pgvector) to start a
throwaway local Postgres, then:
  1. runs the API flow (submit request -> recommendation -> reviewer decision -> audit verify)
     against Postgres instead of SQLite;
  2. checks that pgvector dense search (`ORDER BY embedding <=> query`) returns the same top
     clauses as the in-memory numpy implementation;
  3. checks that a policy chunk no edition contains is deleted on the next sync.
Requests are signed in with locally signed test tokens (backend/tests/tokens.py).

  pip install pgserver   (dev-only; not needed for the app)
  python scripts/verify_postgres.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "tests"))

import pgserver  # noqa: E402

datadir = Path(tempfile.mkdtemp(prefix="claimpilot-pg-"))
srv = pgserver.get_server(datadir, cleanup_mode="stop")
uri = srv.get_uri().replace("postgresql://", "postgresql+psycopg://")
os.environ.update(
    {
        "CLAIMPILOT_DATABASE_URL": uri,
        "CLAIMPILOT_LLM_PROVIDER": "fake",
        "CLAIMPILOT_EMBEDDER": "fastembed",
        "CLAIMPILOT_RERANKER": "none",
    }
)

import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from tokens import key_for, who  # noqa: E402

from claimpilot.api import _sync_chunks, app  # noqa: E402
from claimpilot.engine import policy_index  # noqa: E402
from claimpilot.policies import load_policies  # noqa: E402
from claimpilot.retrieval import get_embedder  # noqa: E402
from claimpilot.store import PolicyChunk, get_engine, pg_dense_search, session_factory  # noqa: E402

app.state.key_for = key_for

case = json.loads((ROOT / "evals/cases.jsonl").read_text().splitlines()[21])
INTAKE, NURSE, COMPLIANCE = who("intake", "intake.pg"), who("nurse", "rn.pg"), who("compliance", "compliance.pg")
with TestClient(app) as c:
    assert c.get("/api/health").json()["database"] == "postgresql"
    r = c.post(
        "/api/requests",
        json={"patient_id": case["patient_id"], "service": case["service"], "request_date": case["request_date"]},
        headers=INTAKE,
    )
    assert r.status_code in (201, 409), r.text  # 409: the request is still open from an earlier run
    rid = r.json()["id"] if r.status_code == 201 else int(r.json()["detail"].split("#")[1].split()[0])
    d = c.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=NURSE)
    assert d.status_code == 201, d.text
    v = c.get("/api/audit/verify", headers=COMPLIANCE).json()
    assert v["valid"], v
    print(
        f"API flow on Postgres OK: request {rid} -> {r.json()['recommendation']}; audit chain valid ({v['events_checked']} events)"
    )

pi = policy_index()
emb = get_embedder()
agree = 0
queries = [
    ("cpap", "AHI greater than or equal to 15 events per hour"),
    ("home_oxygen", "oxygen saturation at or below 88 percent"),
    ("bariatric_surgery", "body mass index 35 co-morbidity"),
    ("ldct_lung_screening", "20 pack-years smoking history"),
]
with session_factory(get_engine())() as s:
    for service, q in queries:
        qv = emb.embed([q])[0]
        pg_top = pg_dense_search(s, qv, service, 3)
        version = str(load_policies()[service]["document_version"])
        mask = np.array([cl.service == service and cl.version == version for cl in pi.clauses])
        mem_top = [pi.clauses[i].clause_id for i in pi.index.dense_ranking(q, np.flatnonzero(mask))[:3]]
        agree += pg_top == mem_top
        print(f"{service:22s} pgvector={pg_top}  numpy={mem_top}")
print(f"pgvector and numpy dense rankings agree on {agree}/{len(queries)} queries")
assert agree == len(queries)
with TestClient(app) as c:
    res = c.get(f"/api/requests/{rid}", headers=NURSE).json()["result"]
    assert res["dense_backend"] == "pgvector", res["dense_backend"]
    print(
        "policy search inside the API ran on pgvector; top clause per criterion:",
        [x["retrieved_clauses"][0]["clause_id"] for x in res["criteria"]],
    )
with session_factory(get_engine())() as s:  # a clause the payer dropped, left over from an older edition
    s.merge(PolicyChunk(clause_id="240.4:B.99@v3", service="cpap", policy_id="240.4", path="B.99", text="dropped",
                        context="", embedder="x", version="3"))  # fmt: skip
    s.commit()
    out = _sync_chunks(s)
    s.commit()
    assert "240.4:B.99@v3" in out["removed_keys"], out
    assert s.get(PolicyChunk, "240.4:B.99@v3") is None
print(f"stale policy chunk deleted on sync ({out['removed']} removed)")
srv.cleanup()
print("postgres path verified")
