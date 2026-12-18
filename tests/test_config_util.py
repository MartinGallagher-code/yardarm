# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The settings file, the colour schemes and the small helpers."""

from __future__ import annotations

import os
import time

from yardarm import config, theme, util
from yardarm.config import AgentProfile


def test_the_settings_file_is_made_with_the_defaults():
    path = config.ensure_config()
    assert path == config.config_path()
    assert os.path.exists(path)
    settings = config.load()
    assert settings.agent == "codex"
    assert settings.max_parallel == 2
    assert settings.git is True
    assert set(settings.profiles) >= {"codex", "claude"}
    assert settings.profile("claude").output == "claude-stream-json"
    assert settings.profile("nobody").name == "codex"
    assert settings.root_path == os.path.expanduser("~/yardarm-projects")


def test_codex_and_claude_command_lines():
    settings = config.Settings()
    values = {"last_message": "/r/01.result.md"}
    codex = settings.profile("codex")
    assert codex.argv(False, values) == [
        "codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only",
        "-o", "/r/01.result.md", "-"]
    assert codex.argv(True, values)[4] == "workspace-write"
    claude = settings.profile("claude")
    read = claude.argv(False, values)
    assert read[:2] == ["claude", "-p"]
    assert read[-4:] == ["--tools", "Read,Glob,Grep", "--permission-mode",
                         "dontAsk"]
    write = claude.argv(True, values)
    assert "acceptEdits" in write and "Bash,Read,Edit,Write,Glob,Grep" in write


def test_settings_can_be_changed_and_broken():
    config.ensure_config()
    with open(config.config_path(), "a", encoding="utf-8") as handle:
        handle.write("\n[agent:mine]\ncommand = my-agent {mode_args} -%\n"
                     "write_args = --yes\noutput = nonsense\n"
                     "[agent:empty]\ncommand =\n[agent:]\ncommand = x\n")
    assert config.save_value("agent", "max_parallel", "oops")
    assert config.save_value("workspace", "git", "maybe")
    assert config.save_value("agent", "timeout_minutes", "soon")
    assert config.save_value("ui", "brand_new", "1")
    assert config.save_value("other", "thing", "2")
    settings = config.load()
    assert settings.max_parallel == 2
    assert settings.git is True
    assert settings.timeout_minutes == 60.0
    mine = settings.profiles["mine"]
    assert mine.argv(True, {}) == ["my-agent", "--yes", "-%"]
    assert mine.output == "text"
    assert "empty" not in settings.profiles
    text = open(config.config_path(), encoding="utf-8").read()
    assert "brand_new = 1" in text and "[other]\nthing = 2" in text
    assert "; Colour scheme" in text


def test_save_value_without_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ensure_config",
                        lambda: str(tmp_path / "missing" / "config.ini"))
    assert not config.save_value("ui", "scheme", "mono")


def test_profile_placeholders_inside_arguments():
    profile = AgentProfile("x", "run --out={last_message} {mode_args} {nope}",
                           read_args="'a b' c")
    assert profile.argv(False, {"last_message": "f"}) == \
        ["run", "--out=f", "a b", "c", "{nope}"]


def test_schemes():
    assert theme.names() == ["midnight", "mono", "turbo"]
    assert theme.init("nonsense") == theme.DEFAULT_SCHEME
    for name in theme.names():
        assert theme.init(name) == name
        assert isinstance(theme.attr("cursor"), int)
    theme.init()


def test_ascii_glyphs(monkeypatch):
    monkeypatch.setenv("YARDARM_ASCII", "1")
    theme.init()
    assert theme.glyph("tl") == "+"
    monkeypatch.delenv("YARDARM_ASCII")
    theme.init()
    assert theme.glyph("nonsense") == " "


def test_hotkeys():
    assert theme.hotkey("~F~ile") == ("File", 0)
    assert theme.strip_hotkey("E~x~it") == "Exit"
    assert theme.hotkey_letter("E~x~it") == "x"
    assert theme.hotkey_letter("Plain") == ""


def test_text_helpers():
    assert util.truncate("abcdef", 4) == "abc~"
    assert util.truncate("abc", 4) == "abc"
    assert util.truncate("abc", 0) == ""
    assert util.ljust("ab", 4) == "ab  " and util.rjust("ab", 4) == "  ab"
    assert util.wrap("one two\n\nthree", 4) == ["one", "two", "", "thre",
                                                 "e"] or \
        util.wrap("one two\n\nthree", 4)[:3] == ["one", "two", ""]
    assert util.plural(1, "run") == "1 run"
    assert util.plural(2, "run") == "2 runs"
    assert util.plural(2, "box", "boxes") == "2 boxes"


def test_time_helpers():
    assert util.duration(45) == "45s"
    assert util.duration(187) == "3m07s"
    assert util.duration(2 * 3600 + 300) == "2h05m"
    assert util.ago(None) == "never"
    assert util.ago(time.time()) == "just now"
    assert util.ago(time.time() - 120) == "2m ago"
    assert util.ago(time.time() - 3 * 86400).endswith("d ago")
    assert util.short_time(None) == "-"
    assert ":" in util.short_time(time.time())
    assert len(util.stamp(0)) == 19


def test_keys():
    assert util.typed_char(ord("a")) == "a"
    assert util.typed_char("é") == "é"
    assert util.typed_char(260) is None
    assert util.typed_char(10) is None


def test_settings_and_projects_from_before_the_rename_still_count(
        tmp_path, monkeypatch):
    # yardarm was called dropbuild: its settings and projects stay put.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path))
    old = tmp_path / "config" / "dropbuild"
    old.mkdir(parents=True)
    (old / "config.ini").write_text("[agent]\nmax_parallel = 7\n")
    (tmp_path / "dropbuild-projects").mkdir()
    assert config.config_dir() == str(old)
    settings = config.load()
    assert settings.max_parallel == 7
    assert settings.root == config.OLD_ROOT
    (tmp_path / "config" / "yardarm").mkdir()
    (tmp_path / "yardarm-projects").mkdir()
    assert config.config_dir().endswith("yardarm")
    assert config.load().root == config.DEFAULT_ROOT
