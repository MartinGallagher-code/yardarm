# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""What a release holds (DB-064): one file that runs, the same every time."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

import yardarm

ROOT = Path(__file__).resolve().parent.parent


def run(*argv, cwd):
    return subprocess.run([sys.executable, *map(str, argv)], cwd=cwd,
                          capture_output=True, text=True)


def test_the_release_files(tmp_path):
    first, again = tmp_path / "one", tmp_path / "two"
    for folder in (first, again):
        built = run(ROOT / "scripts/build_pyz.py", folder, cwd=tmp_path)
        assert (built.stdout, built.stderr) == (yardarm.__version__ + "\n", "")
    program = first / "yardarm.pyz"
    data = program.read_bytes()
    assert data == (again / "yardarm.pyz").read_bytes()
    assert (first / "yardarm.pyz.sha256").read_text() == \
        f"{hashlib.sha256(data).hexdigest()}  yardarm.pyz\n"

    names = set(zipfile.ZipFile(program).namelist())
    assert names == {"__main__.py", "LICENSE"} | {
        f"yardarm/{path.name}" for path in (ROOT / "yardarm").glob("*.py")}
    # Nothing else in the package folder that a release would leave out.
    assert {path.suffix for path in (ROOT / "yardarm").iterdir()
            if path.name != "__pycache__"} == {".py"}

    # From a folder of its own, so it is the file that runs, not the source.
    said = run("-I", program, "-V", cwd=tmp_path)
    assert said.stdout.split() == ["yardarm", yardarm.__version__], said.stderr
    direct = subprocess.run([str(program), "--help"], cwd=tmp_path,
                            capture_output=True, text=True)
    assert "--root" in direct.stdout, direct.stderr

    text = (first / "notes.md").read_text("utf-8")
    assert text.strip() and "\n## " not in text


def test_it_says_how_to_use_it(tmp_path):
    assert run(ROOT / "scripts/build_pyz.py", cwd=tmp_path).returncode == 2
