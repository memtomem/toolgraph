"""One tool key stands for one (server, tool) pair (#325)."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from tests._helpers import seed_merged_colon_key
from toolgraph import cli
from toolgraph.crawler.crawl import crawl_all
from toolgraph.graph import loader, queries
from toolgraph.graph.schema import tool_key
from toolgraph.manifest.ingest import ingest_governance
from toolgraph.models import CrawlResult, Governance, ServerSpec, ToolRecord

FIXTURE = str(Path(__file__).parent / "fixtures" / "named_server.py")
REFUSED = "server name must not end with ':' (it runs into the tool-key delimiter)"


@pytest.mark.parametrize(
    "build",
    [
        lambda name: CrawlResult(server_name=name),
        lambda name: ServerSpec(name=name),
        lambda name: tool_key(name, "b"),
    ],
    ids=["CrawlResult", "ServerSpec", "tool_key"],
)
@pytest.mark.parametrize("name", ["planted:", ":"])
def test_a_server_name_ending_in_a_colon_is_refused(build, name):
    with pytest.raises(ValueError) as raised:
        build(name)
    assert REFUSED in str(raised.value)
    assert "planted" not in str(raised.value)


@pytest.mark.parametrize(
    ("server", "tool", "key"),
    [
        ("a", ":b", "a:::b"),
        ("a", ":", "a:::"),
        ("x:y", "b", "x:y::b"),
        (":a", "b:", ":a::b:"),
        ("", "b", "::b"),
        ("a", "", "a::"),
    ],
)
def test_other_colons_and_empty_names_are_still_accepted(server, tool, key):
    ServerSpec(name=server)
    result = CrawlResult(server_name=server, tools=[ToolRecord(name=tool)])
    assert tool_key(result.server_name, result.tools[0].name) == key


def _accepted(build, name: str) -> bool:
    try:
        build(name)
    except ValidationError:
        return False
    return True


def test_every_accepted_pair_of_short_names_has_its_own_key():
    names = ["".join(p) for n in range(5) for p in itertools.product("ab:", repeat=n)]
    servers = [n for n in names if _accepted(lambda v: CrawlResult(server_name=v), n)]
    tools = [n for n in names if _accepted(lambda v: ToolRecord(name=v), n)]

    assert servers == [n for n in names if "::" not in n and not n.endswith(":")]
    assert tools == [n for n in names if "::" not in n]
    pairs = list(itertools.product(servers, tools))
    assert len(pairs) == 6486
    keys = [tool_key(server, tool) for server, tool in pairs]
    assert len(set(keys)) == len(pairs)
    assert [tuple(key.split("::", 1)) for key in keys] == pairs


def test_a_server_reporting_such_a_name_fails_alone_until_it_is_renamed():
    def spec(reported: str, name: str | None = None) -> ServerSpec:
        return ServerSpec(name=name, command=sys.executable, args=[FIXTURE, reported])

    results, failures = crawl_all([spec("a:"), spec("plain"), spec("a:", "a2")], timeout=60)

    assert [r.server_name for r in results] == ["plain", "a2"]
    assert len(failures) == 1
    assert REFUSED in failures[0][1]


def test_servers_yaml_with_such_a_name_is_rejected_before_any_crawl(tmp_path, monkeypatch):
    def never(*_a, **_k):
        raise AssertionError("crawl_all must not be reached")

    monkeypatch.setattr(cli, "crawl_all", never)
    path = tmp_path / "servers.yaml"
    path.write_text(
        yaml.safe_dump({"servers": [{"name": "a:", "command": "unused"}]}), encoding="utf-8"
    )

    result = CliRunner().invoke(cli.app, ["crawl", "--servers", str(path)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Invalid servers config" in result.stderr
    assert REFUSED in result.stderr


@pytest.mark.parametrize("last", ["a", "a:"])
def test_the_documented_upgrade_keeps_a_deny_on_the_renamed_server(backend_graph, last):
    """The changelog's steps, from a graph where 0.5.0 merged the two tools."""

    def ingest(key: str) -> None:
        report = ingest_governance(
            Governance.model_validate(
                {
                    "agents": ["bot"],
                    "policies": [{"id": "no-go", "effect": "DENY"}],
                    "grants": [{"agent": "bot", "tool": key}],
                    "governed_tools": {key: ["no-go"]},
                }
            ),
            strict_drift=True,
        )
        assert report.warnings == []

    seed_merged_colon_key(last)
    ingest("a:::b")
    before = queries.check_access("bot", "a:::b")
    assert before["verdict"] == "DENY"
    assert (before["server"], before["tool"]) == {"a": ("a", ":b"), "a:": ("a:", "b")}[last]

    loader.load_crawl_result(CrawlResult(server_name="a", tools=[ToolRecord(name=":b")]))
    loader.load_crawl_result(CrawlResult(server_name="a2", tools=[ToolRecord(name="b")]))
    assert loader.retire_unlisted_servers({"a", "a2"}) == (["a:"], [])
    ingest("a2::b")

    assert queries.check_access("bot", "a2::b")["verdict"] == "DENY"
    assert queries.check_access("bot", "a:::b")["verdict"] == "NOT_GRANTED"
    assert {row["tool_key"]: row["servers"] for row in queries.catalog()["tools"]} == {
        "a2::b": ["a2"],
        "a:::b": ["a"],
    }


def test_removing_a_retired_servers_grant_keeps_it_off_the_other_tool(backend_graph):
    """The changelog's step for an entry whose tool is gone."""
    bot = {"agents": ["bot"]}
    seed_merged_colon_key("a:")
    report = ingest_governance(
        Governance.model_validate({**bot, "grants": [{"agent": "bot", "tool": "a:::b"}]})
    )
    assert report.warnings == []
    assert queries.check_access("bot", "a:::b")["verdict"] == "ALLOW"
    loader.retire_unlisted_servers({"a"})
    loader.load_crawl_result(CrawlResult(server_name="a", tools=[ToolRecord(name=":b")]))

    assert ingest_governance(Governance.model_validate(bot)).warnings == []

    assert queries.check_access("bot", "a:::b")["verdict"] == "NOT_GRANTED"
