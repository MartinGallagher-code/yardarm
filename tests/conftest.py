# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Fixtures shared by the whole suite."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from yardarm import config  # noqa: E402
from yardarm.engine import Engine  # noqa: E402
from yardarm.store import Workspace  # noqa: E402

from support import StubScript, stub_profile  # noqa: E402


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    """Every test gets a settings directory of its own."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("EDITOR", raising=False)
    monkeypatch.delenv("VISUAL", raising=False)


@pytest.fixture
def settings(tmp_path):
    out = config.Settings(root=str(tmp_path / "projects"))
    out.profiles["stub"] = stub_profile()
    out.agent = "stub"
    out.git = False
    # The code review (DB-022) is on by default; tests that are about it
    # turn it on, so the rest keep to design, build and test.
    out.review = False
    # So are the questions before planning (DB-024).
    out.questions = False
    # And the start check (DB-050): the stub's projects have no program.
    out.start_check = False
    # And the design review (DB-042): its tests turn it on.
    out.design_review = False
    return out


@pytest.fixture
def script(tmp_path, monkeypatch):
    out = StubScript(str(tmp_path))
    monkeypatch.setenv("STUB_SCRIPT", out.path)
    return out


@pytest.fixture
def ws(settings):
    workspace = Workspace(settings.root)
    workspace.acquire()
    workspace.load()
    yield workspace
    workspace.release()


@pytest.fixture
def engine(ws, settings, script):
    """An engine whose scheduler is driven by the test (``tick``), with
    real agent runs of the stub on threads of their own."""
    eng = Engine(ws, settings)
    yield eng
    eng.shutdown(grace=5)
