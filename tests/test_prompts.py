# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""What the agents are asked, and how their answers are read."""

from __future__ import annotations

import json

import pytest

from yardarm import model, prompts
from yardarm.model import Ticket

from support import good_design


def ticket(**fields) -> Ticket:
    base = {"id": "TA-001", "title": "Add due dates",
            "description": "Each todo gets a date."}
    base.update(fields)
    return Ticket(**base)


def test_the_design_prompt_asks_for_every_field():
    text = prompts.design_prompt("Todo", "Lists and dates.", ticket(), [])
    for spec in model.DESIGN_FIELDS:
        assert f'"{spec.key}"' in text
    assert "Lists and dates." in text
    assert "Each todo gets a date." in text
    assert "blocking_question" in text
    assert "Do not create, change or delete any file" in text
    assert "The current draft" not in text


def test_a_second_design_pass_gets_the_draft_and_the_gaps():
    t = ticket(design={"summary": "Short."},
               design_problems=["Summary is too thin."])
    t.notes.append({"time": 0, "text": "Use ISO 8601."})
    t.comments.append({"time": 0, "author": "you", "text": "Mind time zones"})
    others = [t, ticket(id="TA-002", title="Dark mode")]
    text = prompts.design_prompt("Todo", "", t, others)
    assert "The current draft" in text and "Short." in text
    assert "Summary is too thin." in text
    assert "Use ISO 8601." in text
    assert "Project owner" in text and "Mind time zones" in text
    assert "TA-002" in text and "Dark mode" in text


def test_build_and_test_prompts_carry_the_design():
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    build = prompts.implement_prompt("Todo", "Reqs.", t, [t])
    check = prompts.test_prompt("Todo", "Reqs.", t, [t])
    for text in (build, check):
        assert good_design()["summary"] in text
        assert prompts.RESULT_MARK in text
    assert "DONE" in build and "BLOCKED" in build
    assert "PASS" in check and "FAIL" in check


def test_a_tester_with_a_share_checks_only_its_criteria():
    """Testers side by side each get their own criteria (DB-019)."""
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    whole = prompts.test_prompt("Todo", "Reqs.", t, [t])
    assert "Your share" not in whole
    first = prompts.test_prompt("Todo", "Reqs.", t, [t], share=(1, 2, [1, 2]))
    second = prompts.test_prompt("Todo", "Reqs.", t, [t],
                                 share=(2, 2, [3, 4, 5]))
    assert "You are tester 1 of 2" in first
    assert "\n2. Acceptance criteria item 2" in first
    assert "\n3. Acceptance criteria item 3" not in first
    assert "whole test suite" in first
    assert "You are tester 2 of 2" in second
    assert "_part2" in second
    assert "\n1. Acceptance criteria item 1" not in second
    assert prompts.criteria_label([3, 4, 5]) == "criteria 3-5"
    assert prompts.criteria_label([2]) == "criterion 2"
    assert prompts.criteria_label([1, 3]) == "criteria 1, 3"
    assert prompts.criteria_label([]) == "no criteria"


def test_the_tester_passes_what_the_program_does_only_on_seeing_it():
    """A criterion about what the program makes passes only when the tester
    ran it and saw the result; a program that cannot run fails (DB-012)."""
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    check = prompts.test_prompt("Todo", "Reqs.", t, [t])
    assert "passes only if you ran the program" in check
    assert "Reading the code is not evidence" in check
    assert "mocks or stubs out the thing the criterion is about" in check
    assert "every criterion that needs it running FAILS" in check
    assert "the exact command that installs it" in check
    assert "could not check is a FAIL, never a PASS" in check
    assert "the command you ran and what you saw" in check
    # The builder's part is not the tester's, and the other way round.
    assert "What it needs to run" not in check


def test_the_builder_writes_down_and_installs_what_it_needs():
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    build = prompts.implement_prompt("Todo", "Reqs.", t, [t])
    assert "Write down every library and tool the project needs" in build
    assert "virtual environment in .venv" in build
    assert ".gitignore" in build
    assert "Do not install into the system" in build
    assert "end BLOCKED, naming it" in build
    assert "could not install" in build
    assert "What counts as evidence" not in build


def test_every_prompt_carries_the_conventions():
    """AGENTS.md reaches every stage, and the builder keeps it (DB-023)."""
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    rules = "# Todo: conventions\n\n## Test and lint\nRun `make test`.\n"
    texts = {
        "design": prompts.design_prompt("Todo", "R.", t, [t],
                                        conventions=rules),
        "implement": prompts.implement_prompt("Todo", "R.", t, [t],
                                              conventions=rules),
        "test": prompts.test_prompt("Todo", "R.", t, [t], conventions=rules),
        "review": prompts.review_prompt("Todo", "R.", t, [t], "diff",
                                        conventions=rules),
        "plan": prompts.plan_prompt("Todo", "R.", [], conventions=rules),
        "docs": prompts.docs_write_prompt("Todo", "R.", t, [t], [],
                                          conventions=rules),
        "docs review": prompts.docs_review_prompt("Todo", "R.", t, [t], [],
                                                  conventions=rules),
    }
    for stage, text in texts.items():
        assert "# The project's conventions (AGENTS.md)" in text, stage
        assert "Run `make test`." in text, stage
    assert "update that section of AGENTS.md" in texts["implement"]
    assert "update that section of AGENTS.md" not in texts["test"]
    # The requirements come first, then how the work is done.
    build = texts["implement"]
    assert build.index("R.") < build.index("The project's conventions")
    # A project with none (or an empty file) gets no section.
    bare = prompts.implement_prompt("Todo", "R.", t, [t], conventions=" \n")
    assert "AGENTS.md" not in bare


def test_the_plan_prompt():
    text = prompts.plan_prompt("Todo", "Lists.", [ticket()])
    assert '"tickets"' in text
    assert "Add due dates" in text
    assert '"depends_on": []' in text and "earlier tickets" in text


def test_the_questions_prompt_and_its_answer():
    """Questions before planning (DB-024)."""
    text = prompts.questions_prompt("Todo", "Lists and dates.",
                                    [ticket()], conventions="Use tabs.")
    assert "Lists and dates." in text and "TA-001" in text
    assert "Use tabs." in text
    assert "25 is the ceiling, not a target" in text
    assert "Leave out a minor one" in text
    assert "Do not create, change or delete any file" in text
    assert "an empty list is a good answer" in text
    assert '{"questions": [{"question": "...", "why": "..."}]}' in text
    assert prompts.parse_questions("No JSON here.") is None
    assert prompts.parse_questions('{"questions": "none"}') is None
    assert prompts.parse_questions('Clear.\n{"questions": []}') == []
    many = [{"question": f"Q{n}?\n  more", "why": "Because."}
            for n in range(30)]
    parsed = prompts.parse_questions(json.dumps(
        {"questions": [{"question": " "}, "Just a string?", *many]}))
    assert len(parsed) == 25
    assert parsed[0] == {"question": "Just a string?", "why": ""}
    assert parsed[1] == {"question": "Q0? more", "why": "Because."}


def test_a_whole_manual_is_planned_written_and_edited_from_an_outline():
    """DB-026."""
    t = ticket(id="TA-009", title="Manual: write the first edition",
               kind=model.KIND_DOCS)
    answer = json.dumps({"story": "Ann  plans a trip.", "parts": [
        {"title": "Getting Started", "chapters": [
            {"file": "chapters/01-first.md", "title": "First  Steps",
             "covers": "Installing."},
            {"file": "chapters/00-preface.md", "title": "Preface"},
            {"file": "../etc/passwd", "title": "Bad"},
            {"file": "chapters/01-first.md", "title": "Again"}]},
        {"title": "Empty", "chapters": []},
        {"title": "Reference", "file": "parts/3-reference.md", "chapters": [
            {"file": "chapters/02-commands.md", "title": "Commands",
             "id": "The Commands"}]}]})
    outline = prompts.parse_outline("Here it is.\n" + answer)
    assert outline == {"story": "Ann plans a trip.", "parts": [
        {"title": "Getting Started", "file": "parts/1-getting-started.md",
         "chapters": [{"file": "chapters/01-first.md", "title": "First Steps",
                       "id": "first-steps", "covers": "Installing."}]},
        {"title": "Reference", "file": "parts/3-reference.md",
         "chapters": [{"file": "chapters/02-commands.md", "title": "Commands",
                       "id": "the-commands", "covers": ""}]}]}
    assert prompts.parse_outline('{"parts": []}') is None
    assert prompts.parse_outline("no JSON") is None
    plan = prompts.outline_prompt("Todo", "R.", t, [t], ["a problem"])
    assert "plan the whole book" in plan and "a problem" in plan
    assert "Do not create, change or delete any file" in plan
    assert '"story": "..."' in plan
    chapter = model.outline_chapters(outline)[1]
    write = prompts.chapter_prompt("Todo", "R.", t, outline, chapter,
                                   own_branch=True)
    assert "Write `manual/chapters/02-commands.md`, whole: its first line " \
        "is `# Commands {#the-commands}`" in write
    assert "chapters/02-commands.md: Commands {#the-commands} --    <- yours" \
        in write
    assert "The worked story: Ann plans a trip." in write
    assert "Change no other file" in write and "worktree" in write
    assert prompts.RESULT_MARK + " DONE" in write
    edit = prompts.edit_prompt("Todo", "R.", t, [t], [], outline)
    assert "Make it one book" in edit and "<- yours" not in edit
    assert "1. chapters/01-first.md: First Steps {#first-steps}" in edit
    assert "The manual's check passes" in edit


def test_the_docs_review_has_the_merged_criteria_as_its_checklist():
    """DB-027."""
    t = ticket(id="TA-010", title="Manual: bring it up to date with merged "
               "work", kind=model.KIND_DOCS)
    plain = prompts.docs_review_prompt("Todo", "R.", t, [t], [])
    assert "checklist" not in plain
    t.checklist = [
        {"ticket": "TA-003", "title": "Add due dates",
         "criteria": ["`todo add --due DATE` sets a due date",
                      "`todo list` shows it"]},
        {"ticket": "TA-004", "title": "Refactor", "criteria": []},
        {"ticket": "TA-005", "title": "Lists", "criteria": ["`--list`"]}]
    text = prompts.docs_review_prompt("Todo", "R.", t, [t], [])
    assert "# Your checklist: the merged tickets' acceptance criteria" in text
    assert "## TA-003: Add due dates\n- [ ] TA-003 criterion 1: `todo add " \
        "--due DATE` sets a due date\n- [ ] TA-003 criterion 2: `todo list` " \
        "shows it" in text
    assert "## TA-005: Lists\n- [ ] TA-005 criterion 1: `--list`" in text
    assert "TA-004" not in text
    assert "in the guide, where a user meets it; in the reference" in text
    assert "Go through the checklist one criterion at a time" in text
    assert "is a FAIL: name each one" in text


def test_parse_result():
    assert prompts.parse_result("Did it.\nYARDARM-RESULT: DONE") == \
        ("DONE", "", "Did it.")
    assert prompts.parse_result(
        "x\n**YARDARM-RESULT: FAIL**: the dates\nare wrong") == \
        ("FAIL", "the dates are wrong", "x")
    assert prompts.parse_result("YARDARM-RESULT: PASS\nYARDARM-RESULT: "
                                "BLOCKED: which DB?")[:2] == \
        ("BLOCKED", "which DB?")
    assert prompts.parse_result("no verdict here") == \
        (None, "", "no verdict here")


def test_extract_json():
    text = ('Here: ```json\n{"tickets": []}\n``` and also {"x": 1} '
            'and {"tickets": [{"title": "Last"}]} {broken')
    assert prompts.extract_json(text) == {"tickets": [{"title": "Last"}]}
    assert prompts.extract_json(text, ("x",)) == {"x": 1}
    assert prompts.extract_json("no json") is None


def test_parse_design():
    answer = "Design:\n" + json.dumps(dict(good_design(),
                                           blocking_question=" Which DB? "))
    design, question = prompts.parse_design(answer)
    assert design == good_design()
    assert question == "Which DB?"
    assert prompts.parse_design("nothing") == ({}, "")


def test_parse_plan():
    answer = json.dumps({"tickets": [
        {"title": " First ", "description": "d", "priority": "HIGH"},
        {"title": "", "description": "no title"},
        "junk",
        {"title": "Second", "priority": "urgent"},
    ]})
    assert prompts.parse_plan(answer) == [
        {"title": "First", "description": "d", "priority": "high",
         "depends_on": []},
        {"title": "Second", "description": "", "priority": "normal",
         "depends_on": []},
    ]
    assert prompts.parse_plan("no") == []
    # What each needs: earlier tickets by number, existing ones by id.
    answer = json.dumps({"tickets": [
        {"title": "Base"},
        {"title": "On top", "depends_on": [1, "2", "ta-007", True, ""]},
        {"title": "Odd", "depends_on": 1},
    ]})
    assert [t["depends_on"] for t in prompts.parse_plan(answer)] == [
        [], [1, 2, "TA-007"], [1]]


def test_render_design():
    text = prompts.render_design(good_design(), only=["summary", "goals"])
    assert "### Summary" in text and "### Goals" in text
    assert "Risks" not in text


def test_the_old_result_and_run_lines_are_still_read():
    from yardarm import prompts
    assert prompts.parse_result("done\nDROPBUILD-RESULT: PASS")[0] == "PASS"
    assert prompts.parse_result("done\nYARDARM-RESULT: FAIL: no")[:2] == \
        ("FAIL", "no")
    assert prompts.parse_run("ok\nDROPBUILD-RUN: make run")[1] == "make run"


# ---------------------------------------------------------------------------
# DB-043: a verdict the old pattern missed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("line, verdict, detail", [
    ("All three hold. YARDARM-RESULT: PASS", "PASS", ""),
    ("Tester 2 of 3: YARDARM-RESULT: PASS", "PASS", ""),
    ("**YARDARM-RESULT:** PASS", "PASS", ""),
    ("**YARDARM-RESULT**: PASSED", "PASS", ""),
    ("YARDARM-RESULT: \u2705 PASS", "PASS", ""),
    ("YARDARM\u2011RESULT: PASS", "PASS", ""),
    ("yardarm-result: pass", "PASS", ""),
    ("`YARDARM-RESULT: FAIL: criterion 2 is not met`", "FAIL",
     "criterion 2 is not met"),
    ("YARDARM-RESULT: FAILED - two tests fail", "FAIL", "two tests fail"),
    ("1. YARDARM-RESULT: DONE", "DONE", ""),
])
def test_a_verdict_is_read_however_it_is_written(line, verdict, detail):
    assert prompts.parse_result("Checked my criteria.\n" + line)[:2] == \
        (verdict, detail)


def test_the_prompts_own_example_lines_are_never_a_verdict():
    echo = ("End your final message with one line of its own, exactly:\n"
            "YARDARM-RESULT: PASS\nor\n"
            f"YARDARM-RESULT: FAIL: {prompts.FAIL_HINT}")
    assert prompts.parse_result(echo)[0] is None
    assert prompts.parse_result(echo + "\nIt works.\nYARDARM-RESULT: FAIL: "
                                "the dates")[:3] == \
        ("FAIL", "the dates", "It works.")
    build = f"YARDARM-RESULT: DONE\nor\nYARDARM-RESULT: BLOCKED: " \
            f"{prompts.BLOCKED_HINT}"
    assert prompts.parse_result(build)[0] is None
    # The prompts say what they did before.
    text = prompts.test_prompt("Todo", "reqs", model.Ticket("TA-001", "t"),
                               [])
    assert text.rstrip().endswith(f"YARDARM-RESULT: FAIL: {prompts.FAIL_HINT}")


def test_a_verdict_given_before_the_final_message_is_taken():
    said = ("Criterion 5 holds: ran todo add and saw it listed.\n"
            "YARDARM-RESULT: PASS\nRemoving my temporary folder.\nDone.")
    assert prompts.read_verdict("Done.", said) == \
        ("PASS", "Removing my temporary folder. Done.",
         "Criterion 5 holds: ran todo add and saw it listed.", True)
    # The final message's own verdict comes first.
    assert prompts.read_verdict("YARDARM-RESULT: FAIL: no", said)[:2] == \
        ("FAIL", "no")
    # Nothing anywhere is still nothing.
    assert prompts.read_verdict("I looked around.", "I looked around.") == \
        (None, "", "I looked around.", False)


def test_an_earlier_verdict_is_taken_only_from_a_line_of_its_own():
    # A command's output quoting the marker is not the agent's verdict.
    said = ('<- tests/test_x.py:3: assert parse("YARDARM-RESULT: PASS")\n'
            "Finished.")
    assert prompts.read_verdict("Finished.", said)[0] is None
    # Nor is an earlier PASS taken over a final message that tells of a FAIL.
    assert prompts.read_verdict("2 FAILED in tests/test_x.py",
                                "YARDARM-RESULT: PASS")[0] is None
    # A long run's summary is cut to its end.
    long = "x" * (prompts.EARLIER_CHARS + 500) + "\nYARDARM-RESULT: PASS"
    summary = prompts.read_verdict("", long)[2]
    assert summary.startswith("...") and \
        len(summary) == prompts.EARLIER_CHARS + 3


def test_a_missing_verdict_says_how_the_message_ended():
    assert prompts.no_verdict("") == "its final message was empty"
    assert prompts.no_verdict("Cleaned  up\nthe folder.") == \
        "its final message ended: \u201cCleaned up the folder.\u201d"
    long = prompts.no_verdict("word " * 200)
    assert long.startswith("its final message ended: \u201c...")
    assert len(long) < 300


# ---------------------------------------------------------------------------
# Catching in design what the code review would catch (DB-042)
# ---------------------------------------------------------------------------

def _long_findings(count: int = 10):
    return [{"file": f"app{n}.py", "line": n, "focus": "correctness",
             "blocking": n % 2 == 0,
             "problem": f"Finding {n}: " + "the handler drops the error. " * 12}
            for n in range(1, count + 1)]


def test_the_builder_gets_every_blocking_finding_whole():
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE,
               findings=_long_findings())
    text = prompts.implement_prompt("Todo", "Reqs.", t, [t])
    assert "The code review's blocking findings -- fix every one" in text
    for finding in t.findings:
        line = prompts.finding_line(finding, mark=False)
        assert (line in text) == finding["blocking"]
    assert "Fix every one of the code review's blocking findings" in text
    plain = prompts.implement_prompt(
        "Todo", "Reqs.", ticket(design=good_design()), [])
    assert "fix every one" not in plain


def test_a_follow_up_review_checks_the_last_findings_first():
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    previous = [f for f in _long_findings(4) if f["blocking"]]
    text = prompts.review_prompt("Todo", "Reqs.", t, [t], "+new line",
                                 previous=previous,
                                 since="+the fix\n-the bug")
    assert "# A follow-up review" in text
    assert '"Not fixed:"' in text
    for finding in previous:
        assert prompts.finding_line(finding, mark=False) in text
    assert "## What changed since that review" in text and "+the fix" in text
    assert "real defect" in text
    first = prompts.review_prompt("Todo", "Reqs.", t, [t], "+new line")
    assert "follow-up" not in first
    # A long change is cut, and says so.
    long = prompts.review_prompt("Todo", "Reqs.", t, [t], "+x",
                                 previous=previous,
                                 since="+y\n" * prompts.MAX_DIFF)
    assert "(the first part: read the rest in the files)" in long


def test_the_design_author_is_told_what_the_reviews_will_check():
    reviewed = prompts.design_prompt("Todo", "", ticket(), [])
    assert "# What the reviews will check" in reviewed
    assert "Before anyone builds this design, a reviewer reads it" in reviewed
    for title, _ in prompts.DESIGN_REVIEW_FOCUSES:
        assert title.capitalize() in reviewed
    unreviewed = prompts.design_prompt("Todo", "", ticket(), [],
                                       design_review=False)
    assert "a reviewer reads it" not in unreviewed
    assert "After the build, three reviewers" in unreviewed


def test_the_design_review_prompt_asks_for_field_findings():
    t = ticket(design=good_design(), design_status=model.DESIGN_REVIEW)
    text = prompts.design_review_prompt("Todo", "Reqs.", t, [t])
    assert "before anyone builds it" in text
    assert good_design()["summary"] in text
    assert '"field": "test_plan"' in text
    assert prompts.READ_ONLY in text
    assert "follow-up" not in text
    t.design_findings = [{"field": "test_plan", "blocking": True,
                          "problem": "No test for criterion 2."},
                         {"field": "summary", "blocking": False,
                          "problem": "Wordy."}]
    again = prompts.design_review_prompt("Todo", "Reqs.", t, [t])
    assert "The last design review sent this back" in again
    assert "No test for criterion 2." in again and "Wordy." not in again


def test_a_design_review_answer_names_fields():
    findings = prompts.parse_review(json.dumps({
        "summary": "Close.",
        "findings": [{"field": "test_plan", "problem": "No test.",
                      "blocking": True}]}))
    assert findings is not None
    assert findings[0][0]["file"] == "test_plan"


# ---------------------------------------------------------------------------
# The check tools go into the project's .venv (DB-045)
# ---------------------------------------------------------------------------

def test_the_builder_installs_the_check_tools_into_the_venv():
    t = ticket(design=good_design(), design_status=model.DESIGN_COMPLETE)
    build = prompts.implement_prompt("Todo", "Reqs.", t, [t])
    assert "pytest, ruff and mypy" in build
    assert "development dependencies" in build
    named = prompts.implement_prompt("Todo", "Reqs.", t, [t],
                                     check=".venv/bin/ruff check .")
    assert "Every tool it uses" in named and "Install any that is missing" \
        in named
    tester = prompts.test_prompt("Todo", "Reqs.", t, [t])
    assert "install any that is missing before you name it" in tester
