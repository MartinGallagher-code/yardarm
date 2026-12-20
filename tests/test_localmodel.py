# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The local model setup (DB-029), against a stand-in Ollama and release."""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import socket
import stat
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from yardarm import config, localmodel
from yardarm.localmodel import Choice, SetupError


class FakeOllama:
    """Enough of Ollama's API for the setup, and a release folder."""

    def __init__(self) -> None:
        self.tools = True
        self.pull_error = ""
        self.pulls = 0
        self.created: list = []
        self.asked: list = []
        self.files: dict = {}
        self.up = True
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, body, code=200):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/version":
                    if not outer.up:
                        return self._json({"error": "down"}, 503)
                    return self._json({"version": "9.9.9"})
                name = self.path.rsplit("/", 1)[-1]
                if self.path.startswith("/rel/") and name in outer.files:
                    data = outer.files[name]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers["Content-Length"])))
                if self.path == "/api/pull":
                    outer.pulls += 1
                    self.send_response(200)
                    self.end_headers()
                    if outer.pull_error:
                        lines = [{"status": "pulling manifest"},
                                 {"error": outer.pull_error}]
                    else:
                        lines = [{"status": "pulling manifest"},
                                 {"status": "pulling abc", "digest": "abc",
                                  "total": 2_000_000_000,
                                  "completed": 1_000_000_000},
                                 {"status": "pulling abc", "digest": "abc",
                                  "total": 2_000_000_000,
                                  "completed": 2_000_000_000},
                                 {"status": "success"}]
                    for line in lines:
                        self.wfile.write(json.dumps(line).encode() + b"\n")
                    return
                if self.path == "/api/show":
                    caps = ["completion"] + (["tools"] if outer.tools else [])
                    return self._json({"capabilities": caps})
                if self.path == "/api/create":
                    outer.created.append(body)
                    return self._json({"status": "success"})
                if self.path == "/v1/messages":
                    outer.asked.append(body)
                    return self._json({"content": [{"type": "text",
                                                    "text": "ready"}]})
                self._json({"error": "unknown"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    fake = FakeOllama()
    yield fake
    fake.close()


@pytest.fixture
def claude_on_path(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "claude"
    claude.write_text("#!/bin/sh\nexit 0\n")
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return bin_dir


def _tgz(files: dict) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


# -- choosing -------------------------------------------------------------------
def test_the_recommendation_follows_the_memory():
    assert localmodel.recommended(24.0).tag == "qwen3.5:9b"
    assert localmodel.recommended(32.0).tag == "qwen3-coder:30b"
    assert localmodel.recommended(16.0).tag == "qwen3.5:9b"
    assert localmodel.fits(localmodel.CATALOGUE[-1], 16.0)
    assert localmodel.recommended(128.0).tag == localmodel.CATALOGUE[0].tag
    # Too little for any: the smallest, rather than nothing.
    assert localmodel.recommended(8.0).tag == "qwen3.5:9b"
    assert not localmodel.fits(Choice("big", 30.0, ""), 24.0)
    assert localmodel.fits(Choice("any", 30.0, ""), 0.0)   # unknown memory


def test_names_and_release_files():
    assert localmodel.variant_name("qwen3.5:9b") == "yardarm-qwen3.5-9b"
    assert localmodel.variant_name("devstral") == "yardarm-devstral"
    assert localmodel.variant_name("hf.co/me/m:q4") == "yardarm-m-q4"
    assert localmodel.asset_name("Darwin", "arm64") == "ollama-darwin.tgz"
    assert localmodel.asset_name("Linux", "x86_64") == \
        "ollama-linux-amd64.tar.zst"
    assert localmodel.asset_name("Linux", "aarch64") == \
        "ollama-linux-arm64.tar.zst"
    assert localmodel.asset_name("Windows", "AMD64") == ""
    memory = localmodel.memory_gb()
    assert memory > 0
    # In 2**30-byte GB, as Apple counts: a whole number on a Mac or PC.
    assert abs(memory - round(memory)) < 0.6 or sys.platform != "darwin"


def test_describe():
    assert localmodel.describe("Downloading x", 500_000_000,
                               2_000_000_000) == \
        "Downloading x: 0.5 of 2.0 GB (25%)"
    assert localmodel.describe("Starting Ollama", 0, 0) == "Starting Ollama"


# -- the settings ---------------------------------------------------------------
def test_write_section_replaces_one_section_and_keeps_the_rest():
    path = config.ensure_config()
    before = open(path, encoding="utf-8").read()
    lines = localmodel.profile_lines("http://h:1", "yardarm-m", "o serve")
    assert config.write_section("agent:local", lines)
    once = open(path, encoding="utf-8").read()
    assert once.startswith(before.rstrip("\n"))
    assert once.count("[agent:local]") == 1
    # Again, with another model: still one section, the rest unchanged.
    config.save_value("ui", "scheme", "paper")
    lines = localmodel.profile_lines("http://h:1", "yardarm-n", "o serve")
    assert config.write_section("agent:local", lines)
    twice = open(path, encoding="utf-8").read()
    assert twice.count("[agent:local]") == 1
    assert "yardarm-n" in twice and "yardarm-m" not in twice
    assert "scheme = paper" in twice
    assert "; Colour scheme:" in twice                # comments kept
    settings = config.load()
    profile = settings.profiles["local"]
    assert profile.server == "http://h:1"
    assert profile.serve == "o serve"
    assert profile.output == "claude-stream-json"
    argv = profile.argv(True, {})
    assert argv[0] == "env"
    assert "ANTHROPIC_BASE_URL=http://h:1" in argv
    assert "ANTHROPIC_API_KEY=" in argv
    at = argv.index("claude")
    assert argv[at:at + 3] == ["claude", "--model", "yardarm-n"]
    assert "acceptEdits" in argv


def test_a_section_in_the_middle_is_replaced_in_place(tmp_path):
    path = config.ensure_config()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("[agent]\nuse = claude\n\n[agent:local]\ncommand = old\n"
                     "; old comment\n\n[ui]\nscheme = mono\n")
    assert config.write_section("agent:local", ["[agent:local]",
                                                "command = new"])
    text = open(path, encoding="utf-8").read()
    assert text == ("[agent]\nuse = claude\n\n[agent:local]\ncommand = new"
                    "\n\n[ui]\nscheme = mono\n")


# -- the server ------------------------------------------------------------------
def test_ensure_server_starts_the_serve_command(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    with socket.socket() as probe:               # a port nothing answers on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    assert localmodel.server_version(url) == ""
    pid_file = tmp_path / "pid"
    server = tmp_path / "serve.py"
    server.write_text(
        "import http.server, json, os\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        data = json.dumps({'version': os.environ['OLLAMA_HOST']})"
        ".encode()\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Length', str(len(data)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(data)\n"
        "    def log_message(self, *a): pass\n"
        f"http.server.HTTPServer(('127.0.0.1', {port}), H).serve_forever()\n")
    command = f"{sys.executable} {server}"
    try:
        problem = localmodel.ensure_server(url, command, wait=60)
        log = open(localmodel.server_log(), encoding="utf-8",
                   errors="replace").read()
        assert problem == "", log
        assert localmodel.server_version(url) == f"127.0.0.1:{port}"
        # Answering already: nothing more is started.
        assert localmodel.ensure_server(url, "false") == ""
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), signal.SIGTERM)


def test_ensure_server_says_what_went_wrong(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    url = "http://127.0.0.1:9"
    assert "no serve command" in localmodel.ensure_server(url, "")
    assert "could not start" in localmodel.ensure_server(
        url, str(tmp_path / "missing"))
    problem = localmodel.ensure_server(url, "true", wait=1)
    assert "nothing answered" in problem


def test_the_engine_starts_an_agents_server_before_a_run(engine, settings,
                                                         monkeypatch):
    calls = []
    monkeypatch.setattr(localmodel, "ensure_server",
                        lambda url, cmd: calls.append((url, cmd)) or "boom")
    profile = settings.profiles["stub"]
    profile.server, profile.serve = "http://x:1", "ollama serve"

    class Project:
        logged: list = []

        def log(self, *args):
            self.logged.append(args)

    class Task:
        agent = "stub"
        ticket_id = "T-1"
        project = Project()

    engine._ensure_server(Task())
    assert calls == [("http://x:1", "ollama serve")]
    assert "boom" in Task.project.logged[0][2]
    profile.server = ""
    engine._ensure_server(Task())
    assert len(calls) == 1


# -- downloading Ollama -----------------------------------------------------------
def test_download_ollama_checks_and_unpacks(ollama, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(localmodel, "asset_name", lambda: "ollama-darwin.tgz")
    archive = _tgz({"ollama": b"#!/bin/sh\n", "lib.so": b"x"})
    ollama.files["ollama-darwin.tgz"] = archive
    digest = hashlib.sha256(archive).hexdigest()
    ollama.files["sha256sum.txt"] = (
        f"{'0' * 64}  ./Ollama.dmg\n{digest}  ./ollama-darwin.tgz\n").encode()
    seen = []
    binary = localmodel.download_ollama(
        lambda *a: seen.append(a), releases=ollama.url + "/rel/")
    assert binary == os.path.join(localmodel.own_ollama_dir(), "ollama")
    assert os.stat(binary).st_mode & stat.S_IXUSR
    assert any(what == "Downloading Ollama" for what, _, _ in seen)
    assert localmodel.find_ollama() == binary

    # A file that does not match its checksum installs nothing.
    ollama.files["ollama-darwin.tgz"] = _tgz({"ollama": b"evil"})
    with pytest.raises(SetupError, match="checksum"):
        localmodel.download_ollama(releases=ollama.url + "/rel/")
    assert open(binary, "rb").read() == b"#!/bin/sh\n"


def test_download_refuses_an_unsafe_archive(ollama, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(localmodel, "asset_name", lambda: "ollama-darwin.tgz")
    archive = _tgz({"../escape": b"x"})
    ollama.files["ollama-darwin.tgz"] = archive
    ollama.files["sha256sum.txt"] = (
        f"{hashlib.sha256(archive).hexdigest()}  ollama-darwin.tgz\n").encode()
    with pytest.raises(SetupError, match="unsafe"):
        localmodel.download_ollama(releases=ollama.url + "/rel/")
    assert not (tmp_path / "data" / "yardarm" / "escape").exists()


def test_download_without_a_release_file_says_so(monkeypatch):
    monkeypatch.setattr(localmodel, "asset_name", lambda: "")
    with pytest.raises(SetupError, match="no Ollama download"):
        localmodel.download_ollama()


# -- the whole setup ---------------------------------------------------------------
def test_setup_pulls_makes_asks_and_writes_the_settings(ollama,
                                                        claude_on_path):
    seen = []
    outcome = localmodel.setup("qwen3.5:9b", progress=lambda *a:
                               seen.append(a), url=ollama.url)
    assert outcome.variant == "yardarm-qwen3.5-9b"
    assert outcome.default
    assert ("Downloading qwen3.5:9b", 1_000_000_000, 2_000_000_000) in seen
    assert ollama.created == [{"model": "yardarm-qwen3.5-9b",
                               "from": "qwen3.5:9b",
                               "parameters": {"num_ctx": 65536},
                               "stream": False}]
    assert ollama.asked[0]["model"] == "yardarm-qwen3.5-9b"
    settings = config.load()
    assert settings.agent == "local"
    assert settings.profiles["local"].server == ollama.url
    assert "already running" in outcome.notes[0]


def test_setup_can_leave_the_default_agent_alone(ollama, claude_on_path):
    config.save_value("agent", "use", "claude")
    outcome = localmodel.setup("m", make_default=False, url=ollama.url)
    assert not outcome.default
    settings = config.load()
    assert settings.agent == "claude"
    assert "local" in settings.profiles


@pytest.mark.parametrize("change, match", [
    ("tools", "cannot call tools"),
    ("pull", "could not pull"),
])
def test_a_failed_setup_leaves_the_settings_alone(ollama, claude_on_path,
                                                  change, match):
    if change == "tools":
        ollama.tools = False
    else:
        ollama.pull_error = "file does not exist"
    path = config.ensure_config()
    before = open(path, encoding="utf-8").read()
    with pytest.raises(SetupError, match=match):
        localmodel.setup("m", url=ollama.url)
    assert open(path, encoding="utf-8").read() == before
    assert ollama.created == []


def test_setup_needs_claude_code(ollama, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(SetupError, match="no `claude`"):
        localmodel.setup("m", url=ollama.url)


def test_setup_can_be_cancelled(ollama, claude_on_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(localmodel.Cancelled):
        localmodel.setup("m", url=ollama.url, cancel=cancel)
    assert "local" not in config.load().profiles


def test_setup_downloads_and_starts_ollama_when_none_runs(
        claude_on_path, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(localmodel, "find_ollama", lambda: "")
    monkeypatch.setattr(localmodel, "download_ollama",
                        lambda *a: calls.append("download") or "/o/ollama")
    fake = FakeOllama()
    try:
        fake.up = False

        def start(url, command, wait=60.0):
            calls.append(command)
            fake.up = True
            return FakeProcess(command), ""

        monkeypatch.setattr(localmodel, "start_server", start)
        outcome = localmodel.setup("m", url=fake.url)
    finally:
        fake.close()
    assert calls == ["download", "/o/ollama serve"]
    assert any("downloaded" in note for note in outcome.notes)
    assert config.load().profiles["local"].serve == "/o/ollama serve"


def test_the_command_line_runs_the_setup(monkeypatch, capsys):
    from yardarm import app
    got = []

    def fake_setup(tag, make_default, progress):
        progress("Downloading x", 1, 2)
        progress("Starting Ollama", 0, 0)
        got.append((tag, make_default))
        return localmodel.Outcome("x", "yardarm-x", default=True,
                                  notes=["Ollama 1 started"])

    monkeypatch.setattr(localmodel, "setup", fake_setup)
    assert app.main(["--local-model", "x"]) == 0
    assert got == [("x", True)]
    out = capsys.readouterr()
    assert "Agent 'local' (Claude Code on yardarm-x)" in out.out
    assert "Starting Ollama" in out.err

    def failing(tag, make_default, progress):
        raise SetupError("no luck")

    monkeypatch.setattr(localmodel, "setup", failing)
    assert app.main(["--local-model"]) == 1
    assert "no luck" in capsys.readouterr().err


# -- an Ollama too old for the model (DB-030) ---------------------------------------
TOO_OLD = ("pull model manifest: 412: \nThe model you are attempting to pull "
           "requires a newer version of Ollama.\n")


class FakeProcess:
    def __init__(self, name):
        self.name = name


def test_a_too_old_ollama_the_setup_started_is_replaced(claude_on_path,
                                                        monkeypatch):
    fake = FakeOllama()
    fake.up = False
    fake.pull_error = TOO_OLD
    events = []
    monkeypatch.setattr(localmodel, "find_ollama", lambda: "/old/ollama")

    def start(url, command, wait=60.0):
        events.append(("start", command))
        fake.up = True
        if command.startswith("/new/"):
            fake.pull_error = ""
        return FakeProcess(command), ""

    def stop(process, url, wait=15.0):
        events.append(("stop", process.name))
        fake.up = False

    monkeypatch.setattr(localmodel, "start_server", start)
    monkeypatch.setattr(localmodel, "stop_server", stop)
    monkeypatch.setattr(localmodel, "download_ollama", lambda *a: events.append(
        ("download",)) or "/new/ollama")
    seen = []
    try:
        outcome = localmodel.setup("m", url=fake.url,
                                   progress=lambda *a: seen.append(a[0]))
    finally:
        fake.close()
    assert events == [("start", "/old/ollama serve"),
                      ("stop", "/old/ollama serve"), ("download",),
                      ("start", "/new/ollama serve")]
    assert fake.pulls == 2
    assert any("too old for m" in what for what in seen)
    assert config.load().profiles["local"].serve == "/new/ollama serve"
    assert any("downloaded" in note for note in outcome.notes)


def test_a_too_old_ollama_already_running_is_named(ollama, claude_on_path):
    ollama.pull_error = TOO_OLD
    path = config.ensure_config()
    before = open(path, encoding="utf-8").read()
    with pytest.raises(SetupError) as caught:
        localmodel.setup("m", url=ollama.url)
    message = str(caught.value)
    assert "already running" in message and "9.9.9" in message
    assert "ollama.com/download" in message
    assert not isinstance(caught.value, localmodel.TooOld)
    assert open(path, encoding="utf-8").read() == before


def test_other_pull_errors_are_not_too_old(ollama):
    ollama.pull_error = "file does not exist"
    with pytest.raises(SetupError) as caught:
        localmodel.pull(ollama.url, "m")
    assert not isinstance(caught.value, localmodel.TooOld)
    ollama.pull_error = TOO_OLD
    with pytest.raises(localmodel.TooOld, match="newer version"):
        localmodel.pull(ollama.url, "m")


def test_yardarms_own_ollama_comes_before_the_path(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    on_path = tmp_path / "bin"
    on_path.mkdir()
    (on_path / "ollama").write_text("#!/bin/sh\n")
    (on_path / "ollama").chmod(0o755)
    monkeypatch.setenv("PATH", str(on_path))
    assert localmodel.find_ollama() == str(on_path / "ollama")
    own = tmp_path / "data" / "yardarm" / "ollama"
    own.mkdir(parents=True)
    (own / "ollama").write_text("#!/bin/sh\n")
    (own / "ollama").chmod(0o755)
    assert localmodel.find_ollama() == str(own / "ollama")


def test_start_and_stop_a_real_process(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    url = "http://127.0.0.1:9"
    process, problem = localmodel.start_server(url, "sleep 30", wait=1)
    assert process is None and "nothing answered" in problem
    process, problem = localmodel.start_server(url, "true", wait=5)
    assert process is None
