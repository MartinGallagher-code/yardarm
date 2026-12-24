# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The settings file, the colour schemes and the small helpers."""

from __future__ import annotations

import curses
import os
import time

import pytest

from yardarm import config, theme, util
from yardarm.config import AgentProfile

from support import with_curses_screen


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


def test_testers_a_ticket_are_read_and_kept_in_bounds():
    config.ensure_config()
    assert config.load().fan_out == 1
    text = open(config.config_path(), encoding="utf-8").read()
    assert "; fan_out = 1" in text or "fan_out = 1" in text
    for given, kept in (("3", 3), ("20", config.MAX_FAN_OUT), ("0", 1),
                        ("lots", 1)):
        assert config.save_value("agent", "fan_out", given)
        assert config.load().fan_out == kept


def test_stage_agents_and_test_files_are_read():
    config.ensure_config()
    settings = config.load()
    assert settings.stage_agents == {}
    assert "tests/" in settings.test_files and "*.spec.ts" in \
        settings.test_files
    assert config.save_value("agent", "use_test", "claude")
    assert config.save_value("agent", "use_review", " ")
    assert config.save_value("agent", "test_files", "checks/, *_check.py,")
    settings = config.load()
    assert settings.stage_agents == {"test": "claude"}
    assert settings.test_files == ("checks/", "*_check.py")
    assert config.save_value("agent", "test_files", "")
    assert "tests/" in config.load().test_files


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
    assert theme.names() == ["turbo", "midnight", "contrast", "paper", "mono"]
    assert set(theme.DESCRIPTIONS) == set(theme.names())
    assert theme.init("nonsense") == theme.DEFAULT_SCHEME
    for name in theme.names():
        assert theme.init(name) == name
        assert isinstance(theme.attr("cursor"), int)
    theme.init()


@pytest.mark.parametrize("name", [n for n in theme.names() if n != "mono"])
def test_every_scheme_can_be_read(name):
    """Nothing with words in it is drawn too close to its background: the
    WCAG ratio of 3:1, in the exact colours.  Dark grey on blue, the old
    dim text, was 1.8."""
    for role, (fg, bg, _extra, _mono) in theme.scheme_roles(name).items():
        if role in theme.DECORATIVE:
            continue
        ratio = theme.contrast(fg, bg)
        assert ratio >= 3.0, f"{name}: {role} is {fg} on {bg} ({ratio:.1f})"


def test_contrast_ratios():
    assert theme.contrast("black", "white") == pytest.approx(21.0)
    assert theme.contrast("white", "white") == pytest.approx(1.0)
    assert theme.contrast("darkgray", "blue") < 3.0
    assert theme.contrast("yellow", "blue") > 7.0


@pytest.mark.parametrize("spec, expected", [
    ("white on blue", ("white", "blue")),
    ("Light Grey", ("lightgray", "black")),
    ("on white", ("yellow", "white")),
    ("dark-gray on light_grey", ("darkgray", "lightgray")),
    ("purple", ("magenta", "black")),
])
def test_recolouring_a_part(spec, expected):
    base = ("yellow", "black", 0, 0)
    fg, bg, extra, _mono = theme.parse_spec(spec, base)
    assert (fg, bg) == expected and extra == 0
    assert theme.parse_spec("bold", base)[2] & curses.A_BOLD


@pytest.mark.parametrize("spec, why", [
    ("grean", "no colour called 'grean'"),
    ("white on", "no colour after it"),
    ("", "no colour given"),
    ("red on sky", "no colour called 'sky'"),
])
def test_recolouring_that_makes_no_sense(spec, why):
    with pytest.raises(ValueError, match=why):
        theme.parse_spec(spec, ("white", "blue", 0, 0))


def test_recolourings_laid_over_a_scheme():
    table, problems = theme.apply_overrides(
        theme.SCHEMES["paper"], {"Text": "white on blue", "nope": "red",
                                 "label": "grean"})
    assert table["text"][:2] == ("white", "blue")
    assert problems == ["nope: no part of the screen is called that",
                        "label: no colour called 'grean'"]
    theme.init("turbo", overrides={"hint": "white bold", "x": "y"})
    assert theme.current == "turbo"
    assert len(theme.problems) == 1
    theme.init()
    assert theme.problems == []


def test_exact_colours_on_a_256_colour_terminal():
    def run(stdscr):
        if curses.COLORS < 256:
            pytest.skip("this terminal has fewer than 256 colours")
        theme.init("turbo", exact=True)
        exact = theme.exact()
        number, _ = theme._foreground("yellow")
        theme.init("turbo", exact=False)
        plain = theme.exact()
        palette, _ = theme._foreground("yellow")
        theme.init()
        return exact, number, plain, palette
    exact, number, plain, palette = with_curses_screen(10, 40, run)
    assert exact and number == theme.EXACT["yellow"][0]
    assert not plain and palette == 11


def test_colour_settings(tmp_path):
    path = config.ensure_config()
    text = open(path, encoding="utf-8").read()
    assert "exact_colours = yes" in text and "[colours]" in text
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("text = white on blue\npaneldim = lightgray\n"
                     "[colours:paper]\ntext = black\n")
    text = open(path, encoding="utf-8").read().replace(
        "exact_colours = yes", "exact_colours = no")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    settings = config.load()
    assert settings.exact_colours is False
    assert settings.colours_for("turbo") == {"text": "white on blue",
                                             "paneldim": "lightgray"}
    assert settings.colours_for("paper") == {"text": "black",
                                             "paneldim": "lightgray"}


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


def test_an_empty_config_home_counts_as_unset(tmp_path, monkeypatch):
    """DB-055: it put the settings in the current directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    want = str(tmp_path / ".config")
    assert config.config_base() == want
    assert config.config_path() == os.path.join(want, "yardarm",
                                                "config.ini")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config.config_base() == want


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


def test_the_design_review_setting_and_its_agent_are_read():
    config.ensure_config()
    settings = config.load()
    assert settings.design_review is True
    text = open(config.config_path(), encoding="utf-8").read()
    assert "design_review = yes" in text and "use_design_review =" in text
    assert config.save_value("agent", "design_review", "no")
    assert config.save_value("agent", "use_design_review", "claude")
    settings = config.load()
    assert settings.design_review is False
    assert settings.stage_agents == {"design_review": "claude"}
    assert config.save_value("agent", "design_review", "maybe")
    assert config.load().design_review is True
