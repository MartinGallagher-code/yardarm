# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A project's files: listing, viewing, and editing them, on screen too."""

from __future__ import annotations

import curses
import json
import os
import stat

import pytest

from dropbuild import files
from dropbuild.app import App
from dropbuild.views import BoardView, FilesView, FileView

from support import ScriptedDialogs, StubScreen, screen_text, \
    with_curses_screen


def write(path, data, mode=None):
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode())
    if mode is not None:
        os.chmod(path, mode)
    return str(path)


# ---------------------------------------------------------------------------
# The pieces
# ---------------------------------------------------------------------------

def test_a_listing_puts_directories_first(tmp_path):
    write(tmp_path / "b.txt", "b")
    write(tmp_path / "A.txt", "aa")
    write(tmp_path / "zdir" / "x", "")
    write(tmp_path / "Adir" / "x", "")
    os.symlink(str(tmp_path / "nowhere"), str(tmp_path / "broken"))
    names = [(e.name, e.is_dir) for e in files.list_dir(str(tmp_path))]
    assert names == [("Adir", True), ("zdir", True), ("A.txt", False),
                     ("b.txt", False), ("broken", False)]
    entry = [e for e in files.list_dir(str(tmp_path)) if e.name == "A.txt"][0]
    assert entry.size == 2 and entry.mtime > 0
    with pytest.raises(OSError):
        files.list_dir(str(tmp_path / "missing"))


def test_within_and_sizes():
    assert files.within("/a/b", "/a/b")
    assert files.within("/a/b", "/a/b/c/d")
    assert not files.within("/a/b", "/a/bc")
    assert not files.within("/a/b", "/a")
    assert [files.human_size(n) for n in (0, 999, 1500, 52_000, 3 << 20,
                                          5 << 40)] == \
        ["0", "999", "1.5K", "51K", "3.0M", "5.0T"]


def test_text_or_not():
    assert not files.is_binary(b"plain text\n")
    assert not files.is_binary("café →".encode())
    assert files.is_binary(b"\x89PNG\r\n\x1a\n\0\0")
    assert files.is_binary(b"\xff\xfe latin junk \xe9 more" * 10)
    # A character cut in half by the sniff is still text.
    assert not files.is_binary(b"x" * (files.SNIFF_BYTES - 1)
                               + "é".encode())


def test_hexdump():
    rows = files.hexdump(bytes(range(20)), offset=16)
    assert rows[0].startswith("00000010  00 01 02 03 04 05 06 07  08 09")
    assert rows[1].startswith("00000020  10 11 12 13")
    assert files.hexdump(b"Hi!\n")[0].endswith("Hi!.")


def test_read_for_view(tmp_path, monkeypatch):
    text = files.read_for_view(write(tmp_path / "a.txt", "one\r\ntwo\n"))
    assert (text.lines, text.binary, text.size) == (["one", "two"], False, 9)
    blob = files.read_for_view(write(tmp_path / "b.bin", b"\0\1\2"))
    assert blob.binary and blob.lines[0].startswith("00000000  00 01 02")
    missing = files.read_for_view(str(tmp_path / "nope"))
    assert missing.error
    monkeypatch.setattr(files, "VIEW_BYTES", 8)
    cut = files.read_for_view(write(tmp_path / "c.txt", "0123456789abcdef"))
    assert cut.shown == 8 and cut.size == 16


def test_load_and_save_keep_line_endings_and_mode(tmp_path):
    script = write(tmp_path / "run.sh", "echo one\r\necho two\r\n", 0o755)
    text, newline = files.load_for_edit(script)
    assert (text, newline) == ("echo one\necho two\n", "\r\n")
    files.save_text(script, text + "echo three\n", newline)
    with open(script, "rb") as handle:
        assert handle.read() == b"echo one\r\necho two\r\necho three\r\n"
    assert stat.S_IMODE(os.stat(script).st_mode) == 0o755
    assert os.listdir(str(tmp_path)) == ["run.sh"]        # no temp left
    fresh = str(tmp_path / "new.txt")
    assert files.load_for_edit(fresh) == ("", "\n")
    files.save_text(fresh, "made\n")
    assert open(fresh).read() == "made\n"


@pytest.mark.parametrize("data, why", [
    (b"\0\1\2", "not a text file"),
    (b"\xff\xfe\xe9", "not UTF-8"),
])
def test_the_editor_refuses_what_is_not_text(tmp_path, data, why):
    with pytest.raises(files.EditRefused, match=why):
        files.load_for_edit(write(tmp_path / "x", data))


def test_the_editor_refuses_a_big_file(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "EDIT_BYTES", 4)
    with pytest.raises(files.EditRefused, match="outside editor"):
        files.load_for_edit(write(tmp_path / "x", "12345"))


def test_a_save_that_fails_leaves_the_file(tmp_path):
    target = write(tmp_path / "d" / "x.txt", "old")
    os.chmod(str(tmp_path / "d"), 0o500)
    try:
        if os.access(str(tmp_path / "d"), os.W_OK):
            pytest.skip("running as a user who can write anyway")
        with pytest.raises(OSError):
            files.save_text(target, "new")
        assert open(target).read() == "old"
    finally:
        os.chmod(str(tmp_path / "d"), 0o700)


# ---------------------------------------------------------------------------
# The views and the actions
# ---------------------------------------------------------------------------

@pytest.fixture
def app(ws, engine, settings):
    return App(StubScreen(), ws, engine, settings)


@pytest.fixture
def project(app, ws):
    with ws.lock:
        made = ws.create_project("Todo app", requirements="Reqs.\n",
                                 git=False)
    app.views[0].select(app, made)
    app.views.append(BoardView(made))
    write(os.path.join(made.workspace_dir, "src", "todo.py"),
          "def main():\n\tprint('todo')\n")
    write(os.path.join(made.workspace_dir, "logo.png"), b"\x89PNG\0\0\0")
    return made


def press(app, *keys):
    for k in keys:
        app.handle_key(ord(k) if isinstance(k, str) else k)


def go_to(app, name):
    view = app.view
    for i, entry in enumerate(view.entries()):
        if entry.name == name:
            view.index = i
            return
    raise AssertionError(f"{name} not listed in {view.directory}")


def shot(app, keys=(), rows=30, cols=100):
    def run(stdscr):
        app.stdscr = stdscr
        app.draw()
        for k in keys:
            app.handle_key(ord(k) if isinstance(k, str) else k)
            app.draw()
        return screen_text(stdscr)
    return with_curses_screen(rows, cols, run)


def test_browsing_the_project(app, project):
    press(app, "F")
    view = app.view
    assert isinstance(view, FilesView) and view.directory == project.path
    names = [e.name for e in view.entries()]
    assert names[:3] == ["runs", "tickets", "workspace"]
    assert "project.json" in names and ".." not in names
    go_to(app, "workspace")
    press(app, 10)
    assert view.directory == project.workspace_dir
    assert view.entries()[0].name == ".."
    go_to(app, "src")
    press(app, curses.KEY_RIGHT)
    assert view.directory == os.path.join(project.workspace_dir, "src")
    press(app, curses.KEY_LEFT)                   # up, onto where it was
    assert view.directory == project.workspace_dir
    assert view.selected().name == "src"
    press(app, curses.KEY_BACKSPACE)              # up again
    assert view.directory == project.path
    assert view.selected().name == "workspace"
    press(app, curses.KEY_BACKSPACE)              # at the top: back
    assert isinstance(app.view, BoardView)
    press(app, "F", "F")                          # F again stays put
    assert len([v for v in app.views if isinstance(v, FilesView)]) == 1


def test_never_above_the_project(app, project):
    view = FilesView(project, directory=os.path.dirname(project.path))
    assert view.directory == project.path
    view.enter("/")
    assert view.directory == project.path
    assert not view.up()


def test_the_files_screen(app, project):
    press(app, "F")
    go_to(app, "workspace")
    text = shot(app, [10, curses.KEY_DOWN])
    assert "Files · Todo app" in text or "Files . Todo app" in text
    assert "UP--DIR" in text and "src/" in text and "<DIR>" in text
    assert "logo.png" in text and "todo-app/workspace" in text
    assert "Enter open" in text


def test_reading_a_file(app, project):
    press(app, "F")
    go_to(app, "workspace")
    press(app, 10)
    go_to(app, "src")
    press(app, 10)
    go_to(app, "todo.py")
    press(app, 10)
    assert isinstance(app.view, FileView)
    text = shot(app)
    assert "todo-app/workspace/src/todo.py" in text
    assert "1  def main():" in text
    assert "2      print('todo')" in text           # the tab, expanded
    press(app, curses.KEY_DOWN, curses.KEY_END, curses.KEY_HOME)
    press(app, curses.KEY_F3)                     # already viewing
    assert isinstance(app.view, FileView)
    press(app, curses.KEY_BACKSPACE)
    assert isinstance(app.view, FilesView)
    go_to(app, "..")
    press(app, curses.KEY_F3)                     # F3 on a directory opens it
    assert app.view.directory == project.workspace_dir
    go_to(app, "logo.png")
    press(app, curses.KEY_F3)
    text = shot(app)
    assert "Not text" in text and "89 50 4e 47 00" in text


def test_a_long_file_scrolls_and_follows_changes(app, project):
    path = write(os.path.join(project.workspace_dir, "long.txt"),
                 "\n".join(f"line {n}" for n in range(1, 201)) + "\n")
    app.views.append(FileView(project, path))
    text = shot(app, [curses.KEY_NPAGE, curses.KEY_END])
    assert "200  line 200" in text and "  1  line 1" not in text
    write(path, "fresh\n")
    text = shot(app)
    assert "1  fresh" in text


def test_editing_a_file(app, project, monkeypatch):
    path = os.path.join(project.workspace_dir, "src", "todo.py")
    app.views.append(FilesView(project, os.path.dirname(path)))
    go_to(app, "todo.py")
    scripted = ScriptedDialogs(monkeypatch, edit=[
        "def main():\n\tprint('edited')\n", None])
    press(app, "e")
    assert open(path).read() == "def main():\n\tprint('edited')\n"
    assert scripted.tabs == ["\t"]                # the file uses tabs
    assert "Saved todo-app/workspace/src/todo.py" in app.message
    assert "File edited: workspace/src/todo.py" in \
        project.log_snapshot()[-1].text
    press(app, curses.KEY_F4)                     # cancelled: unchanged
    assert open(path).read() == "def main():\n\tprint('edited')\n"
    # From the viewer too, and a file with no tabs types spaces.
    other = write(os.path.join(project.workspace_dir, "notes.md"), "a\n")
    app.views.append(FileView(project, other))
    scripted = ScriptedDialogs(monkeypatch, edit=["a\nb\n"])
    press(app, "e")
    assert open(other).read() == "a\nb\n" and scripted.tabs == ["    "]


def test_files_that_are_not_edited(app, project, monkeypatch):
    app.views.append(FilesView(project, project.workspace_dir))
    go_to(app, "logo.png")
    scripted = ScriptedDialogs(monkeypatch)
    press(app, "e")
    assert scripted.messages()[0][1] == "Edit file"
    assert "not a text file" in scripted.messages()[0][2]
    go_to(app, "src")
    press(app, "e")
    assert "That is a directory" in app.message
    app.views.append(BoardView(project))
    app.act("edit_file")
    assert "Files view" in app.message
    app.act("view_file")
    assert "Files view" in app.message


def test_a_save_that_fails_is_said(app, project, monkeypatch):
    path = os.path.join(project.workspace_dir, "src", "todo.py")
    app.views.append(FileView(project, path))

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(files, "save_text", refuse)
    scripted = ScriptedDialogs(monkeypatch, edit=["changed\n"])
    press(app, "e")
    assert "Could not save" in scripted.messages()[0][2]
    assert "Permission denied" in scripted.messages()[0][2]


def test_editing_a_ticket_file_reads_the_project_again(app, project,
                                                       monkeypatch):
    ticket = project.new_ticket("Add due dates")
    path = project.ticket_file(ticket.id)
    data = json.load(open(path))
    data["title"] = "Add due dates and times"
    app.views.append(FileView(project, path))
    ScriptedDialogs(monkeypatch, edit=[json.dumps(data, indent=2)])
    press(app, "e")
    assert project.tickets[ticket.id].title == "Add due dates and times"
    assert "read again" in app.message


def test_editing_in_an_outside_editor(app, project, monkeypatch, settings):
    import shlex
    import sys
    for name in ("def_prog_mode", "endwin", "reset_prog_mode", "curs_set"):
        monkeypatch.setattr(curses, name, lambda *a: None)
    settings.editor = shlex.join(
        [sys.executable, "-c",
         "import sys; open(sys.argv[1], 'ab').write(b'\\x00tail')"])
    blob = os.path.join(project.workspace_dir, "logo.png")
    app.views.append(FileView(project, blob))
    press(app, "e")                               # any file, outside
    assert open(blob, "rb").read().endswith(b"\0tail")
    assert "Back from editing" in app.message
    settings.editor = "dropbuild-no-such-editor"
    scripted = ScriptedDialogs(monkeypatch)
    press(app, "e")
    assert scripted.messages()[0][1] == "Editor"


def test_the_shell_opens_where_the_files_view_is(app, project, monkeypatch,
                                                 tmp_path):
    for name in ("def_prog_mode", "endwin", "reset_prog_mode", "curs_set"):
        monkeypatch.setattr(curses, name, lambda *a: None)
    out = tmp_path / "where.txt"
    shell = tmp_path / "fake-shell"
    shell.write_text(f'#!/bin/sh\npwd -P > "{out}"\n')
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    src = os.path.join(project.workspace_dir, "src")
    app.views.append(FilesView(project, src))
    press(app, curses.KEY_F8)
    assert out.read_text().strip() == os.path.realpath(src)
    app.views.append(FileView(project, os.path.join(project.path,
                                                    "project.json")))
    press(app, "!")
    assert out.read_text().strip() == os.path.realpath(project.path)
