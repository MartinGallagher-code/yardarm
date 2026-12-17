# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The Turbo Vision colour engine: sixteen colours, named roles, and chrome.

Adapted from Meridian Commander's ``theme`` module, so yardarm looks like
its sibling: everything is drawn in the sixteen colours an EGA card could
show, a *scheme* names roles ("what colour is a dialog button"), and this
module turns those names into curses attributes and hands out the drawing
primitives -- framed windows, drop shadows, scrollbars, hot-key captions --
the rest of the program builds its screens from.

The rules the look depends on:

* Backgrounds are explicit.  A terminal's own colours are never borrowed, so
  the desktop is Borland blue whatever the user's palette happens to be.
* A role that cannot be given a colour pair -- a monochrome terminal, or one
  that has run out of pairs -- falls back to a monochrome attribute chosen for
  that role, so the layout survives even when the colours do not.
* Frames are drawn with box characters when the locale can encode them and
  with ASCII when it cannot.  ``YARDARM_ASCII=1`` forces ASCII.
"""

from __future__ import annotations

import codecs
import curses
import locale
import os
from typing import Dict, Tuple

# ---------------------------------------------------------------------------
# The palette
# ---------------------------------------------------------------------------

#: The IBM EGA/VGA text palette: name -> (ANSI colour index, bright).
EGA: Dict[str, Tuple[int, bool]] = {
    "black": (0, False),
    "blue": (4, False),
    "green": (2, False),
    "cyan": (6, False),
    "red": (1, False),
    "magenta": (5, False),
    "brown": (3, False),
    "lightgray": (7, False),
    "darkgray": (0, True),
    "lightblue": (4, True),
    "lightgreen": (2, True),
    "lightcyan": (6, True),
    "lightred": (1, True),
    "lightmagenta": (5, True),
    "yellow": (3, True),
    "white": (7, True),
}

_NORMAL = curses.A_NORMAL
_BOLD = curses.A_BOLD
_REV = curses.A_REVERSE
_DIM = curses.A_DIM
_UNDER = curses.A_UNDERLINE

Role = Tuple[str, str, int, int]

#: Each role is (foreground, background, attributes, monochrome attributes).
ROLES: Dict[str, Role] = {
    # -- the desktop behind the windows ------------------------------------
    "desktop": ("darkgray", "blue", 0, _NORMAL),
    "hint": ("lightgray", "blue", 0, _NORMAL),
    "hintkey": ("yellow", "blue", _BOLD, _BOLD),

    # -- the grey chrome: menu bar and key bar ------------------------------
    "menu": ("black", "lightgray", 0, _REV),
    "menuhot": ("red", "lightgray", 0, _REV | _BOLD),
    "menusel": ("white", "green", 0, _NORMAL),
    "menuselhot": ("lightred", "green", 0, _BOLD),
    "menudim": ("darkgray", "lightgray", 0, _REV | _DIM),
    "menushortcut": ("black", "lightgray", 0, _REV),
    "menusep": ("darkgray", "lightgray", 0, _REV),
    "clock": ("black", "lightgray", 0, _REV),
    "keybar": ("black", "lightgray", 0, _REV),
    "keybarkey": ("black", "lightgray", _BOLD, _REV | _BOLD),
    "keybardim": ("darkgray", "lightgray", 0, _REV | _DIM),

    # -- window frames -------------------------------------------------------
    "frame": ("lightgray", "blue", 0, _BOLD),
    "framenc": ("darkgray", "blue", 0, _DIM),
    "title": ("yellow", "blue", _BOLD, _BOLD),
    "titlenc": ("lightgray", "blue", 0, _DIM),
    "scroll": ("lightgray", "blue", 0, _DIM),
    "thumb": ("yellow", "blue", 0, _BOLD),

    # -- lists: the projects list, the board's cards -------------------------
    "panel": ("lightgray", "blue", 0, _NORMAL),
    "panelbright": ("white", "blue", _BOLD, _BOLD),
    "panelhead": ("lightcyan", "blue", 0, _UNDER),
    "paneldim": ("darkgray", "blue", 0, _DIM),
    "cursor": ("black", "cyan", 0, _REV),
    "cursorbright": ("black", "cyan", _BOLD, _REV | _BOLD),
    "cursordim": ("blue", "cyan", 0, _REV | _DIM),
    "cardid": ("lightcyan", "blue", 0, _BOLD),
    "cardhigh": ("lightred", "blue", _BOLD, _BOLD),
    "cardlow": ("darkgray", "blue", 0, _DIM),

    # -- states ---------------------------------------------------------------
    "running": ("lightgreen", "blue", _BOLD, _BOLD),
    "paused": ("yellow", "blue", 0, _NORMAL),
    "attention": ("yellow", "blue", _BOLD, _BOLD),
    "blocked": ("lightred", "blue", _BOLD, _BOLD),
    "good": ("lightgreen", "blue", 0, _BOLD),
    "bad": ("lightred", "blue", _BOLD, _BOLD),
    "busy": ("lightmagenta", "blue", _BOLD, _BOLD),

    # -- the activity log ------------------------------------------------------
    "logtime": ("darkgray", "blue", 0, _DIM),
    "logticket": ("lightcyan", "blue", 0, _NORMAL),
    "logevent": ("white", "blue", _BOLD, _BOLD),
    "logagent": ("lightgray", "blue", 0, _NORMAL),
    "logerror": ("lightred", "blue", _BOLD, _BOLD),
    "logok": ("lightgreen", "blue", _BOLD, _BOLD),

    # -- a document: the ticket and the requirements ---------------------------
    "text": ("yellow", "blue", 0, _NORMAL),
    "textdim": ("lightgray", "blue", 0, _DIM),
    "heading": ("lightgreen", "blue", _BOLD, _BOLD),
    "subheading": ("lightcyan", "blue", _BOLD, _BOLD),
    "label": ("lightgray", "blue", 0, _NORMAL),

    # -- dialogs ----------------------------------------------------------------
    "dialog": ("black", "lightgray", 0, _REV),
    "dialogframe": ("black", "lightgray", 0, _REV),
    "dialogtitle": ("black", "lightgray", _BOLD, _REV | _BOLD),
    "dialoghot": ("red", "lightgray", 0, _REV | _BOLD),
    "dialogdim": ("darkgray", "lightgray", 0, _REV | _DIM),
    "dialogerror": ("red", "lightgray", _BOLD, _REV | _BOLD),
    "input": ("white", "blue", 0, _NORMAL),
    "inputcursor": ("blue", "white", 0, _REV),
    "button": ("black", "green", 0, _NORMAL),
    "buttonsel": ("black", "lightgreen", _BOLD, _REV),
    "buttonhot": ("red", "green", 0, _BOLD),
    "buttonhotsel": ("red", "lightgreen", _BOLD, _REV | _BOLD),
    "sel": ("white", "green", 0, _REV),
    "selhot": ("lightred", "green", 0, _REV | _BOLD),
    "shadow": ("darkgray", "black", 0, _DIM),
}

#: The scheme used when none is asked for, or when one is asked for by a name
#: nobody has.
DEFAULT_SCHEME = "turbo"


def _midnight() -> Dict[str, Role]:
    """Every role on Borland blue moved onto black, a few recoloured.

    Derived rather than listed: a new role on blue gets its midnight form for
    free, so the two schemes cannot drift apart.
    """
    out: Dict[str, Role] = {}
    for role, (fg, bg, extra, mono) in ROLES.items():
        if bg == "blue":
            out[role] = (fg, "black", extra, mono)
    out["text"] = ("lightgray", "black", 0, _NORMAL)
    out["frame"] = ("darkgray", "black", 0, _BOLD)
    out["logtime"] = ("darkgray", "black", 0, _DIM)
    out["cursor"] = ("black", "lightgray", 0, _REV)
    out["cursorbright"] = ("black", "lightgray", _BOLD, _REV | _BOLD)
    out["cursordim"] = ("darkgray", "lightgray", 0, _REV | _DIM)
    out["input"] = ("white", "darkgray", 0, _NORMAL)
    out["inputcursor"] = ("darkgray", "white", 0, _REV)
    return out


#: The bundled schemes.  A scheme lists only what it changes.
SCHEMES: Dict[str, Dict[str, Role]] = {
    "turbo": {},
    "midnight": _midnight(),
    "mono": {},
}

#: ``mono`` is the monochrome column of the table, whatever the terminal can
#: do; naming it as a scheme is how a user asks for that on purpose.
_FORCED_MONO = ("mono",)


# ---------------------------------------------------------------------------
# Glyphs
# ---------------------------------------------------------------------------

UNICODE_GLYPHS = {
    "h": "═", "v": "║", "tl": "╔", "tr": "╗", "bl": "╚", "br": "╝",
    "h1": "─", "v1": "│", "tl1": "┌", "tr1": "┐", "bl1": "└", "br1": "┘",
    "lt1": "├", "rt1": "┤",
    "lcap": "╡", "rcap": "╞",
    "close": "[■]", "shade": "░", "block": "█",
    "up": "▲", "down": "▼", "submenu": "►", "check": "√", "bullet": "•",
    "cross": "×", "run": "►", "pause": "‖", "dot": "·", "arrow": "→",
    "gear": "☼", "tab": "»",
}

ASCII_GLYPHS = {
    "h": "=", "v": "|", "tl": "+", "tr": "+", "bl": "+", "br": "+",
    "h1": "-", "v1": "|", "tl1": "+", "tr1": "+", "bl1": "+", "br1": "+",
    "lt1": "+", "rt1": "+",
    "lcap": "[", "rcap": "]",
    "close": "[x]", "shade": ".", "block": "#",
    "up": "^", "down": "v", "submenu": ">", "check": "+", "bullet": "*",
    "cross": "x", "run": ">", "pause": "=", "dot": ".", "arrow": "->",
    "gear": "*", "tab": ">",
}


def _encoding_handles_box_characters() -> bool:
    """Whether the locale's encoding can carry the box-drawing characters."""
    if os.environ.get("YARDARM_ASCII") or os.environ.get("DROPBUILD_ASCII"):
        return False
    try:
        name = codecs.lookup(locale.getpreferredencoding(False) or "").name
    except (LookupError, ValueError, TypeError):
        return False
    return name in ("utf-8", "utf-16", "utf-32")


#: The glyph set in force; re-chosen by :func:`init`.
GLYPHS = UNICODE_GLYPHS if _encoding_handles_box_characters() else ASCII_GLYPHS


def glyph(name: str) -> str:
    return GLYPHS.get(name, " ")


# ---------------------------------------------------------------------------
# Building the attributes
# ---------------------------------------------------------------------------

_attrs: Dict[str, int] = {}
current: str = DEFAULT_SCHEME
_in_colour: bool = False


def _colours() -> int:
    return getattr(curses, "COLORS", 8) or 8


def _foreground(name: str) -> Tuple[int, int]:
    """A colour number and any attribute needed to reach the bright half."""
    base, bright = EGA.get(name, EGA["lightgray"])
    if not bright:
        return base, 0
    if _colours() >= 16:
        return base + 8, 0
    # Eight colours: bold is how a terminal has always spelled "bright".
    return base, curses.A_BOLD


def _background(name: str) -> int:
    base, bright = EGA.get(name, EGA["black"])
    if bright and _colours() >= 16:
        return base + 8
    return base


def _resolve(scheme: Dict[str, Role], role: str) -> Role:
    return scheme.get(role) or ROLES[role]


def init(scheme: str | None = None) -> str:
    """Allocate the colour pairs for ``scheme`` and return the name used.

    Safe on a terminal with no colour, one that refuses ``init_pair`` and one
    with fewer pairs than roles: each of those leaves more roles on their
    monochrome fallback, and :func:`attr` hides the difference from callers.
    """
    global _attrs, current, _in_colour, GLYPHS

    GLYPHS = UNICODE_GLYPHS if _encoding_handles_box_characters() \
        else ASCII_GLYPHS
    name = scheme if scheme in SCHEMES else DEFAULT_SCHEME
    current = name
    table = SCHEMES[name]
    _attrs = {}
    try:
        colour = bool(curses.has_colors())
    except curses.error:
        colour = False
    _in_colour = colour and name not in _FORCED_MONO
    if not _in_colour:
        return name

    pairs: Dict[Tuple[int, int], int] = {}
    limit = min(getattr(curses, "COLOR_PAIRS", 64) or 64, 256)
    next_pair = 1
    for role in ROLES:
        fg_name, bg_name, extra, _mono = _resolve(table, role)
        fg, bright = _foreground(fg_name)
        bg = _background(bg_name)
        index = pairs.get((fg, bg))
        if index is None:
            if next_pair >= limit:
                continue                      # out of pairs: keep the mono one
            try:
                curses.init_pair(next_pair, fg, bg)
            except (curses.error, ValueError, OverflowError):
                _in_colour = False
                _attrs = {}
                return name
            index = next_pair
            pairs[(fg, bg)] = index
            next_pair += 1
        try:
            _attrs[role] = curses.color_pair(index) | extra | bright
        except (curses.error, ValueError, OverflowError):
            _in_colour = False
            _attrs = {}
            return name
    return name


def attr(role: str) -> int:
    """The curses attribute for a role, monochrome fallback included."""
    found = _attrs.get(role)
    if found is not None:
        return found
    spec = SCHEMES.get(current, {}).get(role) or ROLES.get(role)
    return spec[3] if spec else curses.A_NORMAL


def in_colour() -> bool:
    return _in_colour


def names() -> list:
    """The schemes a user can choose from."""
    return sorted(SCHEMES)


# ---------------------------------------------------------------------------
# Drawing primitives
# ---------------------------------------------------------------------------
#
# Every one of these swallows curses.error.  Writing to the bottom-right cell
# of a window always fails, a resized terminal fails for a moment, and none of
# it is worth taking the application down for: the screen is redrawn from
# scratch on the next tick anyway.

def paint(win, y: int, x: int, text: str, role, width: int | None = None) -> int:
    """Write ``text`` at (y, x) in ``role``, padded or clipped to ``width``.

    Returns the column just past what was written, so callers can chain.
    """
    if width is not None:
        text = text[:width].ljust(width) if width > 0 else ""
    if not text:
        return x
    a = role if isinstance(role, int) else attr(role)
    try:
        win.addstr(y, x, text, a)
    except curses.error:
        pass
    return x + len(text)


def fill(win, y: int, x: int, width: int, role, char: str = " ") -> None:
    if width > 0:
        paint(win, y, x, char * width, role)


def background(win, role: str) -> None:
    try:
        win.bkgd(" ", attr(role))
    except curses.error:
        pass


def hotkey(caption: str) -> Tuple[str, int]:
    """Split a ``~H~ot`` caption into its text and the index of the hot letter."""
    start = caption.find("~")
    if start < 0:
        return caption, -1
    end = caption.find("~", start + 1)
    if end < 0:
        return caption.replace("~", ""), -1
    text = caption[:start] + caption[start + 1:end] + caption[end + 1:]
    return text, start


def strip_hotkey(caption: str) -> str:
    return hotkey(caption)[0]


def hotkey_letter(caption: str) -> str:
    text, index = hotkey(caption)
    return text[index].lower() if index >= 0 else ""


def paint_caption(win, y: int, x: int, caption: str, role, hot_role) -> int:
    """Write a caption, its accelerator letter in the second role."""
    text, index = hotkey(caption)
    end = paint(win, y, x, text, role)
    if index >= 0:
        paint(win, y, x + index, text[index], hot_role)
    return end


def _title_parts(caption: str, width: int, close: bool,
                 double: bool) -> Tuple[str, int, int]:
    """A top border's text, and where the caption sits within it."""
    h = glyph("h" if double else "h1")
    box = glyph("close") if close else ""
    label = f"{glyph('lcap')} {caption} {glyph('rcap')}"
    if len(box) + len(label) + 2 > width:
        text = (box + h + caption)[:width]
        return text, len(box) + 1, max(0, len(text) - len(box) - 1)
    lead = max(1, (width - len(label)) // 2 - len(box))
    text = box + h * lead + label
    return (text + h * max(0, width - len(text)), len(box) + lead, len(label))


def frame(win, y: int, x: int, height: int, width: int, role: str,
          title: str = "", title_role: str | None = None,
          double: bool = True, close: bool = True,
          footer: str = "", footer_role: str | None = None) -> None:
    """Draw a Turbo Vision window frame, caption and all.

    ``double`` picks the double-line border the window with the keyboard
    gets; the others are drawn single, which says where the keyboard is
    without relying on colour.
    """
    if height < 2 or width < 2:
        return
    suffix = "" if double else "1"
    h, v = glyph("h" + suffix), glyph("v" + suffix)
    tl, tr = glyph("tl" + suffix), glyph("tr" + suffix)
    bl, br = glyph("bl" + suffix), glyph("br" + suffix)
    inner = width - 2

    paint(win, y, x, tl + h * inner + tr, role)
    for row in range(y + 1, y + height - 1):
        paint(win, row, x, v, role)
        paint(win, row, x + width - 1, v, role)
    paint(win, y + height - 1, x, bl + h * inner + br, role)

    if title:
        text, at, length = _title_parts(title, inner, close, double)
        paint(win, y, x + 1, text, role, inner)
        if length:
            paint(win, y, x + 1 + at, text[at:at + length], title_role or role)
    if footer and inner > 3:
        text = f"{glyph('lcap')} {footer} {glyph('rcap')}"[:inner - 1]
        paint(win, y + height - 1, x + 2, text, footer_role or role)


def darken(win, y: int, x: int, count: int) -> None:
    """Recolour ``count`` cells as shadow, leaving what they say alone."""
    try:
        max_y, max_x = win.getmaxyx()
    except (curses.error, AttributeError):
        return
    if not (0 <= y < max_y) or x >= max_x:
        return
    x = max(0, x)
    count = min(count, max_x - x)
    if count <= 0:
        return
    try:
        win.chgat(y, x, count, attr("shadow"))
    except (curses.error, AttributeError):
        pass


def shadow(win, y: int, x: int, height: int, width: int) -> None:
    """Two columns to the right and one row below, as Turbo Vision drew it."""
    for row in range(y + 1, y + height + 1):
        darken(win, row, x + width, 2)
    darken(win, y + height, x + 2, width)


def scrollbar(win, y: int, x: int, height: int, top: int, visible: int,
              total: int, role: str = "scroll",
              thumb_role: str = "thumb") -> None:
    """A Turbo Vision scrollbar: arrows at the ends, a block on a shaded track."""
    if height < 2:
        return
    paint(win, y, x, glyph("up"), role)
    paint(win, y + height - 1, x, glyph("down"), role)
    track = height - 2
    if track <= 0:
        return
    for row in range(track):
        paint(win, y + 1 + row, x, glyph("shade"), role)
    if total <= visible or total <= 0:
        return
    span = max(1, total - visible)
    at = min(track - 1, max(0, (top * (track - 1)) // span))
    paint(win, y + 1 + at, x, glyph("block"), thumb_role)


def button(win, y: int, x: int, caption: str, width: int = 0,
           focused: bool = False, disabled: bool = False) -> int:
    """A Turbo Vision push button, with its own little drop shadow."""
    text = strip_hotkey(caption)
    width = width or len(text) + 4
    if disabled:
        role, hot = "dialogdim", "dialogdim"
    elif focused:
        role, hot = "buttonsel", "buttonhotsel"
    else:
        role, hot = "button", "buttonhot"
    fill(win, y, x, width, role)
    paint_caption(win, y, x + max(0, (width - len(text)) // 2), caption,
                  role, hot)
    darken(win, y, x + width, 1)
    darken(win, y + 1, x + 1, width)
    return x + width + 2
