# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The Gemini agent's setup (DB-037), against a stand-in Gemini API."""

from __future__ import annotations

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from yardarm import agent, config, gemini
from yardarm.gemini import GeminiError

GOOD_KEY = "AIza-good"


def _model(name, methods=("generateContent", "countTokens")):
    return {"name": f"models/{name}", "supportedGenerationMethods":
            list(methods)}


class FakeGemini:
    def __init__(self) -> None:
        self.asked: list = []
        self.pages = [
            [_model("gemini-2.5-flash"), _model("gemini-2.5-pro"),
             _model("text-embedding-004", ["embedContent"]),
             _model("gemini-embedding-001", ["embedContent"])],
            [_model("gemini-3.1-pro-preview"),
             _model("gemini-2.5-flash-preview-tts"),
             _model("gemini-2.0-flash")],
        ]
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

            def _bad_key(self):
                return self._json({"error": {
                    "code": 400, "status": "INVALID_ARGUMENT",
                    "message": "API key not valid. Please pass a valid API "
                               "key.",
                    "details": [{"reason": "API_KEY_INVALID"}]}}, 400)

            def do_GET(self):
                url = urlparse(self.path)
                if url.path != "/v1beta/models":
                    return self._json({"error": "not found"}, 404)
                if self.headers.get("x-goog-api-key") != GOOD_KEY:
                    return self._bad_key()
                token = parse_qs(url.query).get("pageToken", ["0"])[0]
                at = int(token)
                body = {"models": outer.pages[at]}
                if at + 1 < len(outer.pages):
                    body["nextPageToken"] = str(at + 1)
                self._json(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers["Content-Length"])))
                outer.asked.append((self.headers.get("x-goog-api-key"),
                                    self.path, body))
                if self.headers.get("x-goog-api-key") != GOOD_KEY:
                    return self._bad_key()
                names = {m["name"] for page in outer.pages for m in page}
                model = self.path.split("/")[-1].split(":")[0]
                if f"models/{model}" not in names:
                    return self._json({"error": {
                        "code": 404, "message": "model not found"}}, 404)
                self._json({"candidates": [{"content": {"parts": [
                    {"text": "thinking...", "thought": True},
                    {"text": "ready"}]}}]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def api():
    fake = FakeGemini()
    yield fake
    fake.close()


@pytest.fixture
def gemini_on_path(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gemini").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "gemini").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


def test_the_models_are_for_code_with_the_newest_pro_first(api):
    names = gemini.models(GOOD_KEY, api.url)
    # Both pages read; embeddings and speech left out; the released Pro
    # first, though a preview Pro is newer.
    assert names[0] == "gemini-2.5-pro"
    assert set(names) == {"gemini-2.5-pro", "gemini-2.5-flash",
                          "gemini-3.1-pro-preview", "gemini-2.0-flash"}
    with pytest.raises(GeminiError, match="refused the key"):
        gemini.models("AIza-bad", api.url)
    with pytest.raises(GeminiError, match="No API key"):
        gemini.models("  ", api.url)
    api.close()
    with pytest.raises(GeminiError, match="list of Gemini models"):
        gemini.models(GOOD_KEY, api.url)


@pytest.mark.parametrize("names, first", [
    (["gemini-2.0-flash", "gemini-2.5-flash"], "gemini-2.5-flash"),
    (["gemini-2.5-pro", "gemini-3-pro-preview"], "gemini-2.5-pro"),
    (["gemini-2.5-pro", "gemini-3.1-pro"], "gemini-3.1-pro"),
    (["gemini-3-pro-preview", "gemini-2.5-flash"], "gemini-3-pro-preview"),
    ([], ""),
])
def test_preferred(names, first):
    assert gemini.preferred(names) == first


def test_setup_checks_saves_the_key_and_writes_the_agent(api,
                                                         gemini_on_path):
    outcome = gemini.setup("gemini-2.5-flash", f"  {GOOD_KEY}\n",
                           url=api.url)
    assert outcome.reply == "ready" and outcome.default   # no thoughts
    assert api.asked[0][0] == GOOD_KEY
    assert api.asked[0][1].endswith("/models/gemini-2.5-flash:generateContent")
    path = gemini.key_path()
    assert open(path).read() == GOOD_KEY + "\n"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert gemini.saved_key() == GOOD_KEY
    # The Gemini CLI's own settings: sign in with the key, and only its
    # owner can change them, or the Gemini CLI skips them.
    cli = gemini.cli_settings_path()
    assert json.load(open(cli))["security"]["auth"]["selectedType"] \
        == "gemini-api-key"
    assert stat.S_IMODE(os.stat(cli).st_mode) == 0o600
    settings = config.load()
    assert settings.agent == "gemini"
    profile = settings.profiles["gemini"]
    assert profile.key_file == path
    assert profile.key_env == "GEMINI_API_KEY"
    assert profile.output == "text"
    writes = profile.argv(True, {})
    reads = profile.argv(False, {})
    assert writes[:2] == ["env", f"GEMINI_CLI_SYSTEM_SETTINGS_PATH={cli}"]
    at = writes.index("gemini")
    assert writes[at:at + 3] == ["gemini", "--model", "gemini-2.5-flash"]
    assert "-p" in writes and "--skip-trust" in writes
    assert writes[-2:] == ["--approval-mode", "yolo"]
    assert reads[-2:] == ["--approval-mode", "plan"]
    text = open(config.config_path()).read()
    assert GOOD_KEY not in text                 # never in the settings
    # Again with another model: one section, replaced.
    gemini.setup("gemini-2.5-pro", GOOD_KEY, make_default=False,
                 url=api.url)
    text = open(config.config_path()).read()
    assert text.count("[agent:gemini]") == 1
    assert "--model gemini-2.5-pro" in text and "2.5-flash" not in text


@pytest.mark.parametrize("model, key, match", [
    ("gemini-2.5-pro", "AIza-bad", "refused the key"),
    ("gemini-9-pro", GOOD_KEY, "no model 'gemini-9-pro'"),
    ("gemini-2.5-pro", "  ", "No API key"),
    ("", GOOD_KEY, "No model"),
])
def test_a_failed_check_changes_nothing(api, gemini_on_path, model, key,
                                        match):
    before = open(config.ensure_config()).read()
    with pytest.raises(GeminiError, match=match):
        gemini.setup(model, key, url=api.url)
    assert open(config.config_path()).read() == before
    assert not os.path.exists(gemini.key_path())
    assert not os.path.exists(gemini.cli_settings_path())


def test_setup_needs_the_gemini_cli(api, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(GeminiError, match="no `gemini`.*npm install"):
        gemini.setup("gemini-2.5-pro", GOOD_KEY, url=api.url)


def test_a_run_gets_the_key_and_the_settings_and_none_without_a_key(
        tmp_path, monkeypatch):
    """The written agent, run: the key reaches the Gemini CLI in its
    environment and nowhere else, and with no key it does not start."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seen = tmp_path / "seen.txt"
    fake = bin_dir / "gemini"
    fake.write_text("#!/bin/sh\n"
                    f"{{ echo \"$GEMINI_API_KEY\"; "
                    f"echo \"$GEMINI_CLI_SYSTEM_SETTINGS_PATH\"; "
                    f"echo \"$@\"; }} > {seen}\n"
                    "cat >/dev/null\necho done\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    config.write_section("agent:gemini",
                         gemini.profile_lines("gemini-2.5-pro"))
    profile = config.load().profiles["gemini"]

    def run():
        return agent.AgentRun(
            profile.argv(True, {}), str(tmp_path / "work"), "the task",
            str(tmp_path / "run.log"), on_line=lambda line: None,
            output=profile.output, key_file=profile.key_file,
            key_env=profile.key_env).run()

    result = run()
    assert result.missing and "no API key" in result.error
    assert not seen.exists()
    gemini.save_key(GOOD_KEY)
    result = run()
    assert result.exit_code == 0 and "done" in result.final
    key, settings, args = seen.read_text().splitlines()
    assert key == GOOD_KEY
    assert settings == gemini.cli_settings_path()
    assert "--approval-mode yolo" in args and GOOD_KEY not in args
    assert GOOD_KEY not in (tmp_path / "run.log").read_text()


def test_the_command_line(monkeypatch, capsys):
    from yardarm import app
    got = []

    def fake_setup(model, key, make_default):
        got.append((model, key, make_default))
        return gemini.Outcome(model, "ready", True)

    monkeypatch.setattr(gemini, "setup", fake_setup)
    monkeypatch.setattr(gemini, "models",
                        lambda key: ["gemini-2.5-pro", "gemini-2.5-flash"])
    monkeypatch.setenv("GEMINI_API_KEY", " AIza-env ")
    assert app.main(["--gemini"]) == 0          # the suggested model
    assert app.main(["--gemini", "gemini-2.5-flash"]) == 0
    assert got == [("gemini-2.5-pro", "AIza-env", True),
                   ("gemini-2.5-flash", "AIza-env", True)]
    assert "now the default agent" in capsys.readouterr().out

    def failing(model, key, make_default):
        raise GeminiError("Google refused the key.")

    monkeypatch.setattr(gemini, "setup", failing)
    assert app.main(["--gemini", "gemini-2.5-pro"]) == 1
    assert "refused the key. Nothing was changed." in capsys.readouterr().err
    # No key anywhere and no terminal to ask on.
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert app.main(["--gemini"]) == 1
    assert "no Gemini API key" in capsys.readouterr().err
