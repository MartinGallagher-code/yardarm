# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""dropbuild's folders moved to yardarm's names, on start, once."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from yardarm import config, oldnames
from yardarm.store import Workspace

#: The settings file as dropbuild wrote it, cut down: it names its projects
#: folder outright.
DROPBUILD_INI = """\
; dropbuild configuration.

[workspace]
; Where the projects live.
root = ~/dropbuild-projects
git = yes

[agent]
; root here is not the projects folder
use = claude
max_parallel = 3
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder of the test's own, with dropbuild's settings in it."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


def dropbuild(home, ini=DROPBUILD_INI, projects=("todo-app",)):
    settings = home / ".config" / "dropbuild"
    settings.mkdir(parents=True)
    (settings / "config.ini").write_text(ini)
    root = home / "dropbuild-projects"
    root.mkdir()
    for name in projects:
        (root / name).mkdir()
        (root / name / "project.json").write_text('{"name": "%s"}' % name)
    return settings, root


def test_both_folders_move_and_the_settings_follow(home):
    dropbuild(home)
    notes = oldnames.move_from_dropbuild()
    assert notes == [
        "Settings moved from ~/.config/dropbuild to ~/.config/yardarm",
        "Projects moved from ~/dropbuild-projects to ~/yardarm-projects"]
    assert not (home / ".config" / "dropbuild").exists()
    assert not (home / "dropbuild-projects").exists()
    assert (home / "yardarm-projects" / "todo-app" / "project.json").exists()
    assert config.config_path() == str(home / ".config" / "yardarm"
                                       / "config.ini")
    text = open(config.config_path()).read()
    assert text == DROPBUILD_INI.replace("root = ~/dropbuild-projects",
                                         "root = ~/yardarm-projects")
    settings = config.load()
    assert settings.root_path == str(home / "yardarm-projects")
    assert settings.max_parallel == 3
    # Once is enough: the next start finds nothing to do.
    assert oldnames.move_from_dropbuild() == []


def test_a_root_written_in_full_is_rewritten_too(home):
    old_root = home / "dropbuild-projects"
    dropbuild(home, ini=f"[workspace]\r\nroot={old_root}\r\n")
    oldnames.move_from_dropbuild()
    assert open(config.config_path(), newline="").read() == \
        "[workspace]\r\nroot=~/yardarm-projects\r\n"


def test_settings_that_name_no_folder_are_left_alone(home):
    dropbuild(home, ini="[agent]\nmax_parallel = 3\n")
    notes = oldnames.move_from_dropbuild()
    assert len(notes) == 2
    assert open(config.config_path()).read() == "[agent]\nmax_parallel = 3\n"
    assert config.load().root_path == str(home / "yardarm-projects")


def test_settings_move_into_an_empty_yardarm_folder(home):
    dropbuild(home)
    (home / ".config" / "yardarm").mkdir()
    assert oldnames.move_from_dropbuild()[0].startswith("Settings moved")
    assert not (home / ".config" / "dropbuild").exists()
    assert (home / ".config" / "yardarm" / "config.ini").exists()


def test_yardarm_settings_already_there_win(home):
    settings, _root = dropbuild(home)
    (home / ".config" / "yardarm").mkdir()
    (home / ".config" / "yardarm" / "config.ini").write_text(
        "[workspace]\nroot = ~/elsewhere\n")
    assert oldnames.move_from_dropbuild() == []
    assert (settings / "config.ini").exists()
    assert (home / "dropbuild-projects").exists()


def test_an_empty_yardarm_projects_folder_is_replaced(home):
    dropbuild(home)
    (home / "yardarm-projects").mkdir()
    (home / "yardarm-projects" / Workspace.LOCK_NAME).write_text("1")
    (home / "yardarm-projects" / ".DS_Store").write_text("")
    notes = oldnames.move_from_dropbuild()
    assert notes[-1].startswith("Projects moved")
    assert (home / "yardarm-projects" / "todo-app").is_dir()


def test_nothing_is_moved_over_a_yardarm_projects_folder_in_use(home):
    dropbuild(home)
    (home / "yardarm-projects" / "other").mkdir(parents=True)
    notes = oldnames.move_from_dropbuild()
    assert "already has things in it" in notes[-1]
    assert (home / "dropbuild-projects" / "todo-app").is_dir()
    assert "root = ~/dropbuild-projects" in open(config.config_path()).read()
    # With no root in the settings, yardarm's folder is the one in use.
    open(config.config_path(), "w").write("[agent]\nuse = claude\n")
    assert oldnames.move_from_dropbuild() == []


def test_nothing_is_moved_while_another_yardarm_holds_it(home):
    dropbuild(home)
    other = Workspace(str(home / "dropbuild-projects"))
    other.acquire()
    try:
        notes = oldnames.move_from_dropbuild()
    finally:
        other.release()
    assert notes[-1] == ("~/dropbuild-projects was not moved to "
                         "~/yardarm-projects: another yardarm is using it")
    assert (home / "dropbuild-projects" / "todo-app").is_dir()
    assert not (home / "yardarm-projects").exists()
    assert "root = ~/dropbuild-projects" in open(config.config_path()).read()


def test_a_root_on_the_command_line_or_of_your_own_stays(home):
    dropbuild(home)
    notes = oldnames.move_from_dropbuild(root_given=True)
    assert notes == [
        "Settings moved from ~/.config/dropbuild to ~/.config/yardarm"]
    assert (home / "dropbuild-projects").is_dir()
    open(config.config_path(), "w").write(
        "[workspace]\nroot = ~/dropbuild-projects/../mine\n")
    assert oldnames.move_from_dropbuild() == []
    assert (home / "dropbuild-projects").is_dir()


def test_settings_that_cannot_be_written_put_the_projects_back(
        home, monkeypatch):
    dropbuild(home)

    def refuse(value):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config, "write_root", refuse)
    notes = oldnames.move_from_dropbuild()
    assert notes[-1] == ("~/dropbuild-projects was not moved: the settings "
                         "could not be changed (Permission denied)")
    assert (home / "dropbuild-projects" / "todo-app").is_dir()
    assert not (home / "yardarm-projects").exists()


def test_a_failed_move_says_why_and_changes_nothing(home, monkeypatch):
    dropbuild(home)
    real = os.rename

    def rename(src, dst):
        if str(src).endswith("dropbuild-projects"):
            raise OSError(18, "Invalid cross-device link")
        return real(src, dst)

    monkeypatch.setattr(oldnames.os, "rename", rename)
    notes = oldnames.move_from_dropbuild()
    assert notes[-1] == ("Could not move ~/dropbuild-projects to "
                         "~/yardarm-projects: Invalid cross-device link")
    assert "root = ~/dropbuild-projects" in open(config.config_path()).read()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_ticket_worktrees_still_work_after_the_move(home):
    _settings, root = dropbuild(home)
    repo = root / "todo-app" / "workspace"
    repo.mkdir()

    def git(*args, cwd=repo):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
             *args], cwd=cwd, capture_output=True, text=True, check=True)

    git("init", "-q")
    (repo / "a.txt").write_text("a\n")
    git("add", "a.txt")
    git("commit", "-q", "-m", "one")
    git("worktree", "add", "-q", "-b", "yardarm/TD-1",
        str(root / "todo-app" / "worktrees" / "TD-1"))
    notes = oldnames.move_from_dropbuild()
    assert notes[-1].startswith("Projects moved")
    tree = home / "yardarm-projects" / "todo-app" / "worktrees" / "TD-1"
    assert git("rev-parse", "--abbrev-ref", "HEAD",
               cwd=tree).stdout.strip() == "yardarm/TD-1"
    listed = git("worktree", "list", "--porcelain",
                 cwd=home / "yardarm-projects" / "todo-app" / "workspace")
    assert str(tree) in listed.stdout
    assert "prunable" not in listed.stdout


def test_rewrite_root_touches_only_the_workspace_root():
    text = ("[agent]\nroot = keep\n[workspace]\n; root = a comment\n"
            "ROOT : ~/old  \ngit = yes\n[ui]\nroot = keep\n")
    assert config.rewrite_root(text, "~/new") == (
        "[agent]\nroot = keep\n[workspace]\n; root = a comment\n"
        "ROOT : ~/new  \ngit = yes\n[ui]\nroot = keep\n")
