# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Choosing models (DB-049): by agent, stage and ticket complexity."""

from __future__ import annotations

import json

import pytest

from yardarm import config, model, models, prompts
from yardarm.config import AgentProfile

from support import ScriptedDialogs, StubScreen, good_design

CLAUDE = config.BUILTIN_PROFILES["claude"]["command"]
CODEX = config.BUILTIN_PROFILES["codex"]["command"]
OLLAMA = ("env ANTHROPIC_BASE_URL=https://ollama.com ANTHROPIC_API_KEY= "
          "ANTHROPIC_DEFAULT_OPUS_MODEL=kimi ANTHROPIC_DEFAULT_SONNET_MODEL=kimi "
          "claude --model kimi -p \"Carry out the task.\" --output-format "
          "stream-json --verbose {mode_args}")


# -- the command line ------------------------------------------------------------
def test_the_model_goes_on_the_command_line():
    claude = AgentProfile("claude", CLAUDE, read_args="--tools Read")
    argv = claude.argv(False, {}, "fable")
    assert argv[0] == "claude"
    at = argv.index("--model")
    assert argv[at:at + 2] == ["--model", "fable"]
    assert argv[at + 2:] == ["--tools", "Read"]        # before the mode args
    assert "--model" not in claude.argv(False, {})     # none chosen

    codex = AgentProfile("codex", CODEX, read_args="--sandbox read-only")
    argv = codex.argv(False, {"last_message": "/r.md"}, "gpt-x")
    assert argv[:2] == ["codex", "exec"]
    assert argv[argv.index("--model") + 1] == "gpt-x"
    assert argv[-1] == "-" and "/r.md" in argv         # stdin still last


def test_a_model_the_command_names_is_replaced():
    ollama = AgentProfile("ollama-cloud", OLLAMA)
    argv = ollama.argv(True, {}, "glm-5.3")
    assert argv.count("--model") == 1
    assert argv[argv.index("--model") + 1] == "glm-5.3"
    assert "ANTHROPIC_DEFAULT_OPUS_MODEL=glm-5.3" in argv
    assert "ANTHROPIC_DEFAULT_SONNET_MODEL=glm-5.3" in argv
    assert "kimi" not in " ".join(argv)
    assert "ANTHROPIC_BASE_URL=https://ollama.com" in argv
    # No {mode_args}: after the program, past env and its settings.
    plain = AgentProfile("x", "env A=1 tool --flag")
    assert plain.argv(False, {}, "m") == ["env", "A=1", "tool", "--model",
                                          "m", "--flag"]
    assert AgentProfile("y", "tool --model=old run").argv(False, {}, "new") \
        == ["tool", "--model", "new", "run"]


def test_the_settings_hold_models_per_agent():
    config.ensure_config()
    for key, value in (("model", "sonnet"), ("model_design", "fable"),
                       ("model_complex", "opus"), ("model_test", "")):
        assert config.save_value("agent:claude", key, value)
    settings = config.load()
    claude = settings.profiles["claude"]
    assert claude.command == CLAUDE                  # still the built-in one
    assert claude.models == {"": "sonnet", "design": "fable",
                             "complex": "opus"}
    assert settings.profiles["codex"].models == {}


# -- which model a run uses ---------------------------------------------------------
def test_choose_follows_stage_then_complexity_then_default():
    p = AgentProfile("claude", CLAUDE, models=dict(models.CLAUDE_PRESET))
    assert models.choose(p, model.STAGE_DESIGN, "complex") == "fable"
    assert models.choose(p, model.STAGE_PLAN) == "fable"
    assert models.choose(p, model.STAGE_IMPLEMENT, "complex") == "opus"
    assert models.choose(p, model.STAGE_TEST, "complex") == "opus"
    assert models.choose(p, model.STAGE_REVIEW, "simple") == "sonnet"
    assert models.choose(p, model.STAGE_IMPLEMENT, "") == "sonnet"
    # Building: the complexity first, then the stage, then every run.
    p.models = {"": "haiku", "implement": "sonnet", "complex": "opus"}
    assert models.choose(p, model.STAGE_IMPLEMENT, "complex") == "opus"
    assert models.choose(p, model.STAGE_IMPLEMENT, "simple") == "sonnet"
    assert models.choose(p, model.STAGE_DESIGN, "complex") == "haiku"
    assert models.choose(AgentProfile("c", CODEX), "design") == ""


@pytest.mark.parametrize("command, kind", [
    (CLAUDE, models.KIND_CLAUDE),
    (CODEX, models.KIND_CODEX),
    (OLLAMA, models.KIND_OLLAMA_CLOUD),
    ("env ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_AUTH_TOKEN=o "
     "claude -p x", models.KIND_LOCAL),
    ("gemini -p x", models.KIND_OTHER),
    ("env ANTHROPIC_BASE_URL=https://proxy.example claude", models.KIND_OTHER),
])
def test_kind_of(command, kind):
    assert models.kind_of(AgentProfile("a", command)) == kind


def test_offered_and_prepared(monkeypatch):
    names = [n for n, _ in models.offered(models.KIND_CLAUDE)]
    assert names == ["fable", "opus", "sonnet", "haiku"]
    assert models.offered(models.KIND_CODEX) == []
    from yardarm import localmodel, ollamacloud
    monkeypatch.setattr(ollamacloud, "models", lambda: ["glm-5.3", "kimi"])
    assert models.offered(models.KIND_OLLAMA_CLOUD) == [("glm-5.3", ""),
                                                        ("kimi", "")]
    monkeypatch.setattr(localmodel, "models", lambda: [
        localmodel.Model("qwen3:8b", 5 * 1024 ** 3, ["tools"]),
        localmodel.Model("plain", 1, ["completion"])])
    assert models.offered(models.KIND_LOCAL) == [("qwen3:8b", "5.0 GB")]
    made = []
    monkeypatch.setattr(localmodel, "make_copy",
                        lambda name: made.append(name) or "yardarm-x")
    assert models.prepare(models.KIND_LOCAL, "qwen3:8b") == "yardarm-x"
    assert models.prepare(models.KIND_LOCAL, "yardarm-x") == "yardarm-x"
    assert models.prepare(models.KIND_CLAUDE, "opus") == "opus"
    assert made == ["qwen3:8b"]
    assert models.describe(AgentProfile("c", CLAUDE)) == \
        "the agent's own default"
    assert models.describe(AgentProfile(
        "c", CLAUDE, models={"": "sonnet", "design": "fable"})) == \
        "sonnet for every run; fable for design"


# -- complexity ------------------------------------------------------------------------
def test_the_designer_rates_complexity():
    design = dict(good_design(), complexity="Complex")
    assert prompts.parse_complexity(json.dumps(design)) == "complex"
    assert prompts.parse_complexity(json.dumps(good_design())) == ""
    assert prompts.parse_complexity(
        json.dumps(dict(good_design(), complexity="huge"))) == ""
    ticket = model.Ticket(id="T-1", title="t")
    ticket.complexity, ticket.complexity_owner = "simple", ""
    assert model.complexity_of(ticket) == "simple"
    ticket.complexity_owner = "complex"
    assert model.complexity_of(ticket) == "complex"
    again = model.Ticket.from_dict(ticket.to_dict())
    assert (again.complexity, again.complexity_owner) == ("simple", "complex")


def test_runs_use_the_chosen_models(ws, engine, script, settings):
    from test_engine import drive, make, started
    stub = settings.profiles["stub"]
    stub.models = {"design": "fable", "simple": "sonnet", "complex": "opus"}
    script.add("design", {"final": "Design.\n" + json.dumps(
        dict(good_design(), complexity="complex"))})
    project = make(ws)
    ticket = project.new_ticket("Add totals")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert ticket.complexity == "complex"
    used = {r["stage"]: r.get("model") for r in ticket.runs}
    assert used["design"] == "fable"
    assert used["implement"] == "opus" and used["test"] == "opus"
    argv = {c["stage"]: c["argv"] for c in script.calls()}
    assert argv["implement"][argv["implement"].index("--model") + 1] == "opus"
    assert argv["design"][argv["design"].index("--model") + 1] == "fable"
    assert any("started with stub on fable" in line.text
               for line in project.log_snapshot())


# -- the screens ------------------------------------------------------------------------
def test_models_dialog_sets_a_preset_a_role_and_a_typed_model(
        ws, engine, settings, monkeypatch):
    from yardarm.app import App
    settings.profiles["claude"] = config.Settings().profile("claude")
    settings.profiles["codex"] = config.Settings().profile("codex")
    app = App(StubScreen(), ws, engine, settings)
    names = sorted(settings.profiles)
    # Claude: the preset, then complex tickets -> haiku, then back out.
    roles = ["preset"] + [k for k, _ in models.ROLES]
    ScriptedDialogs(monkeypatch, menu=[
        names.index("claude"), 0,
        roles.index("complex"), 4,               # (none), fable.. haiku
        None])
    app.act("models")
    claude = app.settings.profiles["claude"]
    assert claude.models["design"] == "fable"
    assert claude.models["complex"] == "haiku"
    assert claude.models[""] == "sonnet"
    # Codex: no list, so the name is typed.
    roles = [k for k, _ in models.ROLES]
    ScriptedDialogs(monkeypatch, menu=[
        names.index("codex"), roles.index("design"), 1, None],
        prompt=["gpt-x"])
    app.act("models")
    assert app.settings.profiles["codex"].models == {"design": "gpt-x"}
    text = open(config.config_path(), encoding="utf-8").read()
    assert "[agent:codex]" in text and "model_design = gpt-x" in text
    # Clearing: every model back to the agent's own.
    ScriptedDialogs(monkeypatch, menu=[names.index("codex"),
                                       len(roles), None], confirm=[True])
    app.act("models")
    assert app.settings.profiles["codex"].models == {}


def test_complexity_dialog_and_the_ticket_screen(ws, engine, settings,
                                                monkeypatch):
    from test_app import draw, project_with_board
    from yardarm.app import App
    from yardarm.views import TicketView
    app = App(StubScreen(), ws, engine, settings)
    project = project_with_board(app)
    ticket = project.new_ticket("Add totals")
    app.views.append(TicketView(project, ticket.id))
    ticket.complexity = "moderate"
    ScriptedDialogs(monkeypatch, menu=[2])
    app.act("complexity")
    assert ticket.complexity_owner == "complex"
    ScriptedDialogs(monkeypatch, menu=[3])
    app.act("complexity")
    assert ticket.complexity_owner == ""
    ticket.runs.append({"n": 1, "stage": "implement", "agent": "claude",
                        "outcome": "done", "started": 1, "ended": 2,
                        "model": "opus"})
    app.views.pop()
    text = draw(app, TicketView(project, ticket.id))
    assert "Complexity moderate" in text and "as the designer rated it" in text
    app.views.pop()
    bottom = draw(app, TicketView(project, ticket.id), keys=[ord("G")])
    assert "implement" in bottom and "opus" in bottom
