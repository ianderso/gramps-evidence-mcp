"""Queries against a gramps-webapi 3.26 server, and the older ones beside it.

3.26 replaced the structured-query body and removed GrampsQL. These tests run
the real tools and the real client against the fake, set to report one
version or the other, and read what was sent. The spellings themselves were
checked against a live 3.26.0 server.
"""

from __future__ import annotations

import json

import pytest

from gramps_evidence_mcp import client as client_module


def _as_version(tools, version: str) -> None:
    tools.fake.metadata["gramps_webapi"]["version"] = version


def _list_params(tools) -> dict:
    """The query string of the newest GET the fake was asked for."""
    gets = [c.request for c in tools.fake.router.calls if c.request.method == "GET"]
    return dict(gets[-1].url.params)


def _historical_person(gid: str = "I1") -> dict:
    """A query row the way 3.26 returns one: booleans are real booleans."""
    return {
        "gramps_id": gid,
        "surname": "Smith",
        "_gid": gid,
        "_handle": f"h-{gid}",
        "_private": False,
        "_birth": {"_class": "Date", "dateval": [1, 1, 1800, False], "text": "1800"},
        "_death": {"_class": "Date", "dateval": [1, 1, 1860, False], "text": "1860"},
    }


# --------------------------------------------------------------------------- #
# query_records
# --------------------------------------------------------------------------- #
async def test_a_3_26_server_is_sent_the_new_dialect(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["person"] = [_historical_person()]
    out = await tools(
        "query_records",
        object_type="person",
        select=[
            "gramps_id",
            {"json_path": ["primary_name", "surname_list", 0, "surname"], "as": "s"},
        ],
        where=[{"column": "surname", "op": "eq", "value": "Smith"}],
        order_by=[{"column": "change", "direction": "desc"}],
        limit=10,
    )
    assert "error" not in out
    _, body = tools.fake.query_bodies[-1]
    assert body["select"][:2] == ["gramps_id", "primary_name.surname_list[0].surname as s"]
    assert body["where_expr"] == "(surname == 'Smith')"
    assert body["order_by"] == ["-change"]
    assert body["limit"] == 10 and body["count"] is True
    assert "where" not in body


async def test_the_privacy_paths_are_translated_too(tools):
    """Without dates every person would be withheld, so these must survive."""
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["person"] = [_historical_person()]
    await tools("query_records", object_type="person", select=["gramps_id"])
    _, body = tools.fake.query_bodies[-1]
    assert "birth.date as _birth" in body["select"]
    assert "death.date as _death" in body["select"]
    assert "private as _private" in body["select"]
    assert "gramps_id as _gid" in body["select"]
    assert "handle as _handle" in body["select"]


async def test_a_historical_person_is_shown_when_the_server_returns_real_booleans(tools):
    """3.26 says ``False`` where 3.21 said ``0``; either must mean "not private"."""
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["person"] = [_historical_person()]
    out = await tools("query_records", object_type="person", select=["gramps_id", "surname"])
    assert out["redacted_count"] == 0
    assert out["rows"] == [{"gramps_id": "I1", "surname": "Smith"}]


async def test_a_living_person_is_still_withheld_on_3_26(tools):
    _as_version(tools, "3.26.0")
    living = _historical_person("I2")
    living["_birth"] = {"_class": "Date", "dateval": [1, 1, 1990, False], "text": "1990"}
    living["_death"] = None
    tools.fake.query_rows["person"] = [living]
    out = await tools("query_records", object_type="person", select=["gramps_id", "surname"])
    assert out["redacted_count"] == 1
    assert out["rows"][0].get("redacted") is True
    assert "surname" not in out["rows"][0]


async def test_a_private_record_is_still_withheld_on_3_26(tools):
    _as_version(tools, "3.26.0")
    row = _historical_person("I3")
    row["_private"] = True
    tools.fake.query_rows["person"] = [row]
    out = await tools("query_records", object_type="person", select=["gramps_id"])
    assert out["redacted_count"] == 1


async def test_an_event_type_name_is_still_translated_to_its_integer(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["event"] = []
    await tools("query_records", object_type="event", event_type="Birth")
    _, body = tools.fake.query_bodies[-1]
    assert body["where_expr"] == "(type.value == 12)"


async def test_a_caller_where_expr_is_kept_beside_the_clauses(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["person"] = []
    await tools(
        "query_records",
        object_type="person",
        select=["gramps_id"],
        where=[{"column": "gender", "value": 1}],
        where_expr="surname == 'Smith'",
    )
    _, body = tools.fake.query_bodies[-1]
    assert body["where_expr"] == "(gender == 1) and (surname == 'Smith')"


async def test_a_query_with_no_spelling_on_3_26_is_an_error_not_a_crash(tools):
    _as_version(tools, "3.26.0")
    out = await tools(
        "query_records",
        object_type="person",
        where=[{"column": "urls", "op": "contains", "value": "x"}],
    )
    assert out["error"] == "unsupported_query"
    assert "note_list" in out["message"]
    assert tools.fake.query_bodies == []  # nothing was sent


@pytest.mark.parametrize("version", ["3.21.1", "3.23.1", "3.25.3"])
async def test_an_older_server_is_sent_the_old_dialect_untouched(tools, version):
    _as_version(tools, version)
    await tools(
        "query_records",
        object_type="person",
        select=["gramps_id", {"json_path": ["private"], "as": "p"}],
        where=[{"column": "surname", "op": "eq", "value": "Smith"}],
    )
    _, body = tools.fake.query_bodies[-1]
    assert {"json_path": ["private"], "as": "p"} in body["select"]
    assert body["where"] == [{"column": "surname", "op": "eq", "value": "Smith"}]
    assert "where_expr" not in body


async def test_a_server_upgraded_while_running_is_noticed(tools, monkeypatch):
    """The version is re-read after its time to live, not kept for the process."""
    monkeypatch.setattr(client_module, "_API_VERSION_TTL", 0.0)
    _as_version(tools, "3.25.3")
    await tools("query_records", object_type="event", select=["gramps_id"])
    assert "gramps_id" in tools.fake.query_bodies[-1][1]["select"]  # the old spelling, as a column
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["event"] = []
    await tools("query_records", object_type="event", where=[{"column": "private", "value": 0}])
    assert tools.fake.query_bodies[-1][1]["where_expr"] == "(private == 0)"


async def test_the_version_is_read_once_within_its_time_to_live(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rows["event"] = []
    before = sum(1 for c in tools.fake.router.calls if c.request.url.path == "/api/metadata/")
    for _ in range(3):
        await tools("query_records", object_type="event", select=["gramps_id"])
    after = sum(1 for c in tools.fake.router.calls if c.request.url.path == "/api/metadata/")
    assert after - before <= 1


# --------------------------------------------------------------------------- #
# query_objects: GrampsQL is gone on 3.26
# --------------------------------------------------------------------------- #
async def test_gql_is_refused_on_3_26_with_the_replacement_named(tools):
    _as_version(tools, "3.26.0")
    out = await tools("query_objects", object_type="person", gql='surname = "Smith"')
    assert out["error"] == "unsupported_query"
    assert "where_expr" in out["message"]


async def test_gql_makes_no_request_on_3_26(tools):
    """Sent anyway, the server answers 422; better never to ask."""
    _as_version(tools, "3.26.0")
    seen = len(tools.fake.router.calls)
    await tools("query_objects", object_type="person", gql='surname = "Smith"')
    sent = [c.request for c in tools.fake.router.calls[seen:]]
    assert not [r for r in sent if "gql" in dict(r.url.params)]


async def test_where_expr_goes_to_3_26_as_a_matches_query_rule(tools):
    _as_version(tools, "3.26.0")
    await tools(
        "query_objects", object_type="person", where_expr="surname == 'Smith'", keys="gramps_id"
    )
    rules = json.loads(_list_params(tools)["rules"])
    assert rules == {"rules": [{"name": "MatchesQuery", "values": ["surname == 'Smith'"]}]}
    assert "gql" not in _list_params(tools)
    assert tools.fake.match_queries == ["surname == 'Smith'"]


async def test_where_expr_is_refused_on_an_older_server(tools):
    _as_version(tools, "3.23.1")
    out = await tools("query_objects", object_type="person", where_expr="surname == 'Smith'")
    assert out["error"] == "unsupported_query"
    assert "gql" in out["message"]


async def test_gql_still_goes_to_an_older_server_as_before(tools):
    _as_version(tools, "3.23.1")
    await tools("query_objects", object_type="citation", gql='page = ""', keys="gramps_id")
    assert _list_params(tools)["gql"] == 'page = ""'


async def test_the_reply_names_the_filter_that_was_used(tools):
    _as_version(tools, "3.26.0")
    out = await tools("query_objects", object_type="person", where_expr="surname == 'X'")
    assert out["query"] == "surname == 'X'"
    assert "where_expr" in out["note"]


# --------------------------------------------------------------------------- #
# The lookups the package makes for itself
# --------------------------------------------------------------------------- #
async def test_the_media_checksum_lookup_is_written_for_the_server_in_use(service, fake):
    """list_where picks the spelling; both name the same question."""
    fake.metadata["gramps_webapi"]["version"] = "3.26.0"
    await service.client.list_where(
        "media", gql='checksum = "abc"', where_expr="checksum == 'abc'", keys="handle"
    )
    rules = json.loads(dict(fake.router.calls[-1].request.url.params)["rules"])
    assert rules["rules"][0]["values"] == ["checksum == 'abc'"]

    fake_old = fake
    fake_old.metadata["gramps_webapi"]["version"] = "3.23.1"
    service.client._api_version_read_at = float("-inf")  # forget what it read
    await service.client.list_where(
        "media", gql='checksum = "abc"', where_expr="checksum == 'abc'", keys="handle"
    )
    assert dict(fake.router.calls[-1].request.url.params)["gql"] == 'checksum = "abc"'


async def test_the_event_reference_name_check_gives_up_quietly_on_3_26(service, fake):
    """It needs two nested lists, which the new language cannot read."""
    fake.metadata["gramps_webapi"]["version"] = "3.26.0"
    assert await service._ref_name_in_tree("Witness") is None
    sent = [c.request for c in fake.router.calls if c.request.url.path == "/api/people/"]
    assert sent == []  # no GrampsQL request that the server would answer with a 422


async def test_a_rejected_rewritten_query_says_it_was_rewritten(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rejection = {
        "error": {
            "code": 422,
            "message": "Invalid 'where_expr'",
            "messages": {"json": {"where_expr": ["unknown field 'bogus' -- known fields: a, b"]}},
        }
    }
    out = await tools(
        "query_records",
        object_type="person",
        where=[{"column": "bogus", "op": "eq", "value": 1}],
    )
    assert "known fields: a, b" in out["message"]
    assert "rewritten" in out["message"]


async def test_a_failed_version_read_does_not_fail_the_query(tools, monkeypatch):
    """The metadata read is a means to an end: a 502 there must not fail a healthy query."""
    from gramps_evidence_mcp.client import GrampsApiError

    _as_version(tools, "3.26.0")
    await tools("query_records", object_type="person", select=["gramps_id"])
    client = tools.service.client
    client._api_version_read_at = float("-inf")  # the cached version has expired

    async def down():
        raise GrampsApiError(502, "bad gateway", method="GET", path="/api/metadata/")

    monkeypatch.setattr(client, "metadata", down)
    assert await client.uses_goql() is True  # the version last read, not an error
    out = await tools("query_records", object_type="person", select=["gramps_id"])
    assert "error" not in out, out


async def test_a_422_that_names_none_of_the_rewritten_parts_is_left_as_it_was(tools):
    _as_version(tools, "3.26.0")
    tools.fake.query_rejection = {"error": {"code": 422, "message": "after: invalid cursor"}}
    out = await tools("query_records", object_type="person", select=["gramps_id"], after="junk")
    assert "invalid cursor" in out["message"]
    assert "rewritten" not in out["message"]
