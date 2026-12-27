"""Persistence: requests, recommendations, reviewer decisions, a hash-chained audit log, and
policy chunks (with pgvector embeddings when running on Postgres).

Works on SQLite (no-Docker path, tests) and Postgres + pgvector (docker compose). The only
dialect-specific part is the embedding column and the dense-search query, both isolated here.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, date, datetime
from functools import lru_cache

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    event,
    select,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import settings

EMBED_DIM = 384


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class PriorAuthRequest(Base):
    __tablename__ = "prior_auth_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(64), index=True)
    service: Mapped[str] = mapped_column(String(64))
    request_date: Mapped[date] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(Text, default="")
    submitted_by: Mapped[str] = mapped_column(String(128), default="intake")
    status: Mapped[str] = mapped_column(
        String(32), default="pending_review"
    )  # pending_review | pended | decided | review_failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # standard: decide within 7 calendar days; expedited: within 72 hours (CMS-0057-F timeframes)
    priority: Mapped[str] = mapped_column(String(16), default="standard")
    expedite_reason: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resubmission_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # the planned date of service: picks the policy edition in force (None on older rows = request_date)
    service_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class Recommendation(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("prior_auth_requests.id"), index=True)
    recommendation: Mapped[str] = mapped_column(String(32))  # likely_approve | needs_more_info | likely_deny
    judge: Mapped[str] = mapped_column(String(128))
    result: Mapped[dict] = mapped_column(JSON)  # full criterion-level output, as shown in the UI
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReviewerDecision(Base):
    __tablename__ = "reviewer_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("prior_auth_requests.id"), index=True)
    reviewer: Mapped[str] = mapped_column(String(128))
    decision: Mapped[str] = mapped_column(String(32))  # approve | deny | pend
    overrides_ai: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Append-only. Each row stores the hash of the previous row, so editing or deleting any
    past event breaks the chain and `verify_audit_chain()` reports where."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class PolicyChunk(Base):
    """One clause of one policy edition. `clause_id` holds the chunk key ("240.4:B.5.a@v3"),
    because the same clause id exists in several editions."""

    __tablename__ = "policy_chunks"
    clause_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    service: Mapped[str] = mapped_column(String(64), index=True)
    policy_id: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    context: Mapped[str] = mapped_column(Text)
    embedder: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(16), default="")


def is_postgres(engine: Engine) -> bool:
    return engine.dialect.name == "postgresql"


@lru_cache(maxsize=4)
def get_engine(url: str | None = None) -> Engine:
    url = url or settings.database_url
    kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
    return create_engine(url, **kwargs)


def init_db(engine: Engine | None = None) -> None:
    engine = engine or get_engine()
    if is_postgres(engine):
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    if is_postgres(engine):
        with engine.begin() as conn:  # embedding column added outside the ORM so SQLite needs no pgvector
            conn.execute(text(f"ALTER TABLE policy_chunks ADD COLUMN IF NOT EXISTS embedding vector({EMBED_DIM})"))


# Columns added after the first release. create_all() never alters an existing table, so a
# database made by an older version gets them here (a minimal migration; no Alembic needed yet).
_LATER_COLUMNS = {
    "prior_auth_requests": {
        "priority": "VARCHAR(16) NOT NULL DEFAULT 'standard'",
        "expedite_reason": "TEXT NOT NULL DEFAULT ''",
        "due_at": "TIMESTAMP WITH TIME ZONE",
        "resubmission_of": "INTEGER",
        "service_date": "DATE",
    },
    "policy_chunks": {"version": "VARCHAR(16) NOT NULL DEFAULT ''"},
}


def _add_missing_columns(engine: Engine) -> None:
    from sqlalchemy import inspect

    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _LATER_COLUMNS.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=engine or get_engine(), expire_on_commit=False)


# --------------------------------------------------------------------------- audit log
def _event_hash(prev_hash: str, ts: datetime, actor: str, action: str, request_id, details: dict) -> str:
    payload = json.dumps([prev_hash, ts.isoformat(), actor, action, request_id, details], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


# The audit log is a hash chain, so two writers must never read the same "last hash".
# One lock per process (SQLite, tests) plus a transaction-scoped advisory lock on Postgres
# (several API workers). Both are held from the read of the chain head until the transaction ends.
_AUDIT_LOCK = threading.Lock()
_AUDIT_ADVISORY_KEY = 7_103_001


@event.listens_for(Session, "after_transaction_end")
def _release_audit_lock(session: Session, transaction) -> None:
    if transaction.parent is None and session.info.pop("audit_lock_held", False):
        _AUDIT_LOCK.release()


def _acquire_audit_lock(session: Session) -> None:
    if session.info.get("audit_lock_held"):
        return
    if not _AUDIT_LOCK.acquire(timeout=30):
        raise RuntimeError("timed out waiting for the audit log lock")
    session.info["audit_lock_held"] = True
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _AUDIT_ADVISORY_KEY})


def hold_write_lock(session: Session) -> None:
    """Take the audit-chain lock early, to make a check-then-insert atomic (for example "is there
    already an open request for this patient?" followed by the insert). Released at commit."""
    _acquire_audit_lock(session)


def audit(
    session: Session, actor: str, action: str, request_id: int | None = None, details: dict | None = None
) -> AuditEvent:
    """Append one event to the hash chain. Commit soon after: the chain lock is held until then."""
    details = details or {}
    _acquire_audit_lock(session)
    last = session.execute(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)).scalar_one_or_none()
    prev = last.hash if last else "0" * 64
    ts = utcnow().replace(microsecond=0)
    ev = AuditEvent(
        ts=ts,
        actor=actor,
        action=action,
        request_id=request_id,
        details=details,
        prev_hash=prev,
        hash=_event_hash(prev, ts, actor, action, request_id, details),
    )
    session.add(ev)
    session.flush()
    return ev


def verify_audit_chain(session: Session, pinned_head: str | None = None) -> dict:
    """Walk the chain from the first event. An edited or deleted row breaks it at that point.

    A chain alone cannot show that its newest rows were cut off (the shorter chain is still
    valid), or that someone with database access rewrote every hash. So the result also gives
    `head_hash`: compliance writes it down somewhere the database cannot reach (a ticket, a
    WORM bucket, a signed email). Passing a recorded head back as `pinned_head` checks that the
    chain still contains it.
    """
    prev = "0" * 64
    n = 0
    seen_pin = pinned_head is None
    for ev in session.execute(select(AuditEvent).order_by(AuditEvent.id)).scalars():
        ts = (ev.ts if ev.ts.tzinfo else ev.ts.replace(tzinfo=UTC)).astimezone(
            UTC
        )  # SQLite drops tzinfo; Postgres may return another zone
        expected = _event_hash(prev, ts, ev.actor, ev.action, ev.request_id, ev.details)
        if ev.prev_hash != prev or ev.hash != expected:
            return {"valid": False, "events_checked": n, "broken_at_event_id": ev.id, "head_hash": prev}
        prev, n = ev.hash, n + 1
        seen_pin = seen_pin or ev.hash == pinned_head
    out = {"valid": seen_pin, "events_checked": n, "broken_at_event_id": None, "head_hash": prev}
    if not seen_pin:
        out["problem"] = "the pinned head hash is not in the chain: events were removed or rewritten"
    return out


# --------------------------------------------------------------------------- policy chunks + pgvector
def sync_policy_chunks(session: Session, clauses, vectors, embedder_name: str) -> dict:
    """Make the policy_chunks table match the policy files: upsert every clause of every edition
    (and, on Postgres, its embedding), and delete rows no edition contains any more.

    Without the delete, a clause the payer dropped would stay in the table, and on Postgres the
    dense search (which reads this table) could still rank it. Reviews keep the text of every
    clause they cited in their own result, so deleting a row loses no history.
    Returns {"written": new rows, "removed": stale rows deleted}."""
    engine = session.get_bind()
    existing = {c.clause_id for c in session.execute(select(PolicyChunk)).scalars()}
    keep = {clause.chunk_key for clause in clauses}
    stale = sorted(existing - keep)
    if stale:
        session.execute(delete(PolicyChunk).where(PolicyChunk.clause_id.in_(stale)))
    n = 0
    for clause, vec in zip(clauses, vectors, strict=True):
        row = PolicyChunk(
            clause_id=clause.chunk_key,
            service=clause.service,
            policy_id=clause.policy_id,
            path=clause.path,
            text=clause.text,
            context=clause.context,
            embedder=embedder_name,
            version=clause.version,
        )
        session.merge(row)
        n += clause.chunk_key not in existing
        if is_postgres(engine) and len(vec) == EMBED_DIM:
            session.flush()
            session.execute(
                text("UPDATE policy_chunks SET embedding = CAST(:v AS vector) WHERE clause_id = :id"),
                {"v": "[" + ",".join(f"{x:.6f}" for x in vec) + "]", "id": clause.chunk_key},
            )
    return {"written": n, "removed": len(stale), "removed_keys": stale}


def pg_dense_search(session: Session, query_vec, service: str, k: int, version: str | None = None) -> list[str]:
    """Dense search inside Postgres: cosine distance (<=>) over the pgvector column, within one
    policy edition (default: the edition in force today). Returns plain clause ids."""
    if version is None:
        from .policies import load_policies

        version = str(load_policies()[service].get("document_version", ""))
    rows = session.execute(
        text(
            "SELECT clause_id FROM policy_chunks WHERE service = :s AND version = :ver AND embedding IS NOT NULL "
            "ORDER BY embedding <=> CAST(:v AS vector) LIMIT :k"
        ),
        {"s": service, "ver": version, "v": "[" + ",".join(f"{x:.6f}" for x in query_vec) + "]", "k": k},
    )
    return [r[0].split("@v")[0] for r in rows]
