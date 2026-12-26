"""LLM clients behind one small interface, so the pipeline never knows which one it has.

  * ClaudeCodeJudge - Claude through the local Claude Code CLI on the user's own login (local default).
  * AnthropicJudge  - Claude via the official `anthropic` SDK, structured output (needs an API key).
  * FakeJudge       - offline heuristic used by tests and CI (no network, no key, deterministic).

Both receive the same already-redacted JudgeInput and both run the PHI guard on the exact text
that would be sent, so the redaction path is exercised in every test run.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from .config import settings

log = logging.getLogger(__name__)

Guard = Callable[[str], None]
"""The PHI guard: raises PHILeakError if the text it is given still holds a patient identifier."""


class LLMError(RuntimeError):
    """The model could not be reached or gave no usable answer (login expired, CLI missing...)."""


Status = Literal["met", "not_met", "insufficient"]


@dataclass
class JudgeInput:
    criterion_id: str
    question: str  # the criterion, phrased as a yes/no question
    guidance: str  # how to decide; what counts as evidence
    clauses: list[dict]  # [{"id": "C1", "label": "NCD 240.4 §B.5.a", "text": ...}]
    facts: list[dict]  # [{"id": "E3", "text": ..., "when": "day -42"}]  (redacted)
    extra: dict = field(default_factory=dict)


class Verdict(BaseModel):
    status: Status = Field(description="met, not_met, or insufficient when the evidence provided cannot settle it")
    evidence_ids: list[str] = Field(default_factory=list, description="ids (E#) of the facts that support the status")
    clause_ids: list[str] = Field(
        default_factory=list, description="ids (C#) of the policy clauses the decision rests on"
    )
    rationale: str = Field(description="one or two sentences; quote values exactly as they appear in the facts")


class Judge(Protocol):
    name: str

    def judge(self, inp: JudgeInput, guard: Guard) -> Verdict: ...


SYSTEM_PROMPT = """You check one prior-authorization criterion against a Medicare coverage policy and a patient's record.

Rules:
- Decide ONLY from the facts and clauses given. Do not use outside medical knowledge to fill gaps.
- status "met": a fact explicitly satisfies the criterion. "not_met": a fact explicitly contradicts it
  (e.g. a measured value outside the threshold). "insufficient": the facts neither confirm nor refute it.
  Absence of documentation is "insufficient", not "not_met".
- Cite every fact you rely on by its id (E#) and the policy clause(s) by id (C#). Cite only ids that appear below.
- When status is "met" or "not_met" you must cite at least one fact and one clause.
- In the rationale, copy numbers exactly as written in the facts. Keep it to two sentences.
- Patient identifiers have been removed; dates are given as days relative to the request date."""


def render_prompt(inp: JudgeInput) -> str:
    clauses = "\n".join(f"[{c['id']}] ({c['label']}) {c['text']}" for c in inp.clauses)
    facts = "\n".join(f"[{f['id']}] ({f['when']}) {f['text']}" for f in inp.facts) or "(no facts retrieved)"
    return (
        f"CRITERION: {inp.question}\nHOW TO DECIDE: {inp.guidance}\n\n"
        f"POLICY CLAUSES:\n{clauses}\n\nPATIENT FACTS:\n{facts}\n\n"
        "Return the verdict as JSON."
    )


class AnthropicJudge:
    """Claude with structured output (`messages.parse` + a Pydantic schema)."""

    def __init__(self, model: str | None = None):
        import anthropic

        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.model = model or settings.llm_model
        self.name = f"anthropic:{self.model}"

    def judge(self, inp: JudgeInput, guard: Guard) -> Verdict:
        import anthropic

        prompt = render_prompt(inp)
        guard(SYSTEM_PROMPT + prompt)  # PHI guard on the exact outgoing text
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=2000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_format=Verdict,
                output_config={"effort": "low"},  # one bounded judgement; low effort keeps cost/latency down
            )
        except anthropic.APIError as e:
            log.warning("anthropic API error: %s", e)
            raise LLMError(f"anthropic: the API call failed ({type(e).__name__})") from e
        if response.stop_reason != "end_turn" or response.parsed_output is None:
            # refusal, schema failure or truncation: abstain rather than guess
            return Verdict(
                status="insufficient", rationale=f"model returned no usable verdict ({response.stop_reason})"
            )
        return response.parsed_output


# --------------------------------------------------------------------------- claude code CLI
JSON_INSTRUCTIONS = (
    "\n\nAnswer with ONLY one JSON object and nothing else (no prose, no code fence), exactly this shape:\n"
    '{"status": "met" | "not_met" | "insufficient", "evidence_ids": ["E1"], "clause_ids": ["C1"], '
    '"rationale": "one or two sentences"}'
)


def find_claude_cli() -> str | None:
    import shutil

    return settings.claude_code_bin or shutil.which("claude")


def parse_verdict_text(text: str) -> Verdict:
    """Pull the JSON object out of the model's text and validate it against Verdict."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the model's answer")
    return Verdict.model_validate_json(text[start : end + 1])


class ClaudeCodeJudge:
    """Claude through the locally installed Claude Code CLI, on the user's own Claude login.

    One headless call per criterion:
        claude -p --output-format json --model opus --max-turns 1 --tools ""
               --system-prompt-file <rules> --no-session-persistence
    The user prompt goes in on stdin. No tools, no MCP servers, no session saved, and it runs in
    an empty temp folder so no project CLAUDE.md is picked up. The PHI guard runs on the exact
    text first, as for the API judge. ANTHROPIC_API_KEY and CLAUDECODE are removed from the
    child's environment so it can only use the subscription login and is not refused as a nested
    session. JSON is requested in the prompt, validated against Verdict, and retried once.
    """

    def __init__(self, model: str | None = None, cli: str | None = None, runner=None):
        self.model = model or settings.claude_code_model
        self.cli = cli or find_claude_cli()
        if not self.cli:
            raise LLMError(
                "claude_code provider: the `claude` CLI was not found on PATH "
                "(install Claude Code, or set CLAIMPILOT_CLAUDE_CODE_BIN)"
            )
        self.name = f"claude_code:{self.model}"
        self._run = runner or self._run_cli
        self.calls = 0

    @staticmethod
    def child_env() -> dict:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
        }
        return env  # CLAUDE_CODE_OAUTH_TOKEN, if set, passes through unchanged

    def command(self, system_file: str) -> list[str]:
        return [
            self.cli,
            "-p",
            "--output-format",
            "json",
            "--model",
            self.model,
            "--max-turns",
            "1",
            "--tools",
            "",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--effort",
            settings.claude_code_effort,
            "--system-prompt-file",
            system_file,
        ]

    @staticmethod
    def workdir():
        """An empty folder for one CLI call. On Windows the CLI's own child processes can still
        hold the folder open for a moment after it exits, and deleting it then fails with
        WinError 32. That must not turn a good answer into a failed review, so cleanup errors are
        ignored (the OS clears the temp folder later)."""
        import tempfile

        return tempfile.TemporaryDirectory(prefix="claimpilot-judge-", ignore_cleanup_errors=True)

    def _run_cli(self, prompt: str) -> dict:
        import subprocess

        with self.workdir() as tmp:
            system_file = os.path.join(tmp, "system.txt")
            with open(system_file, "w", encoding="utf-8") as fh:
                fh.write(SYSTEM_PROMPT)
            try:
                proc = subprocess.run(
                    self.command(system_file),
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    cwd=tmp,
                    env=self.child_env(),
                    timeout=settings.claude_code_timeout,
                )
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"claude_code: no answer within {settings.claude_code_timeout}s") from e
            except OSError as e:  # CLI path missing or not executable
                raise LLMError(f"claude_code: could not start the CLI ({type(e).__name__})") from e
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            # stderr can hold local paths or account details: log it, don't return it to the client
            log.warning(
                "claude CLI exited %s without JSON: %s", proc.returncode, (proc.stderr or proc.stdout or "")[:500]
            )
            raise LLMError(f"claude_code: the CLI exited {proc.returncode} without JSON output (see server log)") from e

    def _ask(self, prompt: str) -> str:
        self.calls += 1
        out = self._run(prompt)
        if out.get("is_error"):
            msg = str(out.get("result") or out.get("subtype") or "unknown error")
            log.warning("claude CLI reported an error: %s", msg[:500])
            if re.search(r"login|auth|expired|401|credential", msg, re.I):
                raise LLMError("claude_code: the Claude login is not valid (run `claude` and sign in again)")
            if re.search(r"rate|limit|429|overloaded|usage", msg, re.I):
                raise LLMError("claude_code: rate or usage limit reached; try again later")
            raise LLMError("claude_code: the CLI reported an error (see server log)")
        return str(out.get("result") or "")

    def judge(self, inp: JudgeInput, guard: Guard) -> Verdict:
        prompt = render_prompt(inp) + JSON_INSTRUCTIONS
        guard(SYSTEM_PROMPT + prompt)  # PHI guard on the exact outgoing text, before any call
        text = self._ask(prompt)
        try:
            return parse_verdict_text(text)
        except ValueError as first:  # pydantic ValidationError is a ValueError
            retry = (
                prompt + "\n\nYour previous answer was not valid JSON for this shape "
                f"({str(first).splitlines()[0][:120]}). Reply with the JSON object only."
            )
            guard(SYSTEM_PROMPT + retry)
            try:
                return parse_verdict_text(self._ask(retry))
            except ValueError:
                return Verdict(status="insufficient", rationale="model returned no valid JSON verdict after one retry")


# --------------------------------------------------------------------------- fake
NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)")


class FakeJudge:
    """A deliberately simple, deterministic stand-in for Claude.

    It reads the same redacted input and applies generic heuristics:
      * if the criterion carries a numeric check (metric keyword + comparison + threshold), find the
        most recent fact mentioning the metric and compare;
      * otherwise, "met" when some fact contains one of the criterion's evidence keywords;
      * else "insufficient".
    It is NOT a model of clinical judgement. Its eval numbers measure the pipeline (retrieval,
    redaction, citation plumbing), and they are reported separately from real-model numbers.
    """

    name = "fake:heuristic-v1"

    def judge(self, inp: JudgeInput, guard: Guard) -> Verdict:
        guard(SYSTEM_PROMPT + render_prompt(inp))
        clause_ids = [inp.clauses[0]["id"]] if inp.clauses else []
        check = inp.extra.get("numeric_check")
        if check:
            facts = [f for f in inp.facts if any(k.lower() in f["text"].lower() for k in check["keywords"])]
            facts.sort(key=lambda f: _day(f["when"]), reverse=True)  # most recent first
            if facts:
                f = facts[0]
                nums = NUM_RE.findall(f["text"].split(":")[-1])
                if nums:
                    v = float(nums[0])
                    ok = _compare(v, check["op"], check["value"])
                    status: Status = "met" if ok else ("not_met" if check.get("refutable", True) else "insufficient")
                    return Verdict(
                        status=status,
                        evidence_ids=[f["id"]],
                        clause_ids=clause_ids,
                        rationale=f"Most recent value is {nums[0]}, threshold {check['op']} {check['value']}.",
                    )
            return Verdict(status="insufficient", rationale="No measurement found for this criterion.")
        keywords = [k.lower() for k in inp.extra.get("keywords", [])]
        hits = [f for f in inp.facts if any(k in f["text"].lower() for k in keywords)]
        if hits:
            return Verdict(
                status="met",
                evidence_ids=[hits[0]["id"]],
                clause_ids=clause_ids,
                rationale=f"Record contains: {hits[0]['text']}.",
            )
        return Verdict(status="insufficient", rationale="No supporting documentation found in the retrieved facts.")


def _day(when: str) -> int:
    m = re.search(r"day ([+-]\d+)", when)
    return int(m.group(1)) if m else (0 if when == "request day" else -(10**6))


def _compare(v: float, op: str, t: float | list) -> bool:
    if op == ">=":
        return v >= t
    if op == "<=":
        return v <= t
    if op == "between":
        return t[0] <= v <= t[1]
    raise ValueError(op)


def get_judge(provider: str | None = None) -> Judge:
    provider = provider or settings.llm_provider
    if provider == "auto":
        if os.environ.get("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif find_claude_cli():
            provider = "claude_code"
        else:
            provider = "fake"
    if provider == "anthropic":
        return AnthropicJudge()
    if provider == "claude_code":
        return ClaudeCodeJudge()
    if provider == "fake":
        return FakeJudge()
    raise ValueError(f"unknown llm provider {provider!r}")


def verdict_json(v: Verdict) -> str:
    return json.dumps(v.model_dump())
