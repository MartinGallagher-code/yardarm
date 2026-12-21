# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Holding the tester to the tests: what counts as a test, and the
snapshot that tells a tester's changes apart (DB-021)."""

from __future__ import annotations

import os
import shutil

import pytest

from yardarm import guard
from yardarm.guard import DEFAULT_TEST_FILES, Changes, Snapshot, matches

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git is not installed")


@pytest.mark.parametrize("path, is_test", [
    ("tests/test_app.py", True),
    ("pkg/tests/helpers.py", True),
    ("test_app.py", True),
    ("src/app_test.go", True),
    ("web/button.test.js", True),
    ("web/button.spec.ts", True),
    ("web/__tests__/button.js", True),
    ("conftest.py", True),
    ("app.py", False),
    ("src/testing.py", False),
    ("tests.py", False),
    ("contest/app.py", False),
])
def test_what_counts_as_a_test(path, is_test):
    assert matches(path, DEFAULT_TEST_FILES) is is_test


def test_a_pattern_list_of_your_own():
    assert matches("checks/a.py", ["checks/"])
    assert matches("a_check.py", [" *_check.py ", ""])
    assert not matches("tests/a.py", ["checks/"])
    assert matches("docs/guide.md", ["docs/*.md"])


def test_changes_are_described_for_a_comment():
    entries = [(f"f{n}.py", "M") for n in range(22)] + [("x.py", "A")]
    text = Changes.describe(entries)
    assert text.startswith("f0.py (changed), f1.py (changed)")
    assert text.endswith("and 3 more")
    assert Changes.describe([("gone.py", "D")]) == "gone.py (deleted)"


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


@needs_git
def test_a_snapshot_tells_changes_apart_and_puts_them_back(tmp_path):
    folder = str(tmp_path / "work")
    write(folder, "app.py", "built\n")
    write(folder, "lib/util.py", "util\n")
    write(folder, "tests/test_app.py", "old test\n")
    write(folder, ".gitignore", "*.log\n")
    write(folder, ".venv/lib/thing.py", "installed\n")
    snapshot = Snapshot(folder).take()
    store = snapshot.store
    write(folder, "app.py", "hacked\n")
    os.remove(os.path.join(folder, "lib/util.py"))
    write(folder, "new/module.py", "new\n")
    write(folder, "tests/test_app.py", "weakened\n")
    write(folder, "tests/test_new.py", "new test\n")
    write(folder, "run.log", "ignored by the project\n")
    write(folder, ".venv/lib/other.py", "installed by the tester\n")
    write(folder, ".coverage", "data\n")
    changes = guard.check_tester(snapshot, DEFAULT_TEST_FILES)
    assert changes is not None and not changes.error
    assert sorted(changes.outside) == [("app.py", "M"), ("lib/util.py", "D"),
                                       ("new/module.py", "A")]
    assert changes.tests_changed == [("tests/test_app.py", "M")]
    assert changes.tests_added == ["tests/test_new.py"]
    assert changes.undone
    read = lambda name: open(os.path.join(folder, name)).read()  # noqa: E731
    assert read("app.py") == "built\n"
    assert read("lib/util.py") == "util\n"
    assert not os.path.exists(os.path.join(folder, "new/module.py"))
    assert read("tests/test_app.py") == "weakened\n"     # tests stay
    assert read(".venv/lib/other.py") == "installed by the tester\n"
    assert not os.path.exists(store)                     # the store is gone
    assert guard.summary(changes)["outside"] == \
        ["app.py", "lib/util.py", "new/module.py"]
    assert guard.summary(None) == {}
    assert guard.check_tester(None, DEFAULT_TEST_FILES) is None


@needs_git
def test_a_snapshot_inside_a_git_worktree_leaves_its_repository_alone(
        tmp_path):
    import subprocess
    folder = str(tmp_path / "repo")
    write(folder, "app.py", "one\n")
    subprocess.run(["git", "init", "-q", folder], check=True)
    before = subprocess.run(["git", "-C", folder, "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    snapshot = Snapshot(folder).take()
    write(folder, "app.py", "two\n")
    changes = guard.check_tester(snapshot, DEFAULT_TEST_FILES)
    assert changes is not None and changes.outside == [("app.py", "M")]
    assert open(os.path.join(folder, "app.py")).read() == "one\n"
    after = subprocess.run(["git", "-C", folder, "status", "--porcelain"],
                           capture_output=True, text=True).stdout
    assert after == before


def test_without_git_there_is_no_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(guard.GuardError, match="git is not installed"):
        Snapshot(str(tmp_path)).take()


@needs_git
def test_what_a_build_leaves_is_not_a_change(tmp_path):
    folder = str(tmp_path / "work")
    write(folder, "src/main.c", "int main(void) { return 0; }\n")
    write(folder, "tests/test_main.sh", "./build/main\n")
    write(folder, "app.jar", "old jar\n")
    snapshot = Snapshot(folder).take()
    # The test compiles the program: build output, compiled and binary
    # files appear or change; and one source is changed, which still counts.
    write(folder, "build/main", "\x7fELF\x00\x01binary")
    write(folder, "build/CMakeCache.txt", "text, but in build/\n")
    write(folder, "src/main.o", "\x00object")
    write(folder, "target/classes/App.class", "class")
    write(folder, "app.jar", "new jar\n")
    write(folder, "tools/helper", "\x00\x01a binary anywhere\n")
    write(folder, "src/main.c", "int main(void) { return 1; }\n")
    changes = guard.check_tester(snapshot, DEFAULT_TEST_FILES)
    assert changes is not None and not changes.error
    assert changes.outside == [("src/main.c", "M")]
    assert sorted(changes.built) == [
        "app.jar", "build/CMakeCache.txt", "build/main", "src/main.o",
        "target/classes/App.class", "tools/helper"]
    # Only the source is put back; what the build made is left as it is.
    assert open(os.path.join(folder, "src/main.c")).read() == \
        "int main(void) { return 0; }\n"
    assert os.path.exists(os.path.join(folder, "build/main"))
    assert open(os.path.join(folder, "app.jar")).read() == "new jar\n"
    assert set(guard.summary(changes)["built"]) == set(changes.built)


def test_a_binary_file_is_told_from_text(tmp_path):
    text = tmp_path / "a.txt"
    text.write_text("plain\n")
    blob = tmp_path / "a.bin"
    blob.write_bytes(b"\x00\x01\x02")
    assert not guard.binary(str(text)) and guard.binary(str(blob))
    assert not guard.binary(str(tmp_path / "missing"))
