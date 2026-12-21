# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Running an agent -- codex, Claude Code, or one of your own -- once.

An :class:`AgentRun` starts the command in the project's workspace, sends
the prompt on its standard input, and reads its output line by line as it
comes: each line goes to the run's own log file and to a callback, which
puts it on the project's running log.  The run blocks the thread it is on --
the engine gives every run a thread of its own -- and ends with a
:class:`RunResult`.

**The final message** is what the verdict is read from.  Codex writes it to
the file named by ``-o`` (``{last_message}`` in the command); Claude Code's
``stream-json`` output ends with a ``result`` event that carries it, and so
does the Antigravity CLI's (``agy-stream-json``, which is sent its task as
one JSON message); for any other agent it is the tail of the output.

**Tokens** are read from whatever the agent reports (:class:`UsageMeter`):
Claude Code's ``result`` event, codex's ``turn.completed`` events when it
writes JSON, or its closing "tokens used" line when it writes text.  An
agent that reports nothing costs nothing as far as yardarm can tell.

**Stopping** sends ``SIGTERM`` to the run's whole process group -- the agent
is started in a session of its own, so the shells and test runners it starts
go with it -- and ``SIGKILL`` to whatever is left after a short grace.
"""

from __future__ import annotations

import collections
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, List, Optional

from . import procs

#: How long a stopped run has to end before its group is killed outright.
STOP_GRACE = 5.0
#: How long the output may go on after the agent itself has exited -- held
#: open by something it left running -- before what is left is stopped.
LINGER = 2.0
#: How many lines of output are kept to stand in for a final message.
TAIL_LINES = 200

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


@dataclass
class Usage:
    """The tokens one run used, as the agent reported them.

    ``input`` counts the prompt tokens the model read fresh (with what it
    wrote to a cache), ``cached`` the ones it read back from a cache --
    many, and far cheaper -- and ``output`` what it wrote.  ``tokens``, the
    figure caps are held to, is input and output: what each run really
    adds.  ``usd`` is the agent's own price for the run, when it gives one.
    """

    input: int = 0
    output: int = 0
    cached: int = 0
    usd: float = 0.0
    #: The agent gave only a total (codex's text output): it is here.
    total_only: int = 0

    @property
    def tokens(self) -> int:
        return self.input + self.output + self.total_only

    @property
    def reported(self) -> bool:
        return bool(self.tokens or self.cached or self.usd)

    def to_dict(self) -> dict:
        out: dict = {"in": self.input, "out": self.output,
                     "cached": self.cached, "total": self.tokens}
        if self.usd:
            out["usd"] = round(self.usd, 4)
        return out

    @classmethod
    def from_dict(cls, data) -> "Usage":
        if not isinstance(data, dict):
            return cls()

        def num(key: str) -> int:
            try:
                return max(0, int(data.get(key) or 0))
            except (TypeError, ValueError):
                return 0
        usage = cls(input=num("in"), output=num("out"), cached=num("cached"))
        total = num("total")
        if total > usage.input + usage.output:
            usage.total_only = total - usage.input - usage.output
        try:
            usage.usd = max(0.0, float(data.get("usd") or 0))
        except (TypeError, ValueError):
            usage.usd = 0.0
        return usage

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.input + other.input, self.output + other.output,
                     self.cached + other.cached, self.usd + other.usd,
                     self.total_only + other.total_only)


_TOKENS_USED = re.compile(r"^\s*tokens used\b[:\s]*([\d,]*)\s*$", re.I)
_NUMBER = re.compile(r"^\s*([\d,]+)\s*$")


class UsageMeter:
    """Reads the tokens a run used from its output, line by line."""

    def __init__(self) -> None:
        self.usage = Usage()
        self._turns = Usage()
        self._result: Optional[Usage] = None
        self._text_total = 0
        self._expect_number = False

    @staticmethod
    def _from_counts(counts: dict) -> Usage:
        def num(*keys: str) -> int:
            total = 0
            for key in keys:
                value = counts.get(key)
                if isinstance(value, (int, float)) and value > 0:
                    total += int(value)
            return total
        cached = num("cache_read_input_tokens", "cached_input_tokens")
        fresh = num("input_tokens", "cache_creation_input_tokens")
        if "cached_input_tokens" in counts:      # codex counts them in input
            fresh = max(0, fresh - cached)
        return Usage(input=fresh, output=num("output_tokens"), cached=cached)

    @staticmethod
    def _from_agy(counts: dict) -> Usage:
        """The Antigravity CLI's counts: thinking is billed as output."""
        def num(key: str) -> int:
            value = counts.get(key)
            return int(value) if isinstance(value, (int, float)) \
                and value > 0 else 0
        return Usage(input=num("input_tokens"),
                     output=num("output_tokens") + num("thinking_tokens"),
                     cached=num("cache_read_tokens"))

    def feed(self, raw: str) -> None:
        text = raw.strip()
        if text.startswith("{"):
            try:
                event = json.loads(text)
            except ValueError:
                event = None
            if isinstance(event, dict):
                if event.get("event") == "result" and \
                        isinstance(event.get("result"), dict):
                    counts = event["result"].get("usage")
                    if isinstance(counts, dict):
                        self._result = self._from_agy(counts)
                    return
                kind = event.get("type")
                counts = event.get("usage")
                if kind == "result" and isinstance(counts, dict):
                    self._result = self._from_counts(counts)
                    cost = event.get("total_cost_usd")
                    if isinstance(cost, (int, float)):
                        self._result.usd = float(cost)
                elif kind == "turn.completed" and isinstance(counts, dict):
                    self._turns = self._turns + self._from_counts(counts)
                return
        if self._expect_number:
            self._expect_number = False
            number = _NUMBER.match(text)
            if number:
                self._text_total = int(number.group(1).replace(",", ""))
                return
        match = _TOKENS_USED.match(text)
        if match:
            if match.group(1):
                self._text_total = int(match.group(1).replace(",", ""))
            else:
                self._expect_number = True

    def result(self) -> Usage:
        if self._result is not None:
            return self._result
        if self._turns.reported:
            return self._turns
        return Usage(total_only=self._text_total)


@dataclass
class RunResult:
    """How a run ended."""

    exit_code: Optional[int] = None
    final: str = ""
    tail: str = ""
    cancelled: bool = False
    timed_out: bool = False
    #: The command could not be started at all -- not installed, say.
    missing: bool = False
    error: str = ""
    #: The agent reported a failure of its own (Claude Code's ``is_error``).
    agent_error: bool = False
    #: The tokens it used, as far as it said.
    usage: Usage = field(default_factory=Usage)

    @property
    def ok(self) -> bool:
        return (self.exit_code == 0 and not self.cancelled
                and not self.timed_out and not self.missing
                and not self.agent_error)

    def failure(self) -> str:
        """A sentence on why the run did not succeed."""
        if self.missing:
            return self.error or "the agent command could not be started"
        if self.timed_out:
            return "the run took too long and was stopped"
        if self.cancelled:
            return "the run was stopped"
        if self.agent_error:
            return f"the agent reported an error: {self.final[:300]}"
        if self.exit_code not in (0, None):
            last = [line for line in self.tail.split("\n") if line.strip()]
            hint = f": {last[-1][:300]}" if last else ""
            return f"the agent exited with status {self.exit_code}{hint}"
        return self.error or "the run failed"


def _summarise_input(data) -> str:
    """One line for a Claude Code tool call's input."""
    if not isinstance(data, dict):
        return str(data)[:160]
    for key in ("command", "file_path", "path", "pattern", "url",
                "description", "query", "prompt"):
        if data.get(key):
            return str(data[key]).replace("\n", " ")[:160]
    return json.dumps(data)[:160]


class ClaudeStream:
    """Turns Claude Code's ``stream-json`` events into readable log lines."""

    def __init__(self) -> None:
        self.final = ""
        self.is_error = False
        self.got_result = False

    def lines(self, raw: str) -> List[str]:
        raw = raw.strip()
        if not raw:
            return []
        try:
            event = json.loads(raw)
        except ValueError:
            return [raw]                     # stderr, or anything not JSON
        if not isinstance(event, dict):
            return [raw]
        kind = event.get("type")
        if kind == "system":
            if event.get("subtype") == "init":
                model = event.get("model") or ""
                return [f"session started{f' ({model})' if model else ''}"]
            return []
        if kind in ("assistant", "user"):
            message = event.get("message") or {}
            content = message.get("content") if isinstance(message, dict) \
                else None
            if isinstance(content, str):
                return content.split("\n") if kind == "assistant" else []
            out: List[str] = []
            for block in content or []:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text" and kind == "assistant":
                    out.extend(line for line in
                               str(block.get("text", "")).split("\n"))
                elif btype == "tool_use":
                    out.append(f"-> {block.get('name', 'tool')}: "
                               f"{_summarise_input(block.get('input'))}")
                elif btype == "tool_result":
                    body = block.get("content")
                    if isinstance(body, list):
                        body = " ".join(str(part.get("text", ""))
                                        for part in body
                                        if isinstance(part, dict))
                    first = str(body or "").strip().split("\n")[0][:160]
                    marker = "<- error: " if block.get("is_error") else "<- "
                    if first:
                        out.append(marker + first)
            return out
        if kind == "result":
            self.got_result = True
            self.final = str(event.get("result") or "")
            self.is_error = bool(event.get("is_error"))
            turns = event.get("num_turns")
            cost = event.get("total_cost_usd")
            bits = [str(event.get("subtype") or "done")]
            if turns:
                bits.append(f"{turns} turns")
            if isinstance(cost, (int, float)):
                bits.append(f"${cost:.2f}")
            return [f"result: {', '.join(bits)}"]
        return []


#: The fields an Antigravity CLI step may carry something readable in.
_AGY_TEXT_KEYS = ("text", "content", "message", "summary", "description",
                  "command", "path", "file_path", "query", "title")


def _agy_text(data, depth: int = 0) -> str:
    """The first readable string in an Antigravity CLI event, looked for
    under :data:`_AGY_TEXT_KEYS`; "" for none."""
    if depth > 6:
        return ""
    if isinstance(data, dict):
        for key in _AGY_TEXT_KEYS:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for value in data.values():
            if isinstance(value, (dict, list)):
                found = _agy_text(value, depth + 1)
                if found:
                    return found
    elif isinstance(data, list):
        for value in data:
            found = _agy_text(value, depth + 1)
            if found:
                return found
    return ""


class AgyStream:
    """Turns the Antigravity CLI's ``stream-json`` events (``init``,
    ``step_update``, ``result``) into readable log lines.

    The ``result`` event is what counts: its ``response`` is the final
    message, and a ``status`` other than ``SUCCESS`` is a failure the agent
    reported, its ``error`` the reason.  What a step carries is not set
    down anywhere, so each one is shown by the first readable text in it,
    and the whole event is in the run's log file either way.
    """

    def __init__(self) -> None:
        self.final = ""
        self.is_error = False
        self.got_result = False
        self._last = ""

    def lines(self, raw: str) -> List[str]:
        raw = raw.strip()
        if not raw:
            return []
        try:
            event = json.loads(raw)
        except ValueError:
            return [raw]                     # stderr, or anything not JSON
        if not isinstance(event, dict):
            return [raw]
        kind = event.get("event") or event.get("type")
        if kind == "init":
            model = _agy_text({"text": event.get("model")}) \
                if isinstance(event.get("model"), str) else ""
            return [f"session started{f' ({model})' if model else ''}"]
        if kind == "result":
            result = event.get("result")
            result = result if isinstance(result, dict) else event
            self.got_result = True
            status = str(result.get("status") or "")
            self.is_error = status != "SUCCESS"
            error = str(result.get("error") or "")
            self.final = str(result.get("response") or "") or error
            bits = [status.lower() or "done"]
            turns = result.get("num_turns")
            if turns:
                bits.append(f"{turns} turns")
            if self.is_error and error:
                bits.append(error[:200])
            return [f"result: {', '.join(bits)}"]
        text = _agy_text(event).split("\n")[0][:200]
        if not text or text == self._last:
            return []
        self._last = text
        return [text]


def read_key(path: str) -> str:
    """The API key in ``path``, without spaces or newlines; "" when the
    file is missing, unreadable or empty."""
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as handle:
            return "".join(handle.read().split())
    except (OSError, UnicodeDecodeError):
        return ""


class AgentRun:
    """One run of an agent command.  :meth:`run` blocks until it ends."""

    def __init__(self, argv: List[str], cwd: str, prompt: str, log_path: str,
                 final_path: str = "", on_line: Callable[[str], None] | None
                 = None, timeout: float = 3600.0, output: str = "text",
                 env: dict | None = None, tag: str = "",
                 nice: int = 0, max_processes: int = 0, key_file: str = "",
                 key_env: str = "") -> None:
        self.argv = argv
        self.cwd = cwd
        self.prompt = prompt
        self.log_path = log_path
        self.final_path = final_path
        self.on_line = on_line or (lambda line: None)
        self.timeout = timeout
        self.output = output
        self.env = env
        #: A file holding the agent's API key, put in its environment as
        #: ``key_env`` for the run: never on the command line or in a log.
        self.key_file = key_file
        self.key_env = key_env or "ANTHROPIC_AUTH_TOKEN"
        #: The mark every process of this run carries (see procs).
        self.tag = tag
        #: How much lower than normal the run's priority is.
        self.nice = max(0, min(19, int(nice)))
        #: The yardarm-wide process limit; the run is capped well under the
        #: machine's own (see procs.headroom).  0: no cap.
        self.max_processes = max(0, int(max_processes))
        self.proc: Optional[subprocess.Popen] = None
        self.started = 0.0
        self._cancelled = False
        self._timed_out = False
        self._lock = threading.Lock()
        self._tail: Deque[str] = collections.deque(maxlen=TAIL_LINES)

    # -- control -------------------------------------------------------------
    def cancel(self) -> None:
        """Stop the run: the whole process group, politely then not."""
        with self._lock:
            self._cancelled = True
            proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        self._signal(proc, signal.SIGTERM)

        def finish() -> None:
            deadline = time.monotonic() + STOP_GRACE
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return
                time.sleep(0.05)
            self._signal(proc, signal.SIGKILL)
            self._reap(proc)

        threading.Thread(target=finish, name="yardarm-stop",
                         daemon=True).start()

    def _reap(self, proc: subprocess.Popen) -> None:
        """Stop whatever the run left behind: the rest of its process group,
        and every process anywhere that carries its mark."""
        self._signal(proc, signal.SIGKILL)
        if self.tag:
            procs.stop(self.tag, grace=1.0)

    def _watch(self, proc: subprocess.Popen) -> None:
        """Once the agent has exited, give its output a moment, then stop
        what it left running -- which also ends output something held open."""
        proc.wait()
        time.sleep(LINGER)
        self._reap(proc)

    @staticmethod
    def _signal(proc: subprocess.Popen, sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                pass

    def _on_timeout(self) -> None:
        self._timed_out = True
        self.cancel()

    # -- running -------------------------------------------------------------
    def run(self) -> RunResult:
        os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
        os.makedirs(self.cwd, exist_ok=True)
        if self.final_path:
            try:
                os.remove(self.final_path)
            except OSError:
                pass
        env = dict(os.environ if self.env is None else self.env)
        env.setdefault("NO_COLOR", "1")
        if self.tag:
            env[procs.MARK] = self.tag
        if self.key_file:
            key = read_key(self.key_file)
            if not key:
                # Never start without it: an agent pointed elsewhere could
                # fall back on the person's own sign-in.
                message = f"no API key in {self.key_file}"
                with open(self.log_path, "a", encoding="utf-8") as log:
                    log.write(f"# {message}\n")
                return RunResult(missing=True, error=message)
            env[self.key_env] = key
        argv = list(self.argv)
        if shutil.which(argv[0], path=env.get("PATH")):
            # Only when the agent is there: a missing one must still be
            # reported as missing, not as the wrapper failing to find it.
            limit = procs.user_tasks() + procs.headroom(self.max_processes) \
                if self.max_processes else 0
            argv = procs.wrap(argv, self.nice, limit)
        with open(self.log_path, "a", encoding="utf-8") as log:
            log.write(f"# started {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                      f"# command: {' '.join(self.argv)}\n"
                      f"# directory: {self.cwd}\n")
            log.flush()
            with self._lock:
                if self._cancelled:
                    return RunResult(cancelled=True)
                try:
                    self.proc = subprocess.Popen(
                        argv, cwd=self.cwd, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        start_new_session=True, env=env)
                except (FileNotFoundError, PermissionError) as exc:
                    message = (f"could not start {self.argv[0]!r}: "
                               f"{exc.strerror or exc}")
                    log.write(f"# {message}\n")
                    return RunResult(missing=True, error=message)
                except OSError as exc:
                    log.write(f"# could not start: {exc}\n")
                    return RunResult(missing=True,
                                     error=f"could not start: {exc}")
            self.started = time.monotonic()
            proc = self.proc
            procs.register(self.tag, proc.pid)
            threading.Thread(target=self._feed, args=(proc,),
                             name="yardarm-stdin", daemon=True).start()
            threading.Thread(target=self._watch, args=(proc,),
                             name="yardarm-reap", daemon=True).start()
            timer = threading.Timer(self.timeout, self._on_timeout)
            timer.daemon = True
            timer.start()
            stream: Optional[Any] = None
            if self.output == "claude-stream-json":
                stream = ClaudeStream()
            elif self.output == "agy-stream-json":
                stream = AgyStream()
            meter = UsageMeter()
            try:
                assert proc.stdout is not None
                for raw in iter(proc.stdout.readline, b""):
                    text = strip_ansi(raw.decode("utf-8", "replace")) \
                        .rstrip("\r\n")
                    log.write(text + "\n")
                    log.flush()
                    meter.feed(text)
                    shown = stream.lines(text) if stream else [text]
                    for line in shown:
                        line = line.rstrip()
                        self._tail.append(line)
                        if line.strip():
                            self.on_line(line)
                code = proc.wait()
            finally:
                timer.cancel()
                self._reap(proc)
            log.write(f"# exited {code} at "
                      f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        tail = "\n".join(self._tail)
        result = RunResult(exit_code=code, tail=tail,
                           cancelled=self._cancelled and not self._timed_out,
                           timed_out=self._timed_out,
                           usage=meter.result())
        if stream is not None and stream.got_result:
            result.final = stream.final
            result.agent_error = stream.is_error
        else:
            result.final = self._read_final() or tail
        if self.final_path and result.final:
            try:
                with open(self.final_path, "w", encoding="utf-8") as handle:
                    handle.write(result.final)
            except OSError:
                pass
        return result

    def _feed(self, proc: subprocess.Popen) -> None:
        """Send the prompt, then close standard input so the agent starts."""
        try:
            assert proc.stdin is not None
            prompt = self.prompt
            if self.output == "agy-stream-json":
                # The Antigravity CLI reads its task from standard input
                # only as one stream-json message.
                prompt = json.dumps({"event": "user", "message": {
                    "content": prompt}}) + "\n"
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def _read_final(self) -> str:
        if not self.final_path:
            return ""
        try:
            with open(self.final_path, encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError:
            return ""
