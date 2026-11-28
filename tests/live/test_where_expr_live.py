"""``where_expr``, gramps-webapi 3.26's query language, asked of a real server.

3.26 removed GrampsQL (see ``needs_grampsql`` in the harness) and put the
expression language of gramps-object-query-language in its place. These check
what the translation in ``goql.py`` sends: that the server accepts each form,
and answers what the older body would have. Skipped on an older server.
"""

from __future__ import annotations

import pytest

from gramps_evidence_mcp.client import GrampsApiError

from .harness import live_version
from .test_pitfalls_live import _event, _person, _source_with_citation

pytestmark = pytest.mark.skipif(live_version() < (3, 26), reason="needs gramps-webapi 3.26")


async def _handles(client, object_type: str, **query) -> list[str]:
    rows = await client.list_objects(object_type, keys="handle", **query)
    return sorted(r["handle"] for r in rows)


async def test_a_list_is_filtered_by_where_expr_with_double_equals(live):
    client = live.client
    _, hit = await _source_with_citation(client)
    assert await _handles(client, "citation", where_expr="page == 'p. 1'") == [hit["handle"]]
    assert await _handles(client, "citation", where_expr="page == 'p. 2'") == []


async def test_gql_is_refused_before_it_is_sent(live):
    from gramps_evidence_mcp.goql import QueryTranslationError

    with pytest.raises(QueryTranslationError, match="where_expr"):
        await live.client.list_objects("citation", gql='page = "p. 1"')


async def test_where_expr_and_rules_cannot_be_combined(live):
    from gramps_evidence_mcp.goql import QueryTranslationError

    with pytest.raises(QueryTranslationError, match="not both"):
        await live.client.list_objects("citation", where_expr="page == 'x'", rules={"rules": []})


async def test_a_structured_query_is_translated_and_answered(live):
    client = live.client
    await _person(client, "Ada", "Wren")
    await _person(client, "Bea", "Ashbee")
    rows, total, _ = await client.structured_query(
        "person",
        {
            "select": [
                "gramps_id",
                {"json_path": ["primary_name", "surname_list", 0, "surname"], "as": "surname"},
            ],
            "where": [{"column": {"json_path": ["primary_name", "first_name"]}, "value": "Ada"}],
            "order_by": [{"column": "gramps_id", "direction": "desc"}],
            "count": True,
        },
    )
    assert [r["surname"] for r in rows] == ["Wren"]
    assert total == 1


@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        ({"op": "like", "value": "W%"}, ["Wren"]),
        ({"op": "regex", "value": "^A"}, ["Ashbee"]),
        ({"op": "in", "value": ["Wren", "Nobody"]}, ["Wren"]),
        ({"op": "ne", "value": "Wren"}, ["Ashbee"]),
    ],
)
async def test_each_operator_means_what_it_did_in_the_older_dialect(live, clause, expected):
    client = live.client
    await _person(client, "Ada", "Wren")
    await _person(client, "Bea", "Ashbee")
    rows, _, _ = await client.structured_query(
        "person",
        {
            "select": [{"json_path": ["primary_name", "surname_list", 0, "surname"], "as": "s"}],
            "where": [
                {"column": {"json_path": ["primary_name", "surname_list", 0, "surname"]}} | clause
            ],
        },
    )
    assert [r["s"] for r in rows] == expected


async def test_contains_asks_a_handle_list_through_its_collection(live):
    client = live.client
    _, citation = await _source_with_citation(client)
    event = await _event(client, citation_list=[citation["handle"]])
    await _event(client, "Death")
    rows, _, _ = await client.structured_query(
        "event",
        {
            "select": ["handle"],
            "where": [{"column": "citation_list", "op": "contains", "value": citation["handle"]}],
        },
    )
    assert [r["handle"] for r in rows] == [event["handle"]]


async def test_a_field_the_object_lacks_is_refused_and_the_known_ones_are_named(live):
    with pytest.raises(GrampsApiError) as exc:
        await live.client.structured_query(
            "person", {"select": ["handle"], "where": [{"column": "bogus", "value": 1}]}
        )
    assert exc.value.status == 422
    assert "known fields" in str(exc.value)


async def test_the_checksum_lookup_finds_a_media_object_by_its_checksum(live):
    client = live.client
    # The server works the checksum out itself, whatever the request says.
    media = await client.create_object(
        "media", {"_class": "Media", "path": "x.jpg", "mime": "image/jpeg"}
    )
    checksum = (await client.get_object("media", media["handle"]))["checksum"]
    assert checksum
    rows = await client.list_where(
        "media",
        gql=f'checksum = "{checksum}"',
        where_expr=f"checksum == '{checksum}'",
        keys="handle",
    )
    assert [r["handle"] for r in rows] == [media["handle"]]
