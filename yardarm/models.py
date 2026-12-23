# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Which model an agent run uses (DB-049).

An agent's section in the settings may name models::

    [agent:claude]
    ; every run, unless a line below says otherwise
    model = sonnet
    ; a stage: design, plan, test, review, ...
    model_design = fable
    model_plan = fable
    ; a ticket's complexity, for building, testing and reviewing it
    model_simple = sonnet
    model_moderate = sonnet
    model_complex = opus

A comment has a line of its own: after a value it would be part of it.

:func:`choose` picks one for a run: for building, testing and reviewing,
the ticket's complexity first, then the stage, then ``model``; for any other
stage, the stage, then ``model``.  With none of them, the agent's own
default.  The designer rates each ticket's complexity with its design; a
person can change it (Ticket > Complexity).

≡ > Models chooses them, from the models each kind of agent offers:
Claude Code's aliases, Ollama's cloud models, the local Ollama's models, or
any name typed in (Codex's, for one).
"""

from __future__ import annotations

import os
import shlex
from typing import Dict, List, Optional, Tuple

from . import model
from .config import AgentProfile

COMPLEXITIES = ("simple", "moderate", "complex")
#: The stages a ticket's complexity chooses the model for.
BY_COMPLEXITY = (model.STAGE_IMPLEMENT, model.STAGE_TEST, model.STAGE_REVIEW)

#: What ≡ > Models offers to set, in order: (key, label).  "" is every run.
ROLES: Tuple[Tuple[str, str], ...] = (
    ("", "Every run (unless set below)"),
    (model.STAGE_DESIGN, "Design"),
    (model.STAGE_DESIGN_REVIEW, "Design review"),
    (model.STAGE_PLAN, "Planning"),
    (model.STAGE_QUESTIONS, "Questions before planning"),
    (model.STAGE_IMPLEMENT, "Building"),
    (model.STAGE_TEST, "Testing"),
    (model.STAGE_REVIEW, "Code review"),
    ("simple", "Simple tickets (build, test, review)"),
    ("moderate", "Moderate tickets (build, test, review)"),
    ("complex", "Complex tickets (build, test, review)"),
)

KIND_CLAUDE = "claude"
KIND_CODEX = "codex"
KIND_OLLAMA_CLOUD = "ollama-cloud"
KIND_LOCAL = "local"
KIND_OTHER = "other"

#: Claude Code's aliases for the latest of each model: (alias, note).
CLAUDE_MODELS = (
    ("fable", "the most capable: design, planning, the hardest work"),
    ("opus", "strong and broad: complex tickets"),
    ("sonnet", "fast and capable: most tickets"),
    ("haiku", "the fastest and cheapest: simple, small work"),
)

#: The preset ≡ > Models offers for a Claude Code agent: Fable to design and
#: plan, Opus for complex tickets, Sonnet for the rest.
CLAUDE_PRESET: Dict[str, str] = {
    "": "sonnet",
    model.STAGE_DESIGN: "fable",
    model.STAGE_DESIGN_REVIEW: "fable",
    model.STAGE_PLAN: "fable",
    model.STAGE_QUESTIONS: "fable",
    "simple": "sonnet",
    "moderate": "sonnet",
    "complex": "opus",
}


def choose(profile: AgentProfile, stage: str, complexity: str = "") -> str:
    """The model for a run of ``profile`` at ``stage`` on a ticket of
    ``complexity``; "" for the agent's own default."""
    chosen = profile.models
    if stage in BY_COMPLEXITY and complexity in COMPLEXITIES \
            and chosen.get(complexity):
        return chosen[complexity]
    return chosen.get(stage) or chosen.get("", "")


def _program(command: str) -> Tuple[str, List[str]]:
    """The program a command runs (past an ``env`` and its settings), and
    the settings."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return "", []
    settings: List[str] = []
    if tokens and os.path.basename(tokens[0]) == "env":
        tokens = tokens[1:]
        while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
            settings.append(tokens.pop(0))
    return (os.path.basename(tokens[0]) if tokens else ""), settings


def kind_of(profile: AgentProfile) -> str:
    """What kind of agent ``profile`` is, for the models it can offer."""
    program, settings = _program(profile.command)
    base = next((s.split("=", 1)[1] for s in settings
                 if s.startswith("ANTHROPIC_BASE_URL=")), "")
    if program == "claude":
        if "ollama.com" in base:
            return KIND_OLLAMA_CLOUD
        if base and ("localhost" in base or "127.0.0.1" in base
                     or ":11434" in base):
            return KIND_LOCAL
        return KIND_CLAUDE if not base else KIND_OTHER
    if program == "codex":
        return KIND_CODEX
    return KIND_OTHER


def offered(kind: str) -> List[Tuple[str, str]]:
    """The models to offer for an agent of ``kind``: (name, note).  Empty
    when they cannot be listed (Codex: type the name)."""
    if kind == KIND_CLAUDE:
        return list(CLAUDE_MODELS)
    if kind == KIND_OLLAMA_CLOUD:
        from . import ollamacloud
        try:
            return [(name, "") for name in ollamacloud.models()]
        except ollamacloud.CloudError:
            return []
    if kind == KIND_LOCAL:
        from . import localmodel
        try:
            found = localmodel.models()
        except localmodel.LocalError:
            return []
        return [(m.name, localmodel.gib(m.size) if m.size else "")
                for m in found if m.tools]
    return []


def prepare(kind: str, name: str) -> str:
    """What to write for model ``name`` chosen for an agent of ``kind``: for
    the local Ollama, the long-context copy the agent needs (made now)."""
    if kind == KIND_LOCAL and name and \
            not name.startswith(_local_prefix()):
        from . import localmodel
        return localmodel.make_copy(name)
    return name


def _local_prefix() -> str:
    from . import localmodel
    return localmodel.PREFIX


def describe(profile: AgentProfile) -> str:
    """What ``profile`` uses, in a line: "fable for design, ..."."""
    chosen = profile.models
    if not chosen:
        return "the agent's own default"
    labels = dict(ROLES)
    parts = []
    for key, _ in ROLES:
        if chosen.get(key):
            label = "every run" if key == "" else labels[key].split(" (")[0]
            parts.append(f"{chosen[key]} for {label.lower()}")
    return "; ".join(parts)


def role_label(key: str) -> Optional[str]:
    return dict(ROLES).get(key)
