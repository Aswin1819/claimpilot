"""All runtime settings in one place, read from environment variables (or backend/.env)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLAIMPILOT_", env_file=".env", extra="ignore")

    # SQLite by default so the app runs with zero infrastructure (no-Docker path).
    # docker-compose sets postgresql+psycopg://... and pgvector is used for dense search.
    database_url: str = f"sqlite:///{(REPO_ROOT / 'backend' / 'claimpilot.db').as_posix()}"
    data_dir: str = str(REPO_ROOT / "data")

    # LLM provider (CLAIMPILOT_LLM_PROVIDER):
    #   "claude_code" - the locally installed Claude Code CLI, headless, on the user's own
    #                   Claude login (subscription). The default for local runs.
    #   "anthropic"   - the Claude API via the anthropic SDK (needs ANTHROPIC_API_KEY).
    #   "fake"        - offline heuristic used by tests and CI.
    #   "auto"        - anthropic if ANTHROPIC_API_KEY is set, else claude_code if the
    #                   `claude` CLI is installed, else fake.
    llm_provider: str = "auto"
    llm_model: str = "claude-sonnet-5-6"  # model for the anthropic provider

    # claude_code provider
    claude_code_model: str = "opus"  # CLI alias; "sonnet" also works
    claude_code_bin: str = ""  # path to the CLI; empty = find `claude` on PATH
    claude_code_effort: str = "low"  # one bounded judgement per call
    claude_code_timeout: int = 240  # seconds per call

    # Retrieval: "fastembed" = local ONNX model (BAAI/bge-small-en-v1.5), downloaded on first use.
    # "hash" = dependency-free hashed n-gram vectors (tests/CI; weaker, but deterministic).
    embedder: str = "fastembed"
    reranker: str = "fastembed"  # "fastembed" cross-encoder or "none"
    clauses_per_criterion: int = 3
    facts_per_criterion: int = 12

    cors_origins: str = "http://localhost:3103"

    # Sign-in (OIDC, DECISIONS.md D22). Access tokens come from Keycloak in docker compose, the dev
    # identity provider without Docker (backend/devidp), or the customer's Okta / Entra ID. The
    # issuer is the browser-facing URL the tokens name; the JWKS URL may differ when the API reaches
    # the provider over another network (compose sets it).
    oidc_issuer: str = "http://localhost:8303/realms/claimpilot"
    oidc_jwks_url: str = ""
    oidc_audience: str = "claimpilot-api"


settings = Settings()
