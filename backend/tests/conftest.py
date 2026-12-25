"""Test setup: everything offline and deterministic.

- fake judge (no network, no API key)
- hash embedder + no reranker (no model download)
- a throwaway SQLite database per test session
"""

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="claimpilot-test-"))
os.environ["CLAIMPILOT_LLM_PROVIDER"] = "fake"
os.environ["CLAIMPILOT_EMBEDDER"] = "hash"
os.environ["CLAIMPILOT_RERANKER"] = "none"
os.environ["CLAIMPILOT_DATABASE_URL"] = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
os.environ.pop("ANTHROPIC_API_KEY", None)  # never call the real API from tests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import json  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def cases():
    return [
        json.loads(line)
        for line in (ROOT / "evals" / "cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.fixture(scope="session")
def case_by_id(cases):
    return {c["case_id"]: c for c in cases}
