# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The local model agent's setup (DB-039), against a stand-in Ollama."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from yardarm import config, localmodel
from yardarm.localmodel import LocalError, Model

GIB = 1024 ** 3


class FakeOllama:
    """Enough of Ollama's API for the setup."""

    def __init__(self) -> None:
        self.listed = [
            {"name": "qwen3:8b", "size": 5 * GIB},
            {"name": "big:70b", "size": 40 * GIB},
            {"name": "plain:3b", "size": 2 * GIB},
            {"name": "yardarm-qwen3-8b", "size": 5 * GIB},
        ]
        self.caps = {"qwen3:8b": ["completion", "tools"],
                     "big:70b": ["completion", "tools"],
                     "plain:3b": ["completion"]}
        self.created: list = []
        self.asked: list = []
        self.answer_status = 200
        self.anthropic = True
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
                    return self._json({"version": "0.40.25"})
                if self.path == "/api/tags":
                    return self._json({"models": outer.listed})
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    return self._json(
                        {"capabilities": outer.caps.get(body["model"], [])})
                if self.path == "/api/create":
                    outer.created.append(body)
                    return self._json({"status": "success"})
                if self.path == "/v1/messages":
                    outer.asked.append((self.headers.get("Authorization"),
                                        body))
                    if not outer.anthropic:
                        return self._json({"error": "not found"}, 404)
                    if outer.answer_status != 200:
                        return self._json(
                            {"error": "timed out waiting for llama runner"},
                            outer.answer_status)
                    return self._json(
                        {"content": [{"type": "text", "text": "ready"}]})
                self._json({"error": "unknown"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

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
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


# -- where Ollama is ----------------------------------------------------------
@pytest.mark.parametrize("host, url", [
    ("", localmodel.DEFAULT_URL),
    ("127.0.0.1:9999", "http://127.0.0.1:9999"),
    ("0.0.0.0", "http://localhost:11434"),
    ("http://box.local/", "http://box.local:11434"),
    ("https://box:8443", "https://box:8443"),
])
def test_ollama_url_follows_ollama_host(monkeypatch, host, url):
    monkeypatch.setenv("OLLAMA_HOST", host)
    assert localmodel.ollama_url() == url


def test_check_running_says_how_to_install_or_start(ollama, monkeypatch):
    assert localmodel.check_running(ollama.url) == "0.40.25"
    dead = "http://127.0.0.1:9"
    monkeypatch.setattr(localmodel, "installed", lambda: True)
    with pytest.raises(LocalError, match="not running.*ollama serve"):
        localmodel.check_running(dead)
    monkeypatch.setattr(localmodel, "installed", lambda: False)
    with pytest.raises(LocalError, match="not installed.*ollama.com/download"):
        localmodel.check_running(dead)


# -- the models ----------------------------------------------------------------
def test_models_are_largest_first_without_the_setups_copies(ollama):
    found = localmodel.models(ollama.url)
    assert [m.name for m in found] == ["big:70b", "qwen3:8b", "plain:3b"]
    assert found[1].capabilities == ["completion", "tools"]
    assert found[1].tools and not found[2].tools
    # A model Ollama says nothing about is not refused.
    assert Model("x").tools


def test_the_recommendation_and_advice_follow_the_memory():
    big, mid, plain = (Model("big", 40 * GIB, ["tools"]),
                       Model("mid", 5 * GIB, ["tools"]),
                       Model("plain", 2 * GIB, ["completion"]))
    found = [big, mid, plain]
    assert localmodel.recommended(found, 16 * GIB) is mid
    assert localmodel.recommended(found, 64 * GIB) is big
    # Nothing fits: the smallest that can call tools.
    assert localmodel.recommended(found, 8 * GIB) is mid
    assert localmodel.recommended([plain], 64 * GIB) is None
    assert localmodel.recommended(found, 0) is big       # memory unknown
    assert "too big" in localmodel.advice(big, 16 * GIB)
    assert "3 to 5 minutes" in localmodel.advice(mid, 16 * GIB)
    assert "16 GB of memory" in localmodel.advice(mid, 16 * GIB)
    assert "depends on the machine" in localmodel.advice(mid, 64 * GIB)
    assert localmodel.gib(16 * GIB) == "16 GB"
    assert localmodel.gib(5 * GIB) == "5.0 GB"
    assert localmodel.memory() > 0


def test_copy_name():
    assert localmodel.copy_name("qwen3:8b") == "yardarm-qwen3-8b"
    assert localmodel.copy_name("hf.co/me/m:Q4_K") == "yardarm-hf.co-me-m-Q4_K"


# -- the whole setup ------------------------------------------------------------
def test_setup_copies_asks_and_writes_the_agent(ollama, claude_on_path):
    outcome = localmodel.setup("qwen3:8b", url=ollama.url)
    assert outcome.copy == "yardarm-qwen3-8b"
    assert outcome.reply == "ready" and outcome.default
    assert ollama.created == [{"model": "yardarm-qwen3-8b",
                               "from": "qwen3:8b", "stream": False,
                               "parameters": {"num_ctx": 65536}}]
    assert ollama.asked[0][1]["model"] == "yardarm-qwen3-8b"
    settings = config.load()
    assert settings.agent == "local"
    argv = settings.profiles["local"].argv(True, {})
    assert f"ANTHROPIC_BASE_URL={ollama.url}" in argv
    assert "ANTHROPIC_AUTH_TOKEN=ollama" in argv
    assert "ANTHROPIC_API_KEY=" in argv
    assert f"API_TIMEOUT_MS={localmodel.REQUEST_MS}" in argv
    at = argv.index("claude")
    assert argv[at:at + 3] == ["claude", "--model", "yardarm-qwen3-8b"]
    assert "acceptEdits" in argv
    # Again with another model, not as the default: one section, replaced.
    config.save_value("agent", "use", "claude")
    localmodel.setup("big:70b", make_default=False, url=ollama.url)
    text = open(config.config_path()).read()
    assert text.count("[agent:local]") == 1
    assert "yardarm-big-70b" in text and "yardarm-qwen3-8b" not in text
    assert config.load().agent == "claude"


@pytest.mark.parametrize("name, change, match", [
    ("plain:3b", None, "cannot call tools"),
    ("missing:1b", None, "ollama pull missing:1b"),
    ("", None, "No model"),
    ("qwen3:8b", "no-api", "no Anthropic-compatible API"),
    ("qwen3:8b", "500", "did not answer.*OLLAMA_LOAD_TIMEOUT"),
])
def test_a_failed_setup_changes_nothing(ollama, claude_on_path, name, change,
                                        match):
    if change == "no-api":
        ollama.anthropic = False
    elif change == "500":
        ollama.answer_status = 500
    before = open(config.ensure_config()).read()
    with pytest.raises(LocalError, match=match):
        localmodel.setup(name, url=ollama.url)
    assert open(config.config_path()).read() == before


def test_setup_needs_claude_and_ollama(ollama, tmp_path, monkeypatch,
                                       claude_on_path):
    monkeypatch.setattr(localmodel, "installed", lambda: True)
    with pytest.raises(LocalError, match="not running"):
        localmodel.setup("qwen3:8b", url="http://127.0.0.1:9")
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    with pytest.raises(LocalError, match="no `claude`"):
        localmodel.setup("qwen3:8b", url=ollama.url)


# -- the command line -------------------------------------------------------------
def test_the_command_line(ollama, monkeypatch, capsys):
    from yardarm import app
    monkeypatch.setenv("OLLAMA_HOST", ollama.url)
    monkeypatch.setattr(localmodel, "memory", lambda: 16 * GIB)
    got = []

    def fake_setup(name, make_default):
        got.append((name, make_default))
        return localmodel.Outcome(name, localmodel.copy_name(name), "ready",
                                  True)

    monkeypatch.setattr(localmodel, "setup", fake_setup)
    assert app.main(["--local-model"]) == 0
    assert got == [("qwen3:8b", True)]          # recommended for 16 GB
    out = capsys.readouterr().out
    assert "3 to 5 minutes" in out
    assert "yardarm-qwen3-8b answered: 'ready'" in out
    assert "OLLAMA_LOAD_TIMEOUT" in out

    def failing(name, make_default):
        raise LocalError("plain:3b cannot call tools.")

    monkeypatch.setattr(localmodel, "setup", failing)
    assert app.main(["--local-model", "plain:3b"]) == 1
    assert "Nothing was changed." in capsys.readouterr().err
    # No model that can call tools at all.
    ollama.listed = [{"name": "plain:3b", "size": GIB}]
    assert app.main(["--local-model"]) == 1
    assert "no model that can call tools" in capsys.readouterr().err
    # Ollama not running.
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9")
    monkeypatch.setattr(localmodel, "installed", lambda: True)
    assert app.main(["--local-model"]) == 1
    assert "not running" in capsys.readouterr().err
    assert os.path.exists(config.config_path())
