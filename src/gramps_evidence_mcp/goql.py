"""Translate a structured-query body into the dialect gramps-webapi 3.26 speaks.

Up to gramps-webapi 3.25 a ``POST /api/<collection>/query/`` body names its
columns as strings or ``{"json_path": [...], "as": "..."}`` objects, its
filters as a list of ``{"column", "op", "value"}`` clauses, and its sort keys
as ``{"column", "direction"}`` objects. 3.26 replaced all three with strings
in the "almost Python" language of gramps-object-query-language: ``select``
entries are paths with an optional ``as`` alias, ``where_expr`` is one
expression, and ``order_by`` entries are paths with a leading ``-`` for
descending. It also dropped the ``gql`` parameter from the list endpoints.

The tools keep one interface, the older one, and this module rewrites a body
for a server that wants the newer one, so a tool never has to know which
server it is talking to. Everything here is a pure function: no I/O, no
state.

The 3.26 reference is ``docs/where_expr.md`` in
https://github.com/dsblank/gramps-object-query-language.
"""

from __future__ import annotations

import re
from typing import Any

#: The first gramps-webapi release that speaks the 3.26 dialect.
GOQL_SERVER_VERSION = (3, 26)

#: A field name as the expression language reads it. Column names reach the
#: server inside an expression, so anything else is refused here instead of
#: being passed along to be parsed as code.
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")

#: Operators that read the same in both dialects, by the legacy name.
_COMPARISONS = {
    "eq": "==",
    "ne": "!=",
    "lt": "<",
    "lte": "<=",
    "gt": ">",
    "gte": ">=",
}

#: Lists of handles. GOQL cannot put a condition on a plain list of values, so
#: "this list holds that handle" is asked through the collection the list
#: points at: ``any(x.handle == 'h' for x in notes)``. Keyed by the stored
#: field, each value is the collection name on the record that owns it.
_HANDLE_COLLECTIONS = {
    "note_list": "notes",
    "citation_list": "citations",
    "media_list": "media",
    "tag_list": "tags",
    "family_list": "families",
    "parent_family_list": "parent_families",
}


class QueryTranslationError(ValueError):
    """A query that has no spelling in the 3.26 dialect, or is not well formed."""


def uses_goql(version: tuple[int, ...] | None) -> bool:
    """Say whether a server of this version speaks the 3.26 dialect.

    Parameters
    ----------
    version : tuple of int or None
        ``(major, minor)`` of gramps-webapi, or None when the server did not
        state one.

    Returns
    -------
    bool
        True from 3.26 on. An unknown version is treated as an older server,
        which is what every release before 3.26 was.
    """
    return version is not None and tuple(version[:2]) >= GOQL_SERVER_VERSION


def parse_version(text: str) -> tuple[int, int] | None:
    """Read ``(major, minor)`` from a version string such as ``"3.26.0"``.

    Parameters
    ----------
    text : str
        The version gramps-webapi reports in its metadata.

    Returns
    -------
    tuple of int or None
        None when the text does not start with two numbers.
    """
    parts = re.findall(r"\d+", str(text or ""))[:2]
    return (int(parts[0]), int(parts[1])) if len(parts) == 2 else None


def literal(value: Any) -> str:
    """Write a Python value as a literal the expression language accepts.

    Parameters
    ----------
    value : Any
        A string, number, boolean, None, or a list of those.

    Returns
    -------
    str
        The literal. A string is quoted by ``repr``, so quotes and
        backslashes inside it cannot end the literal early.

    Raises
    ------
    QueryTranslationError
        For any other type.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(v) for v in value) + "]"
    raise QueryTranslationError(f"A {type(value).__name__} cannot be used as a query value.")


def path(column: Any) -> str:
    """Write a column or ``{"json_path": [...]}`` as a dotted path.

    Parameters
    ----------
    column : str or dict
        A column name, or a mapping holding a ``json_path`` list whose items
        are field names and list positions.

    Returns
    -------
    str
        For example ``primary_name.surname_list[0].surname``.

    Raises
    ------
    QueryTranslationError
        If a name is not a plain identifier, or the shape is wrong.
    """
    if isinstance(column, dict):
        steps = column.get("json_path")
        if not isinstance(steps, (list, tuple)) or not steps:
            raise QueryTranslationError('A column object needs a non-empty "json_path" list.')
    else:
        steps = str(column).split(".") if isinstance(column, str) else None
        if steps is None:
            raise QueryTranslationError(f"A column must be a name or a json_path, not {column!r}.")
    out = ""
    for step in steps:
        if isinstance(step, bool):
            raise QueryTranslationError(f"{step!r} is not a field name or a list position.")
        if isinstance(step, int):
            if not out or step < 0:
                raise QueryTranslationError(f"{step!r} is not a valid list position here.")
            out += f"[{step}]"
        elif isinstance(step, str) and _IDENT.match(step):
            out += f".{step}" if out else step
        else:
            raise QueryTranslationError(f"{step!r} is not a field name or a list position.")
    return out


def _clause(clause: dict) -> str:
    """Turn one ``{"column", "op", "value"}`` condition into an expression."""
    if not isinstance(clause, dict) or "column" not in clause:
        raise QueryTranslationError(f'A where clause needs a "column": {clause!r}.')
    column = path(clause["column"])
    op = clause.get("op", "eq")
    if "value_column" in clause:
        if op not in _COMPARISONS:
            raise QueryTranslationError(
                f"Op {op!r} cannot compare two columns; use one of {', '.join(_COMPARISONS)}."
            )
        return f"{column} {_COMPARISONS[op]} {path(clause['value_column'])}"
    if "value" not in clause:
        raise QueryTranslationError(
            f'A where clause needs a "value" or "value_column": {clause!r}.'
        )
    value = clause["value"]
    if op in _COMPARISONS:
        return f"{column} {_COMPARISONS[op]} {literal(value)}"
    if op == "in":
        if not isinstance(value, (list, tuple)) or not value:
            raise QueryTranslationError("Op 'in' needs a non-empty list value.")
        return f"{column} in {literal(list(value))}"
    if op == "like":
        return f"like({column}, {literal(str(value))})"
    if op == "regex":
        return f"regex({column}, {literal(str(value))})"
    if op == "contains":
        collection = _HANDLE_COLLECTIONS.get(column)
        if collection is None:
            raise QueryTranslationError(
                f"Op 'contains' on {column!r} cannot be written for this server. It works on "
                f"{', '.join(sorted(_HANDLE_COLLECTIONS))}; for another field use "
                "where_expr, e.g. \"any(a.value == 'x' for a in attribute_list)\"."
            )
        return f"any(x.handle == {literal(str(value))} for x in {collection})"
    raise QueryTranslationError(f"Unknown op {op!r}.")


def where_expression(where: list | None, where_expr: str | None = None) -> str | None:
    """Combine ``where`` clauses and a ``where_expr`` into one expression.

    Parameters
    ----------
    where : list, optional
        Conditions in the older dialect, combined with AND.
    where_expr : str, optional
        An expression already in the newer dialect; ANDed with ``where``.

    Returns
    -------
    str or None
        The expression, or None when there is no filter at all.
    """
    parts = [f"({_clause(c)})" for c in where or []]
    if where_expr:
        parts.append(f"({where_expr})")
    return " and ".join(parts) or None


def select_entries(select: list | None) -> list[str] | None:
    """Rewrite ``select`` entries as path strings with ``as`` aliases.

    Parameters
    ----------
    select : list, optional
        Column names and ``{"json_path": [...], "as": "..."}`` objects.

    Returns
    -------
    list of str or None
        None when nothing was selected, so the server's defaults apply.

    Raises
    ------
    QueryTranslationError
        On an unusable alias or column.
    """
    if not select:
        return None
    out = []
    for entry in select:
        text = path(entry)
        alias = entry.get("as") if isinstance(entry, dict) else None
        if alias:
            if not isinstance(alias, str) or not _IDENT.match(alias):
                raise QueryTranslationError(f"{alias!r} is not a usable alias.")
            text += f" as {alias}"
        out.append(text)
    return out


def order_entries(order_by: list | None) -> list[str] | None:
    """Rewrite ``{"column", "direction"}`` sort keys as signed path strings.

    Parameters
    ----------
    order_by : list, optional
        Sort keys, most significant first.

    Returns
    -------
    list of str or None
        A path, with a leading ``-`` for descending.

    Raises
    ------
    QueryTranslationError
        On an unusable column or a direction other than asc or desc.
    """
    if not order_by:
        return None
    out = []
    for key in order_by:
        if not isinstance(key, dict) or "column" not in key:
            raise QueryTranslationError(f'A sort key needs a "column": {key!r}.')
        direction = str(key.get("direction", "asc")).lower()
        if direction not in ("asc", "desc"):
            raise QueryTranslationError(f"Sort direction must be asc or desc, not {direction!r}.")
        out.append(("-" if direction == "desc" else "") + path(key["column"]))
    return out


def translate_query_body(body: dict) -> dict:
    """Rewrite a structured-query body for a server on the 3.26 dialect.

    Parameters
    ----------
    body : dict
        A body in the older dialect: ``select``, ``where``, ``where_expr``,
        ``order_by``, ``limit``, ``after``, ``count``.

    Returns
    -------
    dict
        A new body in the 3.26 dialect. ``limit``, ``after`` and ``count``
        mean the same in both and are copied as they are.

    Raises
    ------
    QueryTranslationError
        If a part of the query has no spelling in the newer dialect.
    """
    out: dict[str, Any] = {k: body[k] for k in ("limit", "after", "count") if k in body}
    select = select_entries(body.get("select"))
    if select:
        out["select"] = select
    expr = where_expression(body.get("where"), body.get("where_expr"))
    if expr:
        out["where_expr"] = expr
    order = order_entries(body.get("order_by"))
    if order:
        out["order_by"] = order
    return out
