# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Tickets, columns and the bar a design document has to clear."""

from __future__ import annotations

import pytest

from yardarm import model

from support import good_design


def test_the_columns():
    assert model.COLUMN_KEYS == ["backlog", "in_process", "testing",
                                 "review", "blocked", "done"]
    assert model.column_title("in_process") == "In Process"
    assert model.column_title("nowhere") == "nowhere"


def test_a_full_design_has_no_problems():
    assert model.design_problems(good_design()) == []
    assert model.weak_fields(good_design()) == []


def test_an_empty_design_lists_every_required_field():
    problems = model.design_problems({})
    required = [s for s in model.DESIGN_FIELDS if s.required]
    assert len(problems) == len(required)
    assert all("empty" in p for p in problems)
    assert set(model.weak_fields({})) == {s.key for s in required}


@pytest.mark.parametrize("key,value,expect", [
    ("summary", "Too short.", "too thin"),
    ("summary", "TBD", "empty"),
    ("goals", ["one goal that is long enough to count here"],
     "needs at least 3"),
    ("goals", ["a", "b", "c"], "too short to be useful"),
    ("estimate", "Q -- a quarter, give or take a week", "must start with"),
])
def test_field_bars(key, value, expect):
    design = dict(good_design(), **{key: value})
    problems = model.field_problems(model.FIELD_BY_KEY[key], value)
    assert any(expect in p for p in problems), problems
    assert key in model.weak_fields(design)


def test_none_is_allowed_where_it_says_so():
    assert model.field_problems(model.FIELD_BY_KEY["dependencies"],
                                ["None"]) == []
    assert model.field_problems(model.FIELD_BY_KEY["open_questions"],
                                []) == []
    assert model.field_problems(model.FIELD_BY_KEY["risks"], ["None"])


def test_values_are_normalised():
    assert model.as_items("- one\n* two\n\n3. three\n") == \
        ["one", "two", "three"]
    assert model.as_items(["  a ", "", 3]) == ["a", "3"]
    assert model.as_items(None) == []
    assert model.as_text(["a", "b"]) == "- a\n- b"
    assert model.as_text(None) == ""
    design = model.normalise_design({"summary": " x ", "goals": "- a\n- b",
                                     "nonsense": 1})
    assert design == {"summary": "x", "goals": ["a", "b"]}


def test_ticket_round_trip_and_order():
    ticket = model.Ticket(id="TA-012", title="T", priority="high",
                          design=good_design(),
                          design_status=model.DESIGN_COMPLETE)
    again = model.Ticket.from_dict(ticket.to_dict())
    assert again == ticket
    assert again.number == 12
    assert again.design_complete
    low = model.Ticket(id="TA-001", title="L", priority="low")
    assert sorted([low, ticket], key=model.Ticket.sort_key)[0] is ticket
    odd = model.Ticket.from_dict({"id": "X-abc", "title": "t",
                                  "column": "nowhere", "priority": "??"})
    assert odd.number == 0
    assert odd.column == model.BACKLOG
    assert odd.priority == "normal"


def test_keys_and_slugs():
    assert model.project_key("Todo app") == "TA"
    assert model.project_key("billing") == "BIL"
    assert model.project_key("!!!") == "DB"
    assert model.slugify("My Great App!") == "my-great-app"
    assert model.slugify("   ") == "project"


def test_a_whole_manual_ticket_keeps_its_outline():
    """DB-026."""
    outline = {"story": "s", "parts": [{"title": "P", "file": "parts/1.md",
                                        "chapters": [{"file": "chapters/1.md",
                                                      "title": "One"},
                                                     {"file": "chapters/2.md",
                                                      "title": "Two"}]}]}
    ticket = model.Ticket(id="TA-001", title="Manual", kind=model.KIND_DOCS,
                          whole_manual=True, outline=outline,
                          chapters_done=["chapters/1.md"])
    again = model.Ticket.from_dict(ticket.to_dict())
    assert again.whole_manual and again.outline == outline
    assert model.chapters_to_write(again) == [2]
    assert [c["title"] for c in model.outline_chapters(outline)] == \
        ["One", "Two"]
    old = model.Ticket.from_dict({"id": "TA-002", "title": "x",
                                  "outline": "nonsense"})
    assert not old.whole_manual and old.outline == {} and \
        model.chapters_to_write(old) == []


def test_design_review_fields_round_trip_and_old_tickets_load():
    ticket = model.Ticket(id="TA-001", title="t",
                          design_status=model.DESIGN_REVIEW,
                          review_commit="abc123",
                          design_findings=[{"file": "test_plan",
                                            "problem": "p",
                                            "blocking": True}])
    again = model.Ticket.from_dict(ticket.to_dict())
    assert again.design_in_review and again.review_commit == "abc123"
    assert again.design_findings == ticket.design_findings
    old = model.Ticket.from_dict({"id": "TA-002", "title": "x",
                                  "design_status": "complete"})
    assert old.design_findings == [] and old.review_commit == ""
    assert not old.design_in_review
