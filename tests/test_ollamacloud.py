# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The Ollama cloud agent's setup (DB-032), against a stand-in cloud."""

from __future__ import annotations

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from yardarm import config, ollamacloud
from yardarm.ollamacloud import CloudError

GOOD_KEY = "sk-good"


class FakeCloud:
    def __init__(self) -> None:
        self.asked: list = []
        self.names = ["glm-5.3", ollamacloud.DEFAULT_MODEL, "gpt-oss:20b"]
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
                if self.path == "/api/tags":
                    return self._json({"models": [
                        {"name": n} for n in outer.names]})
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers["Content-Length"])))
                outer.asked.append((self.headers.get("Authorization"), body))
                if self.headers.get("Authorization") != f"Bearer {GOOD_KEY}":
                    return self._json({"error": "unauthorized"}, 401)
                if body["model"] not in outer.names:
                    return self._json({"error": {"message":
                                                 "model not found"}}, 404)
                self._json({"content": [{"type": "text", "text": "ready"}]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def cloud():
    fake = FakeCloud()
    yield fake
    fake.close()


@pytest.fixture
def claude_on_path(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


def test_the_models_come_with_the_default_first(cloud):
    names = ollamacloud.models(cloud.url)
    assert names[0] == ollamacloud.DEFAULT_MODEL
    assert set(names) == set(cloud.names)
    cloud.close()
    with pytest.raises(CloudError, match="list of cloud models"):
        ollamacloud.models(cloud.url)


def test_setup_checks_saves_the_key_and_writes_the_agent(cloud,
                                                         claude_on_path):
    outcome = ollamacloud.setup("glm-5.3", f"  {GOOD_KEY}\n", url=cloud.url)
    assert outcome.reply == "ready" and outcome.default
    assert cloud.asked[0][0] == f"Bearer {GOOD_KEY}"
    path = ollamacloud.key_path()
    assert open(path).read() == GOOD_KEY + "\n"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert ollamacloud.saved_key() == GOOD_KEY
    settings = config.load()
    assert settings.agent == "ollama-cloud"
    profile = settings.profiles["ollama-cloud"]
    assert profile.key_file == path
    assert profile.key_env == "ANTHROPIC_AUTH_TOKEN"
    argv = profile.argv(True, {})
    assert f"ANTHROPIC_BASE_URL={cloud.url}" in argv
    assert "ANTHROPIC_API_KEY=" in argv
    at = argv.index("claude")
    assert argv[at:at + 3] == ["claude", "--model", "glm-5.3"]
    text = open(config.config_path()).read()
    assert GOOD_KEY not in text                 # never in the settings
    # Again with another model: one section, replaced.
    ollamacloud.setup("gpt-oss:20b", GOOD_KEY, make_default=False,
                      url=cloud.url)
    text = open(config.config_path()).read()
    assert text.count("[agent:ollama-cloud]") == 1
    assert "--model gpt-oss:20b" in text and "glm-5.3" not in text


@pytest.mark.parametrize("model, key, match", [
    ("glm-5.3", "sk-bad", "refused the key"),
    ("no-such", GOOD_KEY, "no model 'no-such'"),
    ("glm-5.3", "  ", "No API key"),
    ("", GOOD_KEY, "No model"),
])
def test_a_failed_check_changes_nothing(cloud, claude_on_path, model, key,
                                        match):
    before = open(config.ensure_config()).read()
    with pytest.raises(CloudError, match=match):
        ollamacloud.setup(model, key, url=cloud.url)
    assert open(config.config_path()).read() == before
    assert not os.path.exists(ollamacloud.key_path())


def test_setup_needs_claude_code(cloud, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(CloudError, match="no `claude`"):
        ollamacloud.setup("glm-5.3", GOOD_KEY, url=cloud.url)


def test_clean_key_and_clipboard(monkeypatch, tmp_path):
    assert ollamacloud.clean_key(" ab\ncd \r\n") == "abcd"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "pbpaste").write_text("#!/bin/sh\necho ' sk-clip '\n")
    (bin_dir / "pbpaste").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert ollamacloud.clean_key(ollamacloud.clipboard()) == "sk-clip"
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    assert ollamacloud.clipboard() == ""


def test_the_command_line(monkeypatch, capsys):
    from yardarm import app
    got = []

    def fake_setup(model, key, make_default):
        got.append((model, key, make_default))
        return ollamacloud.Outcome(model, "ready", True)

    monkeypatch.setattr(ollamacloud, "setup", fake_setup)
    monkeypatch.setenv("OLLAMA_API_KEY", " sk-env ")
    assert app.main(["--ollama-cloud"]) == 0
    assert got == [(ollamacloud.DEFAULT_MODEL, "sk-env", True)]
    assert "now the default agent" in capsys.readouterr().out

    def failing(model, key, make_default):
        raise CloudError("Ollama refused the key.")

    monkeypatch.setattr(ollamacloud, "setup", failing)
    assert app.main(["--ollama-cloud", "glm-5.3"]) == 1
    assert "refused the key. Nothing was changed." in capsys.readouterr().err
    # No key anywhere and no terminal to ask on.
    monkeypatch.delenv("OLLAMA_API_KEY")
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert app.main(["--ollama-cloud"]) == 1
    assert "no Ollama API key" in capsys.readouterr().err
