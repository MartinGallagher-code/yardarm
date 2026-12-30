# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A project's manual: a book about the program, kept in step with the code.

The manual lives in the project's workspace, in ``manual/``, laid out the
way the books repository lays out a book, so that it can be dropped into
that repository's KDP build as it is:

``manual/book.json``
    the title, author, edition, year, licence, blurb, the reading order
    (``front`` and ``parts``), and the ``motif``.
``manual/parts/N-name.md``
    one line each: ``# Getting Started {.part}``.
``manual/chapters/NN-name.md``
    Pandoc Markdown, one chapter each: ``# Title {#id}`` first, ``##``
    sections, and index marks, ``[]{.ix t="term!sub; other term"}``.
``manual/motif.json``
    the book's look: what it evokes, its colours, its type and an ornament.
``manual/cover.latex``
    the paperback's cover in that look, filling the books repository's
    ``@@field@@`` slots (:data:`COVER_FIELDS`), for its KDP build.
``manual/cover.svg``
    the front cover's art, the same picture, for the built page's title.

The agents write and rewrite the chapters (docs tickets, :mod:`engine`);
this module gives a new manual its frame (:func:`create`), the looks to
choose from (:data:`MOTIFS`, :func:`parse_motifs`), the checks a manual has
to pass before its ticket goes to Review (:func:`check`), and a build that
needs nothing but Python (:func:`build_html`): one page with the title, the
copyright page, the contents, every part and chapter, and the index, which
prints as a book from any browser.

``python -m yardarm.manual check|build DIR`` runs the check or the build
on a manual's folder from the shell.
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import manualsizes

#: The manual's folder, inside the project's workspace.
MANUAL_DIR = "manual"
#: The licences a manual's text may carry: (name, address).
LICENCES: Dict[str, Tuple[str, str]] = {
    "CC-BY-SA-4.0": ("the Creative Commons Attribution-ShareAlike 4.0 "
                     "International licence (CC BY-SA 4.0)",
                     "https://creativecommons.org/licenses/by-sa/4.0/"),
    "CC-BY-4.0": ("the Creative Commons Attribution 4.0 International "
                  "licence (CC BY 4.0)",
                  "https://creativecommons.org/licenses/by/4.0/"),
    "CC-BY-NC-SA-4.0": ("the Creative Commons Attribution-NonCommercial-"
                        "ShareAlike 4.0 International licence "
                        "(CC BY-NC-SA 4.0)",
                        "https://creativecommons.org/licenses/by-nc-sa/4.0/"),
    "CC0-1.0": ("the Creative Commons CC0 1.0 Universal dedication (CC0)",
                "https://creativecommons.org/publicdomain/zero/1.0/"),
}
LICENCE_TERMS = {
    "CC-BY-SA-4.0": "you may copy, share and adapt it, for any purpose, "
                    "provided you credit the author and share what you make "
                    "under the same licence.",
    "CC-BY-4.0": "you may copy, share and adapt it, for any purpose, "
                 "provided you credit the author.",
    "CC-BY-NC-SA-4.0": "you may copy, share and adapt it, but not for "
                       "commercial purposes, provided you credit the author "
                       "and share what you make under the same licence.",
    "CC0-1.0": "the author has waived every right to it that the law "
               "allows; you may use it in any way, without asking.",
}
SOFTWARE_LICENCES = {
    "GPL-3.0-or-later": "the GNU General Public License, version 3 or later",
    "MIT": "the MIT License",
    "Apache-2.0": "the Apache License, version 2.0",
    "BSD-3-Clause": "the 3-clause BSD License",
}
#: Words that mark text nobody has written yet.
PLACEHOLDER = re.compile(r"\b(TODO|TBD|FIXME|XXX|[Ll]orem ipsum)\b")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
INDEX_MARK = re.compile(r'\[([^\]]*)\]\{\.ix t="([^"]*)"\}')
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*(\{[^}]*\})?\s*$")

#: The title every cover-drawing docs ticket starts with.
COVER_TITLE = "Manual: draw the cover"
#: The slots the books repository's build fills in a cover.latex.
COVER_FIELDS = frozenset((
    "art", "author", "barcode", "bleed", "blurb", "category", "cover-height",
    "cover-width", "describes", "detail", "detail-caption", "edition",
    "headline", "imprint", "kicker", "licence-line", "notes", "source",
    "spine", "spine-text", "tagline", "title", "title-lines", "trim-height",
    "trim-width", "version"))
#: The slots a cover cannot do without: its size, its spine, its words and
#: the barcode's place.
COVER_NEEDS = ("cover-width", "cover-height", "trim-width", "trim-height",
               "bleed", "spine", "spine-text", "title-lines", "author",
               "blurb", "barcode")
#: LaTeX that reaches outside the cover: never in one.
COVER_FORBIDDEN = re.compile(r"\\(write18|immediate\s*\\write|openout|"
                             r"directlua|ShellEscape|input\s*\{\s*/)")
#: The largest cover.svg the title page takes.
SVG_LIMIT = 400_000


# ---------------------------------------------------------------------------
# Motifs: the book's look
# ---------------------------------------------------------------------------

@dataclass
class Motif:
    """What a book looks like, and what the look is meant to call to mind.

    ``field`` is the deep colour of the title page and the cover, ``accent``
    the colour of rules, numbers and the ornament, ``ink`` the text's and
    ``paper`` the page's.  The fonts are CSS font lists, the first choice
    first.  ``source`` says where it came from: ``builtin``, ``suggested``
    (by an agent) or ``yours``.
    """

    key: str
    name: str
    description: str
    field: str = "#1f3a4d"
    accent: str = "#c08a2e"
    ink: str = "#1c232b"
    paper: str = "#fbf9f4"
    ornament: str = "✦"
    heading_font: str = "'Gill Sans', 'Cabin', 'Helvetica Neue', sans-serif"
    body_font: str = "'EB Garamond', Garamond, Georgia, serif"
    code_font: str = "'JetBrains Mono', 'DejaVu Sans Mono', monospace"
    source: str = "builtin"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Motif":
        base = cls(key="", name="", description="")
        out = cls(key=str(data.get("key") or slug(str(data.get("name", "")))
                          or "motif"),
                  name=str(data.get("name") or "Untitled look").strip(),
                  description=str(data.get("description") or "").strip())
        for name in ("field", "accent", "ink", "paper"):
            value = str(data.get(name) or "").strip()
            setattr(out, name, value if HEX.match(value)
                    else getattr(base, name))
        for name in ("ornament", "heading_font", "body_font", "code_font"):
            value = str(data.get(name) or "").strip()
            if value and len(value) < 200 and not re.search(r"[;{}<>]",
                                                           value):
                setattr(out, name, value)
        out.ornament = out.ornament[:2]
        source = str(data.get("source") or "builtin")
        out.source = source if source in ("builtin", "suggested", "yours") \
            else "builtin"
        return out


MOTIFS: List[Motif] = [
    Motif("chart-room", "Chart room",
          "A ship's instrument at night: a deep sea-green field, brass "
          "rules and numbers, the rhumb lines of an old chart and a "
          "compass card. For tools that find their way through a fleet.",
          field="#12332e", accent="#b8913a", ink="#1d2b28", paper="#fbf8ef",
          ornament="✵",
          heading_font="'Cabin', 'Gill Sans', sans-serif",
          body_font="'EB Garamond', Garamond, Georgia, serif",
          code_font="'Hack', 'DejaVu Sans Mono', monospace"),
    Motif("rack-room", "Rack room",
          "A network rack: deep navy ruled into rack units, a switch's "
          "faceplate of ports with some links lit green, an asset tag for "
          "the author. For tools about networks and machines.",
          field="#14213d", accent="#2fbf71", ink="#1b2433", paper="#fbfcfe",
          ornament="▦",
          heading_font="'IBM Plex Sans', 'Helvetica Neue', sans-serif",
          body_font="'IBM Plex Serif', Georgia, serif",
          code_font="'IBM Plex Mono', 'DejaVu Sans Mono', monospace"),
    Motif("drafting-sheet", "Drafting sheet",
          "An engineer's drawing: blueprint blue, a fine grid, dimension "
          "lines and a title block in the corner. For tools that lay "
          "things out or measure them.",
          field="#1f4e79", accent="#e8a33d", ink="#1a2a3a", paper="#fdfdfb",
          ornament="⌖",
          heading_font="'Inter', 'Helvetica Neue', sans-serif",
          body_font="'TeX Gyre Pagella', Palatino, 'Book Antiqua', serif",
          code_font="'JetBrains Mono', 'DejaVu Sans Mono', monospace"),
    Motif("ledger", "Ledger",
          "A clerk's ledger: oxblood cloth, cream paper ruled in columns, "
          "copperplate headings and a fleuron. For tools that keep "
          "records, logs and accounts.",
          field="#5a1f24", accent="#9c7a3c", ink="#2a1d1a", paper="#fbf6ea",
          ornament="❦",
          heading_font="'Libre Caslon Display', 'Big Caslon', serif",
          body_font="'Libre Caslon Text', 'Baskerville', Georgia, serif",
          code_font="'Courier Prime', 'Courier New', monospace"),
    Motif("field-notebook", "Field notebook",
          "A surveyor's field book: olive cloth, kraft paper, pencil "
          "marks and a triangulation point. For tools that go out and "
          "test things in the field.",
          field="#4b5320", accent="#c46a2b", ink="#26271d", paper="#f7f3e6",
          ornament="△",
          heading_font="'Alegreya Sans', 'Gill Sans', sans-serif",
          body_font="'Alegreya', Georgia, serif",
          code_font="'Courier Prime', 'DejaVu Sans Mono', monospace"),
]
MOTIF_BY_KEY = {m.key: m for m in MOTIFS}


def parse_motifs(text: str) -> List[Motif]:
    """The motifs an agent suggested, from its answer's JSON."""
    from .prompts import extract_json
    data = extract_json(text or "", ("motifs",))
    if not data or not isinstance(data.get("motifs"), list):
        return []
    out = []
    for item in data["motifs"][:6]:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        motif = Motif.from_dict({**item, "source": "suggested"})
        if motif.description:
            out.append(motif)
    return out


def load_motif(directory: str) -> Optional[Motif]:
    data = _read_json(os.path.join(directory, "motif.json"))
    return Motif.from_dict(data) if data else None


def save_motif(directory: str, motif: Motif) -> None:
    _write_json(os.path.join(directory, "motif.json"), motif.to_dict())


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def slug(text: str) -> str:
    """A heading's id as GitHub makes one: "What it does?" -> "what-it-does"."""
    text = re.sub(r"`|\*|_", "", text.lower())
    text = re.sub(r"[^\w\- ]", "", text)
    return re.sub(r"\s+", "-", text.strip())


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def exists(directory: str) -> bool:
    return os.path.isfile(os.path.join(directory, "book.json"))


def git_author(directory: str) -> str:
    try:
        return subprocess.run(["git", "config", "user.name"], cwd=directory,
                              capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# ---------------------------------------------------------------------------
# A new manual's frame
# ---------------------------------------------------------------------------

STANDARD_PARTS = [
    ("parts/1-getting-started.md", "Getting Started"),
    ("parts/2-guide.md", "Guide"),
    ("parts/3-reference.md", "Reference"),
]

PREFACE = """# Preface {{#preface}}

This is the manual for {name}. The agents write it from the program's own
code and documentation, and rewrite it as the program changes; until the
first chapters are written, this page is all there is.
"""


def create(directory: str, name: str, author: str, motif: Motif,
           licence: str = "CC-BY-SA-4.0",
           software_licence: str = "GPL-3.0-or-later",
           repository: str = "") -> None:
    """Write a new manual's frame into ``directory``: book.json, the parts,
    a preface, the motif.  The chapters are the agents' to write."""
    os.makedirs(os.path.join(directory, "chapters"), exist_ok=True)
    os.makedirs(os.path.join(directory, "parts"), exist_ok=True)
    book = {
        "title": name,
        "subtitle": "A Guide and Reference",
        "author": author,
        "edition": "First edition",
        "year": time.localtime().tm_year,
        "imprint": "Imprint: Independently published",
        "publisher": "Independently published",
        "isbn": {"print": "", "ebook": "", "placeholder": ""},
        "licence": licence if licence in LICENCES else "CC-BY-SA-4.0",
        "software": {"name": name, "version": "",
                     "licence": software_licence, "repository": repository},
        "ai-note": "Drafted with the help of an AI model from the program's "
                   "own code and documentation, and kept in step with the "
                   "program by the same means; a person reviewed every "
                   "change before it was taken.",
        "blurb": [],
        "cover": {"title-lines": [name], "kicker": "A guide and reference",
                  "tagline": "", "category": "Computing"},
        "motif": "motif.json",
        "size": "",                    # chosen when the manual is planned
        "front": ["chapters/00-preface.md"],
        "parts": [{"file": f, "chapters": []} for f, _ in STANDARD_PARTS],
    }
    _write_json(os.path.join(directory, "book.json"), book)
    for path, title in STANDARD_PARTS:
        with open(os.path.join(directory, path), "w",
                  encoding="utf-8") as handle:
            handle.write(f"# {title} {{.part}}\n")
    preface = os.path.join(directory, "chapters", "00-preface.md")
    if not os.path.exists(preface):
        with open(preface, "w", encoding="utf-8") as handle:
            handle.write(PREFACE.format(name=name))
    save_motif(directory, motif)


def _drop(path: str, generated: bool) -> None:
    """Remove a file yardarm wrote itself and nobody has written since."""
    if generated:
        try:
            os.remove(path)
        except OSError:
            pass


def apply_outline(directory: str, outline: Dict[str, Any],
                  lines: int = 0) -> None:
    """List a whole manual's outline in book.json -- its parts and, in
    order, their chapters -- and give each part its one-line file.

    With a size (:mod:`manualsizes`), the manual takes its shape: only a
    book has a preface, and what yardarm wrote for a larger one and nobody
    has touched is taken away.  Written files no longer listed are left for
    the writer, whom the check tells about them.
    """
    book = load_book(directory)
    book["parts"] = [
        dict({"file": part["file"]} if part.get("file") else {},
             chapters=[c["file"] for c in part["chapters"]])
        for part in outline.get("parts") or []]
    if outline.get("size"):
        size = manualsizes.BY_KEY[outline["size"]]
        book["size"] = size.key
        book["form"] = str(outline.get("form") or "")
        book["planned-lines"] = lines
        preface = "chapters/00-preface.md"
        path = os.path.join(directory, preface)
        blank = PREFACE.format(name=str(book.get("title") or ""))
        if size.full:
            if not book.get("front"):
                book["front"] = [preface]
            if not os.path.exists(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(blank)
        else:
            book["front"] = []
            _drop(path, _read(path) == blank)
        if book.get("subtitle") in [s.subtitle for s in manualsizes.SIZES]:
            book["subtitle"] = size.subtitle
        cover = book.get("cover")
        if isinstance(cover, dict) and not size.full \
                and cover.get("kicker") == "A guide and reference":
            cover["kicker"] = ""
        for old, title in STANDARD_PARTS:
            if old not in [p.get("file") for p in book["parts"]]:
                old = os.path.join(directory, old)
                _drop(old, _read(old) == f"# {title} {{.part}}\n")
    _write_json(os.path.join(directory, "book.json"), book)
    os.makedirs(os.path.join(directory, "chapters"), exist_ok=True)
    for part in outline.get("parts") or []:
        if not part.get("file"):
            continue
        path = os.path.join(directory, part["file"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"# {part['title']} {{.part}}\n")


def load_book(directory: str) -> Dict[str, Any]:
    return _read_json(os.path.join(directory, "book.json")) or {}


def has_chapters(book: Dict[str, Any]) -> bool:
    """Whether any chapter has been written, beyond the frame's preface."""
    return any(kind == "chapter" for kind, _path in reading_order(book))


def reading_order(book: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Every file of the book in order: (kind, path), kind one of
    ``front``, ``part`` and ``chapter``."""
    out: List[Tuple[str, str]] = []
    for path in book.get("front") or []:
        out.append(("front", str(path)))
    for part in book.get("parts") or []:
        if not isinstance(part, dict):
            continue
        if part.get("file"):
            out.append(("part", str(part["file"])))
        for path in part.get("chapters") or []:
            out.append(("chapter", str(path)))
    for path in book.get("back") or []:
        out.append(("front", str(path)))
    return out


# ---------------------------------------------------------------------------
# The copyright page
# ---------------------------------------------------------------------------

def build_facts(directory: str) -> Dict[str, str]:
    """The commit and date a build is made from."""
    commit = date = ""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"], cwd=directory,
            capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    date = time.strftime("%Y-%m-%d")
    return {"commit": commit, "date": date}


def copyright_lines(book: Dict[str, Any], facts: Dict[str, str]) -> List[str]:
    """The copyright page, a paragraph a line, in the books repository's
    form: what it is, the copyright, the licence, the software's licence,
    trademarks, how it was written, the ISBN, the imprint, the build."""
    title = str(book.get("title") or "")
    subtitle = str(book.get("subtitle") or "")
    author = str(book.get("author") or "")
    year = book.get("year") or time.localtime().tm_year
    software = book.get("software") or {}
    sw_name = str(software.get("name") or "")
    sw_version = str(software.get("version") or "")
    licence = str(book.get("licence") or "CC-BY-SA-4.0")
    name, url = LICENCES.get(licence, LICENCES["CC-BY-SA-4.0"])
    lines = [
        f"**{title}{': ' + subtitle if subtitle else ''}**",
        f"{book.get('edition') or 'First edition'}"
        + (f", describing {sw_name} {sw_version}." if sw_name and sw_version
           else f", describing {sw_name}." if sw_name else "."),
        f"Copyright © {year} {author}.",
        f"This book is licensed under {name}: "
        f"{LICENCE_TERMS.get(licence, '')} The licence: <{url}>.",
    ]
    sw_licence = str(software.get("licence") or "")
    if sw_licence and sw_name:
        words = SOFTWARE_LICENCES.get(sw_licence, sw_licence)
        line = f"{sw_name} is free software, licensed under {words}."
        if software.get("repository"):
            line += f" Its source: <{software['repository']}>."
        lines.append(line)
    lines.append("Product and company names mentioned in this book are the "
                 "trademarks of their owners, used only to describe what "
                 "they are.")
    if book.get("ai-note"):
        lines.append(str(book["ai-note"]))
    isbn = book.get("isbn") or {}
    if isinstance(isbn, dict) and isbn.get("print"):
        lines.append(f"ISBN {isbn['print']} (paperback)"
                     + (f"; {isbn['ebook']} (eBook)" if isbn.get("ebook")
                        else "") + ".")
    if book.get("imprint"):
        lines.append(str(book["imprint"]))
    built = f"Built on {facts.get('date', '')}"
    if facts.get("commit"):
        built += f" from commit {facts['commit']}"
    lines.append(built + ".")
    return lines


# ---------------------------------------------------------------------------
# Checking a manual
# ---------------------------------------------------------------------------

@dataclass
class _Chapter:
    kind: str
    path: str
    text: str
    title: str = ""
    ident: str = ""
    ids: List[str] = field(default_factory=list)
    marks: int = 0


def fence_info(line: str) -> Tuple[str, List[str]]:
    """A code fence's language and classes: ```` ```bash {.run} ```` and
    ```` ```{.bash .run} ```` are both ``("bash", ["run"])``."""
    info = line.strip()[3:].strip()
    classes: List[str] = []
    attrs = re.search(r"\{([^}]*)\}", info)
    if attrs:
        classes = [word[1:] for word in attrs.group(1).split()
                   if word.startswith(".") and len(word) > 1]
        info = info[:attrs.start()] + info[attrs.end():]
    words = info.split()
    if words:
        return words[0].lstrip("."), classes
    return (classes[0], classes[1:]) if classes else ("", [])


def _scan(directory: str, kind: str, path: str) -> _Chapter:
    text = _read(os.path.join(directory, path))
    out = _Chapter(kind, path, text)
    fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        match = HEADING.match(line)
        if match:
            attrs = match.group(3) or ""
            ident = re.search(r"#([\w\-:.]+)", attrs)
            ident_text = ident.group(1) if ident else slug(match.group(2))
            if not out.title:
                out.title = match.group(2)
                out.ident = ident.group(1) if ident else ""
            out.ids.append(ident_text)
        for extra in re.finditer(r"\{#([\w\-:.]+)\}", line):
            if not HEADING.match(line):
                out.ids.append(extra.group(1))
        out.marks += len(INDEX_MARK.findall(line))
    return out


def check(directory: str) -> List[str]:
    """Everything wrong with the manual in ``directory``; empty when it is
    ready for a person to review.  Nothing here judges the prose: that is
    the tester's.  This is what a build would trip on, and the book's
    frame -- the copyright page's facts, every chapter listed and present,
    an id on every chapter, links that land, an index that has entries."""
    problems: List[str] = []
    book = _read_json(os.path.join(directory, "book.json"))
    if book is None:
        return [f"{MANUAL_DIR}/book.json is missing or is not a JSON object"]
    for key in ("title", "author", "year", "edition", "licence"):
        if not book.get(key):
            problems.append(f"book.json has no {key}")
    if book.get("licence") and book["licence"] not in LICENCES:
        problems.append(f"book.json's licence {book['licence']!r} is not one "
                        f"of {', '.join(LICENCES)}")
    if load_motif(directory) is None:
        problems.append("motif.json is missing: choose a motif")
    size = manualsizes.of(book)
    order = reading_order(book)
    chapters = [c for c in order if c[0] == "chapter"]
    if len(chapters) > size.max_chapters:
        problems.append(f"the manual is a {size.name}, which has at most "
                        f"{size.max_chapters} chapter"
                        f"{'' if size.max_chapters == 1 else 's'}, and it "
                        f"has {len(chapters)}: say it in fewer")
    if not chapters:
        problems.append("the book has no chapters yet: list them in "
                        "book.json's parts")
    for part in book.get("parts") or []:
        if isinstance(part, dict) and not part.get("chapters"):
            problems.append(f"part {part.get('file', '?')} has no chapters")
    seen: Dict[str, str] = {}
    scanned: List[_Chapter] = []
    listed = set()
    for kind, path in order:
        listed.add(os.path.normpath(path))
        if not os.path.isfile(os.path.join(directory, path)):
            problems.append(f"{path} is listed in book.json but missing")
            continue
        item = _scan(directory, kind, path)
        scanned.append(item)
        if kind == "part":
            first_line = item.text.strip().splitlines()[0] \
                if item.text.strip() else ""
            if "{.part}" not in first_line:
                problems.append(f"{path} should be one line: "
                                f"'# Name {{.part}}'")
            continue
        if not item.title:
            problems.append(f"{path} has no '# Title {{#id}}' heading")
            continue
        if not item.ident:
            problems.append(f"{path}: its heading needs an id, "
                            f"'# {item.title} {{#some-id}}'")
        for ident in item.ids:
            if ident in seen and seen[ident] != path:
                problems.append(f"{path}: the id #{ident} is used in "
                                f"{seen[ident]} too")
            seen.setdefault(ident, path)
        found = PLACEHOLDER.search(item.text)
        if found:
            problems.append(f"{path} still holds '{found.group(0)}'")
        if size.index and kind == "chapter" and item.marks == 0 \
                and "glossary" not in path.lower():
            problems.append(f"{path} has no index marks "
                            f"([]{{.ix t=\"term\"}})")
    chapters_dir = os.path.join(directory, "chapters")
    if os.path.isdir(chapters_dir):
        for name in sorted(os.listdir(chapters_dir)):
            rel = os.path.normpath(os.path.join("chapters", name))
            if name.endswith(".md") and rel not in listed:
                problems.append(f"chapters/{name} is not listed in "
                                f"book.json")
    for item in scanned:
        for target in re.findall(r"\]\(#([\w\-:.]+)\)", item.text):
            if target not in seen:
                problems.append(f"{item.path} links to #{target}, which no "
                                f"heading has")
    problems.extend(check_cover(directory))
    words = sum(len(item.text.split()) for item in scanned)
    if size.most and words > size.most:
        problems.append(f"the manual is a {size.name} and runs to {words} "
                        f"words: cut it to {size.most} at most, about "
                        f"{size.aim} if it can be")
    if size.index and chapters and sum(c.marks for c in scanned) < 3:
        problems.append("the index would be nearly empty: mark the terms a "
                        "reader will look up")
    return problems


# ---------------------------------------------------------------------------
# The cover
# ---------------------------------------------------------------------------

def _svg_problems(path: str) -> List[str]:
    """What keeps cover.svg off the title page: it must be a plain picture,
    with nothing that runs and nothing fetched from elsewhere."""
    import xml.etree.ElementTree as ET
    try:
        size = os.path.getsize(path)
    except OSError:
        return ["cover.svg is missing"]
    if size > SVG_LIMIT:
        return [f"cover.svg is {size // 1000} kB; keep it under "
                f"{SVG_LIMIT // 1000} kB"]
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return [f"cover.svg is not well-formed XML: {exc}"]
    problems = []
    if not root.tag.endswith("svg"):
        problems.append("cover.svg's root is not <svg>")
    if not root.get("viewBox"):
        problems.append("cover.svg needs a viewBox, so that it scales")
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in ("script", "foreignObject", "iframe", "object", "embed"):
            problems.append(f"cover.svg holds a <{tag}>; draw it instead")
            break
        bad = [k for k in element.attrib if k.lower().startswith("on")]
        hrefs = [v for k, v in element.attrib.items()
                 if k.endswith("href") and not v.startswith("#")
                 and not v.startswith("data:image/")]
        if bad or hrefs:
            problems.append("cover.svg has event handlers or links to "
                            "other files; keep everything in it")
            break
    return problems


def check_cover(directory: str, required: bool = False) -> List[str]:
    """What is wrong with the manual's cover files; with ``required``, their
    absence is wrong too."""
    problems: List[str] = []
    latex = os.path.join(directory, "cover.latex")
    svg = os.path.join(directory, "cover.svg")
    if os.path.isfile(latex):
        text = _read(latex)
        used = set(re.findall(r"@@([a-z0-9-]+)@@", text))
        if "\\documentclass" not in text:
            problems.append("cover.latex has no \\documentclass")
        missing = [f for f in COVER_NEEDS if f not in used]
        if missing:
            problems.append("cover.latex leaves out "
                            + ", ".join(f"@@{f}@@" for f in missing))
        unknown = sorted(used - COVER_FIELDS)
        if unknown:
            problems.append("cover.latex uses slots the build does not fill: "
                            + ", ".join(f"@@{f}@@" for f in unknown))
        if COVER_FORBIDDEN.search(text):
            problems.append("cover.latex writes files or runs commands; a "
                            "cover only draws")
        if text.count("{") != text.count("}"):
            problems.append("cover.latex's braces do not balance")
    elif required:
        problems.append("cover.latex is missing")
    if os.path.isfile(svg):
        problems.extend(_svg_problems(svg))
    elif required:
        problems.append("cover.svg is missing")
    return problems


def _cover_art(directory: str) -> str:
    """cover.svg, ready to put on the title page; '' when there is none fit
    to show."""
    path = os.path.join(directory, "cover.svg")
    if not os.path.isfile(path) or _svg_problems(path):
        return ""
    text = _read(path)
    text = re.sub(r"<\?xml[^>]*\?>|<!DOCTYPE[^>]*>", "", text).strip()
    return f'<div class="art">{text}</div>'


# ---------------------------------------------------------------------------
# Building the book: one page, with contents and an index
# ---------------------------------------------------------------------------

@dataclass
class _Entry:
    term: str
    sub: str
    anchor: str
    where: str


class _Renderer:
    """Pandoc Markdown, as far as the books use it, to HTML."""

    def __init__(self) -> None:
        self.entries: List[_Entry] = []
        self.where = ""
        self._marks = 0

    # -- inline ----------------------------------------------------------------
    def inline(self, text: str) -> str:
        keep: List[str] = []

        def hold(fragment: str) -> str:
            keep.append(fragment)
            return f"\x00{len(keep) - 1}\x00"

        def mark(match: re.Match) -> str:
            self._marks += 1
            anchor = f"ix-{self._marks}"
            for term in match.group(2).split(";"):
                term = term.strip()
                if not term:
                    continue
                main, _, sub = term.partition("!")
                self.entries.append(_Entry(main.strip(), sub.strip(), anchor,
                                           self.where))
            inner = self.inline(match.group(1)) if match.group(1) else ""
            return hold(f'<a class="ix" id="{anchor}"></a>{inner}')

        text = INDEX_MARK.sub(mark, text)
        text = re.sub(r"`([^`]+)`",
                      lambda m: hold(f"<code>{html.escape(m.group(1))}"
                                     f"</code>"), text)
        text = re.sub(r"<(https?://[^>\s]+)>",
                      lambda m: hold(f'<a href="{html.escape(m.group(1))}">'
                                     f'{html.escape(m.group(1))}</a>'), text)
        text = html.escape(text, quote=False)

        def link(match: re.Match) -> str:
            href = html.escape(match.group(2), quote=True)
            return f'<a href="{href}">{match.group(1)}</a>'

        text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, text)
        text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])",
                      r"<em>\1</em>", text)
        text = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])",
                      r"<em>\1</em>", text)
        while "\x00" in text:
            text = re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))],
                          text)
        return text

    # -- blocks ----------------------------------------------------------------
    def blocks(self, text: str, number: str,
               sections: List[Tuple[str, str, str]]) -> str:
        """Render a chapter's body (its first heading taken off); the
        ``##`` sections are numbered under ``number`` and listed in
        ``sections`` as (number, id, title)."""
        out: List[str] = []
        lines = text.splitlines()
        i = 0
        section = 0
        para: List[str] = []

        def flush() -> None:
            if para:
                out.append(f"<p>{self.inline(' '.join(para))}</p>")
                para.clear()

        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            if stripped.startswith("```"):
                flush()
                lang = fence_info(stripped)[0]
                body = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith(
                        "```"):
                    body.append(lines[i])
                    i += 1
                i += 1
                cls = f' class="language-{html.escape(lang)}"' if lang \
                    else ""
                out.append(f"<pre><code{cls}>"
                           f"{html.escape(chr(10).join(body))}</code></pre>")
                continue
            heading = HEADING.match(line)
            if heading:
                flush()
                level = len(heading.group(1))
                attrs = heading.group(3) or ""
                ident = re.search(r"#([\w\-:.]+)", attrs)
                title = heading.group(2)
                ident_text = ident.group(1) if ident else slug(title)
                label = ""
                if level == 2 and number:
                    section += 1
                    label = f"{number}.{section}"
                    sections.append((label, ident_text, title))
                tag = min(6, level + 1)
                num = f'<span class="num">{label}</span> ' if label else ""
                out.append(f'<h{tag} id="{html.escape(ident_text)}">{num}'
                           f'{self.inline(title)}</h{tag}>')
                i += 1
                continue
            if not stripped:
                flush()
                i += 1
                continue
            if stripped.startswith("|") and i + 1 < len(lines) and \
                    re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", lines[i + 1]):
                flush()
                rows = []
                while i < len(lines) and lines[i].strip().startswith("|"):
                    rows.append(lines[i])
                    i += 1
                out.append(self._table(rows))
                continue
            listed = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", line)
            if listed and not para:
                flush()
                ordered = listed.group(2)[0].isdigit()
                items: List[str] = []
                while i < len(lines):
                    m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", lines[i])
                    if m:
                        items.append(m.group(3))
                    elif lines[i].startswith("  ") and lines[i].strip() \
                            and items:
                        items[-1] += " " + lines[i].strip()
                    else:
                        break
                    i += 1
                kind = "ol" if ordered else "ul"
                out.append(f"<{kind}>" + "".join(
                    f"<li>{self.inline(item)}</li>" for item in items)
                    + f"</{kind}>")
                continue
            if stripped.startswith(">"):
                flush()
                quote = []
                while i < len(lines) and lines[i].strip().startswith(">"):
                    quote.append(lines[i].strip()[1:].strip())
                    i += 1
                out.append("<blockquote><p>"
                           + self.inline(" ".join(quote))
                           + "</p></blockquote>")
                continue
            para.append(stripped)
            i += 1
        flush()
        return "\n".join(out)

    def _table(self, rows: List[str]) -> str:
        def cells(row: str) -> List[str]:
            row = row.strip()
            if row.startswith("|"):
                row = row[1:]
            if row.endswith("|"):
                row = row[:-1]
            return [c.strip() for c in row.split("|")]

        head = cells(rows[0])
        body = [cells(r) for r in rows[2:]]
        out = ["<table><thead><tr>"]
        out += [f"<th>{self.inline(c)}</th>" for c in head]
        out.append("</tr></thead><tbody>")
        for row in body:
            out.append("<tr>" + "".join(f"<td>{self.inline(c)}</td>"
                                        for c in row) + "</tr>")
        out.append("</tbody></table>")
        return "".join(out)


def _sort_key(term: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", term.lower().replace("`", "")).strip() \
        or term.lower()


def _index_html(renderer: _Renderer) -> str:
    grouped: Dict[str, Dict[str, List[_Entry]]] = {}
    for entry in renderer.entries:
        grouped.setdefault(entry.term, {}).setdefault(entry.sub, []).append(
            entry)
    if not grouped:
        return ""

    def refs(entries: List[_Entry]) -> str:
        seen: Dict[str, str] = {}
        for entry in entries:
            seen.setdefault(entry.where, entry.anchor)
        return ", ".join(f'<a href="#{a}">{html.escape(w)}</a>'
                         for w, a in seen.items())

    out = ['<section class="index" id="index"><h1>Index</h1>']
    letter = ""
    for term in sorted(grouped, key=_sort_key):
        first = (_sort_key(term)[:1] or "#").upper()
        if not first.isalpha():
            first = "#"
        if first != letter:
            if letter:
                out.append("</ul>")
            letter = first
            out.append(f'<h3 class="letter">{html.escape(letter)}</h3>'
                       f'<ul class="ixlist">')
        subs = grouped[term]
        top = subs.get("", [])
        line = f"<li>{renderer.inline(term)}"
        if top:
            line += f" {refs(top)}"
        rest = sorted((s for s in subs if s), key=_sort_key)
        if rest:
            line += "<ul>" + "".join(
                f"<li>{renderer.inline(s)} {refs(subs[s])}</li>"
                for s in rest) + "</ul>"
        out.append(line + "</li>")
    out.append("</ul></section>")
    return "\n".join(out)


def _css(motif: Motif, book: Dict[str, Any]) -> str:
    trim = (book.get("print") or {}).get("trim") or [7.44, 9.69]
    try:
        width, height = float(trim[0]), float(trim[1])
    except (TypeError, ValueError, IndexError):
        width, height = 7.44, 9.69
    return f"""
:root {{ --field: {motif.field}; --accent: {motif.accent};
  --ink: {motif.ink}; --paper: {motif.paper}; }}
@page {{ size: {width}in {height}in; margin: 0.9in 0.75in 0.9in 0.85in; }}
html {{ background: #d9d6ce; }}
body {{ max-width: 42em; margin: 0 auto; padding: 2em 2.5em 4em;
  background: var(--paper); color: var(--ink); font-family: {motif.body_font};
  font-size: 11.5pt; line-height: 1.5; }}
h1, h2, h3, h4, .toc, .titlepage {{ font-family: {motif.heading_font}; }}
h1 {{ color: var(--field); font-size: 1.9em; margin: 0 0 0.8em;
  border-bottom: 2px solid var(--accent); padding-bottom: 0.25em; }}
h2 {{ color: var(--field); font-size: 1.3em; margin-top: 1.6em; }}
h3 {{ font-size: 1.08em; margin-top: 1.3em; }}
.num {{ color: var(--accent); margin-right: 0.35em; }}
.chapnum {{ display: block; font-size: 0.55em; letter-spacing: 0.15em;
  text-transform: uppercase; color: var(--accent); }}
a {{ color: var(--field); }}
code {{ font-family: {motif.code_font}; font-size: 0.9em; }}
pre {{ background: color-mix(in srgb, var(--field) 6%, white);
  border-left: 3px solid var(--accent); padding: 0.7em 0.9em;
  white-space: pre-wrap; font-size: 0.86em; }}
table {{ border-collapse: collapse; margin: 1em 0; width: 100%;
  font-size: 0.92em; }}
th, td {{ border-bottom: 1px solid #0002; padding: 0.3em 0.5em;
  text-align: left; vertical-align: top; }}
th {{ border-bottom: 2px solid var(--accent); }}
blockquote {{ margin: 1em 0; padding-left: 1em;
  border-left: 3px solid var(--accent); font-style: italic; }}
.titlepage {{ background: var(--field); color: var(--paper); margin: -2em -2.5em 0;
  padding: 5em 2.5em 4em; min-height: 70vh; position: relative; }}
.titlepage .kicker {{ color: var(--accent); letter-spacing: 0.2em;
  text-transform: uppercase; font-size: 0.85em; }}
.titlepage h1 {{ color: var(--paper); border: 0; font-size: 2.8em;
  line-height: 1.1; margin: 0.4em 0; }}
.titlepage .subtitle {{ font-size: 1.3em; }}
.titlepage .author {{ position: absolute; bottom: 3em; font-size: 1.2em; }}
.titlepage .ornament {{ color: var(--accent); font-size: 4em;
  line-height: 1; }}
.titlepage .art svg {{ display: block; width: 100%; height: auto;
  max-height: 48vh; margin: 0 0 1.5em; }}
.titlepage .rule {{ border-top: 2px solid var(--accent); width: 5em;
  margin: 1.5em 0; }}
.copyright {{ font-size: 0.85em; margin-top: 3em; }}
.copyright p {{ margin: 0 0 0.8em; }}
.toc ol {{ list-style: none; padding-left: 0; }}
.toc ol ol {{ padding-left: 1.6em; font-weight: normal; }}
.toc .part {{ margin-top: 1em; }}
.toc .partname, .toc .part > a {{ text-transform: uppercase;
  letter-spacing: 0.1em; color: var(--accent); font-size: 0.9em; }}
.toc li {{ margin: 0.2em 0; }}
.toc a {{ text-decoration: none; color: var(--ink); }}
.part-page {{ text-align: center; padding: 6em 0; }}
.part-page h1 {{ border: 0; font-size: 2.2em; }}
.part-page .ornament {{ color: var(--accent); font-size: 2.5em; }}
.index h3.letter {{ color: var(--accent); margin-bottom: 0.2em; }}
.index ul.ixlist {{ list-style: none; padding-left: 0; columns: 2;
  font-size: 0.9em; }}
.index ul ul {{ list-style: none; padding-left: 1.2em; }}
.index ul.ixlist > li {{ break-inside: avoid; }}
section.chapter, section.part-page, section.index, section.toc,
section.copyright-page {{ break-before: page; }}
@media screen {{ section.chapter, section.part-page, section.index,
  section.toc, section.copyright-page {{ margin-top: 3em; padding-top: 2em;
  border-top: 1px solid color-mix(in srgb, var(--accent) 50%, transparent); }} }}
.masthead {{ background: var(--field); color: var(--paper);
  font-family: {motif.heading_font}; margin: -2em -2.5em 2em;
  padding: 0.9em 2.5em; }}
.masthead .ornament {{ color: var(--accent); }}
.masthead .name {{ font-weight: bold; }}
.masthead .subtitle {{ opacity: 0.8; margin-left: 0.6em; }}
body.page section, body.guide section {{ break-before: auto; }}
body.guide section.toc h1 {{ font-size: 1.2em; }}
body.page section.chapter {{ margin-top: 0; padding-top: 0; border: 0; }}
body.page footer.copyright, body.guide footer.copyright {{
  border-top: 1px solid var(--accent); padding-top: 1em; font-size: 0.72em; }}
@media print {{
  html {{ background: none; }}
  .masthead {{ margin: 0 0 1.5em; }}
  body {{ max-width: none; padding: 0; margin: 0; }}
  .titlepage {{ margin: 0; min-height: {height - 1.8:.2f}in; }}
  h1, h2, h3 {{ break-after: avoid; }}
  pre, table {{ break-inside: avoid; }}
}}
"""


def build_html(directory: str, out_path: str) -> Tuple[str, List[str]]:
    """Build the manual in ``directory`` into one HTML page.

    Returns (the page's path, the check's problems): it builds whatever is
    there, so that a draft can be looked at, and says what is wrong too.
    """
    problems = check(directory)
    book = load_book(directory)
    motif = load_motif(directory) or MOTIFS[0]
    facts = build_facts(directory)
    renderer = _Renderer()
    title = str(book.get("title") or "Manual")
    subtitle = str(book.get("subtitle") or "")
    cover = book.get("cover") or {}

    size = manualsizes.of(book)
    compact = manualsizes.small(size)
    body: List[str] = []
    art = "" if compact else _cover_art(directory)
    title_page = (
        '<section class="titlepage">'
        + (art or f'<div class="ornament">{html.escape(motif.ornament)}'
                  f'</div>') +
        f'<div class="kicker">{html.escape(str(cover.get("kicker") or ""))}'
        f'</div><h1>{html.escape(title)}</h1>'
        f'<div class="subtitle">{html.escape(subtitle)}</div>'
        '<div class="rule"></div>'
        f'<div class="edition">{html.escape(str(book.get("edition") or ""))}'
        f'</div><div class="author">'
        f'{html.escape(str(book.get("author") or ""))}</div></section>')
    copyright_html = "".join(f"<p>{renderer.inline(line)}</p>"
                             for line in copyright_lines(book, facts))
    if compact:
        # A small manual starts at the top of its first page, and its
        # copyright lines are at the foot of its last.
        body.append(
            '<header class="masthead">'
            f'<span class="ornament">{html.escape(motif.ornament)}</span> '
            f'<span class="name">{html.escape(title)}</span>'
            + (f' <span class="subtitle">{html.escape(subtitle)}</span>'
               if subtitle else "") + "</header>")
    else:
        body.append(title_page)
        body.append('<section class="copyright-page"><div class="copyright">'
                    + copyright_html + "</div></section>")

    toc: List[str] = []
    chapters: List[str] = []
    number = 0
    open_part = False
    for kind, path in reading_order(book):
        text = _read(os.path.join(directory, path))
        lines = text.splitlines()
        first = next((i for i, line in enumerate(lines) if line.strip()),
                     None)
        heading = HEADING.match(lines[first]) if first is not None else None
        name = heading.group(2) if heading else os.path.basename(path)
        attrs = (heading.group(3) or "") if heading else ""
        ident_m = re.search(r"#([\w\-:.]+)", attrs)
        ident = ident_m.group(1) if ident_m else slug(name) or slug(path)
        if kind == "part":
            if open_part:
                toc.append("</ol></li>")
            toc.append(f'<li class="part"><span class="partname">'
                       f'{html.escape(name)}</span><ol>')
            open_part = True
            chapters.append(f'<section class="part-page" id="part-'
                            f'{html.escape(slug(name))}">'
                            f'<div class="ornament">'
                            f'{html.escape(motif.ornament)}</div>'
                            f'<h1>{html.escape(name)}</h1></section>')
            continue
        label = ""
        if kind == "chapter":
            number += 1
            # One chapter needs no number.
            label = str(number) if size.max_chapters > 1 else ""
        renderer.where = label or name
        rest = "\n".join(lines[first + 1:]) if first is not None else ""
        sections: List[Tuple[str, str, str]] = []
        inner = renderer.blocks(rest, label, sections)
        chapnum = f'<span class="chapnum">Chapter {label}</span>' if label \
            else ""
        chapters.append(f'<section class="chapter"><h1 id="'
                        f'{html.escape(ident)}">{chapnum}'
                        f'{renderer.inline(name)}</h1>\n{inner}</section>')
        sub = "".join(f'<li><a href="#{html.escape(i)}">{n} '
                      f'{renderer.inline(t)}</a></li>'
                      for n, i, t in sections)
        prefix = f"{label} " if label else ""
        toc.append(f'<li><a href="#{html.escape(ident)}">{prefix}'
                   f'{renderer.inline(name)}</a>'
                   + (f"<ol>{sub}</ol>" if sub else "") + "</li>")
    if open_part:
        toc.append("</ol></li>")
    index = _index_html(renderer) if size.index else ""
    if index:
        toc.append('<li class="part"><a href="#index">Index</a></li>')
    if size.max_chapters > 1:
        body.append('<section class="toc"><h1>Contents</h1><ol>'
                    + "".join(toc) + "</ol></section>")
    body.extend(chapters)
    if index:
        body.append(index)
    if compact:
        body.append('<footer class="copyright">' + copyright_html
                    + "</footer>")
    page = ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, "
            "initial-scale=1\">"
            f"<title>{html.escape(title)}</title>"
            f"<meta name=\"author\" content=\""
            f"{html.escape(str(book.get('author') or ''))}\">"
            f"<style>{_css(motif, book)}</style></head>"
            f"<body class=\"{size.key}\">\n"
            + "\n".join(body) + "\n</body></html>\n")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(page)
    return out_path, problems


# ---------------------------------------------------------------------------
# From the shell
# ---------------------------------------------------------------------------

def _run_command(directory: str) -> str:
    """How the program beside the manual in ``directory`` is started: the
    project's own command (``project.json``, two folders up), else a guess
    from the program's files."""
    from . import launch
    program = os.path.dirname(os.path.abspath(directory))
    data = _read_json(os.path.join(os.path.dirname(program),
                                   "project.json")) or {}
    for key in ("run_override", "run_command"):
        if str(data.get(key) or "").strip():
            return str(data[key]).strip()
    found = launch.guess(program)
    return found.command if found else ""


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    run = ""
    if "--run" in args:
        at = args.index("--run")
        run = args[at + 1] if at + 1 < len(args) else ""
        del args[at:at + 2]
    if len(args) < 2 or args[0] not in ("check", "build"):
        print("usage: python -m yardarm.manual check DIR [--run COMMAND]\n"
              "       python -m yardarm.manual build DIR [OUT.html]",
              file=sys.stderr)
        return 2
    directory = args[1]
    if args[0] == "check":
        from . import runcheck
        problems = check(directory) + runcheck.check_commands(
            directory, run_command=run or _run_command(directory))
        for problem in problems:
            print(problem)
        return 1 if problems else 0
    out = args[2] if len(args) > 2 else os.path.join(directory,
                                                     "manual.html")
    path, problems = build_html(directory, out)
    print(path)
    for problem in problems:
        print(f"warning: {problem}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
