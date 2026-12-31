# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The help screen's text: how yardarm works, and every key."""

from __future__ import annotations

from .dialogs import HelpSection

INTRO = (
    "yardarm runs a coding agent (codex by default, or Claude Code) in the "
    "background against your projects. Each project is a directory with its "
    "requirements, its tickets and its code. While yardarm is open, every "
    "running project's tickets in Backlog, In Process and Testing are worked "
    "on, several at once: each ticket is first written up as a full design "
    "document, then built, then tested, then its code reviewed. Passing "
    "tickets wait in Review for "
    "you; only you move a ticket from Review to Done, unless you let the "
    "project approve its own (Project > Auto-approve tickets). A ticket the "
    "agent cannot finish goes to Blocked with a comment saying why."
)

SECTIONS = (
    HelpSection("Everywhere", (
        ("Esc", "The menu bar (also Alt+letter)."),
        ("View > Colours", "Choose a colour scheme, seeing each as you "
                           "go; any part can be recoloured in the settings' "
                           "[colours]."),
        ("≡ > Models", "Choose an agent's models: for every run, a stage, "
                       "or a ticket's complexity (Fable to design, Opus "
                       "for complex tickets, Sonnet for the rest...)."),
        ("View > Scorecard", "How often each model's work passed first "
                             "time, and its tokens a ticket, by stage and "
                             "complexity. a: this project or all of them; "
                             "Enter: set a model it suggests."),
        ("Ticket > Sea trials", "Have two agents, or two models, build the "
                                "ticket apart, and keep the better work: "
                                "for a ticket worth about twice the cost. "
                                "Shows how each did, and lets you take the "
                                "other's work instead."),
        ("View > Ship's log", "Have an agent read what sent the project's "
                              "tickets back and propose rules that would "
                              "have prevented it. Those you accept go under "
                              "Lessons in AGENTS.md, which every run "
                              "reads."),
        ("≡ > Ollama cloud", "Add the agent 'ollama-cloud': Claude Code "
                             "on a model in Ollama's cloud, with your "
                             "Ollama API key."),
        ("≡ > Local model", "Add the agent 'local': Claude Code on a "
                            "model the local Ollama runs. Slow on a small "
                            "machine."),
        ("≡ > Antigravity", "Add the agent 'agy': Google's Antigravity "
                            "CLI, signed in with your own Google account "
                            "(agy login)."),
        ("≡ > Google Gemini", "Add the agent 'gemini': Google's Gemini CLI "
                              "on a Gemini model, with your Gemini API "
                              "key."),
        ("i", "Ask about what is on the screen, in a chat box: the run "
              "being watched (a copy of its own session answers), the "
              "ticket, the project, or every project from the projects "
              "screen. The agent reads but changes nothing."),
        ("F1  ?", "This help."),
        ("F10  Ctrl-C", "Quit, once you say yes. Running work stops and is "
                        "picked up again next time."),
        ("Bksp  q", "Back to the previous screen."),
        ("r  F2", "Edit the project's requirements."),
        ("C", "Edit the project's conventions, workspace/AGENTS.md: how it "
              "is built, run and tested. Every run reads it."),
        ("s  F5", "Start processing the project."),
        ("p  F6", "Pause processing: stop running work now, or let it "
                  "finish."),
        ("R", "Restart from the current state: stop, re-read the project "
              "from disk, clear retry counts, start again."),
        ("P", "Plan tickets from the requirements (added to the Backlog). "
              "The agent first asks about what they leave open; your "
              "answers go into them under Decisions. P again answers "
              "questions that wait."),
        ("K", "Stop every agent run now, everything they started with them, "
              "and pause every project. The status line counts the agents' "
              "processes; past max_processes (300) yardarm does this itself."),
        ("l", "The project's activity log, full size."),
        ("W", "Open a file -- a built manual, a PDF, a picture -- in its "
              "own application ([ui] opener in the settings)."),
        ("v", "Activity: events only, or everything the agents say."),
        ("x", "Run the project: start what the agents built, on the "
              "terminal, and come back with Enter. On a ticket that is not "
              "Done it runs that ticket's own work, in its worktree; w in "
              "the dialog runs the workspace (what is Done) instead. The "
              "agent says how to start it as it builds and tests; with "
              "nothing said, yardarm guesses from the files, or asks the "
              "agent."),
        ("!", "A shell where x runs: on a ticket that is not Done, in its "
              "worktree; otherwise in the project's workspace; in the Files "
              "view, in the directory shown. exit comes back; the agents "
              "keep working meanwhile. On the board, Ticket > Shell in its "
              "files does the same for the selected ticket."),
        ("F", "The project's files: browse its directory, read any file, "
              "edit any text file."),
    )),
    HelpSection("Projects", (
        ("Up/Down", "Choose a project."),
        ("Enter  F3", "Open its board."),
        ("n  F7", "New project: a directory under the workspace root."),
        ("Tab", "Switch between the list and the activity log."),
        ("F4", "The activity log, full size."),
        ("F8", "Restart from the current state."),
        ("F9", "Plan tickets from the requirements."),
        ("a", "Archive the project (asks first): it goes from this list, "
              "and nothing else about it changes. On an archived project, "
              "a brings it back."),
        ("H", "Show archived projects too, marked as such, or hide them "
              "again (also View > Archived projects too)."),
    )),
    HelpSection("Board", (
        ("Left/Right Tab", "Move between columns."),
        ("Up/Down", "Move between tickets."),
        ("Enter  F3", "Open the ticket."),
        ("n  F7", "New ticket. Its design document is written for you."),
        ("e  F4", "Edit the ticket's title, description, priority and the "
                  "tickets it depends on."),
        ("c", "Add a comment. In Review or Blocked, you can send it back "
              "to work in the same step."),
        ("a", "Add a note: an instruction the agent reads every time."),
        ("m  F8", "Move the ticket to any column."),
        ("<  >", "Move the ticket one column left or right."),
        ("d  F9", "Mark a ticket in Review as Done."),
        ("+  -", "Raise or lower its priority: which ticket is worked on "
                "first. The cards stay in number order."),
        ("D", "Send it back through the design stage."),
        ("o", "The output of its agent runs."),
        ("h", "Hold the ticket: its run stops and none starts on it until h "
              "again. The rest of the project carries on; p pauses all of "
              "it."),
        ("X", "Cancel the ticket (asks first): never worked on again, "
              "nothing of it merged. m moves it back."),
        ("y", "Retry now: a ticket waiting to be tried again after a "
              "failure, or for its agent's tokens, is tried at once."),
    )),
    HelpSection("Ticket", (
        ("Up/Down PgUp/PgDn", "Scroll the ticket."),
        ("G  End", "Jump to the bottom of the ticket; g or Home, the top."),
        ("f  F5", "Edit one field of the design document."),
        ("a  F6", "Add a note."),
        ("c  F7", "Add a comment."),
        ("o  F3", "The output of its agent runs, live while one runs."),
        ("e m d D", "Edit, move, mark done, redesign -- as on the board."),
        ("h  X  y", "Hold or release it; cancel it; retry it now -- as on "
                    "the board."),
    )),
    HelpSection("Files", (
        ("Up/Down PgUp/PgDn", "Choose a file or directory."),
        ("Enter  Right", "Open a directory, or read a file (also F3)."),
        ("Left  Bksp", "Up a directory; at the project's top, back."),
        ("e  F4", "Edit the file: the built-in editor, or the outside one "
                  "named in the settings. A file that is not text is shown "
                  "as bytes and is not edited in the built-in editor."),
        ("!  F8", "A shell in the directory shown."),
    )),
    HelpSection("Editing text", (
        ("F2  Ctrl-S", "Save."),
        ("Esc", "Cancel (asks first if you typed anything)."),
        ("Ctrl-K", "Cut the whole line."),
        ("Home/End", "Start or end of the row (also Ctrl-A, Ctrl-E)."),
    )),
    HelpSection("The columns", (
        ("Backlog", "Waiting. The design document is written here first, "
                    "then read by a reviewer before it is built (Project > "
                    "Design review): a blocking finding sends it back to be "
                    "rewritten."),
        ("In Process", "Being built by the agent."),
        ("Testing", "Being checked against its acceptance criteria, by "
                    "several testers side by side with fan_out above 1; "
                    "then yardarm runs the project's own checks (Project > "
                    "Check command) and tries its run command on a clean "
                    "copy, as you would. A failure sends it back to In "
                    "Process, and so does a tester's change to anything "
                    "but the tests (test_files), which is undone. Project "
                    "> Agent > By stage gives testing an agent of its "
                    "own. Then up to three reviewers read the diff side by "
                    "side (Project > Code review): a blocking finding "
                    "sends it back, the rest wait on the ticket for you."),
        ("Review", "Passed testing; waiting for you."),
        ("Blocked", "The agent needs you: read the latest comment. Or it "
                    "waits for the tickets it depends on, and goes back by "
                    "itself once they are Done. A ticket that keeps failing "
                    "its tests first goes back to be fixed (fix_rounds)."),
        ("Done", "Finished. Only you put tickets here, or the project "
                 "itself with auto-approve on. Its branch is merged now -- "
                 "or, if other work was merged since it was tested, it is "
                 "tested again on top of that first and merged when it "
                 "passes. Cancelled tickets wait at its foot, marked as such."),
    )),
    HelpSection("The manual (Manual menu)", (
        ("Start", "Give the project a manual, in manual/: choose its motif "
                  "and author; a docs ticket writes the first edition."),
        ("Size", "Chosen for you, with its form, from what the program "
                 "does: a page, a short guide, a handbook or a full book, "
                 "the smallest that will do."),
        ("Motif", "The manual's look. Choose a built-in one, have an agent "
                  "suggest some, or describe your own. A full book has its "
                  "cover drawn in it by a docs ticket."),
        ("Build", "The book as one page: title, copyright, contents, "
                  "chapters, index. Print it to PDF for paper."),
        ("Check", "What the book's frame is missing: listed chapters, ids, "
                  "links, index marks. And what it shows of the program "
                  "that is not so: flags --help does not list, {.run} "
                  "blocks that print something else."),
        ("Docs tickets", "Marked 'manual' on the board. Each merged code "
                         "ticket leaves one behind to bring the manual up "
                         "to date, with its acceptance criteria as the "
                         "reviewer's checklist; they skip the design."),
        ("Whole manual", "The first edition and Update it all: an outline, "
                         "then one writer for a page or a guide; for a "
                         "larger one, a writer for each chapter (up to "
                         "fan_out side "
                         "by side; a failed chapter is written again alone), "
                         "then one editor, then the review."),
    )),
)
