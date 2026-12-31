# Changelog

## 0.26.1 — 2026-12-31

- Each version is now a GitHub release with the whole program in one file,
  `yardarm.pyz`, and its checksum (DB-064). The link in the README always
  fetches the newest. CI publishes it when a change is merged to `main` and
  every check has passed.

## 0.26.0 — 2026-12-30

- Sea trials (DB-060): Ticket → Sea trials has two agents, or two models of
  one, build the same ticket apart, from the same commit, each on a branch
  of its own. Both go through the usual testing and code review. The one
  that passes wins; if both do, a judge that is not told who built which
  recommends one; if neither does, you choose. The winner becomes the
  ticket's work, and you can take the other's instead until the ticket is
  Done or cancelled. It costs about twice as much, so it is off unless you
  start it, and asks first.
- A ticket's activity and run output include its entrants', and the
  scorecard counts each entrant as a build of its own.

## 0.25.0 — 2026-12-30

- The ship's log (DB-058): a project learns from its own rework. View →
  Ship's log has an agent read what sent the project's code tickets back --
  testers, checks, the start check, code reviews -- and propose short rules
  that would have prevented what recurs, each with the tickets it was seen
  in and about what the rework took. You accept, edit or reject each; an
  accepted rule goes under Lessons in AGENTS.md, which every run reads, and
  a rejected one is not proposed again.
- Every failure is now kept on its ticket (`failures`), where a code
  review's findings were written over by the next round's. Those of older
  tickets are read from their comments.
- Builders are told to leave the Lessons in AGENTS.md alone.

## 0.24.1 — 2026-12-30

- The start check tries a ticket with a command its own files support
  (DB-061): yours, else the one this ticket's agent gave, else that of the
  work merged into its branch, else a guess from its files. It used the
  project's latest, which another ticket still being built might have given,
  so a ticket with nothing wrong in it could fail until it was Blocked. `x`
  and the manual's check choose the same way, and once a ticket is merged
  its command is the project's.
- Work merged before the manual's first edition is written waits for it
  (DB-063). Its "bring it up to date" ticket was given to an agent with no
  manual to update; it now depends on the first edition, and if that is
  cancelled it writes the whole manual.
- Ticket → Shell in its files opens a cancelled ticket's own folder, which
  is kept (DB-062). It opened the workspace and said that nothing of the
  ticket was kept. With the folder gone, it names the branch.

## 0.24.0 — 2026-12-28

- A scorecard of models (DB-059). View → Scorecard of models shows, for
  each stage and complexity of ticket, how often each agent and model
  passed first time and the tokens it used a ticket, for one project or all
  of them. It is counted from what the tickets already record, so it covers
  the work done before this version and starts no agent. Where a model has
  done clearly better than the one its agent uses now, with at least five
  tickets counted for each, it suggests it, and Enter sets it after asking.

## 0.23.0 — 2026-12-27

- Planning can ask up to 25 questions about the requirements, where it
  stopped at ten (DB-057). The agent is told to let the project set the
  number, that 25 is a ceiling and not a target, and to leave out minor
  questions: those a sensible default would settle, or where a wrong guess
  is cheap to change later.

## 0.22.4 — 2026-12-27

- The board's columns are in ticket number order (DB-056). They were sorted
  by priority first, so a high-priority card jumped above lower numbers.
  Priority still decides which ticket is worked on first. Cancelled tickets
  stay at the foot of Done, in number order among themselves.
- A reused variable name that the newest mypy rejects is renamed, so CI
  passes again.

## 0.22.3 — 2026-12-23

- Three small faults (DB-055). `XDG_CONFIG_HOME` set but empty no longer
  puts the settings in a `yardarm/` folder of the directory yardarm was
  started in: it counts as unset, `~/.config`. The design's Estimate field
  and its message name `XS`, which was always taken. The `editor` setting's
  comment says what that editor opens: whole files, a project's
  requirements among them, not a ticket's text, notes or comments.

## 0.22.2 — 2026-12-23

- Moving a ticket to Done no longer deletes work that was never committed
  (DB-054). Its worktree was removed by force once its branch was merged,
  and an edit of your own in it, or all the work of a ticket moved to Done
  before it was tested, went with it, with no word said. Now it is put on a
  branch of its own first, `yardarm-kept/<id>`, which is not merged, and a
  comment on the ticket and the activity log say so; if it cannot be, the
  ticket is not merged and its worktree stays. The tidying at start-up keeps
  what the worktree of a Done ticket holds the same way. Files git ignores
  are still removed with the worktree.

## 0.22.1 — 2026-12-22

- Ticket → Shell in its files (DB-053) opens your shell in the selected
  ticket's worktree, as `!` on the ticket does; the menu had no entry for
  it. A ticket with no files of its own (Done and merged, cancelled, or
  not built yet) opens the workspace, and the shell's first lines say why.

## 0.22.0 — 2026-12-22

- The start check (DB-050): a code ticket no longer passes testing until
  its program starts the way a person starts it. The testers and checks
  ran in the ticket's worktree, where the agents had set things up by hand
  (a `.venv` with a newer Python's packages in it), none of which is
  merged, so a ticket could pass and be auto-approved while the run
  command yardarm gave failed at once (`.venv/bin/simple: not found`; a
  `pip install -e` this machine's Python 3.9 cannot do). Now, once the
  testers and the project's checks pass, yardarm copies the ticket's files
  as they will be merged (git's tracked files and new unignored ones: no
  `.venv`, `node_modules` or build output) into a fresh folder and runs the
  run command there, in a terminal, with nothing typed. Exit status 0, or
  still running quietly after `start_quiet_seconds` (a server, a program
  waiting for you), passes; anything else sends the ticket back like a
  failed test, with the command, how it ended and its last lines. Builders
  and testers are told beforehand. The ticket's Checks list shows each
  try. `start_check`, `start_minutes` and `start_quiet_seconds` in the
  settings.

## 0.21.0 — 2026-12-22

- A manual is sized to its program (DB-052). There are four sizes: a page,
  a short guide, a handbook and the full book, which was the only one
  before, so that a program that prints the answer to 2+2 was given 14
  chapters in 3 parts. The run that plans the manual reads the program and
  picks the smallest that tells a user what they need; nobody is asked.
  yardarm holds it to a ceiling by how much code there is (a page up to
  150 lines, a guide up to 1,500, a handbook up to 6,000), the check fails
  a page or guide that runs long, and the reviewer fails padding.
- The same run chooses the manual's form -- a quick start, how-tos, a
  reference, a game's rules of play, or another -- and names its parts and
  chapters to suit, instead of always Getting Started, Guide and
  Reference.
- A page or a guide is written whole in one run, with no preface, index,
  glossary or printed cover, and builds as a short document rather than a
  book with a title page. Only a book gets a cover ticket, once it is
  planned, and it waits for the book to be written.
- The manual's check asks the program for `--help` only when the manual
  shows a flag to look up. Before, the manual of a program that takes no
  arguments, and so refuses `--help`, could never pass and ended in
  Blocked.
- When merged work takes a program past its manual's ceiling, the next
  docs ticket plans the manual again. Manuals from before stay as they are
  until Manual → Update it all, which chooses afresh.

## 0.19.1 — 2026-12-22

- Manual → Choose motif works before there is a manual (DB-051). It lists
  the motifs, the suggested ones included, and offers to start a manual in
  the one picked. Before, it only said "No manual yet" on the status line,
  so after Suggest motifs, whose log line sends you to Choose motif, it
  looked as if nothing happened.

## 0.19.0 — 2026-12-22

- Choose the models an agent uses (DB-049): one for every run, one for a
  stage (design, design review, planning, questions, building, testing,
  code review) and one for each complexity of ticket, so a ticket can be
  designed by Fable and built by Opus or Sonnet as its complexity asks.
  ≡ → Models picks the agent, what to set and the model: Claude Code's
  `fable`, `opus`, `sonnet` and `haiku` (or a full name), Ollama's cloud
  models, the local Ollama's (making the long-context copy), or a name
  typed in for Codex and any other agent; a Claude Code agent offers a
  preset of Fable to design and plan, Opus for complex tickets and Sonnet
  for the rest. For building, testing and code review the ticket's
  complexity decides first, then the stage, then every run. The settings
  keep it as `model`, `model_<stage>` and `model_simple` /
  `model_moderate` / `model_complex` in the agent's section, and yardarm
  puts `--model` on each run's command line in place of any model the
  command names (and of the Ollama agents' `…_MODEL=` settings).
- The designer rates each ticket's complexity -- simple, moderate or
  complex -- with its design. The ticket's screen shows it, and Ticket →
  Complexity sets it yourself, which wins, or hands it back. Each run in a
  ticket's history names its model, and the log line that starts a run
  says which.

## 0.18.0 — 2026-12-21

- Catch in design what the code review would catch later (DB-042), in
  three parts:
  - A design review. Once a code ticket's design clears every bar, a
    reviewer reads it before anything is built, for the code review's
    focuses asked of a design: correctness and completeness, testability,
    and security, errors and scope. A blocking finding sends the design
    back to its author with the findings, counting as a design attempt;
    with none, the design is complete and the notes are kept on the
    ticket. The design author is told up front what the reviews check. On
    unless `design_review = no`; Project → Design review turns it off or
    on for one project, and `use_design_review` gives it its own agent.
    Project → Activity log and Parallel work move to Alt+Y and Alt+L to
    make room for its Alt+W.
  - Follow-up code reviews. The review after a fix gives each reviewer the
    blocking findings of its focus from the last round and what the
    branch changed since; it checks those first, raises one not fixed as
    blocking ("Not fixed: ..."), and marks a new finding blocking only for
    a real defect. Each round closes what the last opened rather than
    starting afresh.
  - The builder is given every blocking finding whole. Comments are cut
    short in the discussion, which lost the last findings of a long
    review; the findings now come in a section of their own and the
    builder is asked to say how it fixed each.
- A verdict said before the agent's last word is found (DB-043). A tester
  that said `YARDARM-RESULT: PASS` and then ended with something else, or
  wrote it in bold, a bullet, lower case or as `Passed`, was counted as
  giving no PASS or FAIL. yardarm now reads the result line more
  leniently and, when the final message has none, looks back through what
  the agent said in the run (all of Claude Code's messages; the end of any
  other agent's output), logging that it did. A run that still gives none
  says what its final message ended on.
- Agents going round on a read-only file system are stopped (DB-044).
  Reading stages say every write is refused, temporary files and shell
  here-documents included, and not to retry; a run that reports a
  read-only file system or a temporary file it cannot create eight times
  is stopped and fails, quoting the last such line, as an attempt.
- The project's check tools go into its `.venv` (DB-045). Builders are
  told to install the test runner, linter and type checker (pytest, ruff,
  mypy) into `.venv` as development dependencies, and testers to install
  any the check command needs. If the checks still fail for want of a
  well-known check tool, yardarm installs it into `.venv` (making the
  `.venv` if the command names one) and runs the checks once more, saying
  so on the ticket; if it cannot, the checks fail with why.
- Running out of tokens is waited out, not failed (DB-046). A run that
  fails because the agent hit its usage or rate limit, ran out of tokens or
  credits, or found the service overloaded is closed as "out of tokens",
  counts no attempt, and holds that agent's runs until the tokens are back:
  the time the message names (plus a minute, at most six hours), or else 2,
  5, 10, 15 and then every 30 minutes. Other agents carry on; the status
  line shows who waits and until when.
- A tester may build the program (DB-047). A test that compiles the
  program failed the ticket for "changing files outside the tests". Build
  directories, compiled files and any binary file are now listed as built,
  left as they are and not counted; a change to a source still fails, and
  its comment says how to exempt other build output (`.gitignore`), which
  builders are asked to list there.
- Retry now (DB-048). `y`, or Ticket → Retry now, tries a ticket that is
  waiting out a retry -- after a failure, or for its agent's tokens -- at
  once. The ticket's line says "(y retries now)" while it waits.

## 0.17.0 — 2026-12-21

- Ask about what is on the screen (DB-041). `i`, or View → Ask about this,
  opens a chat box: a side conversation about the run being watched (one
  run, or one part of a fanned-out one), the ticket, the project, or, on
  the projects screen, yardarm and every project in it. Type a question
  and the answer appears when it comes. Asked about a run Claude Code did,
  the first question forks that run's own session (`--resume`,
  `--fork-session`) so the answer comes from a copy that knows all the run
  has done; later questions continue the copy, and the run is not
  touched. Anything else is asked with what the screen shows written into
  the question. The agent runs read-only. A conversation is kept on disk
  beside what it is about, an answer still coming when the box is closed
  is kept, and the tokens count on the project.

## 0.16.1 — 2026-12-21

- The Ticket menu is on the menu bar only while the board is showing
  (DB-040), where a ticket is chosen. On the projects list, a log, a
  ticket's own screen and the rest it is left out, and the menus after it
  move up; Alt+T opens nothing there, and Esc opens the Project menu (≡
  on the projects list). The ticket keys still work where they did.

## 0.16.0 — 2026-12-21

- A ticket that keeps failing its tests goes back to be fixed rather than
  to Blocked (DB-033). After failing testing `max_attempts` times it
  returns to In Process for a round of fixing, with the latest failures
  in a comment the builder reads and its attempts afresh, up to
  `fix_rounds` times (a new setting, 2 by default; 0 keeps the old
  behaviour); only then does it stay in Blocked, with the last failures
  recorded. Tickets already in Blocked for failing testing are brought
  back the same way; those in Blocked for any other reason stay. Moving a
  ticket yourself starts its rounds again.
- `G` (or End) jumps to the bottom of a ticket's screen and `g` (or Home)
  to the top, for keyboards without an End key such as a Mac laptop's
  (DB-034). They are in the hint, the help and the README.
- Dialogs leave the screen beneath alone and keep their sides in line
  (DB-035). Text is measured in columns rather than characters: zero-width
  joiners and variation selectors are left out (U+FE0F made "⚠" two
  columns wide in the terminal while curses counted it as one, so the row
  shifted and whatever a dialog drew over it landed in the wrong cells),
  control characters become spaces, and text is padded or cut to columns
  without splitting a wide character. Dialogs size themselves in columns
  and clip their text to the frame. A dialog no longer darkens the screen
  around it, and each puts back exactly what it covered when it closes,
  so one opened from another leaves nothing behind.
- Scrolling stops cleanly at the bottom of a long ticket (DB-036). Scroll
  keys that are already waiting are handled together and drawn once, the
  first other key kept in order. A trackpad's momentum or a held arrow
  sent them faster than the screen could be drawn after each one, so at
  the bottom the screen looked frozen and scrolling back up waited behind
  the backlog; now it answers at once.

## 0.15.0 — 2026-12-21

- The local model setup is back, rebuilt (DB-039). ≡ → Local model, or
  `yardarm --local-model [MODEL]`, adds the agent `local`: Claude Code on
  a model this machine's Ollama has pulled. It checks Ollama is running
  (and says how to install or start it when not), lists the pulled models
  largest first, marks the one it recommends for the machine's memory and
  those too big or without tool calling, makes `yardarm-<model>` with a
  65,536-token context, asks it for a reply, and writes `[agent:local]`,
  optionally as the default agent. Nothing changes unless the reply
  comes. Unlike 0.11.0's, which 0.11.2 withdrew, it does not download or
  start Ollama; it says plainly that a local model is slow on a small
  machine (3 to 5 minutes a step on a 16 GB MacBook Air); and the agent
  tells Claude Code to wait up to an hour for each reply, with advice on
  raising Ollama's own load time limit.

## 0.14.0 — 2026-12-21

- An agent on Google's Antigravity CLI, `agy` (DB-038), signed in with
  your own Google account rather than an API key, so a school or work
  account can be used where its organisation allows. ≡ → Antigravity, or
  `yardarm --agy [MODEL]`, checks agy is installed and signed in, lists
  the models it offers (or leaves the choice to agy), runs a one-word task
  the way the agent's runs will be run, and writes `[agent:agy]`
  (`--mode plan` for reading runs, `--dangerously-skip-permissions` for
  building ones), optionally as the default agent. Nothing changes if any
  step fails.
- A new `output` kind for agents, `agy-stream-json`: the task is sent as
  one stream-json message on standard input, and the closing `result`
  event gives the final message, the tokens used and whether the run
  succeeded. A signed-out agy now fails at once with its reason instead of
  waiting for a browser sign-in.
- Builds on 0.13.0 (Google Gemini, DB-037), whose pull request is not
  merged yet; 0.13.0 is published with it or not at all.
## 0.13.0 — 2026-12-21

- An agent on Google's Gemini models (DB-037). ≡ → Google Gemini, or
  `yardarm --gemini [MODEL]`, takes your Gemini API key (the saved one,
  the clipboard's, typed into a field that shows dots, or
  `$GEMINI_API_KEY`), lists the Gemini models it can use for code (the
  newest released Pro first), asks the chosen one for a reply, and then
  keeps the key in `~/.config/yardarm/gemini-key` (readable by you only),
  writes `[agent:gemini]` (Google's Gemini CLI, read-only `--approval-mode
  plan` for reading runs and `yolo` for building ones) and, if you choose,
  makes it the default agent. A refused key or unknown model changes
  nothing. Each run is pointed at `~/.config/yardarm/gemini-cli-settings.json`,
  which makes the Gemini CLI sign in with the key even when it is signed
  in to a Google account, so only the key is billed.
## 0.12.0 — 2026-12-19

- An agent on Ollama's cloud models (DB-032). ≡ → Ollama cloud, or
  `yardarm --ollama-cloud [MODEL]`, lists Ollama's cloud models, takes
  your Ollama API key (the saved one, the clipboard's, typed into a field
  that shows dots, or `$OLLAMA_API_KEY`), asks the model for a reply with
  it, and then keeps the key in `~/.config/yardarm/ollama-cloud-key`
  (readable by you only), writes `[agent:ollama-cloud]` (Claude Code
  pointed at `https://ollama.com`) and, if you choose, makes it the
  default agent. The running yardarm reads its settings again. A refused
  key or unknown model changes nothing. Nothing runs on your own machine
  but Claude Code, so it suits a small laptop.
- An agent may name a `key_file` and a `key_env`: each run gets the key
  from the file in that environment variable (by default
  `ANTHROPIC_AUTH_TOKEN`), so it is never on a command line, in the
  settings or in a log. Without the key the run does not start, and the
  ticket's log says where to put it.

## 0.11.2 — 2026-12-19

- The local model setup is withdrawn (DB-031): 0.11.0's ≡ → Local model,
  `--local-model` and the agents' `server` and `serve` settings, and
  0.11.1's Ollama update, are taken out, and yardarm is 0.10.0 again
  apart from its version. On a 16 GB MacBook Air a local model read
  Claude Code's 22,000-30,000-token prompts at about 120 tokens a second,
  3 to 5 minutes a step, and Ollama gave up on steps after 5 minutes; a
  smaller model would be too weak to be the agent. An `[agent:local]`
  section the setup wrote stays in the settings file and still works by
  hand while Ollama runs; set `[agent] use` back to `claude` or `codex`.

## 0.11.1 — 2026-12-19

- The local model setup gets a newer Ollama when the one it found is too
  old for the model (DB-030). Before, an older Ollama on the machine was
  started and the pull ended with Ollama's "412: requires a newer
  version". Now the setup stops the Ollama it started, downloads the
  latest into `~/.local/share/yardarm/ollama`, starts that and pulls
  again, and the agent's `serve` names the new copy; yardarm's own copy
  is the first it looks for from then on. An Ollama that was already
  running is not stopped: the setup names its version and says how to
  update it.
- Memory is counted as Apple counts it: a 16 GB Mac said 17 GB. A model
  needs about 5 GB beside it, not 6, so `qwen3.5:9b` fits a 16 GB Mac.

## 0.11.0 — 2026-12-19

- A local model (DB-029). ≡ → Local model, or `yardarm --local-model
  [MODEL]`, sets up a model in Ollama and the agent `local`, Claude Code
  working with it. It finds Ollama, or downloads its latest release for
  macOS or Linux (checked against the release's checksums) into
  `~/.local/share/yardarm/ollama`, and starts it; pulls a model that can
  call tools, recommending the largest that fits the machine's memory;
  makes `yardarm-<model>` with a 64k-token context; asks it for a reply
  through Ollama's Anthropic API; and writes `[agent:local]` into the
  settings, as the default agent if you choose. The menu's setup runs in
  the background with its progress on the status line, and the running
  yardarm reads the new settings when it is done. Stopped or failed, it
  changes no settings.
- An agent may name a `server` that must answer before its runs and a
  `serve` command that starts it; `[agent:local]` uses them to start
  Ollama again after a restart of the machine.

## 0.10.0 — 2026-12-19

- A docs follow-up carries the merged tickets' acceptance criteria, each
  ticket's under its own heading, and the docs reviewer goes through them
  as a checklist: any criterion a user can see that the guide, the
  reference or the index leaves out fails the review, by name. Before,
  the follow-up had each ticket's summary and files only, and the
  reviewer no checklist.
- The whole manual is written in three steps. A first edition, or Update
  it all against the code, starts with a read-only outline (the parts,
  each chapter's file, title, id and what it covers, and the Guide's
  worked story), kept on the ticket and listed in `book.json`; then a
  writer for each chapter, up to `fan_out` side by side, each told to
  write only its own; then one editor over the whole book. The review and
  the checks follow as before, and what they send back goes to the
  editor. A failed writer fails the step and only its chapter is written
  again. The ticket's page shows the outline and which chapters are
  written. A follow-up docs ticket is still one run. Before, a whole
  manual was one agent run, and a long book's later chapters came out
  thin.
- The manual's commands are tried on the program. Every flag in a
  `bash`, `sh` or `console` block that runs the program (by
  `software.command` or the software's name in `book.json`, or by the run
  command) must be one its `--help` lists, or its subcommand's; a block
  marked `{.run}` is run in the project's directory and must print what
  the block after it shows. A program that cannot run is one problem.
  These problems send a docs ticket back after its reviewer passes it, and
  Manual → Check the manual and `python -m yardarm.manual check DIR
  [--run COMMAND]` report them. The writer is told about `{.run}`. Before,
  only the reviewer agent judged whether the commands were true.
- A code block's language is read from ```` ```bash {.run} ```` and
  ```` ```{.bash .run} ```` alike when the book is built.
- Questions before planning. `P` first has the agent read the
  requirements, and any code, and ask up to ten questions about what they
  leave open, each with why it matters. They open in a dialog on the
  project's screen (or wait for `P`): answer some, all or none, or plan
  without answering. The answers are added to `requirements.md` under a
  dated `## Decisions` block, and the planning run starts and reads them.
  With nothing to ask, or no answer, planning goes ahead by itself.
  `questions = no` in the settings plans at once. Before, gaps in the
  requirements became guesses in the tickets.
- A conventions file in every project. A new project's workspace gets
  `AGENTS.md`, from a template with sections for the stack, how to run
  it, the test and lint commands, the layout, the style and what done
  means, and a `CLAUDE.md` that brings it in for Claude Code. Every run
  (design, build, test, code review, planning, the manual's writer and
  reviewer) has it in its prompt after the requirements, read from the
  ticket's own worktree; a build that settles one of its points is asked
  to update it. `C` (Project → Conventions) edits it, and offers one from
  the template to a project made before. Before, an agent learnt the
  project's ways only from its code.
- A confirmation's text is wrapped to the dialog, so one long sentence no
  longer runs off its edge.
- Testers side by side. With `fan_out` above 1 (in the settings, or for
  one project in Project → Parallel work), a code ticket's acceptance
  criteria are shared out, in order and as evenly as they go, among up to
  8 test runs going at once, never more than there are criteria or room
  under `max_parallel`. Each tester checks only its own criteria; the first
  also runs the whole test suite, and the others put any new tests in files
  of their own (`_part2`, ...). The ticket passes only if every tester
  passes; one FAIL sends it back with every failing tester's reason in one
  comment. Each tester is a run of its own in the ticket's history, with
  its own output, counts toward `max_parallel` and the ticket's token cap
  (past which the others are stopped), and is stopped with the rest.
  `project_parallel` now counts tickets, not runs. Before, every stage of a
  ticket was one run.
- yardarm runs the project's own checks before a ticket reaches Review.
  After every tester's PASS on a code ticket it runs the check command
  itself in the ticket's worktree, as it runs an agent: at low priority,
  under the process limits, stopped after `check_minutes` (15). Failing
  checks, or checks that take too long, send the ticket back to In Process
  with the command and the last lines of its output, and count as an
  attempt; the re-test before merging runs them too. The command is your
  own (Project → Check command) or the first an agent gives on a
  `YARDARM-CHECK:` line; every check run is listed under Checks on the
  ticket's page. Before, a tester's PASS was taken on its word.
- An agent for each stage. Project → Agent → By stage chooses the agent
  for design, build or test on one project, and `use_design`,
  `use_implement`, `use_test` and `use_review` in the settings for every
  project, so the agent that judges a ticket need not be the one that built
  it. Nothing changes until you choose one. Each run, and each line of the
  ticket's history, names the agent.
- The tester keeps to the tests. yardarm notes a ticket's files before a
  test run (in a private git store, with or without git on) and compares
  afterwards: a change outside `test_files` (`tests/`, `test_*.py`,
  `*.spec.ts`, ...) is undone and sends the ticket back, naming the files;
  a change to an existing test is named in the comment so a weakened test
  is seen. Testers are told so. Before, a tester could change the program
  it was judging.
- A code review after testing. A code ticket that passes testing (and the
  project's checks) stays in Testing while up to three reviewers read its
  diff side by side, read only, one focus each: correctness against the
  design and criteria; whether the tests truly test; and security, errors,
  scope and maintainability. A blocking finding (file, line, what is wrong)
  sends the ticket back as an attempt; the others are kept on the ticket
  and shown under Code review on its page. On by default (`review = yes`);
  Project → Code review turns it off for one project. Docs tickets skip
  it. Each reviewer has its own output and counts toward the token cap.
- Archive a project: `a` on the projects screen (or Project → Archive or
  unarchive) asks, then hides it from the list, and changes nothing else:
  its files, tickets and state stay as they are, and a running project
  goes on running. `H` (View → Archived projects too) lists every project,
  archived ones marked, and `a` on one brings it back. The list's title
  counts the archived projects; archiving is kept in `project.json`.
- A build answer with no `YARDARM-RESULT:` line is a failed run, tried
  again. Before, a clean exit without one was taken as DONE, though the
  agent may have stopped half way.

## 0.9.0 — 2026-12-18

- Tickets wait for the tickets they depend on. Planning now says, for each
  ticket, which earlier ones (or tickets already there) must be finished
  first, kept as the ticket's `depends_on`, and `e` sets it by hand. In a
  running project a ticket whose dependencies are not all Done waits in
  Blocked, marked ◄ and "waits", and goes back to the column it came from by
  itself once they are; a cancelled dependency counts as finished, and a
  dependency that would make two tickets wait for each other is refused.
  The board, the strip and the ticket's page say what it waits for. Before,
  planned tickets carried no order, and a ticket could be built before the
  one it needed.
- Hold one ticket (`h`, Ticket → Hold or release): any run on it stops, it
  stays where it is, marked ‖, and no run starts on it (nor does
  auto-approve land it) until `h` releases it, while the rest of the
  project carries on. Before, `p` paused the whole project or nothing. The
  hold is kept in the ticket's file; a person moving the ticket clears it.
- Cancel a ticket (`X`, Ticket → Cancel ticket, or Cancelled in `m`'s list):
  after asking, any run on it stops and it goes to Cancelled, shown at the
  foot of the Done lane, marked ×, with the lane's caption counting it
  apart. It is never worked on and nothing of it is merged; its record,
  branch and worktree are kept, so `m` brings it back with nothing lost.
  Before, the only way to be rid of a ticket was Done, which merges it. An
  older yardarm reading a cancelled ticket's file puts it in the Backlog.
- `!` on a ticket that is not Done opens the shell in its own worktree
  (`worktrees/<id>/`), where its work is until it is merged, as `x` already
  runs there; `YARDARM_WORKSPACE` names the worktree and the shell's first
  line says whose work it is. On a Done ticket, or one with no worktree,
  the shell opens in `workspace/` as before; in the Files view, in the
  directory it is showing.
- A drop-down menu taller than the screen scrolls inside it, with ▲ and ▼
  on its frame where there is more. The Project menu, with Stop all agents
  now and Auto-approve tickets, no longer fits under the menu bar on an
  80 by 24 terminal: it covered the menu bar and lost its bottom edge.
- The help screen (F1) says what 0.8 does: only you move a ticket to Done
  unless the project approves its own; F10 and Ctrl-C ask first; `x` runs a
  ticket's own work while it is not Done, and `w` in its dialog the
  workspace; `!` opens where `x` runs. The README and 0.8.0's entry above
  called the run dialog's key `W`; it is `w` (`W` opens a file in its app).

## 0.8.0 — 2026-12-18

- dropbuild's folders move to yardarm's: the first time yardarm starts it
  moves `~/.config/dropbuild` to `~/.config/yardarm` and
  `~/dropbuild-projects` to `~/yardarm-projects`, changes the settings'
  `root` to match (the rest of the file stays as it was) and repairs each
  project's ticket worktrees. Nothing moves while another yardarm is using
  the old folder, over a `~/yardarm-projects` that already has something
  in it, with `--root`, or when the settings name a folder of your own;
  the hint line says why.
- The arrow keys move through every item of a menu, the greyed-out ones
  too, as in Turbo Vision. The Ticket menu, mostly greyed out until a
  ticket is chosen on the board, would not move at all. A greyed item under
  the cursor has its own colour, `menuseldim`; Enter on it does nothing.
- `x` runs a ticket's own work while it is not Done. Until then its code
  is only in its worktree, but `x` always ran in `workspace/`, so trying a
  ticket in Review failed with "No such file or directory". On a ticket
  that is not Done, `x` runs in its worktree; elsewhere, in the worktree of
  the ticket whose build said how to start it, while that one is not Done.
  The run dialog says where, `W` runs the workspace instead, and a guess
  from the files looks in the same place.
- Auto-approve, a project at a time (Project → Auto-approve tickets): a
  ticket that passes testing is merged and put in Done without waiting for
  you in Review; the tester's PASS is the approval. It is landed as `d`
  would land it, tested again first if the workspace has moved on; one that
  will not merge goes back to be fixed and, after `max_attempts`, to
  Blocked. Turning it on asks first. It is kept in `project.json`; the
  projects list, the board's hint line and each ticket in Review show it.
- The tester passes what the program does only on seeing it done. A
  criterion about a file it makes, what it prints or how it answers passes
  only if the tester ran the program and saw the result, never on reading
  the code or on a test that mocks the thing the criterion is about; a
  program that cannot run, for a missing library say, fails and names the
  command that installs it; a criterion it could not check is a FAIL. A
  ticket that should have made a PNG passed with Pillow not installed. The
  builder now writes down what the project needs and installs it in the
  project's own directory (`.venv` for Python, kept out of git), and says
  what it could not install. With auto-approve the tester's PASS is the
  only check, so this matters more. The README says codex's sandbox has no
  network by default and how to allow it.
- F10, Ctrl-C and Project → Exit always ask before yardarm closes, not
  only while agents are running. No is the default; Y quits.
- The README says that a settings file from an older yardarm has no line
  for a setting added since, and that such a setting has its default.
- The package's links name the yardarm repository.
- Two process tests no longer hang on timing: the wrapper test counts
  the user's threads once, and the freezing test waits for one more
  process than it asserts, since its count can include a `sleep` that
  is gone by the freeze.

## 0.7.1 — 2026-12-18

- A `CLAUDE.md` for sessions that work on yardarm: every task is a ticket in
  shared_tools, bundles and handovers are made with shared_tools' scripts,
  and where the version is written.
- CI checks that every change moves the version: `tests/check_version.sh`
  (shared_tools' template) runs on every pull request and push to `main`.

## 0.7.0 — 2026-12-18

- Readable colours. On a 256-colour terminal the schemes are drawn in exact
  colours, not whatever the terminal profile calls yellow or grey, and no
  text is drawn dark grey on a dark ground any more: every part with words
  in it clears a 3:1 contrast ratio in every scheme. `exact_colours = no`
  keeps the terminal's palette.
- Two new schemes: `contrast` (bright on black, yellow selection) and
  `paper` (dark on light).
- View → Colours shows each scheme behind the list as you move through it;
  Esc puts back the one you had.
- Any part of the screen can be recoloured in the settings, in `[colours]`
  or `[colours:<scheme>]` (`text = white on blue`); mistakes are reported
  on the hint line.

## 0.6.0 — 2026-12-18

- Agent runs can no longer take the machine over. They run at low priority
  (`nice`, 10), each with the operating system's process limit set just
  above what you already have, and yardarm counts their processes and
  memory every second: past `max_processes` (300) or `max_memory` (50% of
  the machine) it freezes and kills them all, pauses every project, and
  writes what they were to `process-snapshot-<time>.txt`.
- `K` (Project → Stop all agents now) stops every run and everything it
  started, and pauses every project.
- Nothing an agent starts is left behind: what a run leaves running is
  stopped when it ends, everything when yardarm quits, and what an earlier
  session left when yardarm starts (on Linux).
- The status line shows the agents' processes and memory.
- Smaller defaults: 2 runs at once in all (was 4), 1 per project (was 2).
  An existing settings file keeps its own numbers.

## 0.5.0 — 2026-12-17

- Renamed **yardarm**, from dropbuild: the package, the command, the
  settings folder (`~/.config/yardarm`), the projects folder
  (`~/yardarm-projects`), ticket branches (`yardarm/<id>`), the lines agents
  end with (`YARDARM-RESULT:`, `YARDARM-RUN:`) and the variables a run or
  shell gets (`YARDARM_PROJECT`, `YARDARM_WORKSPACE`). Nothing has to move:
  an old settings or projects folder is used while there is no new one, old
  branches are renamed when yardarm meets them, the old lines are still
  read, the old variables are still set, and `dropbuild` still runs it.

## 0.4.0 — 2026-12-17

- Tokens: every run's, read from what Claude Code and codex report, in the
  log, on the ticket and per project; an optional cap per ticket
  (`ticket_tokens`) that holds a ticket in Blocked once it is spent, and an
  optional price beside the tokens.
- W opens a project's documents, pages and pictures in their own
  applications (`[ui] opener`, else the system's default); building the
  manual offers to open the book.
- A ticket is only merged as it was tested: if the workspace moved on since
  it passed, Done brings its branch up to date and tests it again first,
  merging it the moment it passes and nothing if it fails.
- Start-up and restart tidy what a crash leaves: git lock files, a
  half-done merge, stray worktree folders, and the worktrees and merged
  branches of tickets that are Done or gone.
- Every ticket is built and tested in a git worktree of its own, on the
  branch `yardarm/<id>`, so parallel runs never share files.
- Passing testing commits only that ticket's branch. Moving the ticket to
  Done merges it into the workspace and removes the branch and worktree;
  any other move leaves the workspace untouched.
- A merge that conflicts sends the ticket back to In Process; its next build
  merges the workspace in and the agent resolves the conflict.
- Manuals: a Manual menu gives any project a book in `workspace/manual/`,
  in the books repository's layout (book.json, parts, chapters with ids and
  index marks), with a copyright page under a Creative Commons licence.
- Motifs, the book's look: five built in, more suggested by an agent for
  the project, or made from the owner's own description.
- The cover drawn in the motif by a docs ticket of its own: cover.latex for
  the books repository's KDP build, in the shared cover's `@@field@@`
  slots, and cover.svg for the built page's title, both checked.
- Docs tickets: no design stage, the manual's check must pass before
  Review, and every merged code ticket leaves one behind it.
- The book built with Python alone: title, copyright page, contents,
  numbered chapters and sections, and an index; `python -m yardarm.manual
  check|build` from the shell.
## 0.3.0 — 2026-12-17

- The project's files from inside yardarm (`F`, Project → Files): browse
  its directory, read any file (text with line numbers, anything else as a
  hex dump), and edit any file -- text in the built-in editor, anything in
  the outside editor named in the settings. Saves keep line endings and
  permissions; editing `project.json` or a ticket re-reads the project.
- `!` opens the shell in the directory the Files view shows.
- The built-in editor draws a tab as one marked cell, and types a tab for
  Tab in a file indented with tabs.

## 0.2.0 — 2026-12-17

- Run the project from yardarm (`x`, Project → Run the project): the
  command runs on the terminal in the project's workspace, and Enter comes
  back. Nothing to configure: build and test runs now say how the project is
  started (`YARDARM-RUN: <command>`), yardarm guesses from the files when
  no agent has said, and can ask the agent in a short read-only run. Your
  own command (Project → Run command) wins over both.
- A shell in the project's workspace (`!`, Project → Shell in the
  workspace); `exit` comes back.
- Ctrl-C in a program or shell started from yardarm stops that program,
  not yardarm. The agents keep working meanwhile.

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
