# yardarm

*Formerly dropbuild.* A yardarm is the tip of a ship's yard, where the
signal flags were run up for every other ship to read: the board shows
where every ticket stands at a glance.

A terminal board that runs a coding agent in the background on your
projects. You create a project, write its requirements and add tickets (or
let the agent plan them from the requirements). While yardarm is open,
every running project's tickets are worked on, several at once:

1. **Design.** Each ticket is written up as a full design document first:
   summary, background, goals, non-goals, technical design, user experience,
   acceptance criteria, test plan, dependencies, risks, open questions and an
   estimate. Every field has a minimum bar (length, number of items, no
   placeholders). A design that falls short goes back to the agent with the
   list of gaps, until it clears every bar or needs a person. The design
   author is told what the reviews will look for, so that it settles
   those points in the design.
2. **Design review.** A reviewer reads the design before anything is built,
   for what the code review would otherwise find after the build: whether
   it does all the ticket asks, whether every criterion has a test that can
   fail, and security, errors and scope. A blocking finding sends the
   design back to its author (below, "Design review").
3. **Build.** The agent implements the ticket in the project's workspace,
   writes down the libraries it needs and installs them in the project's
   own directory where it can (a `.venv` for Python), the tools that
   check it (pytest, ruff, mypy) included.
4. **Test.** The agent checks the work against the ticket's acceptance
   criteria and test plan. A criterion about what the program does or makes
   passes only if the tester ran it and saw the result, never on reading
   the code or on a test that mocks it; a program that cannot run (a
   library missing, say) fails, naming what to install. A failure sends it
   back to be built again. With `fan_out` above 1, the criteria are shared
   out among that many testers working side by side (below, "Testers side
   by side"). Once the tester passes it, yardarm runs the project's own
   checks itself (below, "The project's checks").
5. **Code review.** Up to three reviewers read the ticket's change side by
   side, each for its own focus: correctness, the tests, and security,
   errors and scope. A blocking finding sends it back to be built; the
   rest are kept on the ticket for you (below, "Code review").
6. **Review.** Passing tickets wait for you. Only you move a ticket from
   Review to Done, unless you let a project approve its own (below,
   "Auto-approve").

Anything the agent cannot finish goes to **Blocked** with a comment saying
why. You answer with a comment or a note and send it back.

At any point you can **run the project** (`x`) to try what the agents have
built, open a **shell** in its code (`!`), or **browse, read and edit its
files** (`F`), without leaving yardarm.

[codex](https://developers.openai.com/codex/noninteractive) is the default
agent. [Claude Code](https://code.claude.com/docs/en/headless) works too,
per project or as the default.

The look is [Meridian Commander](https://github.com/MartinGallagher-code/meridian_commander)'s,
and Turbo Vision's before it: a menu bar with a clock, framed windows on a
blue desktop, buttons with drop shadows, modal dialogs and an F-key bar. It
uses the same pure-Python curses techniques and has no dependencies beyond
the standard library. A dialog casts no shadow on the screen around it, and
puts back exactly what it covered when it closes. Text is measured in
columns, so wide characters and emoji in an agent's output cannot push a
frame out of line.

```
  ≡  Project  Ticket  View  Help                                               yardarm 0.26.1  20:29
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
 n new  c comment  a note  m move  < > shift  d done  Enter open  x run  ! shell            Agents 0/2
1Help     2Reqs     3Open     4Edit     5Start    6Pause    7New      8Move     9Done     10Quit
```

## Install and run

Python 3.9 or newer on Linux or macOS. Install the agent you want to use
(`codex`, `claude`, or both), put it on the `PATH`, and sign in to it.

The whole program is one file,
[`yardarm.pyz`](https://github.com/MartinGallagher-code/yardarm/releases/latest/download/yardarm.pyz),
and that link always fetches the newest version:

```bash
curl -fLO https://github.com/MartinGallagher-code/yardarm/releases/latest/download/yardarm.pyz
```

```bash
python3 yardarm.pyz
```

Every version is on the
[releases page](https://github.com/MartinGallagher-code/yardarm/releases),
with its changes and a checksum. Or install it from a clone of this
repository, which gives you the `yardarm` command:

```bash
pip install .
```

```bash
yardarm
```

`python -m yardarm` works too. Options:

- `--root DIR` keeps the projects somewhere other than the configured root.
- `--agent NAME` sets the default agent for this session: `codex`,
  `claude`, or one you define.
- `--ollama-cloud [MODEL]` sets up the agent `ollama-cloud`, makes it the
  default, and exits (see [Ollama's cloud models](#ollamas-cloud-models)).
- `--gemini [MODEL]` sets up the agent `gemini`, makes it the default, and
  exits (see [Google's Gemini models](#googles-gemini-models)).
- `--agy [MODEL]` sets up the agent `agy`, makes it the default, and exits
  (see [Google's Antigravity CLI](#googles-antigravity-cli-agy)).
- `--local-model [MODEL]` sets up the agent `local` on a model this
  machine's Ollama has pulled, makes it the default, and exits (see
  [A local model](#a-local-model)).
- `-V` prints the version.

Only one yardarm runs on a given root at a time.

## The screens

- **Projects.** Every project, its state (running or paused), how many
  tickets are in each column, how many agents are working on it, and the
  running activity log of the one under the cursor. Tab moves between the
  list and the log. Archived projects are left out until `H` shows them.
- **Board.** One project's kanban board: Backlog, In Process, Testing,
  Review, Blocked, Done, with cancelled tickets at the foot of Done. Each
  column is in ticket number order; priority (`!` high, `▼` low) decides
  which ticket is worked on first, not where its card is. A card shows what
  is happening to it: the stage an agent is running, a retry back-off,
  review, help needed, waiting for another ticket (◄), held (‖), cancelled
  (×). The strip along the bottom shows the selected ticket and what comes
  next for it.
- **Ticket.** The whole ticket as a document: description, the design
  document field by field (each marked as meeting its bar or not, with the
  gaps), notes, comments, its history and every agent run. `G` (or End)
  jumps to the bottom and `g` (or Home) to the top.
- **Activity log.** The project's log, or one ticket's, full size. It
  follows new lines and shows either everything (agent output included) or
  only events (`v`).
- **Run output.** The complete output of one agent run, followed live
  while it runs.
- **Files.** The project's directory, a directory at a time, in the manner
  of a commander's panel: requirements, tickets, runs and the workspace's
  code. It never goes above the project.
- **Scorecard.** How often each model's work passed first time and what it
  cost, by stage and complexity (below, "The scorecard").
- **File.** One file, read-only, with line numbers (anything that is not
  text is shown as a hex dump), read again whenever it changes.

## What you do

On a project: **start** processing (`s`), **pause** it (`p`: stop the
running work now, or let it finish), **restart from the current state**
(`R`: stop, re-read the project from disk, clear retry counts, start again),
**edit the requirements** (`r`), **edit the conventions** (`C`, below),
**plan tickets** from the requirements (`P`, after answering the agent's
questions about them, below), **run** it (`x`), open a **shell** in its
code (`!`), choose
its agent (or one for each stage), how many of its tickets run at once and
how many testers check each one, **archive** it (`a` on the projects
screen, Project → Archive or unarchive), and let it **approve its
own tickets** (Project → Auto-approve tickets).

On the board: **create** tickets (`n`), **edit** them (`e`), add **notes**
(`a`, instructions the agent reads every time) and **comments** (`c`, the
discussion; a comment on a ticket in Review or Blocked can send it straight
back to work), **move** them to any column (`m`, or `<` `>`), mark Review
tickets **done** (`d`), change priority (`+` `-`), edit a design field
yourself (`f`), send a ticket back through design (`D`), read its agents'
output (`o`), **hold** one ticket (`h`), **cancel** one (`X`) and
**retry** one now (`y`).

**Retry now** (`y`, Ticket → Retry now) tries a ticket that is waiting to
be tried again -- "Retrying in 4m" after a failure, or waiting for its
agent's tokens -- at once, instead of when the wait is up. It clears the
ticket's wait, its agent's wait for tokens, and the minute's pause after an
agent that could not start, and the log says so. The project must be
running, and a held ticket stays held until `h` releases it.

**Hold** (`h`, Ticket → Hold or release) stops one ticket and leaves the
rest of the project working, where `p` pauses all of it: any run on the
ticket stops, the ticket stays where it is, marked ‖, and no run starts on
it (nor does auto-approve land it) until `h` releases it. The hold is kept
with the ticket, so it lasts until you release it or move the ticket.

**Cancel** (`X`, Ticket → Cancel ticket) puts a ticket aside without
merging it, as moving it to Done would. It asks first, then stops any run
on the ticket and moves it to Cancelled, at the foot of the Done lane,
marked ×. It is never worked on, and nothing of it is merged; its record,
branch and worktree are kept, so `m` moves it back to any column, Cancelled
being one of them, and nothing is lost. A ticket file in Cancelled read by
yardarm older than 0.9.0 lands in the Backlog.

**Tickets that wait for others.** Planning says, for each ticket it
proposes, which of the others must be finished before it can start, and
`e` (after the title, description and priority) sets the same by hand:
the ids of the tickets it depends on, blank for none. A ticket that would
make two tickets wait for each other is left out, and said so. In a
running project, a ticket whose dependencies are not all Done is moved to
**Blocked**, marked ◄ and "waits", and goes back to the column it came from by
itself once they are, to be worked on from there; a cancelled dependency
counts as finished, so nothing waits for ever. The board, the strip and
the ticket's page say what it waits for and where each of those is. In a
paused project nothing is moved, but a ticket that would wait is marked
"waits" all the same.

Everything else the system does itself. A person moving a ticket stops any
run on it, clears a hold and a wait (a ticket that still cannot start
waits again) and resets its retry counts.

Esc opens the menu bar, and Alt+letter opens a menu directly. The Ticket
menu is on the bar only while the board is showing, where a ticket is
chosen; elsewhere its keys still work where they make sense. In an open
menu the arrow keys move through every item, the greyed-out ones too: those
need something that is not there yet (a ticket chosen on the board, say),
and Enter on one does nothing. A menu longer than the screen scrolls, with
▲ and ▼ on its frame where there is more. F1 lists every key. F10, Ctrl-C and
Project → Exit always ask before yardarm closes; No is the default, so Y
quits.

## Questions before planning

Every ticket is planned from the requirements, so a gap in them becomes a
guess in a ticket. Before planning, then, `P` has the agent read the
requirements (and the code, if there is any) and ask you about what they
leave open: as many questions as the project needs, up to 25, each saying
why it matters, and only those whose answers would change what gets built.
It is told to leave out minor ones, where a sensible default would do or a
wrong guess is cheap to change. The activity log shows it as "Asking about
the requirements started with" the agent.

The questions open by themselves when they arrive, if the project is on
screen, and otherwise wait for `P` on it, from one session to the next.
You can **answer them** one at a time (a blank answer skips a question,
and Esc stops asking and plans with the answers so far), **plan without
answering**, or leave them for **later**. The answers are added to
`requirements.md` under a `## Decisions` heading, a dated block for each
time you answer, as `- **The question?** Your answer.`; the planning run
then starts and reads them, and so does every run after it, as part of the
requirements. Edit them there like the rest.

With nothing worth asking, the agent says so and planning goes ahead by
itself, as it does when no questions come back. `questions = no` in the
settings plans at once, as before 0.10.0.

## The conventions file

The requirements say *what* a project is for; its conventions say *how*
the work is done: the stack, the commands that run it and its tests, the
layout, the style, what "done" means. They are kept in `workspace/AGENTS.md`,
with the code, where codex and the other agents look for them, and a
`workspace/CLAUDE.md` holding `@AGENTS.md` brings the same file in for
Claude Code. A new project gets both, AGENTS.md from a template with a
heading for each of those points.

Every run reads it: design, build, test, code review, planning and the
manual's writer and reviewer each find it in their prompt, after the
requirements. A build that settles one of its points (the test command,
a library chosen, where something lives) is asked to update that section,
so the file fills in as the project grows; the change is in the ticket's
diff and reaches the workspace when the ticket is merged. Until then each
run reads the file as its ticket's worktree has it.

`C` (Project → Conventions) edits it, in the same editor as the
requirements. A project made before 0.10.0 has none: `C` offers to make
one from the template, with its CLAUDE.md, and nothing is written over a
file that is there. The check command yardarm runs itself (below, "The
project's checks") stays in `project.json`, where you set it; AGENTS.md
can say the same in words.

## Sea trials

For a ticket worth the extra cost, Ticket → Sea trials has two agents build
it, or two models of one agent, and keeps the better work. The ticket must
have a complete design and nothing built yet, and git must be on. It costs
about twice as much as one build, so yardarm says so and asks first.

Both entrants, A and B, start from the same commit, each on a branch and in
a worktree of its own, and neither is told of the other. Each builds with
its own agent and model; the testers, checks, start check and code review
are the project's usual ones, the same for both. Each gets its first build
and one round of fixing. The trial counts as one ticket against the
project's limit and as two runs against `max_parallel`, and both count
towards the ticket's token cap. Holding, pausing, cancelling and stopping
act on both, and a restart carries on where it was.

- **One passes:** it wins.
- **Both pass:** a judge, the agent that reviews code, reads both changes in
  a random order without being told who made which, and recommends one, with
  its reasons.
- **Neither passes, or the judge gives no answer:** the ticket waits in
  Blocked for you to choose.

The winner's work becomes the ticket's and goes to Review, where it is an
ordinary ticket: `d` merges it, tested again first if the workspace has
moved on. With auto-approve on, it is merged without waiting for you.
Ticket → Sea trials shows how each did and what it changed, and until the
ticket is Done or cancelled you can take the other's work instead. Then the
one not kept is removed; the activity log gives the git command that brings
it back. The scorecard counts the two as builds of their own.

## The ship's log

Each ticket's failures teach the agents working on that ticket, and nobody
else. The ship's log carries them over to the rest of the project. View →
Ship's log has the project's agent read what sent its code tickets back to
be built again -- the testers, the project's checks, the start check and the
code review's blocking findings -- and propose up to five rules that would
have prevented what recurs. It is one read-only run, and only you start it.

When the activity log says rules are proposed, open View → Ship's log again
to go through them. Each comes with its evidence: the tickets it was seen
in, out of how many built, and about how many tokens the rework took (the
runs between each failure and the next, or Review). yardarm works those
figures out itself, and drops a rule whose failures are not real ones of two
tickets or more. For each rule:

- **Accept** adds it under **Lessons** in `workspace/AGENTS.md`, which every
  run reads. The rest of the file is left as it is. With git on, a ticket
  started afterwards has it in its worktree.
- **Edit** lets you word it yourself first, on one line of up to 300
  characters.
- **Reject** keeps it out, and the next reading is told not to propose it
  again.
- **Leave it** keeps it for later, as Esc does for the rest.

Lessons holds ten rules, since every run pays to read them; take one out
with `C` to make room. `shipslog.json` keeps every rule with its evidence and
what you decided. The manual's tickets are not read. Every failure is kept
on its ticket from 0.25.0 on; those of older tickets are read from the
comments they left.

## Archiving a project

A project you are not working on can be archived: `a` on the projects
screen (or Project → Archive or unarchive) asks, then takes it off the
list. That is all it does. Its directory, tickets and settings stay as
they are, nothing is deleted, and a project that is running goes on
running while it is hidden (`p` pauses it first). The list's title counts
the archived ones.

`H` on the projects screen (or View → Archived projects too) lists every
project, archived ones too, marked "(archived)"; `a` on an archived one
brings it back. `H` again hides them. Archiving is kept in the project's
`project.json`, so a project stays archived from one session to the next.

## Auto-approve

Project → Auto-approve tickets lets one project approve its own work: a
ticket that passes testing goes on to Done without waiting for you in
Review. The tester's PASS is the approval, so turn it on for a project
whose acceptance criteria you trust the tester to check. Turning it on asks
first; turning it off does not. While it is on, the menu item is checked,
the projects list shows "(auto-approve)" after the project's name, the
board's hint line starts "Auto-approve on", and a ticket in Review says it
is being merged.

The ticket still passes through Review, and is landed just as `d` would
land it: merged if it was tested on the workspace as it is, or else tested
again on top of the workspace first and merged when it passes. A ticket
that will not merge goes back to be fixed and counts as an attempt, so
after `max_attempts` it goes to Blocked rather than round for ever. Nothing
is approved while the project is paused; tickets already in Review when you
turn it on go once the project runs. Each such move says "auto-approved" in
the ticket's history and in the activity log.

## Asking about what is on the screen

`i` (View → Ask about this) opens a chat box: a conversation beside the
work, about whatever the screen shows. Type a question, press Enter, and
the answer appears when it comes; the box redraws itself while it waits.

- **The run being watched** (Run output, `o`): one agent run, or one part
  of a fanned-out run. If Claude Code did it (the `claude` agent, or
  `local` or `ollama-cloud`), the first question forks that run's own
  session (`--resume <its session> --fork-session`), in the folder the run
  works in: the answer comes from a copy that has read, done and said
  everything the run has so far, and later questions continue the copy.
  The run itself is not touched and does not know. With another agent, or
  once the run's worktree is gone, its agent is asked with the run's task
  and the end of its output written into the question.
- **A ticket** (its screen, or its activity log): its description,
  design, notes, comments, history, runs and the latest run's output.
- **A project** (its board, files or log): its requirements, its board and
  its recent activity.
- **yardarm** (the projects screen): every project's board, the runs
  going and the recent events.

The answer comes from the run's agent, or the project's (yardarm's default
agent on the projects screen), with the read-only arguments: it can read
the project's files but changes nothing, and it does not take up the work.
Enter while an answer is still coming says so; ^X stops it; Esc closes the
box, and an answer still coming is kept, so `i` opens it again with the
answer in. Up/Down and PgUp/PgDn scroll the conversation; Left/Right,
Home/End (^A, ^E) and ^U edit the line being typed.

Each conversation is kept beside what it is about -- the run's
`NN-stage.chat.jsonl` in `runs/<ticket>/`, `runs/<ticket>/ticket.chat.jsonl`,
the project's `chat.jsonl`, and `.chat.jsonl` in the projects folder for
yardarm -- with each answer's run beside it, and its tokens are counted on
the project.

## Running the project

`x` starts the project the way a person would try it: yardarm puts its
screen away, runs the command on the terminal in the project's `workspace/`,
and comes back when you press Enter after it ends. A ticket's work stays in
its own folder (`worktrees/<id>`, on its own branch) until it is Done, so
`x` on a ticket that is not Done yet -- one in Review, say -- runs that
ticket's work there; anywhere else it runs the work of the ticket whose
build said how to start it, while that ticket is not Done. The run dialog
says which, and `w` there runs the workspace (what is Done) instead. Ctrl-C
stops the program and not yardarm. You never have to say how to start it; the command comes
from, in order:

1. **Your own**, if you typed one (Project → Run command). Blank hands the
   choice back.
2. **The agent.** Every build and test run is asked to end with a
   `YARDARM-RUN: <command>` line saying how the project is started as it
   now stands. The latest is kept in `project.json`, and each ticket's
   with the ticket: in a ticket's own folder its own command is used, else
   the merged work's, never one that only another unfinished ticket gave.
3. **A guess from the files**: a Makefile `run` target, a `package.json`
   `start` or `dev` script, `Cargo.toml`, `go.mod`, `manage.py`, a Python
   `__main__.py`, `main.py` or `app.py` (with the project's own `.venv` if
   it has one), `run.sh`, or an `index.html` (opened in the browser).

With none of those, `x` offers to ask the agent: a short read-only run that
only answers how to start it. The run dialog shows the command and where it
came from before anything runs, and can change it or ask the agent again.

`!` opens your shell (`$SHELL`) where the code you are looking at is: on a
ticket that is not Done, in its own worktree (`worktrees/<id>/`, where its
work is until it is merged); in the directory the Files view is showing;
otherwise in the project's `workspace/`. `YARDARM_PROJECT` and
`YARDARM_WORKSPACE` are set, the second to the worktree or the workspace,
and the shell's first line says which; `exit` comes back. The agents keep working on the
project's tickets while you are in either. On the board, **Ticket → Shell
in its files** opens the selected ticket's worktree the same way, a cancelled
ticket's too, since it is kept; a ticket with no files of its own (Done and
merged, or not built yet) opens the workspace, and the first lines say why.
For a cancelled ticket whose worktree is gone they name the branch that
holds its work.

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

Projects are directories under one root, `~/yardarm-projects` by default.
Everything about a project stays in its directory:

```
~/yardarm-projects/
  todo-app/
    project.json         name, ticket key, running or paused, agent, limits,
                         auto-approve, how to run it
    requirements.md      what the project is for; every run reads it
    activity.log         the running log, tab-separated
    tickets/TA-001.json  one file per ticket: design, notes, comments, history
    runs/TA-001/         per run: 01-design.prompt.md, .log, .result.md
    workspace/           the code, as merged so far (a git repository)
    workspace/AGENTS.md  how the project is built; every run reads it
    worktrees/TA-001/    one ticket's work in progress, on its own branch
    build/               the manual, built (below, "The manual")
    trials/              the entrants of sea trials, one file each
    shipslog.json        the rules proposed from what sent tickets back
    motifs.json          the motifs an agent last suggested for the manual
```

Each ticket is built and tested in `worktrees/<id>/`, a git worktree on the
branch `yardarm/<id>`, so tickets running at once never touch each other's
files. When a ticket passes testing, yardarm commits its branch with the
ticket's id and title as the message; the workspace is not touched. Review
the change with `git diff HEAD...yardarm/<id>` in `workspace/`, or look in
the worktree.

Moving a ticket to Done merges its branch into the workspace and removes
the branch and worktree. Moving it anywhere else leaves the workspace alone.
Only what was committed when the ticket passed testing is merged. Anything
the worktree still holds uncommitted (an edit of your own, or a ticket moved
to Done before it was tested) is first put on a branch, `yardarm-kept/<id>`,
and a comment on the ticket says so; if that fails, nothing is merged or
removed. yardarm never merges or deletes such a branch: look with `git diff
HEAD...yardarm-kept/<id>` in `workspace/`, and delete it when you are done
with it. Files git ignores (a `.venv`, a build) go with the worktree.

Two tickets can each pass on their own and still break once both are
merged, so a ticket is only merged as it was tested. If the workspace has
moved on since the ticket passed (another ticket was merged in the
meantime), moving it to Done brings its branch up to date and sends it back
to Testing instead; it is merged and put in Done by itself the moment it
passes, with no second trip through Review. If that re-test fails, nothing
is merged and the ticket goes back to be fixed. If bringing the branch up
to date conflicts, nothing is merged and the ticket goes back to In
Process: the next build merges the workspace into the branch and the agent
resolves the conflict, then the ticket comes back to Review.

When yardarm starts, and when a project is restarted with nothing
running, it tidies what a crash leaves behind: git lock files, a merge into
the workspace that never finished, folders in `worktrees/` that are not
worktrees, and the worktrees and merged branches of tickets that are Done
or gone. A branch whose work is merged nowhere is kept, and so is what a
worktree holds uncommitted, on `yardarm-kept/<id>`; the activity log says so.

`git = no` in the settings turns all of this off: every run then works in
the shared workspace, and nothing is committed.

## The manual

Any project can have a manual: a book about the program, written by the
agents from its code and kept in step with it. **Manual → Start a manual**
asks for its motif and its author, puts the book's frame in
`workspace/manual/` and adds a docs ticket to write the first edition.

The layout is the one the [books](https://github.com/MartinGallagher-code/books)
repository uses, so a manual can go into that repository's KDP build as it
is:

```
workspace/manual/
  book.json            title, author, edition, year, licence, blurb, reading order
  motif.json           the book's look
  parts/1-getting-started.md     "# Getting Started {.part}"
  chapters/01-first-steps.md     "# First Steps {#first-steps}", then the chapter
```

Chapters are Pandoc Markdown with an id on every heading and index marks,
`[]{.ix t="term!subterm; other term"}`, before the sentences a reader
looking a term up should land on.

**Its size and form** are not asked of you: the run that plans the manual
reads the program and chooses them, the smallest size that tells a user
what they need.

| Size | For | What it is |
|---|---|---|
| page | a program with one job | one chapter, about 300 words: what it is, how to run it, what it prints |
| guide | a small program | two to four short chapters, about 1,200 words, no parts |
| handbook | several features, options to look up | four to eight chapters in two or three parts, and an index |
| book | a large program | parts, a preface, a glossary, an index and a printed cover; up to 40 chapters |

The form is how it talks to its reader: a quick start, a walkthrough,
how-tos, a reference, a game's rules of play, a guide and reference, or
another that suits the program better; its parts and chapters are named to
match. yardarm also sets a ceiling by how much code there is (blank lines
and tests left out): a page up to 150 lines, a guide up to 1,500, a
handbook up to 6,000. An outline above it goes back to be planned smaller,
and the check fails a page or a guide that runs long. When merged work
takes the program past its ceiling, the next docs ticket plans the manual
again. The choice is kept in `book.json` (`size`, `form`); a manual from
before there were sizes stays the book it is until **Update it all**,
which chooses afresh.

**The motif** is the book's look, drawn from a world the program belongs
to: colours for the title page, the accents and the text, the type, and an
ornament. Five come built in (chart room, rack room, drafting sheet,
ledger, field notebook). **Suggest motifs** has an agent propose three
that fit the project, and **Describe the look you want** turns your own
words into three to choose from. **Choose motif** changes it at any time;
before there is a manual, it offers to start one in the motif you pick.

**The cover** of a book (the smaller sizes have none) is drawn in the
motif by a docs ticket of its own, made when the book is planned, worked on
once it is written, and pointed at the new look whenever the motif changes:
`manual/cover.latex`, the paperback's whole cover (back, spine and front)
for the books repository's KDP build, filling the same `@@field@@` slots as
its shared `tools/book/cover.latex` and keeping its geometry; and
`manual/cover.svg`, the front's art, which the built page puts on its title
page. The check holds the cover to that contract: every slot the build
needs and none it does not fill, braces that balance, nothing that writes
files or runs commands, and an SVG with no script and no outside links.

**The whole manual** -- the first edition, and **Update it all against
the code** -- starts with an outline. A page or a guide is then written
whole by one run. A handbook or a book is written in three steps, so
that its later chapters are written as carefully as its first:

1. **Outline.** An editor run reads the code (and the chapters there are),
   chooses the size and form, and plans the manual: its parts, each chapter's file, title, id and what
   it covers, and the Guide's worked story. It changes nothing; yardarm
   keeps the outline on the ticket (shown on its page) and lists it in
   `book.json`.
2. **Chapters.** A writer for each chapter, each given the rules, the
   outline and its own chapter, and told to change no other file: as many
   side by side as `fan_out` and `max_parallel` allow, the rest in later
   rounds. A writer that fails fails the step, as any run does; the
   chapters written are kept and only the failed ones are written again.
3. **Editor.** One run with the whole book makes it read as one: the
   worked story carried from chapter to chapter, one word for one thing,
   links that land, index marks spelled alike, nothing said twice.

Then the reviewer and the checks below gate it as they gate any docs
ticket; what the review sends back goes to the editor, the outline and
chapters standing. Each step runs with the agent chosen for building.

**Docs tickets** keep the manual current. They skip the design stage: the
agent writes, a reviewer checks the manual against the code, and the
manual's own check must pass before the ticket goes to Review, and so must
what it shows of the program (below). Every code ticket merged at Done
leaves a docs ticket behind it; merges collect in one docs ticket while it
waits in the Backlog, and each is written in one run. While the first
edition is not finished that ticket waits for it (in Blocked, by itself). The docs ticket
carries, under each merged ticket's own heading, its summary, how users
meet it, the files it changed and its **acceptance criteria**. Those
criteria are the docs reviewer's checklist: each one a user can see must be
in the guide, the reference and the index, and the review fails naming any
that is not ("TA-003 criterion 2: not in the reference"). **Update it all
against the code** adds a ticket for a full pass, in the three steps above.

**Build the book** makes `build/<project>-manual.html`: the title page, the
copyright page (the edition, © year and author, the Creative Commons
licence of the text, the program's own licence, how the book was written,
the commit it was built from), the contents, every part and chapter
numbered, and the index. It needs nothing but Python; print it from a
browser for a PDF. **Check the manual** lists what the frame is missing:
chapters listed but absent or present but unlisted, headings without ids,
links that land nowhere, chapters without index marks, placeholders left
in; and what the book says of the program that is not so (next). The
same from the shell (`--run` gives the command that starts the program,
when it is not the project's own):

```bash
python -m yardarm.manual check ~/yardarm-projects/todo-app/workspace/manual
python -m yardarm.manual check DIR --run "python3 -m todo"
python -m yardarm.manual build ~/yardarm-projects/todo-app/workspace/manual todo.html
```

**What the manual shows is tried on the program**, as doctest tries the
examples in code. Every shell command in a chapter's `bash`, `sh` or
`console` block that runs the program (by `software.command` in
`book.json`, else the software's name, or by the project's run command)
may use only the flags that the program's `--help` lists, and for a
subcommand `PROGRAM SUBCOMMAND --help`; one it lacks is a problem naming
the chapter, the line and the flag. A block marked `{.run}`,

````
```bash {.run}
todo list
```

```
1  milk
2  bread
```
````

is run, and what it prints must be what the block right after it shows,
line for line (trailing spaces and blank lines at either end aside).
Everything runs in the project's directory (a docs ticket's worktree),
`--help` for 20 seconds at most and a `{.run}` block for 30. When the
manual calls the program by a name that is not installed, a small script
of that name runs the project's run command (`x`) in its place. A program
that cannot be run is one problem, not a pass; one whose manual shows no
flags is not asked for `--help`, which it may not have. A docs ticket's
reviewer is told all this; its problems send the ticket back as the
frame's do, after the reviewer passes it.

The text is CC BY-SA 4.0 unless `book.json`'s `licence` says otherwise
(CC BY 4.0, CC BY-NC-SA 4.0 or CC0 1.0).

## Tokens

Every run's tokens are counted from what its agent reports: Claude Code's
closing `result` event, codex's `turn.completed` events when it writes
JSON, or the "tokens used" line it ends its text with. A run's tokens are
what it read fresh and what it wrote; what it read back from a cache is
counted apart, since it is many and cheap. The activity log gives each
run's, the board's ticket panel and the ticket's page give the ticket's,
and the projects screen has a Tokens column for each project, planning and
motif runs included.

`ticket_tokens` in `[agent]` caps the tokens one ticket may use. A ticket
that goes over it after a run is moved to Blocked with a comment saying
so, and starts no more runs; moving it on gives it the same allowance
again, counted from there. A run is never stopped partway, so a ticket can
end a little over its cap.

Tokens are what an agent reports on any plan. A price is shown beside them
when there is one: Claude Code's own, or `usd_per_million_input` and
`usd_per_million_output` in `[agent]` for agents that give none.

## Opening files

**W** (Project → Open a file in its app) lists the project's documents,
pages and pictures -- PDFs, HTML, EPUB, SVG and other images, Markdown,
text, office files -- newest first: the selected ticket's worktree first,
then the built manual, then the workspace. The one chosen opens in its own
application, in the background: the system's default (`xdg-open`, or
`open` on a Mac) unless `[ui] opener` in the settings names another, with
the file's path added at the end. Building the manual offers to open the
book the same way.

## Agents

Each run gets a prompt on standard input. Design and planning runs are
read-only and run in the project's `workspace/`. Build and test runs may
write, and run in the ticket's worktree.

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

codex's sandbox also has no network by default, so neither the build nor
the test can download a library the project needs. They are told to say
so and name the command that installs it, rather than pass without running
the program: the ticket fails testing, or goes to Blocked, and says what to
install. Install it yourself (in the ticket's worktree, or the workspace),
or let codex's writing runs reach the network with `network_access = true`
under `[sandbox_workspace_write]` in `~/.codex/config.toml`.

### Ollama's cloud models

≡ → Ollama cloud (or `yardarm --ollama-cloud [MODEL]`) adds the agent
`ollama-cloud`: Claude Code, working with a model on
[Ollama's](https://ollama.com) servers instead of Anthropic's. Nothing but
Claude Code runs on your machine, so a small laptop does as well as a big
one. You need an Ollama account and an API key from
<https://ollama.com/settings/keys>; Ollama's plans decide how much use it
gives.

1. It lists Ollama's cloud models, `kimi-k2.7-code` (the one Ollama's own
   Claude Code guide uses) first.
2. It asks for the key: the one already saved, the clipboard's, or typed
   into a field that shows dots. The command line takes `$OLLAMA_API_KEY`,
   then the saved key, then asks.
3. It asks the model for a reply with that key. A refused key or an
   unknown model stops it with nothing changed.
4. It keeps the key in `~/.config/yardarm/ollama-cloud-key`, which only
   you can read, writes `[agent:ollama-cloud]` into the settings (another
   setup replaces it), and, if you say so, sets `[agent] use =
   ollama-cloud`. The running yardarm reads the settings again.

The key is never in the settings, on a command line or in a log: the
agent's `key_file` names the file, and each run gets the key in its
environment as `key_env` (`ANTHROPIC_AUTH_TOKEN`). Any agent may use those
two settings. If the file is missing or empty, the run does not start, and
the ticket's log says so: an agent pointed at another server must not fall
back on your own Claude sign-in. To use another model, set up again, or
change `--model` and the four `…_MODEL=` names in the section's
`command`.

### Google's Gemini models

≡ → Google Gemini (or `yardarm --gemini [MODEL]`) adds the agent `gemini`:
Google's own [Gemini CLI](https://github.com/google-gemini/gemini-cli)
working with a Gemini model, paid for by your Gemini API key. Install the
Gemini CLI first (`npm install -g @google/gemini-cli`), and make a key at
<https://aistudio.google.com/apikey>.

1. It asks for the key: the one already saved, the clipboard's, or typed
   into a field that shows dots. The command line takes `$GEMINI_API_KEY`,
   then the saved key, then asks.
2. It lists the Gemini models that key can use for writing code (not the
   speech, picture or embedding ones), the newest released Pro model
   first. A refused key stops it here. The command line, given no model,
   takes that first one.
3. It asks the model for a reply with that key. An unknown model stops it
   with nothing changed.
4. It keeps the key in `~/.config/yardarm/gemini-key`, which only you can
   read, writes `~/.config/yardarm/gemini-cli-settings.json` (below),
   writes `[agent:gemini]` into the settings (another setup replaces it),
   and, if you say so, sets `[agent] use = gemini`. The running yardarm
   reads the settings again.

Reading runs (design, review) use the Gemini CLI's read-only
`--approval-mode plan`; building and testing runs use `--approval-mode
yolo`, which lets it edit files and run commands without asking, as the
other agents' writing runs do. Each run gets the key in its environment as
`GEMINI_API_KEY`, never on a command line, in the settings or in a log,
and does not start without it.

**Only the key pays.** If you have signed the Gemini CLI in to a Google
account (or Vertex AI), it uses that sign-in rather than
`GEMINI_API_KEY`. So each run points the Gemini CLI at
`gemini-cli-settings.json` (through `GEMINI_CLI_SYSTEM_SETTINGS_PATH`),
which it reads above your own settings and which says to sign in with the
key. Your other Gemini CLI settings still apply. The Gemini CLI ignores
that file, with a warning in the run's log, if anyone but you can change
it or a folder above it. The agent's output is read as plain text, so
yardarm does not count a Gemini run's tokens. To use another model, set up
again, or change `--model` in the section's `command`.

### Google's Antigravity CLI (agy)

≡ → Antigravity (or `yardarm --agy [MODEL]`) adds the agent `agy`:
[Google's Antigravity CLI](https://antigravity.google/docs/cli/headless),
signed in with your own Google account rather than an API key. A school
or work (Workspace) account works where your organisation allows it, which
makes this the agent to use when a Gemini API key is not available to you
(see [Google's Gemini models](#googles-gemini-models)). Install it
(`curl -fsSL https://antigravity.google/cli/install.sh | bash`) and sign in
once in a terminal with `agy login`.

1. It checks that `agy` is installed and signed in (`agy login --status`),
   and says what to do if not.
2. It lists the models `agy models` offers, after "agy's own choice of
   model" (no `--model`, so agy picks).
3. It runs a one-word task through agy exactly as the agent's reading runs
   will be run. A refused sign-in or an unknown model stops it with
   nothing changed.
4. It writes `[agent:agy]` into the settings (another setup replaces it)
   and, if you say so, sets `[agent] use = agy`. The running yardarm reads
   the settings again.

yardarm keeps no key for it: agy keeps its own sign-in. Reading runs
(design, review) use `--mode plan`; building and testing runs use
`--dangerously-skip-permissions`, which lets it edit files and run commands
without asking, as the other agents' writing runs do.

Each run sends the task on standard input as one `stream-json` message
(`output = agy-stream-json`) rather than with `agy -p`, which takes its
task on the command line and has been seen to hang, or print nothing, when
no one is at a terminal. agy's closing `result` event gives the reply, the
tokens used and whether it succeeded; a run that is signed out ends at
once with agy's reason, which the ticket's history shows. The steps in
between are shown by the first readable text in each, and every event is
in the run's log file. To use another model, set up again, or change
`--model` in the section's `command`.

### A local model

≡ → Local model (or `yardarm --local-model [MODEL]`) adds the agent
`local`: Claude Code, working with a model that
[Ollama](https://ollama.com) runs on this machine. Nothing leaves the
machine and nothing is paid for, but it is slow on a small one: on a
16 GB MacBook Air each step took 3 to 5 minutes, because Claude Code's
prompts run to 22,000-30,000 tokens. A machine with more memory and a
faster GPU does much better; Ollama's cloud models (above) suit a small
laptop.

1. Ollama must be installed and running (its app, or `ollama serve`).
   yardarm does not install or start it: if nothing answers at
   `$OLLAMA_HOST` (by default `http://localhost:11434`), it says how.
2. It lists the models Ollama has pulled, largest first, with their
   sizes, and marks the one it recommends: the largest that can call
   tools and leaves room (its size plus about 6 GB within three-quarters
   of the memory). A model that cannot call tools is marked and refused,
   since Claude Code works by calling them; one too big for the machine
   is marked. Pull a model first with `ollama pull`, for example
   `ollama pull qwen3:8b`.
3. It says what to expect on this machine, and asks whether `local`
   should be the agent every project uses.
4. It makes `yardarm-<model>`, a copy of the model with a 65,536-token
   context: Ollama otherwise gives a model far less room than Claude
   Code's prompts need.
5. It asks that copy for a reply, through the Anthropic-compatible API
   Claude Code uses. The first reply loads the model, which can take
   minutes. Nothing is written unless the reply comes.
6. It writes `[agent:local]` into the settings (another setup replaces
   it) and, if you said so, sets `[agent] use = local`. The running
   yardarm reads the settings again.

Long steps are not cut short by yardarm: the agent tells Claude Code to
wait up to an hour for each reply (`API_TIMEOUT_MS`), and a run has the
settings' `timeout_minutes`. Ollama gives up on a model that has not
loaded within its own `OLLAMA_LOAD_TIMEOUT`, 5 minutes by default; if a
step fails with "timed out waiting for llama runner", start Ollama with
it raised (on a Mac, `launchctl setenv OLLAMA_LOAD_TIMEOUT 30m`, then quit
and reopen Ollama). `OLLAMA_KEEP_ALIVE=30m` keeps the model loaded
between steps. Lower `max_parallel` too: every run shares the one model.

### Choosing models

Left alone, an agent uses its own default model. ≡ → Models chooses others,
agent by agent: one for every run, one for a stage, and one for each
complexity of ticket.

1. Pick the agent. Each is listed with what it uses now.
2. Pick what to set: every run; design, design review, planning,
   questions, building, testing or code review; or simple, moderate or
   complex tickets. A Claude Code agent also offers a preset: Fable to
   design and plan (and review designs, and ask questions), Opus for
   complex tickets, Sonnet for the rest.
3. Pick the model, from what the agent offers:
   - **Claude Code** (`claude`): `fable`, `opus`, `sonnet` or `haiku`,
     Claude Code's names for the latest of each, or a full model name
     typed in to pin one.
   - **Codex** (`codex`): type the name of a model your Codex account
     offers.
   - **Ollama's cloud** (`ollama-cloud`): Ollama's list of cloud models.
   - **A local model** (`local`): your Ollama's models that can call
     tools; yardarm makes the long-context copy the agent needs.
   - Any other agent: a name typed in, as its `--model` takes it.

A run's model is chosen this way: for building, testing and code review,
the ticket's complexity first, then the stage, then every run; for any
other stage, the stage, then every run. Nothing chosen: the agent's own
default. Each run in a ticket's history names its model, and the log line
that starts it says "started with claude on opus".

The designer rates each ticket's complexity with its design: `simple` (a
small, contained change with obvious tests), `moderate` (several parts or
files) or `complex` (new structure, many parts, subtle or risky). The
ticket's screen shows it, and Ticket → Complexity sets it yourself, which
wins over the designer's, or hands it back.

It is all in the agent's section of the settings: `model`, `model_<stage>`
(`model_design`, `model_plan`, `model_implement`, `model_test`,
`model_review`, ...) and `model_simple`, `model_moderate`,
`model_complex`. yardarm puts `--model <name>` on the agent's command line
for each run, in place of any model the command names itself (and, for
the Ollama agents, of the `…_MODEL=` settings in front of it).

### The scorecard

View → Scorecard of models shows how each model has done, counted from
what the tickets already record: no agent runs, and it costs no tokens. From
the projects screen it counts every project, archived ones too; from
anywhere else, the project showing, and `a` switches between the two.

For each stage and complexity of ticket there is a line for each agent and
model, with its runs, its tickets, its **first pass** and its tokens a
ticket (every try at that stage, among the runs that report them; "not
told" when none does).

- A **build** passes first time when the ticket's first build goes on to
  Review with nothing sending it back: not a tester, the project's checks,
  the start check or the code review, nor you from Review. A build that
  fails or ends asking for help has not passed. A re-test before merging
  that fails, or a merge conflict, is not held against it.
- A **design** passes first time when the first one clears every bar, and
  its design review if the project has one.
- Testing and the reviews have no first pass: a tester that fails a ticket
  may well be right.

A run that was stopped, ran out of tokens or could not start is not a try,
and a ticket still on its way is not counted yet. A line with fewer than
five tickets counted says "few". A ticket is listed under the complexity it
has now. The manual's tickets, planning and questions are left out.

Under **Suggestions** it names a model when the same agent has done clearly
better with it than with the one it uses now: at least five tickets counted
for each, and a difference that chance alone would give less than one time
in ten. Designs are compared as a whole, builds by complexity. Enter sets
the model, after asking, as ≡ → Models would: for every project, and a
complexity's model is used for testing and code review too. Tickets are not
shared out at random -- the model you give the hard ones looks worse than it
is -- so take a suggestion as a hint. yardarm never changes a model by
itself.

### An agent for each stage

A project works with one agent unless you say otherwise, but the agent that
judges a ticket need not be the one that built it. Project → Agent → By
stage chooses an agent for design, design review, build (implement), test
or code review on that project alone; `use_design`, `use_design_review`,
`use_implement`, `use_test` and `use_review` in the settings do it for
every project. A stage runs with the project's
own choice for it, else the settings', else the project's agent. Every run
in a ticket's history names its agent, and the history's lines say which
agent built it and which tested it.

### The tester keeps to the tests

A tester may add and fix tests, never the program: a tester that changes
the code it is judging can make anything pass. Before a test run yardarm
notes the state of the ticket's files (in a git store of its own, whether
or not the project uses git, and leaving the project's repository alone);
afterwards it looks at what changed. A change outside the test files --
`test_files` in the settings: `tests/`, `test_*.py`, `*.spec.ts` and the
like -- is undone, and the ticket goes back to In Process with the files
named. A change to a test file that was already there is named in the
ticket's comment, so that you see any test that was weakened; new test
files are fine. What git does not see (files the project ignores, `.venv`,
`node_modules`, coverage data, caches) is not counted. Without git
installed, the tester's changes are not checked, and the log says so.

A tester may build the program to test it. What a build leaves behind is
not counted as a change: build directories (`build/`, `dist/`, `target/`,
`obj/`, `_build/`, `cmake-build-*/`, `.gradle/` and the like), compiled
files (`*.o`, `*.so`, `*.dll`, `*.class`, `*.jar`, `*.wasm`, ...), and any
binary file anywhere. Those are left as they are, the log lists them, and
the run's record keeps them under "built". A change to a source file still
fails. Anything else the build makes can be listed in the project's
`.gitignore`; builders are asked to list their build output there.

### What the agent answers

The agent reports how a build or test went on a line of its own:
`YARDARM-RESULT: DONE`, `BLOCKED: <why>`, `PASS` or `FAIL: <why>`, and how
the project is started on another: `YARDARM-RUN: <command>`. A design
or a plan comes back as one JSON object. Failed runs are retried with a
growing back-off (30 s, then 60 s, and so on, up to 10 minutes). After
`max_attempts` tries the ticket goes to Blocked -- except a ticket that
failed testing: that goes back to In Process for a round of fixing, with
the latest failures in a comment the builder reads first and its attempts
afresh, up to `fix_rounds` times (2 unless you change it). Only after that
does it stay in Blocked, with the last failures recorded. A ticket already
in Blocked for failing its tests, from an older yardarm, is brought back
the same way; one in Blocked for any other reason (the agent asked for
help, it waits for another ticket, its token cap, you put it there) stays.
Moving a ticket yourself starts its rounds again. If the agent cannot be
started at all, nothing new starts for a minute and the status line says
why.

The result line belongs at the end of the agent's final message, but an
agent sometimes says it earlier and ends with something else ("All tests
pass. Let me also check..."). When the final message has no result line,
yardarm looks back through what the agent said in the run (every message,
for Claude Code; the end of its output, for any other agent) for one on a
line of its own, takes the last, and logs that it did. It does not take an
earlier PASS when the final message reports a failure. Bold, a bullet, a
lower-case `pass` or `Passed` all count. A run that still gives none fails
with what its final message ended on, so you can see why.

### Out of tokens

When an agent's tokens, credits or quota run out for now -- it says it hit
its usage limit, a rate limit, `429 Too Many Requests`, `RESOURCE_EXHAUSTED`,
not enough tokens, or the service is overloaded -- the run is not a failed
attempt. yardarm closes it as "out of tokens" and starts nothing more with
that agent until the tokens are back; other agents carry on. If the message
says when (`try again in 3h 20m`, `resets 3pm`, `Retry-After: 30`), it waits
that long and a minute more, up to six hours; otherwise it waits 2 minutes,
then 5, 10, 15, and then 30 minutes each time for as long as it takes. The
first run that gets through clears the wait. The status line shows which
agent waits and until when, the log says why, and the ticket keeps its
place and its attempts. Only a run that failed is read this way, from its
error and the end of its output, so an agent that writes about rate limits
in working code is not taken for one out of tokens. Planning, questions and
the other runs you start yourself say when to ask again.

Reading stages (design, design review, code review, planning, questions)
run read only, and their prompts say that every write is refused,
temporary files and shell here-documents included. An agent that keeps
trying anyway -- eight lines saying the file system is read-only or a
temporary file cannot be made -- is stopped, and the run fails with the
last of them quoted; it counts as an attempt, not as you stopping it.

## Settings

`~/.config/yardarm/config.ini` is created with every setting and a
comment on each the first time yardarm runs. You can edit it from inside
yardarm (≡ → Settings file). It is never rewritten as a whole after
that, so a file made by an older yardarm has no line for a setting added
since: such a setting has its default (below) until you add the line
yourself. Only a few choices write single lines or a section back,
keeping the rest: the colour scheme (View → Colours), and the agent
setups' sections (`[agent:ollama-cloud]`, `[agent:gemini]`, `[agent:agy]`,
`[agent:local]`) and `use`.

yardarm was called dropbuild. The first time it starts it moves
dropbuild's settings (`~/.config/dropbuild`) and projects
(`~/dropbuild-projects`) to yardarm's places, and changes the settings'
`root` to match. It leaves them where they are, and says why on the hint
line, when another yardarm is using the old folder, when
`~/yardarm-projects` already has something in it, when you gave `--root`,
or when the settings name a projects folder of your own.

```ini
[workspace]
root = ~/yardarm-projects
git = yes

[agent]
use = codex
use_design =
use_design_review =
use_implement =
use_test =
use_review =
test_files = tests/, test/, __tests__/, spec/, test_*.py, *_test.py, conftest.py, *_test.go, *.test.js, *.test.ts, *.spec.js, *.spec.ts, *_spec.rb
max_parallel = 2
project_parallel = 1
fan_out = 1
max_processes = 300
max_memory = 50
nice = 10
max_attempts = 3
fix_rounds = 2
design_attempts = 3
timeout_minutes = 60
review = yes
design_review = yes
questions = yes
check_minutes = 15
start_check = yes
start_minutes = 5
start_quiet_seconds = 20
ticket_tokens = 0
usd_per_million_input = 0
usd_per_million_output = 0

[agent:codex]
command = codex exec --skip-git-repo-check {mode_args} -o {last_message} -
read_args = --sandbox read-only
write_args = --sandbox workspace-write

[ui]
scheme = turbo
exact_colours = yes
editor =
opener =
```

- `use`: the default agent. A project can choose its own.
- `use_design`, `use_design_review`, `use_implement`, `use_test`,
  `use_review`: an agent for one
  stage of every project; blank uses the project's agent (above, "An agent
  for each stage").
- `test_files`: which files a tester may change. A pattern ending in `/` is
  a directory anywhere in the path; any other is matched against the
  file's name (above, "The tester keeps to the tests").
- `max_parallel`: agent runs at once, across every project. Each run is
  many processes, so keep it small on a laptop. Every tester of a ticket
  tested side by side counts as a run.
- `project_parallel`: tickets worked on at once in one project, unless the
  project sets its own.
- `fan_out`: how many testers may check one ticket side by side, 1 to 8;
  1 tests each ticket in one run. A project can set its own (Project →
  Parallel work).
- `max_processes`, `max_memory`: past this many processes, or this share of
  the machine's memory (percent), for all the agents together, every run is
  stopped and every project paused (below, "Keeping the machine yours");
  0 turns a check off.
- `nice`: how much lower than your own programs the agents run, 0 to 19.
- `max_attempts`: failed builds or tests before a ticket goes to Blocked.
- `fix_rounds`: how many times a ticket that failed testing `max_attempts`
  times goes back to be fixed, with the failures in front of the agent,
  before it stays in Blocked; 0 leaves it in Blocked at once.
- `design_attempts`: design passes before an incomplete design goes to
  Blocked.
- `timeout_minutes`: a longer run is stopped and counts as a failure.
- `review`: whether code tickets are reviewed after testing (above, "Code
  review"); a project can turn it off or on for itself.
- `design_review`: whether a code ticket's design is reviewed before it is
  built (above, "Design review"); a project can turn it off or on for
  itself.
- `questions`: whether planning first asks you about the requirements
  (above, "Questions before planning").
- `start_check`, `start_minutes`, `start_quiet_seconds`: the start check
  (see [Starting the program](#starting-the-program)): whether a code
  ticket's run command is tried on a clean copy before it passes, the most
  time a busy start may take, and how long a program must run quietly to
  count as started.
- `check_minutes`: how long the project's checks may take; longer, they are
  stopped and fail.
- `ticket_tokens`: the most tokens one ticket may use before it is held in
  Blocked; 0 for no cap (below, "Tokens").
- `usd_per_million_input`, `usd_per_million_output`: a price to show
  beside the tokens of agents that give none; 0 shows none.
- `scheme`: `turbo`, `midnight`, `contrast`, `paper` or `mono` (below,
  "Colours").
- `exact_colours`: draw exact colours on a 256-colour terminal; `no` uses
  the terminal's own palette.
- `editor`: blank for the built-in editor, or a command such as `vim`,
  `nano` or `$EDITOR`. It opens whole files, a project's requirements among
  them; a ticket's text, notes and comments are always written in the
  built-in one.
- `opener`: what W opens files with; blank for the system's default.

Any `[agent:NAME]` section adds an agent. `{mode_args}` becomes
`read_args` or `write_args`. `{last_message}`, `{workspace}` (the
directory the run works in), `{project}`, `{ticket}` and `{stage}` are
filled in. `output = claude-stream-json` reads
Claude Code's event stream; anything else is read as plain text.

With git on, several runs on one project work on separate branches, so
`project_parallel` above 1 is safe; two tickets that change the same lines
meet as a merge conflict when the second goes to Done. With `git = no` they
share the workspace and can touch the same files at once; set
`project_parallel` to 1 for such a project (Project → Parallel work).

### The project's checks

A tester's PASS is the agent's word. Before a ticket goes to Review, yardarm
also runs the project's own checks -- its tests, and its linter and type
checker where it has them -- itself, in the ticket's worktree, as it runs an
agent: at low priority, under the process limits, and stopped after
`check_minutes`. If they fail (exit with anything but 0, or take too long),
the ticket goes back to In Process with the command and the last lines of
its output as a comment, and it counts as a failed attempt. The re-test
before merging runs them too.

The command comes from, in order:

1. **Your own** (Project → Check command), one shell command; join several
   with `&&`, as in `.venv/bin/python -m pytest -q && .venv/bin/ruff
   check .`. Blank hands the choice back.
2. **The agent's**: builders and testers are asked to give one on a line of
   its own, `YARDARM-CHECK: <command>`. yardarm keeps the first it is given
   and is not talked out of it by a later one.

A project with neither runs no checks, as before, and the ticket's page
says so.

Builders are asked to install the tools the checks use (its test runner,
linter and type checker) into the project's `.venv`, listed as development
dependencies. If the checks still fail because one is missing --
`No module named pytest`, `.venv/bin/ruff: not found` -- yardarm installs
it into `.venv` itself (`.venv/bin/python -m pip install`, making the
`.venv` if the command names one and there is none) and runs the checks
once more; the ticket's page and the log say so. It installs only
well-known check tools (pytest, ruff, mypy, black, flake8, isort, pylint,
pyright, coverage, pyflakes, pycodestyle, bandit), never a name an error
message gives otherwise. If the install fails (no network, say), the checks
fail with why, and the builder is told to install it. Every check run is listed under Checks on the ticket's page: the
command, its exit status, how long it took and what it followed; its whole
output is in the ticket's runs folder (`NN-check.log`).

A build whose answer has no `YARDARM-RESULT:` line is a failed run, tried
again, never taken as done: the agent may have stopped half way.

### Starting the program

The testers and the project's checks run in the ticket's worktree, where
the agents have set things up as they went: a `.venv` holding a newer
Python's packages, a `node_modules`, a build. None of that is merged. So a
ticket could pass every test and still leave a project whose run command
fails at once for you -- `.venv/bin/simple: not found`, or a `pip install`
that this machine's `python3` cannot do.

So once the testers and the checks have passed a code ticket, yardarm
tries the project's run command the way you will run it (the start
check):

1. It copies the ticket's files as they will be merged into a fresh
   folder: what git tracks, and the new files it does not ignore. No
   `.venv`, `node_modules` or build output. (Without git: everything but
   those.)
2. It runs the run command there with `/bin/sh` (yours, else the one this
   ticket's agent gave, else that of the work merged into its branch), in a terminal of its own
   (so a program that draws a screen can draw it), with nothing typed, at
   low priority.
3. It passes when the command exits with status 0, or is still running
   and has printed nothing for `start_quiet_seconds` (20): a server, or a
   program waiting for you. Any other exit fails, and so does a command
   still busy after `start_minutes` (5).

A failure sends the ticket back to be built like a failed test, with the
command, how it ended and the last lines it printed, and counts as an
attempt (and towards `fix_rounds`). The builders and testers are told
beforehand that this is how their `YARDARM-RUN:` line is tried, so they
make it set up what a fresh checkout needs, with the tools this machine
has. The ticket's Checks list shows each try ("Started it: …"), and its
output is in the ticket's runs folder (`NN-start.log`). It runs again in
the re-test before merging. With no run command yet it is skipped, and the
log says so; a run command that only opens a file (`open index.html`) is
not tried. `start_check = no` turns it off.

### Code review

Tests do not catch everything: scope creep, dead code, errors swallowed, a
security hole, a test that cannot fail. So a code ticket that passes
testing (and the project's checks) stays in Testing for a code review
before it goes to Review. yardarm starts the reviewers side by side, read
only, in the ticket's worktree, each given the design, the acceptance
criteria and the ticket's diff against the workspace it branched from
(with git off there is no diff, and they read the code). There are three
focuses:

1. **correctness** against the design and the acceptance criteria;
2. **the tests**: whether they truly test what the criteria say -- no
   mocks of the thing under test, no assertion that cannot fail;
3. **security, errors and scope**: untrusted input, secrets, errors
   swallowed, changes beyond the ticket, dead code, code that will be hard
   to change.

Each reviewer takes one focus when `max_parallel` leaves room for three;
with less room, fewer reviewers share them, and one reviewer alone looks at
all three. Each finding names a file and line, says what is wrong and is
marked blocking or not. A blocking finding sends the ticket back to In
Process with every finding as a comment, and counts as an attempt; the
builder is given every blocking finding whole, ahead of the discussion,
and asked to say how it fixed each. With none blocking, the ticket
goes to Review, and the other findings are listed under Code review on its
page for you. A reviewer that answers with no findings at all fails the
run, which is tried again. Each reviewer is a run of its own: `o` shows its
output, and its tokens count toward the ticket's cap.

The review after a fix follows the last one up. Each reviewer is given
the blocking findings of its own focus from the round before, and what
the branch changed since (with git on), and checks those first: one not
fixed is raised again as blocking, starting "Not fixed:". A new finding is
blocking only if it is a real defect -- a bug, a criterion not met, a
security hole -- above all in what changed; something the last round could
have raised, in code that did not change, is a note. So each round closes
what the last opened rather than starting afresh.

The review is on unless `review = no` in the settings; Project → Code
review turns it off (or on) for one project. Off, a ticket goes from
testing straight to Review. Docs tickets have their own reviewer and skip
it. `use_review` (or Project → Agent → By stage) gives it an agent of its
own.

### Design review

A problem found in the code review costs a build, a test and a review; the
same problem found in the design costs a rewrite of the design. So once a
code ticket's design clears every bar, a design reviewer reads it, read
only, with the requirements, the ticket and the project's code, for the
code review's three focuses asked of a design:

1. **correctness and completeness**: does it do all the ticket asks, with
   its edge cases, errors and messages named, and every criterion specific
   enough to check?
2. **testability**: does the test plan give every criterion a test that
   would fail if the criterion were not met, run against the real thing?
3. **security, errors and scope**: untrusted input, secrets, how errors
   are reported, and scope kept to the ticket.

Each finding names the design field it is about and is marked blocking or
not. A blocking finding sends the design back to its author with the
findings (a comment, and in the next design prompt), and counts as a
design attempt; the next design review checks those findings first. After
`design_attempts` the ticket goes to Blocked, with the findings. With none
blocking the design is complete, and the other findings are kept under
Design review on the ticket's page. A reviewer whose answer is not the
JSON asked for fails the run, which is tried again after a wait.

The board marks a ticket waiting for its design review "design review".
The review is on unless `design_review = no` in the settings; Project →
Design review turns it off (or on) for one project, and a ticket waiting
for it then goes on to be built. `use_design_review` (or Project → Agent →
By stage) gives it an agent of its own. Docs tickets skip it.

### Testers side by side

With `fan_out` above 1, yardarm tests a ticket with several agent runs at
once instead of one. It shares the ticket's acceptance criteria out among
them in order, as evenly as they go (five criteria and three testers: 1-2,
3-4 and 5), and never makes more testers than there are criteria or than
there is room for under `max_parallel`. Each tester is told which criteria
are its own and checks only those. The first also runs the project's whole
test suite; the others run only what their criteria need, and each puts any
new test in a file of its own (ending `_part2`, `_part3`, ...) so that
testers working in the same worktree do not write over each other.

The ticket passes only if every tester passes. One FAIL sends it back to be
built, with every failing tester's reason in one comment ("Tester 2 of 3
(criteria 3-4): ..."); a tester that gives no PASS or FAIL counts as a
failed run, as a single tester's would. Each tester is a run of its own in
the ticket's history and has its own output (`o`); their lines in the log
start `[2/3]`. Stopping the ticket, pausing the project or reaching the
ticket's token cap stops every tester at once. Only the testing of a code
ticket is shared out; designing, building and documentation tickets are one
run each.

## Colours

View → Colours (or ≡ → Colours) lists the schemes and shows each one
behind the list as you move through it; Enter keeps it, Esc goes back.

| Scheme | |
|---|---|
| `turbo` | Borland blue, the classic |
| `midnight` | the same on black |
| `contrast` | high contrast: white and bright colours on black, white menus, a yellow bar for what is selected |
| `paper` | dark text on a light ground |
| `mono` | no colour at all |

On a terminal with 256 colours -- nearly all of them, macOS Terminal and
iTerm included -- each scheme is drawn in exact colours, so a terminal
profile cannot wash it out: its "yellow" or "light grey" is not used.
Every part with words in it, in every scheme, clears a contrast ratio of
3:1 against its background (the tests check). `exact_colours = no` in the
settings goes back to the terminal's own palette.

Anything still hard to see can be recoloured in the settings (≡ →
Settings file), for every scheme in `[colours]` or for one in
`[colours:<scheme>]`:

```ini
[colours]
text = white on blue
paneldim = lightgray
menu = black on white bold

[colours:paper]
text = black
```

A part is given a colour, `on` and a background, or only one of them, and
`bold` if wanted. The colours are black, blue, green, cyan, red, magenta,
brown, lightgray, darkgray, lightblue, lightgreen, lightcyan, lightred,
lightmagenta, yellow and white ("grey", "light grey" and "purple" work
too). The parts most worth knowing:

| Part | What it colours |
|---|---|
| `panel`, `panelbright`, `paneldim` | lists: the projects, cards; their bright and quiet text |
| `text`, `textdim`, `label`, `heading` | the ticket and other documents |
| `cardid`, `cardhigh`, `cardlow` | ticket ids, high- and low-priority cards |
| `logtime`, `logagent`, `logevent` | the activity log: times, agents' output, events |
| `hint`, `hintkey` | the hint line above the key bar |
| `menu`, `menuhot`, `menusel` | the menu bar, its hot letters, the open item |
| `menudim`, `menuseldim` | a greyed-out menu item, and one under the cursor |
| `keybar`, `keybarkey` | the F-key bar |
| `dialog`, `dialogdim`, `input` | dialogs, their notes, the text you type |
| `cursor`, `sel` | the line under the cursor, in lists and in menus |
| `title`, `frame`, `framenc` | window titles and frames, active and not |

Every part is named in `ROLES` in `yardarm/theme.py`. A part or colour
yardarm does not know is reported on the hint line and left as it was.

## Keeping the machine yours

An agent run is many processes and threads: codex or claude, a shell for
each command it runs, and the builds, installs, test runners and servers it
starts. yardarm keeps them from taking the machine over:

- **Low priority.** Agents run `nice`d (10 by default), so your own work
  stays responsive.
- **A process cap.** Each run starts with the operating system's limit on
  how many processes it may make set a little above what you already have
  (`RLIMIT_NPROC`), so something that starts copies of itself gets
  "resource temporarily unavailable" instead of filling the machine.
- **A watch.** Every second while anything runs, yardarm counts the agents'
  processes and their memory; the status line shows them
  (`Agents 1/2 · 37 proc 1.2G`). Past `max_processes` (300) or `max_memory`
  (50% of the machine), it freezes every one of them, kills them, pauses
  every project, and writes what they were to
  `process-snapshot-<time>.txt` in the projects folder, so the cause can be
  found afterwards.
- **`K`** (Project → Stop all agents now) does the same whenever you say.
- **Nothing left behind.** When a run ends, whatever it started and left
  running is stopped; when yardarm quits, everything its agents started is
  stopped; when it starts, anything an earlier session left (it crashed or
  was killed) is stopped too.

A run's processes are the ones in its session -- each run starts as a
session of its own -- and, on Linux, any carrying its mark
(`YARDARM_AGENT`) in their environment, which also finds the few that leave
the session. macOS does not let one program read another's environment,
so there a process that starts a session of its own, and outlives a crashed
yardarm, is not found when yardarm starts again. Programs you start with
`x` and shells you open with `!` are yours and are never stopped.

## Development

```bash
pip install -e '.[dev]'
```

```bash
pytest
```

```bash
ruff check . && mypy yardarm
```

The tests never run a real agent: `tests/stub_agent.py` stands in for one
and answers from a script. The screens are drawn on a real curses screen on
a pseudo-terminal, and one test starts the program itself on a terminal and
watches a ticket travel from Backlog to Review.

Merging to `main` publishes the version: once CI's checks pass, its `release`
job builds `yardarm.pyz` with `scripts/build_pyz.py` and puts it on a GitHub
release, with that version's section of `CHANGELOG.md` as the notes.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
