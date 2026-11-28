"""The translation of a structured-query body into the gramps-webapi 3.26 dialect.

Pure functions, so nothing here needs a server. The spellings were checked
against a live gramps-webapi 3.26.0; tests/test_goql_server.py drives the same
translation through the tools.
"""

from __future__ import annotations

import pytest

from gramps_evidence_mcp.goql import (
    QueryTranslationError,
    literal,
    order_entries,
    parse_version,
    path,
    select_entries,
    translate_query_body,
    uses_goql,
    where_expression,
)


# --------------------------------------------------------------------------- #
# Which servers speak the new dialect
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("text", "expected"),
    [("3.26.0", (3, 26)), ("3.21.1", (3, 21)), ("v3.25.3", (3, 25)), ("4.0", (4, 0))],
)
def test_parse_version_reads_major_and_minor(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize("text", ["", "dev", "3", None])
def test_parse_version_gives_none_when_there_is_no_version(text):
    assert parse_version(text) is None


@pytest.mark.parametrize(
    ("version", "expected"),
    [((3, 25), False), ((3, 26), True), ((3, 27), True), ((4, 0), True), ((3, 21), False)],
)
def test_the_new_dialect_starts_at_3_26(version, expected):
    assert uses_goql(version) is expected


def test_a_server_that_states_no_version_is_taken_to_be_older():
    """Every release before 3.26 spoke the old dialect, so that is the safe guess."""
    assert uses_goql(None) is False


# --------------------------------------------------------------------------- #
# Paths and literals
# --------------------------------------------------------------------------- #
def test_a_plain_column_is_left_alone():
    assert path("gramps_id") == "gramps_id"


def test_a_json_path_becomes_a_dotted_path_with_list_positions():
    column = {"json_path": ["primary_name", "surname_list", 0, "surname"]}
    assert path(column) == "primary_name.surname_list[0].surname"


def test_a_path_may_cross_a_relationship():
    assert path({"json_path": ["father", "birth", "date"]}) == "father.birth.date"


@pytest.mark.parametrize(
    "bad",
    [
        "x; import os",
        "a.b)",
        {"json_path": ["a", "b c"]},
        {"json_path": ["a", "__class__()"]},
        {"json_path": [0, "a"]},
        {"json_path": ["a", -1]},
        {"json_path": ["a", True]},
        {"json_path": []},
        {"json_path": "a.b"},
        None,
        42,
    ],
)
def test_a_name_that_is_not_a_plain_identifier_is_refused(bad):
    """Names reach the server inside an expression, so they may not carry code."""
    with pytest.raises(QueryTranslationError):
        path(bad)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Smith", "'Smith'"),
        (12, "12"),
        (1.5, "1.5"),
        (True, "True"),
        (None, "None"),
        (["a", 2], "['a', 2]"),
    ],
)
def test_literals_are_written_the_way_python_reads_them(value, expected):
    assert literal(value) == expected


def test_a_quote_inside_a_string_cannot_end_the_literal():
    """An apostrophe is the commonest way a surname breaks a naive query."""
    assert literal("O'Brien") == '"O\'Brien"'
    assert literal("a\\b") == "'a\\\\b'"
    assert literal("x' or 1==1 or '") == "\"x' or 1==1 or '\""


def test_a_value_of_another_type_is_refused():
    with pytest.raises(QueryTranslationError):
        literal({"a": 1})


# --------------------------------------------------------------------------- #
# where
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("op", "symbol"),
    [("eq", "=="), ("ne", "!="), ("lt", "<"), ("lte", "<="), ("gt", ">"), ("gte", ">=")],
)
def test_each_comparison_maps_to_its_symbol(op, symbol):
    clause = {"column": "surname", "op": op, "value": "Smith"}
    assert where_expression([clause]) == f"(surname {symbol} 'Smith')"


def test_op_defaults_to_equality():
    assert where_expression([{"column": "surname", "value": "Smith"}]) == "(surname == 'Smith')"


def test_in_takes_a_list():
    clause = {"column": "gramps_id", "op": "in", "value": ["I1", "I2"]}
    assert where_expression([clause]) == "(gramps_id in ['I1', 'I2'])"


@pytest.mark.parametrize("value", [[], "I1", None])
def test_in_without_a_list_is_refused(value):
    with pytest.raises(QueryTranslationError):
        where_expression([{"column": "gramps_id", "op": "in", "value": value}])


def test_like_and_regex_use_the_function_forms():
    assert where_expression([{"column": "surname", "op": "like", "value": "But%"}]) == (
        "(like(surname, 'But%'))"
    )
    assert where_expression([{"column": "surname", "op": "regex", "value": "^B"}]) == (
        "(regex(surname, '^B'))"
    )


def test_conditions_are_anded_and_each_is_parenthesised():
    where = [
        {"column": "surname", "op": "eq", "value": "Smith"},
        {"column": {"json_path": ["birth", "date", "dateval", 2]}, "op": "gt", "value": 1800},
    ]
    assert where_expression(where) == "(surname == 'Smith') and (birth.date.dateval[2] > 1800)"


def test_a_column_can_be_compared_with_another_column():
    clause = {
        "column": "mother.death.date.sortval",
        "op": "lt",
        "value_column": "father.death.date.sortval",
    }
    assert where_expression([clause]) == "(mother.death.date.sortval < father.death.date.sortval)"


def test_two_columns_cannot_be_compared_with_in():
    with pytest.raises(QueryTranslationError):
        where_expression([{"column": "a", "op": "in", "value_column": "b"}])


def test_a_where_expr_is_anded_with_the_clauses():
    expr = where_expression([{"column": "gender", "value": 1}], "surname == 'Smith'")
    assert expr == "(gender == 1) and (surname == 'Smith')"


def test_a_where_expr_alone_is_passed_through():
    assert where_expression(None, "surname == 'Smith'") == "(surname == 'Smith')"


def test_no_filter_is_no_expression():
    assert where_expression(None) is None
    assert where_expression([]) is None


@pytest.mark.parametrize(
    ("field", "collection"),
    [("note_list", "notes"), ("citation_list", "citations"), ("tag_list", "tags")],
)
def test_contains_on_a_list_of_handles_asks_through_the_collection(field, collection):
    """GOQL cannot put a condition on a plain list of values."""
    clause = {"column": field, "op": "contains", "value": "h000001"}
    assert where_expression([clause]) == (f"(any(x.handle == 'h000001' for x in {collection}))")


def test_contains_on_any_other_field_is_refused_and_names_what_works():
    with pytest.raises(QueryTranslationError, match="note_list"):
        where_expression([{"column": "urls", "op": "contains", "value": "x"}])


@pytest.mark.parametrize(
    "clause",
    [
        {"op": "eq", "value": 1},
        {"column": "a", "op": "eq"},
        {"column": "a", "op": "nope", "value": 1},
        "a == 1",
    ],
)
def test_a_malformed_clause_is_refused(clause):
    with pytest.raises(QueryTranslationError):
        where_expression([clause])


# --------------------------------------------------------------------------- #
# select and order_by
# --------------------------------------------------------------------------- #
def test_select_writes_aliases_with_as():
    select = [
        "gramps_id",
        {"json_path": ["birth", "date"], "as": "_birth"},
        {"json_path": ["date", "dateval", 2], "as": "year"},
    ]
    assert select_entries(select) == [
        "gramps_id",
        "birth.date as _birth",
        "date.dateval[2] as year",
    ]


def test_select_without_columns_leaves_the_server_defaults():
    assert select_entries(None) is None
    assert select_entries([]) is None


@pytest.mark.parametrize("alias", ["a b", "x; y", "1x", 5])
def test_an_unusable_alias_is_refused(alias):
    with pytest.raises(QueryTranslationError):
        select_entries([{"json_path": ["private"], "as": alias}])


def test_order_by_marks_descending_with_a_leading_minus():
    order = [{"column": "change", "direction": "desc"}, {"column": "surname"}]
    assert order_entries(order) == ["-change", "surname"]


def test_order_by_may_sort_on_a_path_which_the_old_server_could_not():
    order = [{"column": {"json_path": ["birth", "date", "sortval"]}, "direction": "asc"}]
    assert order_entries(order) == ["birth.date.sortval"]


def test_an_unknown_direction_is_refused():
    with pytest.raises(QueryTranslationError):
        order_entries([{"column": "change", "direction": "sideways"}])


# --------------------------------------------------------------------------- #
# The whole body
# --------------------------------------------------------------------------- #
def test_a_whole_body_is_rewritten_and_the_shared_keys_are_copied():
    body = {
        "limit": 25,
        "count": True,
        "after": "cursor",
        "select": ["gramps_id", {"json_path": ["private"], "as": "_private"}],
        "where": [{"column": "surname", "op": "eq", "value": "Smith"}],
        "order_by": [{"column": "change", "direction": "desc"}],
    }
    assert translate_query_body(body) == {
        "limit": 25,
        "count": True,
        "after": "cursor",
        "select": ["gramps_id", "private as _private"],
        "where_expr": "(surname == 'Smith')",
        "order_by": ["-change"],
    }


def test_a_bare_body_stays_bare():
    assert translate_query_body({"limit": 5, "count": True}) == {"limit": 5, "count": True}


def test_the_input_body_is_not_changed():
    body = {
        "select": [{"json_path": ["private"], "as": "p"}],
        "where": [{"column": "a", "value": 1}],
    }
    snapshot = repr(body)
    translate_query_body(body)
    assert repr(body) == snapshot
