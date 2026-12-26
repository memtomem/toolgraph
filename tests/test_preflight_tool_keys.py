"""Every tool key in a real preflight artifact matches the published schema (#332)."""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

from toolgraph import cli, preflight
from toolgraph.graph import driver, loader, queries, selector
from toolgraph.graph.schema import tool_key
from toolgraph.manifest.ingest import ingest_governance
from toolgraph.models import AccessGrant, CrawlResult, Governance, Policy, ToolRecord
from toolgraph.preflight import build_preflight

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "contracts" / "preflight.schema.json").read_text(
        encoding="utf-8"
    )
)
REFUSAL = "a tool key needs one '::' between two non-empty names: "

PUBLISHED = [
    ("a", "b", "a::b"),
    ("a", "x:y", "a::x:y"),
    ("x:y", "b", "x:y::b"),
    ("a", ":b", "a:::b"),
    ("s", "https://id.test/t", "s::https://id.test/t"),
]
REFUSED = [("", "b", "::b"), ("a", "", "a::")]


def _govern(*tools: tuple[str, str], deny: bool = False) -> None:
    # One crawl per server: a second one would drop the tools of the first.
    for server in dict.fromkeys(server for server, _ in tools):
        records = [ToolRecord(name=tool) for owner, tool in tools if owner == server]
        loader.load_crawl_result(CrawlResult(server_name=server, tools=records))
    keys = [f"{server}::{tool}" for server, tool in tools]
    assert ingest_governance(
        Governance(
            agents=["bot"],
            policies=[Policy(id="p", effect="DENY")],
            grants=[AccessGrant(agent="bot", tool=key) for key in keys],
            governed_tools={key: ["p"] for key in keys} if deny else {},
        )
    ).applied


def _preflight(*candidates: str, agent: str = "bot") -> dict:
    doc = build_preflight(agent=agent, candidates=list(candidates), profile="review", run_id="r")
    Draft202012Validator(SCHEMA).validate(doc)
    return doc


@pytest.mark.parametrize(("server", "tool", "key"), PUBLISHED)
def test_an_eligible_key_is_published(backend_graph, server, tool, key):
    _govern((server, tool))
    assert _preflight(key)["eligible"] == [key]


@pytest.mark.parametrize(("server", "tool", "key"), PUBLISHED)
def test_a_denied_key_is_published(backend_graph, server, tool, key):
    _govern((server, tool), deny=True)
    [row] = _preflight(key)["rejected"]
    assert (row["tool_key"], row["reason"]) == (key, "DENY_VIOLATION")


@pytest.mark.parametrize(("server", "tool", "key"), PUBLISHED)
def test_an_ambiguous_key_is_published(backend_graph, server, tool, key):
    _govern((server, tool), ("other", tool))
    [row] = _preflight(tool)["rejected"]
    assert row["reason"] == "AMBIGUOUS_TOOL"
    assert row["candidates"] == sorted([key, f"other::{tool}"])


@pytest.mark.parametrize("deny", [False, True])
@pytest.mark.parametrize(("server", "tool", "key"), REFUSED)
def test_a_key_with_an_empty_name_is_refused(backend_graph, server, tool, key, deny):
    _govern((server, tool), deny=deny)
    with pytest.raises(ValueError) as raised:
        _preflight(key)
    assert str(raised.value) == f"{REFUSAL}{key!r}"


def test_an_ambiguous_key_with_an_empty_name_is_refused(backend_graph, tmp_path):
    _govern(("", "b"), ("other", "b"))
    with pytest.raises(ValueError) as raised:
        _preflight("b")
    assert str(raised.value) == f"{REFUSAL}'::b'"
    assert _run_cli(tmp_path / "out.json", "b").stderr == f"ERROR: {REFUSAL}'::b'\n"


def test_a_key_an_older_release_stored_is_refused(backend_graph, tmp_path):
    # Server "a:" with tool ":b", before #325 refused such a server name.
    _govern(("a", "b"))
    with driver.session() as s:
        s.run("CREATE (:Tool {key: 'a::::b', server: 'a:', name: ':b'})")
    with pytest.raises(ValueError) as raised:
        _preflight("a::::b")
    assert str(raised.value) == f"{REFUSAL}'a::::b'"
    result = _run_cli(tmp_path / "out.json", "a::::b")
    assert result.stderr == f"ERROR: {REFUSAL}'a::::b'\n"


def test_a_candidate_that_matches_no_tool_is_not_refused(backend_graph):
    _govern(("a", "b"))
    absent = ["a::", "::b", "a::missing:x"]
    assert [
        (row["candidate"], row["tool_key"], row["reason"])
        for row in _preflight(*absent)["rejected"]
    ] == [(ref, None, "TOOL_NOT_FOUND") for ref in absent]
    assert _preflight(*absent, agent="ghost")["decision"] == "unresolved_identity"


def _run_cli(out: Path, *candidates: str):
    out.write_bytes(b"previous")
    result = CliRunner().invoke(
        cli.app, ["preflight", "bot", *candidates, "--run-id", "r", "--output", str(out)]
    )
    assert out.read_bytes() == b"previous"
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1
    return result


def test_the_command_names_every_refused_key_once(backend_graph, tmp_path):
    _govern(("", "b"), ("a", ""), ("a", "x:y"))
    result = _run_cli(tmp_path / "out.json", "a::", "::b", "a::x:y", "b")
    assert result.stderr == f"ERROR: {REFUSAL}'::b', 'a::'\n"


def test_a_refused_key_with_a_newline_or_uri_keeps_one_error_line(backend_graph, tmp_path):
    keys = ["::b\nc", "::https://id.test/private?q=123"]
    _govern(*(("", key[2:]) for key in keys))
    with pytest.raises(ValueError) as raised:
        _preflight(*keys)
    assert str(raised.value) == REFUSAL + ", ".join(map(repr, keys))
    result = _run_cli(tmp_path / "out.json", *keys)
    assert result.stderr.startswith(f"ERROR: {REFUSAL}'::b\\nc', ")
    assert "q=123" not in result.stderr


def test_a_joined_key_shaped_like_a_credential_is_refused_unseen(backend_graph, tmp_path):
    # The bare name passes the input check; only the joined key is refused.
    bare = "//user:hunter2@host"
    _govern(("ok", "fine"))
    assert _preflight(bare)["rejected"][0]["reason"] == "TOOL_NOT_FOUND"
    with driver.session() as s:
        s.run("CREATE (:Tool {key: $key, server: '', name: $name})", key=f"::{bare}", name=bare)
    with pytest.raises(ValueError) as raised:
        _preflight(bare)
    assert str(raised.value) == "artifact identity contains credential-shaped data"
    assert "hunter2" not in _run_cli(tmp_path / "out.json", bare).stderr


def test_a_refused_key_in_a_read_the_graph_moved_under_is_retried(monkeypatch):
    generation = iter([1, 2, 2, 2])
    monkeypatch.setattr(queries, "graph_state", lambda: queries.GraphState("i", next(generation)))
    monkeypatch.setattr(queries, "_bracket_backoff", lambda _: None)
    monkeypatch.setattr(selector, "rank_features", lambda *a: {"features": []})
    reads = iter(["::b", "a::b"])
    monkeypatch.setattr(
        selector,
        "filter_features",
        lambda *a: {"agent_found": True, "eligible": [next(reads)], "rejected": []},
    )
    assert _preflight("b")["eligible"] == ["a::b"]


def test_the_producer_and_the_schema_accept_the_same_keys():
    pattern = SCHEMA["$defs"]["qualifiedToolKey"]["pattern"]
    assert pattern == f"^{preflight._TOOL_KEY.pattern}$"


@pytest.mark.parametrize(
    ("key", "published"),
    [
        ("a::b", True),
        ("a::x:y", True),
        ("x:y::b", True),
        ("a:::b", True),
        ("a::b:", True),
        ("a:::", True),
        (":a::b", True),
        ("::b", False),
        ("a::", False),
        ("::", False),
        ("a::::b", False),
        ("a::b::c", False),
        ("a:b", False),
        ("b", False),
        ("", False),
    ],
)
def test_the_schema_pattern(key, published):
    pattern = SCHEMA["$defs"]["qualifiedToolKey"]["pattern"]
    assert bool(re.search(pattern, key)) is published


def test_the_schema_pattern_is_the_graph_rule_for_non_empty_names():
    names = ["".join(p) for n in range(1, 5) for p in itertools.product("a:", repeat=n)]
    built = set()
    for server, tool in itertools.product(names, repeat=2):
        try:
            built.add(tool_key(server, tool))
        except ValueError:
            continue
    strings = {"".join(p) for n in range(7) for p in itertools.product("a:", repeat=n)}
    pattern = SCHEMA["$defs"]["qualifiedToolKey"]["pattern"]
    assert {s for s in strings if re.search(pattern, s)} == built & strings
    assert all(re.search(pattern, key) for key in built)
