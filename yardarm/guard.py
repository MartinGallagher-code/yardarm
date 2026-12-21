# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Holding the tester to the tests.

A tester may add and fix tests, but not the program: a tester that changes
the code under test can make anything pass.  So before a test run yardarm
takes a :class:`Snapshot` of the directory it works in, and afterwards asks
what changed (:meth:`Snapshot.compare`): a change outside the test files is
undone (:meth:`Snapshot.restore`) and fails the ticket, and a change to a
test file that was already there is named in the ticket's comment, so the
owner sees any test that was weakened.

The snapshot is kept in a private git store of its own, in a temporary
directory, with the directory as its work tree: it works the same whether
or not the project uses git, never touches the project's own repository,
and honours the project's ``.gitignore``.  What git cannot see -- ignored
files, and the tool caches in :data:`ARTIFACTS` -- is not counted.

Nor is what building the program leaves behind (DB-047): a test may have
to compile the program to run it.  The build directories and compiled
files in :data:`BUILD_OUTPUT`, and any binary file, are listed as built,
left as they are, and do not fail the ticket: a tester cannot make a test
pass by writing an object file, and it still may not change a source.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

#: Which files count as tests, by default: a pattern ending in ``/`` is a
#: directory anywhere in the path; any other is matched against the name.
DEFAULT_TEST_FILES: Tuple[str, ...] = (
    "tests/", "test/", "__tests__/", "spec/", "test_*.py", "*_test.py",
    "conftest.py", "*_test.go", "*.test.js", "*.test.ts", "*.spec.js",
    "*.spec.ts", "*_spec.rb")
#: What running tests leaves behind, never counted as a change: coverage
#: data, caches, installed packages.
ARTIFACTS: Tuple[str, ...] = (
    ".coverage", ".coverage.*", "coverage.xml", "htmlcov/", "*.pyc",
    "__pycache__/", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/",
    ".hypothesis/", ".tox/", ".nox/", ".venv/", "venv/", "node_modules/",
    "*.egg-info/")
#: What compiling a program leaves behind, in the languages yardarm is most
#: often used with: build directories and compiled files.  Listed as built,
#: never counted as a change.  Any binary file counts too (:func:`binary`).
BUILD_OUTPUT: Tuple[str, ...] = (
    "build/", "dist/", "target/", "obj/", "_build/",
    ".build/", "cmake-build-*/", "CMakeFiles/", "CMakeCache.txt",
    "cmake_install.cmake", ".gradle/", ".next/", ".nuxt/", ".parcel-cache/",
    ".cache/", ".dart_tool/", "zig-cache/", ".zig-cache/", "zig-out/",
    "*.o", "*.obj", "*.a", "*.lib", "*.so", "*.so.*", "*.dylib", "*.dll",
    "*.exe", "*.class", "*.jar", "*.war", "*.pyo", "*.pyd", "*.wasm",
    "*.gch", "*.pch", "*.tsbuildinfo", "*.d.ts.map", "*.js.map")
#: How much of a file is read to tell whether it is binary.
BINARY_PEEK = 8192
#: How long git may take to look at the directory, in seconds.
GIT_TIMEOUT = 600.0


def binary(full: str) -> bool:
    """Whether the file at ``full`` is binary (a NUL in its first bytes):
    compiled, not written by hand."""
    try:
        with open(full, "rb") as handle:
            return b"\0" in handle.read(BINARY_PEEK)
    except OSError:
        return False


def matches(path: str, patterns: Sequence[str]) -> bool:
    """Whether ``path`` (relative, with ``/``) matches any of ``patterns``."""
    parts = path.split("/")
    for pattern in patterns:
        pattern = pattern.strip()
        if not pattern:
            continue
        if pattern.endswith("/"):
            if any(fnmatch.fnmatch(part, pattern[:-1]) for part in parts[:-1]):
                return True
        elif fnmatch.fnmatch(parts[-1], pattern) \
                or fnmatch.fnmatch(path, pattern):
            return True
    return False


@dataclass
class Changes:
    """What a test run changed, sorted by what it means."""

    #: Files outside the tests: (path, A/M/D).  They are undone.
    outside: List[Tuple[str, str]] = field(default_factory=list)
    #: Test files that were there before, changed or deleted.
    tests_changed: List[Tuple[str, str]] = field(default_factory=list)
    #: New test files.
    tests_added: List[str] = field(default_factory=list)
    #: What building the program left outside the tests (DB-047): build
    #: directories, compiled and binary files.  Left as they are.
    built: List[str] = field(default_factory=list)
    #: Whether the files outside the tests were put back as they were.
    undone: bool = False
    #: Why the changes could not be read or undone, if they could not.
    error: str = ""

    @staticmethod
    def describe(entries: Sequence[Tuple[str, str]], limit: int = 20) -> str:
        """``app.py (changed), old.py (deleted)``: for a comment."""
        words = {"A": "added", "M": "changed", "D": "deleted",
                 "T": "changed"}
        shown = [f"{path} ({words.get(kind, 'changed')})"
                 for path, kind in entries[:limit]]
        more = len(entries) - limit
        return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


class GuardError(Exception):
    """git failed, or is not installed."""


class Snapshot:
    """The state of a directory's files before a test run, kept in a
    private git store, to compare with and put back afterwards."""

    def __init__(self, directory: str) -> None:
        self.directory = directory
        self.store = ""
        self.before = ""

    def _git(self, *args: str) -> str:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("GIT_")}
        env.update(GIT_DIR=self.store, GIT_WORK_TREE=self.directory,
                   GIT_INDEX_FILE=os.path.join(self.store, "index"),
                   GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        try:
            done = subprocess.run(
                ["git", "-c", "core.autocrlf=false", "-c",
                 "core.safecrlf=false", "-c", "core.quotePath=false", *args],
                cwd=self.directory, env=env, capture_output=True, text=True,
                timeout=GIT_TIMEOUT)
        except FileNotFoundError as exc:
            raise GuardError("git is not installed") from exc
        except subprocess.TimeoutExpired as exc:
            raise GuardError(f"git took over {int(GIT_TIMEOUT)}s") from exc
        except OSError as exc:
            raise GuardError(f"git could not run: {exc}") from exc
        if done.returncode != 0:
            raise GuardError((done.stderr or done.stdout).strip()[:300]
                             or f"git {args[0]} failed")
        return done.stdout

    def _tree(self) -> str:
        self._git("add", "-A", "--ignore-errors", ".")
        return self._git("write-tree").strip()

    def take(self) -> "Snapshot":
        """Record the directory as it is now."""
        self.store = tempfile.mkdtemp(prefix="yardarm-snapshot-")
        try:
            subprocess.run(["git", "init", "-q", "--bare", self.store],
                           capture_output=True, check=True,
                           timeout=GIT_TIMEOUT)
        except FileNotFoundError as exc:
            self.close()
            raise GuardError("git is not installed") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            self.close()
            raise GuardError(f"git init failed: {exc}") from exc
        with open(os.path.join(self.store, "info", "exclude"), "w",
                  encoding="utf-8") as handle:
            handle.write("\n".join(ARTIFACTS) + "\n")
        try:
            self.before = self._tree()
        except GuardError:
            self.close()
            raise
        return self

    def compare(self, test_files: Sequence[str]) -> Changes:
        """What changed since :meth:`take`, sorted by ``test_files``."""
        after = self._tree()
        listing = self._git("diff-tree", "-r", "-z", "--name-status",
                            "--no-renames", self.before, after)
        fields = listing.split("\0")
        changes = Changes()
        for kind, path in zip(fields[0::2], fields[1::2]):
            if not path or matches(path, ARTIFACTS):
                continue
            kind = kind[:1]
            if matches(path, test_files):
                if kind == "A":
                    changes.tests_added.append(path)
                else:
                    changes.tests_changed.append((path, kind))
            elif matches(path, BUILD_OUTPUT) or (
                    kind != "D"
                    and binary(os.path.join(self.directory, path))):
                changes.built.append(path)
            else:
                changes.outside.append((path, kind))
        return changes

    def restore(self, entries: Sequence[Tuple[str, str]]) -> None:
        """Put ``entries`` back as they were at :meth:`take`: a new file is
        removed, a changed or deleted one written back."""
        back: List[str] = []
        for path, kind in entries:
            if kind == "A":
                full = os.path.join(self.directory, path)
                try:
                    if os.path.isdir(full) and not os.path.islink(full):
                        shutil.rmtree(full)
                    else:
                        os.remove(full)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    raise GuardError(f"could not remove {path}: {exc}") \
                        from exc
            else:
                back.append(path)
        for start in range(0, len(back), 200):
            self._git("checkout", self.before, "--", *back[start:start + 200])

    def close(self) -> None:
        if self.store:
            shutil.rmtree(self.store, ignore_errors=True)
            self.store = ""


def check_tester(snapshot: Optional[Snapshot], test_files: Sequence[str]
                 ) -> Optional[Changes]:
    """Compare after a test run, undo what was changed outside the tests,
    and let the store go; None when there was no snapshot."""
    if snapshot is None:
        return None
    try:
        changes = snapshot.compare(test_files)
    except GuardError as exc:
        snapshot.close()
        return Changes(error=str(exc))
    try:
        if changes.outside:
            snapshot.restore(changes.outside)
            changes.undone = True
    except GuardError as exc:
        changes.error = str(exc)
    finally:
        snapshot.close()
    return changes


def summary(changes: Optional[Changes]) -> Dict[str, object]:
    """What a run record keeps of a tester's changes."""
    if changes is None:
        return {}
    kept: Dict[str, object] = {
        "outside": [path for path, _ in changes.outside],
        "tests_changed": [path for path, _ in changes.tests_changed],
        "tests_added": list(changes.tests_added)}
    if changes.built:
        kept["built"] = list(changes.built)
    return kept
