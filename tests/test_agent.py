# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Running an agent command: output, the final message, stopping it."""

from __future__ import annotations

import json
import sys
import threading
import time

from yardarm.agent import AgentRun, ClaudeStream, RunResult, strip_ansi


def python(code: str) -> list:
    return [sys.executable, "-c", code]


def run(tmp_path, argv, prompt="the prompt", **kwargs):
    lines: list = []
    agent = AgentRun(argv, str(tmp_path / "work"), prompt,
                     str(tmp_path / "runs" / "01.log"),
                     final_path=str(tmp_path / "runs" / "01.result.md"),
                     on_line=lines.append, **kwargs)
    return agent, agent.run(), lines


def test_output_is_logged_and_the_prompt_arrives(tmp_path):
    _, result, lines = run(tmp_path, python(
        "import sys; data = sys.stdin.read(); "
        "print('\\x1b[1mgot\\x1b[0m', data); print('done')"))
    assert result.ok
    assert result.exit_code == 0
    assert lines == ["got the prompt", "done"]
    log = (tmp_path / "runs" / "01.log").read_text()
    assert "# command:" in log and "got the prompt" in log
    assert "# exited 0" in log
    # With no -o file, the final message is the end of the output.
    assert result.final.endswith("done")
    assert (tmp_path / "runs" / "01.result.md").read_text() == result.final


def test_the_last_message_file_wins(tmp_path):
    target = tmp_path / "runs" / "01.result.md"
    target.parent.mkdir(parents=True)
    target.write_text("stale")
    _, result, _ = run(tmp_path, python(
        f"open({str(target)!r}, 'w').write('final answer'); print('noise')"))
    assert result.final == "final answer"


def test_a_failing_command(tmp_path):
    _, result, _ = run(tmp_path, python(
        "import sys; print('it broke'); sys.exit(4)"))
    assert not result.ok
    assert result.exit_code == 4
    assert "status 4: it broke" in result.failure()


def test_a_missing_command(tmp_path):
    _, result, _ = run(tmp_path, ["yardarm-no-such-program"])
    assert result.missing
    assert "could not start" in result.failure()


def test_cancel_stops_the_whole_group(tmp_path):
    agent = AgentRun(python(
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', 'import time; "
        "time.sleep(60)']); print('started', flush=True); time.sleep(60)"),
        str(tmp_path), "", str(tmp_path / "x.log"))
    holder: dict = {}
    thread = threading.Thread(target=lambda: holder.update(r=agent.run()))
    thread.start()
    deadline = time.monotonic() + 10
    while agent.proc is None and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.3)
    agent.cancel()
    thread.join(timeout=10)
    assert not thread.is_alive()
    result = holder["r"]
    assert result.cancelled and not result.ok
    assert result.failure() == "the run was stopped"


def test_cancel_before_it_starts(tmp_path):
    agent = AgentRun(python("print(1)"), str(tmp_path), "",
                     str(tmp_path / "x.log"))
    agent.cancel()
    assert agent.run().cancelled


def test_a_run_that_takes_too_long(tmp_path):
    _, result, _ = run(tmp_path, python("import time; time.sleep(30)"),
                       timeout=0.3)
    assert result.timed_out and not result.cancelled
    assert "too long" in result.failure()


def test_claude_stream_json(tmp_path):
    events = [
        {"type": "system", "subtype": "init", "model": "some-model"},
        {"type": "system", "subtype": "other"},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Looking at the code."},
            {"type": "tool_use", "name": "Bash",
             "input": {"command": "pytest -q"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "3 passed\nmore"}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True,
             "content": [{"type": "text", "text": "no such file"}]}]}},
        {"type": "result", "subtype": "success", "result":
         "All done.\nYARDARM-RESULT: DONE", "is_error": False,
         "num_turns": 4, "total_cost_usd": 0.1234},
    ]
    code = "import sys\n" + "".join(
        f"print({json.dumps(json.dumps(e))})\n" for e in events) + \
        "print('not json at all')\n"
    _, result, lines = run(tmp_path, python(code),
                           output="claude-stream-json")
    assert result.ok
    assert result.final == "All done.\nYARDARM-RESULT: DONE"
    assert lines == ["session started (some-model)", "Looking at the code.",
                     "-> Bash: pytest -q", "<- 3 passed",
                     "<- error: no such file",
                     "result: success, 4 turns, $0.12", "not json at all"]


def test_claude_reporting_an_error(tmp_path):
    event = {"type": "result", "subtype": "error_max_turns",
             "result": "ran out", "is_error": True}
    _, result, _ = run(tmp_path, python(f"print({json.dumps(json.dumps(event))})"),
                       output="claude-stream-json")
    assert result.agent_error and not result.ok
    assert "reported an error: ran out" in result.failure()


def test_claude_stream_odd_events():
    stream = ClaudeStream()
    assert stream.lines("") == []
    assert stream.lines("[1, 2]") == ["[1, 2]"]
    assert stream.lines(json.dumps({"type": "assistant",
                                    "message": {"content": "a\nb"}})) == \
        ["a", "b"]
    assert stream.lines(json.dumps({"type": "user",
                                    "message": {"content": "x"}})) == []
    assert stream.lines(json.dumps({"type": "assistant", "message": {
        "content": ["junk", {"type": "tool_use", "name": "Edit",
                             "input": {"weird": 1}}]}})) == \
        ['-> Edit: {"weird": 1}']
    assert stream.lines(json.dumps({"type": "unknown"})) == []
    assert not stream.got_result


def test_run_result_wording():
    assert RunResult(exit_code=0).ok
    assert RunResult().failure() == "the run failed"
    assert RunResult(error="odd").failure() == "odd"


def test_strip_ansi():
    assert strip_ansi("\x1b[31mred\x1b[0m \x1b]0;title\x07x") == "red x"


def test_tokens_are_read_from_what_each_agent_reports():
    from yardarm.agent import Usage, UsageMeter
    # Claude Code: its result event, with the cache counted apart.
    meter = UsageMeter()
    meter.feed('{"type": "assistant", "message": {"usage": '
               '{"input_tokens": 99999}}}')
    meter.feed('{"type": "result", "usage": {"input_tokens": 10, '
               '"cache_creation_input_tokens": 100, '
               '"cache_read_input_tokens": 5000, "output_tokens": 50}, '
               '"total_cost_usd": 0.12}')
    usage = meter.result()
    assert (usage.input, usage.output, usage.cached, usage.tokens) == \
        (110, 50, 5000, 160)
    assert usage.usd == 0.12
    # codex --json: every turn, its cached input taken out of the input.
    meter = UsageMeter()
    for _ in range(2):
        meter.feed('{"type": "turn.completed", "usage": {"input_tokens": '
                   '1000, "cached_input_tokens": 800, "output_tokens": 20}}')
    assert meter.result() == Usage(input=400, output=40, cached=1600)
    # codex's text: "tokens used", the number on its own line after.
    meter = UsageMeter()
    for line in ("All done.", "tokens used", "12,345"):
        meter.feed(line)
    assert meter.result().tokens == 12345
    # Nothing said, nothing counted; and the record round-trips.
    assert not UsageMeter().result().reported
    assert Usage.from_dict(usage.to_dict()) == usage


# -- an agent's API key from a file (DB-032) ---------------------------------
def test_the_key_file_goes_in_the_environment_never_the_log(tmp_path):
    (tmp_path / "work").mkdir()
    key = tmp_path / "key"
    key.write_text("  sk-secret-123 \n")
    _, result, lines = run(tmp_path, python(
        f"import os; print('got', os.environ['MY_KEY'] == "
        f"open({str(key)!r}).read().strip())"),
        key_file=str(key), key_env="MY_KEY")
    assert result.exit_code == 0
    assert "got True" in lines
    log = (tmp_path / "runs" / "01.log").read_text()
    assert "sk-secret" not in log
    # The default variable is Claude Code's bearer token.
    _, result, lines = run(tmp_path, python(
        "import os; print(len(os.environ.get('ANTHROPIC_AUTH_TOKEN', '')))"),
        key_file=str(key))
    assert str(len("sk-secret-123")) in lines


def test_no_key_means_no_run(tmp_path):
    (tmp_path / "work").mkdir()
    marker = tmp_path / "ran"
    for key_file in (tmp_path / "missing", tmp_path / "empty"):
        if key_file.name == "empty":
            key_file.write_text("\n")
        _, result, _ = run(tmp_path, python(
            f"open({str(marker)!r}, 'w').write('x')"), key_file=str(key_file))
        assert result.missing
        assert result.error == f"no API key in {key_file}"
        assert not marker.exists()
