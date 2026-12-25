"""The claude_code provider, tested with a stand-in for the CLI (no process is started, no login needed)."""

import json
from datetime import date

import pytest

from claimpilot import llm
from claimpilot.engine import review
from claimpilot.llm import ClaudeCodeJudge, JudgeInput, LLMError, parse_verdict_text
from claimpilot.redaction import PHILeakError

GOOD = {"status": "met", "evidence_ids": ["E1"], "clause_ids": ["C1"], "rationale": "BMI 41.2 is at least 35."}


def cli_reply(result, is_error=False):
    return {"type": "result", "subtype": "success", "is_error": is_error, "result": result}


class FakeCLI:
    """Records each prompt and plays back canned CLI outputs in order."""

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]


def judge_with(*outputs):
    cli = FakeCLI(*outputs)
    return ClaudeCodeJudge(model="opus", cli="claude", runner=cli), cli


INP = JudgeInput(
    "bar.bmi",
    "Is BMI 35 or more?",
    "Use the latest BMI.",
    [{"id": "C1", "label": "NCD 100.1 §B.1", "text": "BMI >= 35"}],
    [{"id": "E1", "when": "day -3", "text": "BMI: 41.2 kg/m2"}],
)


def no_guard(_text):
    return None


def test_parses_plain_fenced_and_wrapped_json():
    assert parse_verdict_text(json.dumps(GOOD)).status == "met"
    assert parse_verdict_text("```json\n" + json.dumps(GOOD) + "\n```").evidence_ids == ["E1"]
    assert parse_verdict_text("Here you go: " + json.dumps(GOOD) + " Done.").clause_ids == ["C1"]
    with pytest.raises(ValueError):
        parse_verdict_text('{"status": "probably"}')


def test_valid_answer_is_one_call():
    j, cli = judge_with(cli_reply(json.dumps(GOOD)))
    v = j.judge(INP, no_guard)
    assert v.status == "met" and v.evidence_ids == ["E1"] and j.calls == 1
    assert "PATIENT FACTS" in cli.prompts[0] and "ONLY one JSON object" in cli.prompts[0]


def test_invalid_json_is_retried_once():
    j, cli = judge_with(cli_reply("I think it is met."), cli_reply(json.dumps(GOOD)))
    assert j.judge(INP, no_guard).status == "met"
    assert j.calls == 2 and "not valid JSON" in cli.prompts[1]


def test_two_invalid_answers_abstain():
    j, _ = judge_with(cli_reply("nope"), cli_reply('{"status": "maybe"}'))
    v = j.judge(INP, no_guard)
    assert v.status == "insufficient" and j.calls == 2


def test_is_error_is_a_clear_failure():
    j, _ = judge_with(cli_reply("OAuth token has expired. Please run /login", is_error=True))
    with pytest.raises(LLMError, match="sign in again"):
        j.judge(INP, no_guard)


def test_phi_guard_runs_before_the_cli():
    j, cli = judge_with(cli_reply(json.dumps(GOOD)))

    def guard(_text):
        raise PHILeakError("leak")

    with pytest.raises(PHILeakError):
        j.judge(INP, guard)
    assert cli.prompts == []  # nothing was sent


def test_child_env_drops_api_key_and_nesting_guard(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-test-value")
    env = ClaudeCodeJudge.child_env()
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDECODE" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-test-value"


def test_command_is_headless_single_turn_without_tools():
    j, _ = judge_with(cli_reply("{}"))
    cmd = j.command("system.txt")
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--max-turns") + 1] == "1"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "opus"
    assert "--bare" not in cmd  # --bare ignores the OAuth login


def test_auto_prefers_claude_code_when_the_cli_exists(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(llm, "find_claude_cli", lambda: "claude")
    assert llm.get_judge("auto").name == "claude_code:opus"
    monkeypatch.setattr(llm, "find_claude_cli", lambda: None)
    assert llm.get_judge("auto").name.startswith("fake")


def test_full_review_sends_only_redacted_text(case_by_id):
    case = case_by_id["case-022"]
    j, cli = judge_with(
        cli_reply(
            json.dumps({"status": "insufficient", "evidence_ids": [], "clause_ids": [], "rationale": "Not enough."})
        )
    )
    out = review(case["patient_id"], case["service"], date.fromisoformat(case["request_date"]), judge=j)
    assert out["judge"] == "claude_code:opus" and len(cli.prompts) == len(out["criteria"])
    sent = "\n".join(cli.prompts)
    assert case["patient_id"] not in sent and case["request_date"] not in sent
