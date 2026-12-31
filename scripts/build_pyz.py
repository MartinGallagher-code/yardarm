#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Build what a release holds: ``python3 scripts/build_pyz.py DIR``.

Writes into DIR:

- ``yardarm.pyz``: the whole program in one file that Python runs
- ``yardarm.pyz.sha256``: its checksum, as ``shasum -a 256 -c`` reads it
- ``notes.md``: this version's section of the changelog

and prints the version.  The same source gives the same bytes: the files go
in by name, with one fixed date.  CI's release job runs this on every merge
to main (DB-064).
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "yardarm.pyz"
MAIN = "from yardarm.app import main\nraise SystemExit(main())\n"
DATE = (2026, 1, 1, 0, 0, 0)


def version() -> str:
    found = re.search(r'^__version__ = "([^"]+)"',
                      (ROOT / "yardarm/__init__.py").read_text("utf-8"), re.M)
    if not found:
        raise SystemExit("build_pyz: yardarm/__init__.py has no __version__")
    return found.group(1)


def notes(wanted: str) -> str:
    """The changelog's section for one version, without its heading."""
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    for section in re.split(r"^## ", text, flags=re.M)[1:]:
        heading, _, body = section.partition("\n")
        if heading.split()[0] == wanted and body.strip():
            return body.strip() + "\n"
    raise SystemExit(f"build_pyz: CHANGELOG.md says nothing about {wanted}")


def build(target: Path) -> None:
    files = {"__main__.py": MAIN.encode(),
             "LICENSE": (ROOT / "LICENSE").read_bytes()}
    for path in (ROOT / "yardarm").rglob("*.py"):
        files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    with open(target, "wb") as out:
        out.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(out, "w") as archive:
            for name in sorted(files):
                entry = zipfile.ZipInfo(name, DATE)
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, files[name])
    os.chmod(target, 0o755)


def main(argv: list) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        print("usage: build_pyz.py DIR", file=sys.stderr)
        return 2
    folder = Path(argv[0])
    folder.mkdir(parents=True, exist_ok=True)
    now = version()
    (folder / "notes.md").write_text(notes(now), "utf-8")
    build(folder / NAME)
    digest = hashlib.sha256((folder / NAME).read_bytes()).hexdigest()
    (folder / f"{NAME}.sha256").write_text(f"{digest}  {NAME}\n", "utf-8")
    print(now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
