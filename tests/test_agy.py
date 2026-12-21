# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The Antigravity CLI agent (DB-038), against a stand-in ``agy``.

The stand-in behaves as agy 1.6.1 was seen to: ``login --status`` exits 1
when signed out, and a ``stream-json`` run reads one JSON message from
standard input and ends with a ``result`` event (signed out: status
``ERROR``, "authentication failed or timed out", exit 1).
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from yardarm import agent, agy, config
from yardarm.agy import AgyError

FAKE_AGY = r'''#!{python}
import json, os, sys
state = os.environ["FAKE_AGY_STATE"]
signed_in = os.path.exists(os.path.join(state, "signed-in"))
args = sys.argv[1:]
with open(os.path.join(state, "calls.jsonl"), "a") as log:
    log.write(json.dumps(args) + "\n")
if args[:2] == ["login", "--status"]:
    if signed_in:
        print("Signed in as someone@school.example.edu")
        sys.exit(0)
    print("Error: not signed in; run 'agy login' to sign in", file=sys.stderr)
    sys.exit(1)
if args[:1] == ["models"]:
    print("Fetching available models...")
    if not signed_in:
        print("Error: Please sign in to view available models.")
        sys.exit(0)
    print("Available models:")
    print("  Gemini 3.1 Pro (gemini-3.1-pro)")
    print("  - `gemini-3-flash`")
    print("  claude-sonnet-4-6  Anthropic")
    sys.exit(0)
message = json.loads(sys.stdin.readline())
with open(os.path.join(state, "stdin.json"), "w") as out:
    json.dump(message, out)
def result(status, response="", error="", code=0):
    body = {{"conversation_id": "c1", "status": status, "response": response,
            "duration_seconds": 1, "num_turns": 2,
            "usage": {{"input_tokens": 1200, "output_tokens": 30,
                      "thinking_tokens": 70, "cache_read_tokens": 500,
                      "total_tokens": 1800}}}}
    if error:
        body["error"] = error
    print(json.dumps({{"event": "result", "result": body}}))
    sys.exit(code)
if not signed_in:
    print("Error: authentication required. Run 'agy' to log in, then retry.",
          file=sys.stderr)
    result("ERROR", error="authentication failed or timed out", code=1)
if "--model" in args and args[args.index("--model") + 1] == "no-such":
    result("ERROR", error="unknown model 'no-such'", code=1)
print(json.dumps({{"event": "init", "model": "gemini-3.1-pro"}}))
print(json.dumps({{"event": "step_update", "step": {{"type": "tool",
      "tool_name": "run_command", "args": {{"command": "pytest -q"}}}}}}))
print(json.dumps({{"event": "step_update", "step": {{"type": "tool",
      "tool_name": "run_command", "args": {{"command": "pytest -q"}}}}}}))
result("SUCCESS", response="ready\nVERDICT: PASS")
'''


@pytest.fixture
def fake_agy(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "agy-state"
    state.mkdir()
    script = bin_dir / "agy"
    script.write_text(FAKE_AGY.format(python=sys.executable))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("FAKE_AGY_STATE", str(state))

    class Fake:
        def sign_in(self):
            (state / "signed-in").write_text("")

        def calls(self):
            path = state / "calls.jsonl"
            return [json.loads(line) for line in path.read_text().splitlines()] \
                if path.exists() else []

        def stdin(self):
            return json.loads((state / "stdin.json").read_text())

    return Fake()


def test_signed_out_stops_the_setup_at_once_with_nothing_changed(fake_agy):
    before = open(config.ensure_config()).read()
    with pytest.raises(AgyError, match="not signed in.*agy login"):
        agy.setup("")
    with pytest.raises(AgyError, match="authentication failed"):
        agy.ask("")
    assert agy.models() == []
    assert open(config.config_path()).read() == before


def test_not_installed(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(AgyError, match="no `agy`.*install.sh"):
        agy.check_signed_in()


def test_models_are_read_from_agys_list(fake_agy):
    fake_agy.sign_in()
    assert agy.models() == ["gemini-3.1-pro", "gemini-3-flash",
                            "claude-sonnet-4-6"]


def test_setup_runs_a_task_the_agents_way_and_writes_the_agent(fake_agy):
    fake_agy.sign_in()
    outcome = agy.setup("gemini-3.1-pro")
    assert outcome.reply.startswith("ready") and outcome.default
    check = fake_agy.calls()[-1]
    assert check[:2] == ["--model", "gemini-3.1-pro"]
    assert check[-2:] == ["--mode", "plan"]        # the check changes nothing
    assert fake_agy.stdin()["message"]["content"].startswith("Reply with")
    settings = config.load()
    assert settings.agent == "agy"
    profile = settings.profiles["agy"]
    assert profile.output == "agy-stream-json"
    assert profile.key_file == ""                   # agy keeps its sign-in
    assert profile.argv(False, {})[-2:] == ["--mode", "plan"]
    assert profile.argv(True, {})[-1] == "--dangerously-skip-permissions"
    # Again, agy's own choice of model, not the default: one section.
    agy.setup("", make_default=False)
    text = open(config.config_path()).read()
    assert text.count("[agent:agy]") == 1 and "--model" not in text
    with pytest.raises(AgyError, match="unknown model 'no-such'"):
        agy.setup("no-such")
    assert open(config.config_path()).read() == text


def _run(profile, tmp_path, lines):
    return agent.AgentRun(
        profile.argv(True, {}), str(tmp_path / "work"),
        "Fix the bug.\nThen say VERDICT.", str(tmp_path / "run.log"),
        on_line=lines.append, output=profile.output).run()


def test_a_run_sends_the_task_as_json_and_reads_the_result(fake_agy,
                                                           tmp_path):
    fake_agy.sign_in()
    config.write_section("agent:agy", agy.profile_lines("gemini-3.1-pro"))
    profile = config.load().profiles["agy"]
    lines: list = []
    result = _run(profile, tmp_path, lines)
    assert fake_agy.stdin() == {"event": "user", "message": {
        "content": "Fix the bug.\nThen say VERDICT."}}
    assert result.ok and result.final == "ready\nVERDICT: PASS"
    assert lines == ["session started (gemini-3.1-pro)", "pytest -q",
                     "result: success, 2 turns"]      # a repeat not shown
    assert (result.usage.input, result.usage.output, result.usage.cached) \
        == (1200, 100, 500)


def test_a_signed_out_run_fails_with_agys_reason(fake_agy, tmp_path):
    config.write_section("agent:agy", agy.profile_lines())
    profile = config.load().profiles["agy"]
    result = _run(profile, tmp_path, [])
    assert not result.ok and result.agent_error
    assert "authentication failed" in result.failure()


@pytest.mark.parametrize("raw, shown", [
    ("not json at all", ["not json at all"]),
    ('{"event": "step_update", "step": {"type": "thought"}}', []),
    ('{"event": "step_update", "step": {"content": [{"text": "Reading '
     'the tests\\nmore"}]}}', ["Reading the tests"]),
    ('[1, 2]', ["[1, 2]"]),
])
def test_agy_stream_shows_what_it_can(raw, shown):
    assert agent.AgyStream().lines(raw) == shown


def test_the_command_line(monkeypatch, capsys):
    from yardarm import app
    got = []

    def fake_setup(model, make_default):
        got.append((model, make_default))
        return agy.Outcome(model, "ready", True)

    monkeypatch.setattr(agy, "setup", fake_setup)
    assert app.main(["--agy"]) == 0
    assert app.main(["--agy", "gemini-3.1-pro"]) == 0
    assert got == [("", True), ("gemini-3.1-pro", True)]
    assert "now the default agent" in capsys.readouterr().out

    def failing(model, make_default):
        raise AgyError("agy is not signed in.")

    monkeypatch.setattr(agy, "setup", failing)
    assert app.main(["--agy"]) == 1
    assert "not signed in. Nothing was changed." in capsys.readouterr().err
