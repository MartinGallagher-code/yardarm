# dropbuild

A terminal board that runs a coding agent in the background on your
projects. You create a project, write its requirements and add tickets (or
let the agent plan them from the requirements). While dropbuild is open,
every running project's tickets are worked on, several at once:

1. **Design.** Each ticket is written up as a full design document first:
   summary, background, goals, non-goals, technical design, user experience,
   acceptance criteria, test plan, dependencies, risks, open questions and an
   estimate. Every field has a minimum bar (length, number of items, no
   placeholders). A design that falls short goes back to the agent with the
   list of gaps, until it clears every bar or needs a person.
2. **Build.** The agent implements the ticket in the project's workspace.
3. **Test.** The agent checks the work against the ticket's acceptance
   criteria and test plan. A failure sends it back to be built again.
4. **Review.** Passing tickets wait for you. Only you move a ticket from
   Review to Done.

Anything the agent cannot finish goes to **Blocked** with a comment saying
why. You answer with a comment or a note and send it back.

At any point you can **run the project** (`x`) to try what the agents have
built, open a **shell** in its code (`!`), or **browse, read and edit its
files** (`F`), without leaving dropbuild.

[codex](https://developers.openai.com/codex/noninteractive) is the default
agent. [Claude Code](https://code.claude.com/docs/en/headless) works too,
per project or as the default.

The look is [Meridian Commander](https://github.com/MartinGallagher-code/meridian_commander)'s,
and Turbo Vision's before it: a menu bar with a clock, framed windows on a
blue desktop, drop shadows, modal dialogs and an F-key bar. It uses the same
pure-Python curses techniques and has no dependencies beyond the standard
library.

```
  ≡  Project  Ticket  View  Help                                               dropbuild 0.3.0   20:29
┌─╡ Backlog 3 ╞─┐┌─In Process    ┐┌─╡ Testing 1 ╞─┐┌─╡ Review 1 ╞──┐╔[■]═Blocked 1  ╗┌───╡ Done 1 ╞────┐
│TA-005        ▲││              ▲││TA-004        ▲││TA-002  review▲│║TA-003    help▲║│TA-001!         ▲│
│Keyboard      ░││              ░││CSV export    ░││Due dates on  ░│║Sync with     ░║│Dark mode       ░│
│shortcuts     ░││              ░││              ░││todos         ░│║calendar      ░║│                ░│
│TA-006        ░││              ░││              ░││              ░│║              ░║│                ░│
│Undo delete   ░││              ░││              ░││              ░│║              ░║│                ░│
│              ░││              ░││              ░││              ░│║              ░║│                ░│
│TA-007        ░││              ░││              ░││              ░│║              ░║│                ░│
│Search        ░││              ░││              ░││              ░│║              ░║│                ░│
│              ▼││              ▼││              ▼││              ▼│║              ▼║│                ▼│
└───────────────┘└───────────────┘└───────────────┘└───────────────┘╚═══════════════╝└─────────────────┘
┌──────────────────────────────────────────────╡ TA-003 ╞──────────────────────────────────────────────┐
│ Sync with calendar                                                                                   │
│ Blocked  ·  normal priority  ·  design complete √  ·  attempts 0/3                                   │
│ Blocked: Google Calendar or CalDAV? (c comments, m moves it back)                                    │
│ Agent, 20:29: Blocked: Google Calendar or CalDAV?                                                    │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
 n new  c comment  a note  m move  < > shift  d done  Enter open  x run  ! shell            Agents 0/4
1Help     2Reqs     3Open     4Edit     5Start    6Pause    7New      8Move     9Done     10Quit
```

## Install and run

Python 3.9 or newer on Linux or macOS. Install the agent you want to use
(`codex`, `claude`, or both), put it on the `PATH`, and sign in to it.

```bash
pip install .
```

```bash
dropbuild
```

`python -m dropbuild` works too. Options:

- `--root DIR` keeps the projects somewhere other than the configured root.
- `--agent NAME` sets the default agent for this session: `codex`,
  `claude`, or one you define.
- `-V` prints the version.

Only one dropbuild runs on a given root at a time.

## The screens

- **Projects.** Every project, its state (running or paused), how many
  tickets are in each column, how many agents are working on it, and the
  running activity log of the one under the cursor. Tab moves between the
  list and the log.
- **Board.** One project's kanban board: Backlog, In Process, Testing,
  Review, Blocked, Done. A card shows what is happening to it: the stage an
  agent is running, a retry back-off, review, help needed. The strip along
  the bottom shows the selected ticket and what comes next for it.
- **Ticket.** The whole ticket as a document: description, the design
  document field by field (each marked as meeting its bar or not, with the
  gaps), notes, comments, its history and every agent run.
- **Activity log.** The project's log, or one ticket's, full size. It
  follows new lines and shows either everything (agent output included) or
  only events (`v`).
- **Run output.** The complete output of one agent run, followed live
  while it runs.
- **Files.** The project's directory, a directory at a time, in the manner
  of a commander's panel: requirements, tickets, runs and the workspace's
  code. It never goes above the project.
- **File.** One file, read-only, with line numbers (anything that is not
  text is shown as a hex dump), read again whenever it changes.

## What you do

On a project: **start** processing (`s`), **pause** it (`p`: stop the
running work now, or let it finish), **restart from the current state**
(`R`: stop, re-read the project from disk, clear retry counts, start again),
**edit the requirements** (`r`), **plan tickets** from the requirements
(`P`), **run** it (`x`), open a **shell** in its workspace (`!`), and choose
its agent and how many of its tickets run at once.

On the board: **create** tickets (`n`), **edit** them (`e`), add **notes**
(`a`, instructions the agent reads every time) and **comments** (`c`, the
discussion; a comment on a ticket in Review or Blocked can send it straight
back to work), **move** them to any column (`m`, or `<` `>`), mark Review
tickets **done** (`d`), change priority (`+` `-`), edit a design field
yourself (`f`), send a ticket back through design (`D`), and read its agents'
output (`o`).

Everything else the system does itself. A person moving a ticket stops any
run on it and resets its retry counts.

Esc opens the menu bar, and Alt+letter opens a menu directly. F1 lists
every key.

## Running the project

`x` starts the project the way a person would try it: dropbuild puts its
screen away, runs the command on the terminal in the project's `workspace/`,
and comes back when you press Enter after it ends. Ctrl-C stops the program
and not dropbuild. You never have to say how to start it; the command comes
from, in order:

1. **Your own**, if you typed one (Project → Run command). Blank hands the
   choice back.
2. **The agent.** Every build and test run is asked to end with a
   `DROPBUILD-RUN: <command>` line saying how the project is started as it
   now stands, and the latest is kept in `project.json`.
3. **A guess from the files**: a Makefile `run` target, a `package.json`
   `start` or `dev` script, `Cargo.toml`, `go.mod`, `manage.py`, a Python
   `__main__.py`, `main.py` or `app.py` (with the project's own `.venv` if
   it has one), `run.sh`, or an `index.html` (opened in the browser).

With none of those, `x` offers to ask the agent: a short read-only run that
only answers how to start it. The run dialog shows the command and where it
came from before anything runs, and can change it or ask the agent again.

`!` opens your shell (`$SHELL`) in the project's `workspace/` -- or in the
directory the Files view is showing -- with `DROPBUILD_PROJECT` and
`DROPBUILD_WORKSPACE` set; `exit` comes back. The agents keep working on the
project's tickets while you are in either.

## Files

`F` (Project → Files) browses the project's directory. Enter or Right opens
a directory or reads a file (F3), Left or Backspace goes up, and `e` (F4)
edits the file under the cursor or on screen:

- With no `editor` in the settings, in the built-in editor. It takes UTF-8
  text up to 1 MB, keeps the file's line endings and permissions, and
  types a tab for Tab in a file indented with tabs (a Makefile, say). A
  file that is not text is refused, not mangled.
- With `editor` set (`vim`, `$EDITOR`), in that editor, for any file.

Editing `project.json` or a ticket's file re-reads the project, so the board
shows what the file now says. The agents may be changing the workspace at the
same time; pause the project (`p`) first if that matters.

## Where things live

Projects are directories under one root, `~/dropbuild-projects` by default.
Everything about a project stays in its directory:

```
~/dropbuild-projects/
  todo-app/
    project.json         name, ticket key, running or paused, agent, limits,
                         how to run it
    requirements.md      what the project is for; every run reads it
    activity.log         the running log, tab-separated
    tickets/TA-001.json  one file per ticket: design, notes, comments, history
    runs/TA-001/         per run: 01-design.prompt.md, .log, .result.md
    workspace/           the code; the agents work here (a git repository)
```

When a ticket passes testing, dropbuild commits the workspace with the
ticket's id and title as the message (`git = no` in the settings turns this
off).

## Agents

Each run gets a prompt on standard input and runs in the project's
`workspace/`. Design and planning runs are read-only. Build and test runs
may write.

| | codex (default) | Claude Code |
|---|---|---|
| Command | `codex exec --skip-git-repo-check … -o <result> -` | `claude -p … --output-format stream-json --verbose …` |
| Read-only runs | `--sandbox read-only` | `--tools Read,Glob,Grep --permission-mode dontAsk` |
| Writing runs | `--sandbox workspace-write` | `--permission-mode acceptEdits --allowedTools Bash,Read,Edit,Write,Glob,Grep` |

The agents differ in how a writing run is contained. codex's
`workspace-write` sandbox keeps writes inside the workspace. Claude Code's
permission settings decide which tools it may use without asking, but
`Bash` commands run with your own permissions, outside any sandbox. Use
Claude Code on projects and machines where that is acceptable, or narrow
`write_args` in the settings.

The agent reports how a build or test went on a line of its own:
`DROPBUILD-RESULT: DONE`, `BLOCKED: <why>`, `PASS` or `FAIL: <why>`, and how
the project is started on another: `DROPBUILD-RUN: <command>`. A design
or a plan comes back as one JSON object. Failed runs are retried with a
growing back-off (30 s, then 60 s, and so on, up to 10 minutes). After
`max_attempts` tries the ticket goes to Blocked. If the agent cannot be
started at all, nothing new starts for a minute and the status line says
why.

## Settings

`~/.config/dropbuild/config.ini` is created with every setting and a
comment on each the first time dropbuild runs. You can edit it from inside
dropbuild (≡ → Settings file).

```ini
[workspace]
root = ~/dropbuild-projects
git = yes

[agent]
use = codex
max_parallel = 4
project_parallel = 2
max_attempts = 3
design_attempts = 3
timeout_minutes = 60

[agent:codex]
command = codex exec --skip-git-repo-check {mode_args} -o {last_message} -
read_args = --sandbox read-only
write_args = --sandbox workspace-write

[ui]
scheme = turbo
editor =
```

- `use`: the default agent. A project can choose its own.
- `max_parallel`: agent runs at once, across every project.
- `project_parallel`: runs at once on one project, unless the project sets
  its own.
- `max_attempts`: failed builds or tests before a ticket goes to Blocked.
- `design_attempts`: design passes before an incomplete design goes to
  Blocked.
- `timeout_minutes`: a longer run is stopped and counts as a failure.
- `scheme`: `turbo`, `midnight` or `mono`.
- `editor`: blank for the built-in editor, or a command such as `vim`,
  `nano` or `$EDITOR`.

Any `[agent:NAME]` section adds an agent. `{mode_args}` becomes
`read_args` or `write_args`. `{last_message}`, `{workspace}`, `{project}`,
`{ticket}` and `{stage}` are filled in. `output = claude-stream-json` reads
Claude Code's event stream; anything else is read as plain text.

Several runs on one project share its workspace, so with
`project_parallel` above 1 two tickets can touch the same files at once. Set
it to 1 for a project where that matters (Project → Parallel work).

## Development

```bash
pip install -e '.[dev]'
```

```bash
pytest
```

```bash
ruff check . && mypy dropbuild
```

The tests never run a real agent: `tests/stub_agent.py` stands in for one
and answers from a script. The screens are drawn on a real curses screen on
a pseudo-terminal, and one test starts the program itself on a terminal and
watches a ticket travel from Backlog to Review.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
