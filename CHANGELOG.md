# Changelog

## 0.3.0 — 2026-12-17

- The project's files from inside dropbuild (`F`, Project → Files): browse
  its directory, read any file (text with line numbers, anything else as a
  hex dump), and edit any file -- text in the built-in editor, anything in
  the outside editor named in the settings. Saves keep line endings and
  permissions; editing `project.json` or a ticket re-reads the project.
- `!` opens the shell in the directory the Files view shows.
- The built-in editor draws a tab as one marked cell, and types a tab for
  Tab in a file indented with tabs.

## 0.2.0 — 2026-12-17

- Run the project from dropbuild (`x`, Project → Run the project): the
  command runs on the terminal in the project's workspace, and Enter comes
  back. Nothing to configure: build and test runs now say how the project is
  started (`DROPBUILD-RUN: <command>`), dropbuild guesses from the files when
  no agent has said, and can ask the agent in a short read-only run. Your
  own command (Project → Run command) wins over both.
- A shell in the project's workspace (`!`, Project → Shell in the
  workspace); `exit` comes back.
- Ctrl-C in a program or shell started from dropbuild stops that program,
  not dropbuild. The agents keep working meanwhile.

## 0.1.0 — 2026-12-17

The first version.

- Projects as directories under one root, each holding its requirements,
  tickets, activity log, agent runs and code.
- A kanban board per project: Backlog, In Process, Testing, Review, Blocked,
  Done. Only a person moves a ticket from Review to Done.
- A background engine that works every running project's Backlog, In
  Process and Testing tickets with parallel agent runs: design, then build,
  then test.
- Tickets written up as design documents with twelve fields, each with a
  minimum bar. Designs that fall short go back to the agent with the gaps.
- Planning tickets from a project's requirements.
- codex as the default agent, read-only or `workspace-write` sandboxed by
  stage; Claude Code supported, with its stream-json output shown as
  readable lines. Further agents can be added in the settings.
- Start, pause (stop now or let runs finish) and restart from the current
  state, per project.
- Notes, comments, moves, priorities and design-field edits from the board.
- The projects screen with live counts and the running activity log; full
  logs per project or ticket; the complete output of any run, followed live.
- Meridian Commander's Turbo Vision look: menu bar with clock, framed
  windows, shadows, dialogs, F-key bar; turbo, midnight and mono schemes.
