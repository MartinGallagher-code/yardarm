# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A branch and a worktree of its own for every ticket.

When git is on, a ticket is built and tested in ``worktrees/<id>`` of its
project, on the branch ``yardarm/<id>``, never in the shared workspace.
Two tickets running at once never touch each other's files, a ticket that
passes testing is committed on its own branch with nothing else swept in,
and the branch is merged into the workspace's branch only when a person
moves the ticket to Done.  A ticket that is sent back or dropped leaves the
workspace untouched.

Every git call on one repository goes through that repository's lock, so
the worktrees, the branches and the merges never race each other.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from typing import Dict, List, Set, Tuple

#: Branches yardarm makes are named this, plus the ticket's id.
BRANCH_PREFIX = "yardarm/"
#: The prefix branches had when yardarm was called dropbuild; such a branch
#: is renamed to the new prefix the first time yardarm meets it.
OLD_PREFIX = "dropbuild/"
#: What a worktree still held uncommitted when it was removed is on a branch
#: named this, plus the ticket's id; yardarm never merges or deletes one.
KEPT_PREFIX = "yardarm-kept/"
#: How long one git command may take.
GIT_TIMEOUT = 120

_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(repo: str) -> threading.Lock:
    key = os.path.realpath(repo)
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def branch_name(ticket_id: str) -> str:
    return BRANCH_PREFIX + ticket_id


def available(repo: str) -> bool:
    """Whether ``repo`` is a git repository yardarm can branch from."""
    return bool(shutil.which("git")) and os.path.isdir(
        os.path.join(repo, ".git"))


def _git(directory: str, *args: str) -> subprocess.CompletedProcess:
    """Run git in ``directory`` with an identity to fall back on."""
    identity: List[str] = []
    probe = subprocess.run(["git", "config", "user.email"], cwd=directory,
                           capture_output=True, text=True,
                           timeout=GIT_TIMEOUT)
    if not probe.stdout.strip():
        identity = ["-c", "user.name=yardarm",
                    "-c", "user.email=yardarm@localhost"]
    return subprocess.run(["git", *identity, *args], cwd=directory,
                          capture_output=True, text=True, timeout=GIT_TIMEOUT)


def _why(result: subprocess.CompletedProcess) -> str:
    return (result.stderr.strip() or result.stdout.strip())[:300]


def _adopt_old(repo: str, ticket_id: str) -> None:
    """Rename a ticket's branch from the old prefix, if it has one."""
    old, new = OLD_PREFIX + ticket_id, branch_name(ticket_id)
    if _has_branch(repo, old) and not _has_branch(repo, new):
        _git(repo, "branch", "-m", old, new)


def _has_branch(repo: str, branch: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet",
                f"refs/heads/{branch}").returncode == 0


def _commit_all(directory: str, message: str) -> Tuple[bool, str]:
    """Commit everything in ``directory``: (whether a commit was made, note)."""
    _git(directory, "add", "-A")
    if not _git(directory, "status", "--porcelain").stdout.strip():
        return False, "nothing to commit"
    result = _git(directory, "commit", "-q", "-m", message)
    if result.returncode != 0:
        return False, "git commit failed: " + _why(result)
    head = _git(directory, "rev-parse", "--short", "HEAD").stdout.strip()
    return True, f"committed {head}" if head else "committed"


def _keep_uncommitted(repo: str, path: str,
                      ticket_id: str) -> Tuple[str, str]:
    """Put what a worktree holds uncommitted on a branch of its own, before
    the worktree is removed: (that branch or '', an error or '').

    The commit is made beside the ticket's branch, not on it, so nothing
    untested is merged; a half-resolved merge is kept as its files stand.
    Files git ignores are not kept.  With an error, the worktree must not be
    removed.
    """
    if not os.path.exists(os.path.join(path, ".git")):
        return "", ""
    # Asked for by name: a user's status.showUntrackedFiles=no hides them.
    status = _git(path, "status", "--porcelain", "--untracked-files=all")
    if status.returncode != 0:
        return "", _why(status) or "git status failed"
    if not status.stdout.strip():
        return "", ""
    added = _git(path, "add", "-A")
    if added.returncode != 0:
        return "", _why(added) or "git add failed"
    tree = _git(path, "write-tree")
    if tree.returncode != 0:
        return "", _why(tree) or "git write-tree failed"
    commit = _git(path, "commit-tree", tree.stdout.strip(), "-p", "HEAD",
                  "-m", f"{ticket_id}: uncommitted when its worktree was "
                        f"removed")
    if commit.returncode != 0:
        return "", _why(commit) or "git commit-tree failed"
    name, n = KEPT_PREFIX + ticket_id, 1
    while _has_branch(repo, name):
        n += 1
        name = f"{KEPT_PREFIX}{ticket_id}-{n}"
    made = _git(repo, "branch", "--no-track", name, commit.stdout.strip())
    if made.returncode != 0:
        return "", _why(made) or "git branch failed"
    return name, ""


def _ensure_base(repo: str) -> str:
    """Give the workspace a commit to branch from; an error, or ''.

    A new project's repository has no commit yet, and files a person put in
    the workspace by hand are not committed; both are committed here, so
    every ticket's branch starts from what the workspace holds.
    """
    has_head = _git(repo, "rev-parse", "--verify", "--quiet",
                    "HEAD").returncode == 0
    made, note = _commit_all(repo, "yardarm: workspace snapshot")
    if not made and note.startswith("git commit failed"):
        return note
    if not has_head and not made:
        result = _git(repo, "commit", "-q", "--allow-empty", "-m",
                      "yardarm: start")
        if result.returncode != 0:
            return "git commit failed: " + _why(result)
    return ""


def base_branch(repo: str) -> str:
    """The workspace's branch: where finished tickets are merged."""
    name = _git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip()
    return name or "HEAD"


def open_worktree(repo: str, path: str, ticket_id: str,
                  sync: bool = True, start: str = "") -> Tuple[str, str]:
    """The ticket's worktree, made if need be: (its path or '', a note).

    With ``sync``, an existing worktree is brought up to date with the
    workspace's branch first, so a ticket sent back picks up what has been merged since.  If
    that merge conflicts, the conflict is left in the files for the agent to
    resolve, and the note says so.  A new branch starts from ``start``, by
    default the workspace as it stands.
    """
    branch = branch_name(ticket_id)
    with _lock(repo):
        try:
            _adopt_old(repo, ticket_id)
            if os.path.exists(os.path.join(path, ".git")):
                return path, _sync(repo, path, ticket_id) if sync else ""
            error = _ensure_base(repo)
            if error:
                return "", error
            _git(repo, "worktree", "prune")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if _has_branch(repo, branch):
                result = _git(repo, "worktree", "add", "-q", path, branch)
                note = f"reopened branch {branch}"
            else:
                result = _git(repo, "worktree", "add", "-q", "-b", branch,
                              path, start or "HEAD")
                note = f"new branch {branch}"
            if result.returncode != 0:
                return "", "git worktree failed: " + _why(result)
            return path, note
        except (OSError, subprocess.SubprocessError) as exc:
            return "", f"git failed: {exc}"


def _sync(repo: str, path: str, ticket_id: str) -> str:
    """Merge the workspace's branch into the ticket's; a note."""
    base = base_branch(repo)
    if _git(path, "ls-files", "--unmerged").stdout.strip():
        return "conflicts from an earlier merge are still unresolved"
    _commit_all(path, f"{ticket_id}: work in progress")
    result = _git(path, "merge", "--no-edit", "-q", base)
    if result.returncode == 0:
        return ""
    files = _git(path, "diff", "--name-only",
                 "--diff-filter=U").stdout.split()
    if not files:
        _git(path, "merge", "--abort")
        return "could not merge " + base + ": " + _why(result)
    return "CONFLICT " + ", ".join(files)


def commit_ticket(path: str, message: str) -> str:
    """Commit the ticket's worktree on its branch; a short note."""
    try:
        common = _git(path, "rev-parse", "--git-common-dir").stdout.strip()
        repo = os.path.dirname(os.path.abspath(os.path.join(path, common)))
        with _lock(repo):
            return _commit_all(path, message)[1]
    except (OSError, subprocess.SubprocessError) as exc:
        return f"git failed: {exc}"


def rename(repo: str, ticket_id: str, new_id: str) -> str:
    """Make one ticket's branch another's (DB-060), its worktree staying
    where it is; an error, or ''."""
    try:
        with _lock(repo):
            result = _git(repo, "branch", "-m", branch_name(ticket_id),
                          branch_name(new_id))
    except (OSError, subprocess.SubprocessError) as exc:
        return f"git failed: {exc}"
    return "" if result.returncode == 0 else \
        "git branch failed: " + _why(result)


def discard(repo: str, path: str, ticket_id: str) -> Tuple[str, str]:
    """Remove a branch and its worktree though the work is not merged
    (DB-060): (note, error).  What was uncommitted is committed first, and
    the note names the commit, so that all of it can be brought back until
    git clears it out.  With an error, nothing is removed."""
    if not available(repo):
        return "", ""
    branch = branch_name(ticket_id)
    with _lock(repo):
        try:
            if os.path.exists(os.path.join(path, ".git")):
                made, note = _commit_all(path, f"{ticket_id}: when it was "
                                               f"removed")
                if not made and note != "nothing to commit":
                    return "", note
            if not _has_branch(repo, branch):
                return "", ""
            head = _git(repo, "rev-parse", "--short",
                        branch).stdout.strip()
            _git(repo, "worktree", "remove", "--force", path)
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            _git(repo, "worktree", "prune")
            result = _git(repo, "branch", "-D", branch)
            if result.returncode != 0:
                return "", "git branch failed: " + _why(result)
            return (f"removed {branch} and its worktree (git branch "
                    f"{branch} {head} brings the work back)"), ""
        except (OSError, subprocess.SubprocessError) as exc:
            return "", f"git failed: {exc}"


def has_branch(repo: str, ticket_id: str) -> bool:
    if not available(repo):
        return False
    with _lock(repo):
        _adopt_old(repo, ticket_id)
        return _has_branch(repo, branch_name(ticket_id))


def unmerged_work(repo: str, ticket_id: str) -> List[str]:
    """The branches that hold work of the ticket the workspace does not: its
    own, and those its uncommitted changes were kept on (DB-062)."""
    if not available(repo):
        return []
    own, kept = branch_name(ticket_id), KEPT_PREFIX + ticket_id
    try:
        with _lock(repo):
            names = _git(repo, "for-each-ref", "--format=%(refname:short)",
                         "refs/heads/" + own, "refs/heads/" + kept,
                         f"refs/heads/{kept}-*").stdout.split()
            return [name for name in names
                    if _git(repo, "merge-base", "--is-ancestor", name,
                            "HEAD").returncode != 0]
    except (OSError, subprocess.SubprocessError):
        return []


def merge_ticket(repo: str, path: str, ticket_id: str,
                 message: str) -> Tuple[bool, str, str]:
    """Merge the ticket's branch into the workspace and tidy up after it.

    Returns (merged, note, kept).  Only what is committed on the branch --
    what passed testing -- is merged.  On a conflict nothing changes: the
    merge is undone, the branch and worktree stay, and the note lists the
    files.  On success the worktree and the branch are removed; what the
    worktree still held uncommitted is first put on the branch ``kept``
    ('' when there was nothing), and if that fails nothing is merged.
    """
    branch = branch_name(ticket_id)
    with _lock(repo):
        try:
            if not _has_branch(repo, branch):
                return True, "", ""
            error = _ensure_base(repo)
            if error:
                return False, error, ""
            kept, error = _keep_uncommitted(repo, path, ticket_id)
            if error:
                return False, ("its worktree holds uncommitted changes that "
                               "could not be kept: " + error), ""
            result = _git(repo, "merge", "--no-ff", "-q", "-m", message,
                          branch)
            if result.returncode != 0:
                files = _git(repo, "diff", "--name-only",
                             "--diff-filter=U").stdout.split()
                _git(repo, "merge", "--abort")
                if kept:                # the worktree stays and holds it all
                    _git(repo, "branch", "-D", kept)
                if files:
                    return False, "conflict in " + ", ".join(files), ""
                return False, "git merge failed: " + _why(result), ""
            head = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
            _git(repo, "worktree", "remove", "--force", path)
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            _git(repo, "worktree", "prune")
            _git(repo, "branch", "-D", branch)
            return True, (f"merged {branch} into {base_branch(repo)} "
                          f"({head})"), kept
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"git failed: {exc}", ""


def commit_workspace(repo: str, message: str) -> str:
    """Commit what is in the workspace itself (the manual's frame, a new
    motif) on the workspace's branch; a short note."""
    if not available(repo):
        return ""
    with _lock(repo):
        try:
            return _commit_all(repo, message)[1]
        except (OSError, subprocess.SubprocessError) as exc:
            return f"git failed: {exc}"


def last_merge_files(repo: str) -> List[str]:
    """The files the workspace's last commit -- a merge -- changed."""
    with _lock(repo):
        try:
            result = _git(repo, "diff", "--name-only", "HEAD^1", "HEAD")
        except (OSError, subprocess.SubprocessError):
            return []
    return result.stdout.split() if result.returncode == 0 else []


def ticket_diff(repo: str, ticket_id: str) -> str:
    """What merging the ticket's branch would bring into the workspace: its
    changes since the point it branched from, as a stat and a patch; ''
    when there is no branch."""
    if not available(repo):
        return ""
    with _lock(repo):
        try:
            result = _git(repo, "diff", "--no-color", "--stat", "--patch",
                          f"HEAD...{branch_name(ticket_id)}")
        except (OSError, subprocess.SubprocessError):
            return ""
    return result.stdout if result.returncode == 0 else ""


def ticket_head(repo: str, ticket_id: str) -> str:
    """The commit the ticket's branch points at; '' when there is none."""
    if not available(repo):
        return ""
    with _lock(repo):
        try:
            result = _git(repo, "rev-parse", "--verify", "--quiet",
                          branch_name(ticket_id))
        except (OSError, subprocess.SubprocessError):
            return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def diff_since(repo: str, ticket_id: str, commit: str) -> str:
    """What the ticket's branch changed after ``commit``, as a stat and a
    patch; '' when either is gone."""
    if not commit or not available(repo):
        return ""
    with _lock(repo):
        try:
            result = _git(repo, "diff", "--no-color", "--stat", "--patch",
                          commit, branch_name(ticket_id))
        except (OSError, subprocess.SubprocessError):
            return ""
    return result.stdout if result.returncode == 0 else ""


def is_current(repo: str, ticket_id: str) -> bool:
    """Whether the ticket's branch already holds everything on the
    workspace's branch -- so what was tested is what a merge would make."""
    with _lock(repo):
        try:
            return _git(repo, "merge-base", "--is-ancestor", "HEAD",
                        branch_name(ticket_id)).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


def bring_up_to_date(repo: str, path: str, ticket_id: str) -> Tuple[bool, str]:
    """Merge the workspace's branch into the ticket's, in its worktree.

    Returns (done, note).  On a conflict the merge is undone, leaving the
    worktree as it was, and the note lists the files; the ticket's next
    build merges again and leaves the conflict for its agent.
    """
    with _lock(repo):
        try:
            if not os.path.exists(os.path.join(path, ".git")):
                return False, "the ticket's worktree is missing"
            error = _ensure_base(repo)
            if error:
                return False, error
            base = base_branch(repo)
            _commit_all(path, f"{ticket_id}: work in progress")
            result = _git(path, "merge", "--no-edit", "-q", base)
            if result.returncode == 0:
                return True, f"merged {base} into {branch_name(ticket_id)}"
            files = _git(path, "diff", "--name-only",
                         "--diff-filter=U").stdout.split()
            _git(path, "merge", "--abort")
            if files:
                return False, "conflict in " + ", ".join(files)
            return False, f"could not merge {base}: " + _why(result)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"git failed: {exc}"


def tidy(repo: str, worktrees: str, live: Set[str]) -> List[str]:
    """Clear up what a crash or a killed run leaves behind; what was done.

    Run only while no agent runs, since it takes any git lock file to be
    stale.  ``live`` holds the ids of the tickets still being worked on or
    waiting (every ticket not in Done): their worktrees and branches stay.

    * lock files git left in the workspace and the worktrees;
    * a merge into the workspace that never finished, undone;
    * worktrees git no longer knows of, and folders that are not worktrees;
    * the worktrees of tickets that are Done or gone, with what they hold
      uncommitted put on a branch first (one that cannot be is left);
    * their branches too, when the workspace already holds them -- a
      branch with work nowhere else is kept, and said so.
    """
    if not available(repo):
        return []
    notes: List[str] = []
    git_dir = os.path.join(repo, ".git")
    with _lock(repo):
        try:
            locks = [os.path.join(git_dir, "index.lock")]
            meta = os.path.join(git_dir, "worktrees")
            if os.path.isdir(meta):
                locks += [os.path.join(meta, name, "index.lock")
                          for name in os.listdir(meta)]
            for lock in locks:
                if os.path.exists(lock):
                    os.remove(lock)
                    notes.append(f"removed a stale lock, "
                                 f"{os.path.relpath(lock, repo)}")
            if os.path.exists(os.path.join(git_dir, "MERGE_HEAD")):
                _git(repo, "merge", "--abort")
                notes.append("undid a merge into the workspace that never "
                             "finished")
            _git(repo, "worktree", "prune")
            for old in _git(repo, "for-each-ref", "--format=%(refname:short)",
                            "refs/heads/" + OLD_PREFIX).stdout.split():
                ticket_id = old[len(OLD_PREFIX):]
                _adopt_old(repo, ticket_id)
                if _has_branch(repo, branch_name(ticket_id)):
                    notes.append(f"renamed {old} to {branch_name(ticket_id)}")
            listed = _git(repo, "worktree", "list", "--porcelain").stdout
            known = {os.path.realpath(line[len("worktree "):])
                     for line in listed.splitlines()
                     if line.startswith("worktree ")}
            if os.path.isdir(worktrees):
                for name in sorted(os.listdir(worktrees)):
                    path = os.path.join(worktrees, name)
                    if not os.path.isdir(path):
                        continue
                    if os.path.realpath(path) not in known:
                        shutil.rmtree(path, ignore_errors=True)
                        notes.append(f"removed worktrees/{name}, which git "
                                     f"did not know as a worktree")
                    elif name not in live:
                        kept, error = _keep_uncommitted(repo, path, name)
                        if error:
                            notes.append(f"left the worktree of {name}: its "
                                         f"uncommitted changes could not be "
                                         f"kept: {error}")
                            continue
                        if kept:
                            notes.append(f"kept the uncommitted changes of "
                                         f"{name} on {kept}")
                        _git(repo, "worktree", "remove", "--force", path)
                        shutil.rmtree(path, ignore_errors=True)
                        notes.append(f"removed the worktree of {name}, "
                                     f"which is Done or gone")
                _git(repo, "worktree", "prune")
            refs = _git(repo, "for-each-ref", "--format=%(refname:short)",
                        "refs/heads/" + BRANCH_PREFIX).stdout.split()
            for branch in refs:
                ticket_id = branch[len(BRANCH_PREFIX):]
                if ticket_id in live:
                    continue
                merged = _git(repo, "merge-base", "--is-ancestor", branch,
                              "HEAD").returncode == 0
                if merged:
                    _git(repo, "branch", "-D", branch)
                    notes.append(f"deleted {branch}, already merged")
                else:
                    notes.append(f"kept {branch}: its ticket is Done or "
                                 f"gone, but its work is not merged")
        except (OSError, subprocess.SubprocessError) as exc:
            notes.append(f"git failed while tidying: {exc}")
    return notes
