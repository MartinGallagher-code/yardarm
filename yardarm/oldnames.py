# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Moving dropbuild's folders to yardarm's, once.

yardarm was called dropbuild until 0.5.0.  Its settings lived in
``~/.config/dropbuild`` and its projects in ``~/dropbuild-projects``, and a
settings file dropbuild wrote names that projects folder outright, so
yardarm went on using both.  On start, :func:`move_from_dropbuild` moves
them to yardarm's places and points the settings at the new folder.

It moves nothing it cannot move safely -- another yardarm is using the old
folder, the new one already holds something, a projects folder of your own
choosing -- and says why.  Whatever stays is still found by the old-name
fallbacks in :mod:`yardarm.config`, so a move that does not happen changes
nothing.
"""

from __future__ import annotations

import os
import subprocess
from typing import List

from . import config, procs
from .store import InstanceLocked, Workspace

#: What a folder may hold and still count as empty: yardarm's own lock, and
#: the Finder's notes.
_LITTER = {Workspace.LOCK_NAME, ".DS_Store"}


def move_from_dropbuild(root_given: bool = False) -> List[str]:
    """Move dropbuild's settings and projects folders to yardarm's; a line
    for each thing done or not done, and nothing when there was nothing to
    do.  With ``root_given`` (``--root`` on the command line) the projects
    folder is left where it is."""
    notes = _move_settings()
    if not root_given:
        notes += _move_projects()
    return notes


def short(path: str) -> str:
    """A path as a person writes it: ``~/x`` for one in the home folder."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def _why(exc: OSError) -> str:
    return exc.strerror or str(exc)


# ---------------------------------------------------------------------------
# The settings folder
# ---------------------------------------------------------------------------

def _move_settings() -> List[str]:
    base = config.config_base()
    old = os.path.join(base, "dropbuild")
    new = os.path.join(base, "yardarm")
    old_file = os.path.join(old, "config.ini")
    new_file = os.path.join(new, "config.ini")
    if not os.path.isfile(old_file) or os.path.exists(new_file):
        return []
    try:
        if os.path.lexists(new):
            os.rename(old_file, new_file)
            _remove_if_empty(old)
        else:
            os.rename(old, new)
    except OSError as exc:
        return [f"Could not move the settings from {short(old)} to "
                f"{short(new)}: {_why(exc)}"]
    return [f"Settings moved from {short(old)} to {short(new)}"]


# ---------------------------------------------------------------------------
# The projects folder
# ---------------------------------------------------------------------------

def _move_projects() -> List[str]:
    old = os.path.expanduser(config.OLD_ROOT)
    new = os.path.expanduser(config.DEFAULT_ROOT)
    if not os.path.isdir(old):
        return []
    written = config.written_root()
    if written and not _same_place(written, old):
        return []                       # a folder of the user's own choosing
    if os.path.lexists(new) and not _empty(new):
        if not written:
            return []                   # yardarm's folder is already in use
        return [f"{short(old)} was not moved: {short(new)} already has "
                f"things in it. Move the projects across by hand, then set "
                f"root = {config.DEFAULT_ROOT} in the settings"]
    held = Workspace(old)
    try:
        held.acquire()
    except InstanceLocked:
        return [f"{short(old)} was not moved to {short(new)}: another "
                f"yardarm is using it"]
    except OSError as exc:
        return [f"Could not move {short(old)} to {short(new)}: {_why(exc)}"]
    notes: List[str] = []
    try:
        # A run's processes carry a mark made from the folder's path, so
        # any an earlier session left behind must go before the path moves.
        left = procs.stop(procs.root_tag(old), grace=2.0)
        if left:
            notes.append(f"Stopped {left} process"
                         f"{'' if left == 1 else 'es'} an earlier session's "
                         f"agents left running")
        if os.path.lexists(new):
            for name in os.listdir(new):
                os.remove(os.path.join(new, name))
            os.rmdir(new)
        os.rename(old, new)
    except OSError as exc:
        return notes + [f"Could not move {short(old)} to {short(new)}: "
                        f"{_why(exc)}"]
    finally:
        held.release()
    if written:
        try:
            config.write_root(config.DEFAULT_ROOT)
        except OSError as exc:
            # The settings would send yardarm back to an empty old folder:
            # put the projects back where they say.
            try:
                os.rename(new, old)
            except OSError:
                pass
            return notes + [f"{short(old)} was not moved: the settings "
                            f"could not be changed ({_why(exc)})"]
    notes.append(f"Projects moved from {short(old)} to {short(new)}")
    notes += _repair_worktrees(new)
    return notes


def _same_place(written: str, path: str) -> bool:
    def norm(p: str) -> str:
        return os.path.normcase(os.path.abspath(os.path.expanduser(p)))
    return norm(written) == norm(path)


def _empty(path: str) -> bool:
    try:
        return os.path.isdir(path) and not os.path.islink(path) and \
            set(os.listdir(path)) <= _LITTER
    except OSError:
        return False


def _remove_if_empty(path: str) -> None:
    try:
        if _empty(path):
            for name in os.listdir(path):
                os.remove(os.path.join(path, name))
            os.rmdir(path)
    except OSError:
        pass


def _repair_worktrees(root: str) -> List[str]:
    """Point each project's git worktrees at where they now are: git keeps
    a worktree's place, and the place of the repository it belongs to, as
    full paths.  Returns a line for any project it could not repair."""
    notes: List[str] = []
    for name in sorted(os.listdir(root)):
        project = os.path.join(root, name)
        repo = os.path.join(project, "workspace")
        trees = os.path.join(project, "worktrees")
        if not (os.path.isdir(os.path.join(repo, ".git"))
                and os.path.isdir(trees)):
            continue
        paths = [os.path.join(trees, t) for t in sorted(os.listdir(trees))
                 if os.path.exists(os.path.join(trees, t, ".git"))]
        if not paths:
            continue
        try:
            result = subprocess.run(
                ["git", "-C", repo, "worktree", "repair", *paths],
                capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            notes.append(f"{name}: could not repair its ticket worktrees "
                         f"({exc})")
            continue
        if result.returncode != 0:
            why = (result.stderr or result.stdout).strip().splitlines()
            notes.append(f"{name}: could not repair its ticket worktrees"
                         + (f" ({why[-1]})" if why else ""))
    return notes

