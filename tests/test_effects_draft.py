"""`toolgraph effects draft` (ADR-0019).

The property under test: a tool known in part never looks like a known tool.
Expected rows are written out by hand, never computed by the code under test.
"""

from __future__ import annotations

import itertools
import json
import stat
import sys
from dataclasses import replace
from importlib.resources import files
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from tests._helpers import ROOT, flat_output
from toolgraph import cli, config
from toolgraph.crawler.client import crawl_server
from toolgraph.effects.draft import build_draft
from toolgraph.effects.effect_map import (
    UNCHECKED_MAP,
    Effect,
    EffectMap,
    PackageRecord,
    load_effect_map,
    map_lines,
)
from toolgraph.effects.evidence import drafted_coverage
from toolgraph.effects.manifest_text import HEADER, merge_rows
from toolgraph.effects.resources import (
    NO_EFFECT,
    effect_resource,
    governed_resources,
    reaches,
    read_target,
    server_places,
)
from toolgraph.graph import driver, loader, queries, selector
from toolgraph.manifest.ingest import dry_run_ingest, ingest_governance
from toolgraph.models import CrawlResult, DataAccess, Governance, ServerSpec, ToolRecord
from toolgraph.policy_impact import build_policy_impact
from toolgraph.uris import containment_identity_error, normalize_resource_uri

FIXTURE = ROOT / "tests" / "fixtures" / "effect-map.jsonl"
SECRET = "file:///private/secrets.env"
PINNED = ServerSpec(name="fs", command="npx", args=["-y", "@demo/server-files@1.2.3", "/tmp"])


def _effect(kind: str, target: str) -> Effect:
    return Effect(kind=kind, target=target, evidence="a.js:1", how="static")


def _governance(**fields) -> Governance:
    return Governance.model_validate(
        {
            "agents": ["bot"],
            "policies": [{"id": "no", "effect": "DENY"}, {"id": "yes", "effect": "ALLOW"}],
            "governed_by": {SECRET: ["no"]},
        }
        | fields
    )


def _demo(*tools: dict, version: str = "1.0.0", **fields) -> EffectMap:
    record = PackageRecord.model_validate(
        {"ecosystem": "npm", "package": "demo", "version": version, "status": "mapped"}
        | {"tools": list(tools)}
        | fields
    )
    return EffectMap("test", "sha256:0", {("npm", "demo"): {version: record}})


def _tool(*effects: Effect, name: str = "t", coverage: str = "complete", gaps=()) -> dict:
    return {
        "name": name,
        "coverage": coverage,
        "gaps": list(gaps),
        "effects": [e.model_dump() for e in effects],
    }


def _spec(pin: str = "demo@1.0.0", **fields) -> ServerSpec:
    return ServerSpec(**{"name": "s", "command": "npx", "args": ["-y", pin]} | fields)


def _edges(draft) -> list[tuple[str, str, str]]:
    return [(r.tool, r.mode, r.resource) for r in draft.rows]


# --- resources -------------------------------------------------------------


@pytest.mark.parametrize(
    "kind,target,uri",
    [
        ("file_read", "{path}", "file:///"),
        ("file_write", "~/.config/{name}.json", "file:///"),  # `name` may hold `..`
        ("file_read", "/etc/app.conf", "file:///etc/app.conf"),
        ("file_write", "~/.config/app.json", "file:///~/.config/app.json"),
        ("file_write", "$TMPDIR/out dir/x", "file:///$TMPDIR/out%20dir/x"),
        ("file_write", "data/db.json", "file:///$CWD/data/db.json"),
        ("file_write", "<configured>", "configured:///my%20server/file"),
        ("file_write", "<configured>/log/{path}", "file:///"),
        ("file_write", "<configured>/log/*", "configured:///my%20server/file"),
        # A `*` is a name the code makes up: the folder is known.
        ("file_write", "~/.app/logs/app-*.log", "file:///~/.app/logs"),
        ("file_write", "$TMPDIR/app-*", "file:///$TMPDIR"),
        ("file_read", "/*", "file:///"),
        ("file_read", "~/.app/node_modules/@demo/x/a.js", "file:///~/.app/node_modules"),
        ("net_read", "API.github.com", "https://api.github.com/"),
        ("net_read", "localhost:3000", "https://localhost:3000/"),
        ("net_write", "*", "net:///"),
        ("net_write", "*.example.com", "net:///*.example.com"),
        ("net_write", "127.0.0.1:3000", "https://localhost:3000/"),
        ("net_write", "[::1]", "https://localhost/"),
        ("net_write", "h.test/x", "net:///"),
        ("net_write", "<configured>", "configured:///my%20server/host"),
        ("db_read", "<configured>", "configured:///my%20server/database"),
        ("db_write", "*", "database:///"),
        ("exec", "git", "exec:///git"),
        ("exec", "*", "exec:///"),
        ("db_read", "~/.app/history.db", "file:///~/.app/history.db"),
        ("exec", "/bin/ls", "exec:///ls"),
        ("exec", "google chrome", "exec:///google%20chrome"),
        ("exec", "bash", "exec:///bash"),
        ("exec", "$session = 1", "exec:///"),
        ("env_read", "GITHUB_TOKEN", "configured:///my%20server/environment"),
        ("env_read", "*", "env:///"),
        # An identity toolgraph refuses falls back to the kind's root.
        ("file_read", "/data/token=abc", "file:///"),
    ],
)
def test_each_effect_has_one_resource(kind, target, uri):
    drafted = effect_resource(read_target(_effect(kind, target)), "my server")
    assert drafted == uri
    assert normalize_resource_uri(uri) == uri
    assert containment_identity_error(uri) is None


@pytest.mark.parametrize(
    "kind,target,uri",
    [
        ("exec", "bash", "exec:///"),  # its arguments are commands
        ("exec", "git", "exec:///git"),
        ("file_write", "~/.app/*.log", "file:///"),
        ("net_write", "*.example.com", "net:///"),
    ],
)
def test_a_parameter_widens_a_pattern_and_an_interpreter(kind, target, uri):
    effect = _effect(kind, target).model_copy(update={"param": "p"})
    assert effect_resource(read_target(effect), "s") == uri


def test_a_scoped_server_name_makes_a_valid_identity():
    uri = effect_resource(read_target(_effect("db_read", "<configured>")), "@demo/db")
    assert uri == "configured:///~demo%2Fdb/database"
    assert containment_identity_error(uri) is None


def test_the_no_effect_resource_passes_the_identity_rule():
    assert containment_identity_error(NO_EFFECT) is None


_PLACES = ServerSpec(
    name="s",
    command="x",
    args=["--root=/srv/app", "~/notes", "https://db.corp.test/x"],
    env={"DB": "postgres://u:p@db.corp.test/prod"},
    cwd="/work/repo",
)


@pytest.mark.parametrize(
    "kind,target,governed,expected",
    [
        ("file_read", "{path}", SECRET, True),
        ("file_read", "{path}", "sqlite:///data/a.db", True),
        ("file_read", "{path}", "https://h.test/", False),
        ("file_read", "/private/secrets.env", SECRET, True),
        ("file_read", "/private/../private/SECRETS.env", SECRET, True),
        ("file_read", "/private", SECRET, True),  # a directory that holds it
        ("file_read", "/private/secrets.env", "file:///private/", True),  # held by it
        ("file_read", "/priv", SECRET, False),  # whole segments only
        ("file_read", "~/.ssh/id", "file:///home/me/.ssh/id", True),
        ("file_read", "~/.ssh/id", "file:///home/me", True),
        ("file_read", "~/.ssh/id", SECRET, False),
        ("file_read", "~/../x", SECRET, True),
        ("file_read", "~/.app/logs/*.log", "file:///home/me/.app/logs/a.log", True),
        ("file_read", "~/.app/logs/*.log", "file:///home/me/.app/logs/a.db", False),
        ("file_read", "~/.app/logs/*.log", SECRET, False),
        ("file_read", "~/.app/logs/*.log", "file:///data/home/me/.app", True),
        ("file_read", "~/*", "file:///Users/me/.ssh/id", True),
        ("file_read", "~/*", SECRET, False),
        ("file_write", "$TMPDIR/app-*", "file:///tmp/app-1", True),
        ("file_write", "$TMPDIR/*", "file:///var/folders/a/b/T/x", True),
        ("file_write", "$TMPDIR/*", "file:///tmp/a/b", True),
        ("file_write", "$TMPDIR/*", "file:///home/me/a", False),
        ("file_read", "$OTHER/*", SECRET, True),  # a folder nothing is known about
        ("file_read", "$CWD/*", "file:///work/repo/a/b", True),
        ("file_read", "$CWD/*", SECRET, False),
        ("file_read", "$CWD/.env", "file:///work/repo/.env", True),
        ("file_read", "$CWD/.env", "file:///other/.env", False),
        ("file_write", "/x", "file:///", True),
        ("file_write", "<configured>", "file:///srv/app/.env", True),
        ("file_write", "<configured>", "file:///home/me/notes/a", True),
        ("file_write", "<configured>", SECRET, False),
        ("net_read", "api.github.com", "https://api.github.com/repos/x", True),
        ("net_read", "api.github.com", "http://API.GITHUB.com/", True),
        ("net_read", "api.github.com", "https://github.com/", False),
        ("net_read", "api.github.com", "net:///", True),
        ("net_read", "*.github.com", "https://api.github.com/", True),
        ("net_read", "*.github.com", "https://github.com/", True),
        ("net_read", "*.github.com", "https://notgithub.com/", False),
        ("net_read", "localhost:80", "http://127.0.0.1:8080/x", True),
        ("net_read", "ec2.amazonaws.com", "https://ec2.eu-west-1.amazonaws.com/", True),
        (
            "net_read",
            "api.pricing.amazonaws.com",
            "https://api.pricing.us-east-1.amazonaws.com/",
            True,
        ),
        ("net_read", "ec2.amazonaws.com", "https://ec2.eu-west-1.api.aws/", True),
        ("net_read", "ec2.amazonaws.com", "https://ec2-fips.us-gov-west-1.amazonaws.com/", True),
        ("net_read", "s3.amazonaws.com", "https://payroll.s3.eu-west-1.amazonaws.com/x", True),
        ("net_read", "s3.amazonaws.com", "https://s3-us-west-2.amazonaws.com/", True),
        ("net_read", "sqs.us-west-2.amazonaws.com", "https://sqs.amazonaws.com/", True),
        ("net_read", "sqs.us-west-2.amazonaws.com", "https://sqs.eu-west-1.amazonaws.com/", False),
        ("net_read", "ec2.amazonaws.com", "https://iam.amazonaws.com/", False),
        (
            "net_read",
            "cache.s3.amazonaws.com",
            "https://payroll.s3.eu-west-1.amazonaws.com/",
            False,
        ),
        ("net_read", "ec2.amazonaws.com", "https://ec2.eu-west-1.amazonaws.com.test/", False),
        ("net_write", "*", "https://h.test/?q=1", True),
        ("net_write", "*", SECRET, False),
        ("net_write", "<configured>", "https://db.corp.test/", True),
        ("net_write", "<configured>", "https://h.test/", False),
        ("db_read", "<configured>", "postgres://any.test/db", True),
        ("db_read", "<configured>", "file:///srv/app/a.db", True),
        ("db_read", "<configured>", "file:///data/a.db", False),
        ("db_read", "*", "file:///data/a.db", True),
        ("db_read", "~/.app/a.db", "file:///home/me/.app/a.db", True),
        ("db_read", "~/.app/a.db", "postgres://h.test/db", False),
        ("exec", "*", "urn:payroll", True),
        ("exec", "*", "ledger", True),
        ("exec", "git", "file:///srv/app/.env", True),
        ("exec", "git", "file:///work/repo/.env", True),
        ("exec", "git", SECRET, False),
        ("exec", "git", "exec:///git", True),
        ("exec", "git", "exec:///curl", False),
        ("env_read", "A", "env:///A", True),
        ("env_read", "A", "env:///B", False),
        ("env_read", "*", "env:///B", True),
    ],
)
def test_which_governed_resource_an_effect_reaches(kind, target, governed, expected):
    resources = governed_resources(
        _governance(governed_by={}, governed_resources={governed: ["no"]})
    )
    (resource,) = resources.resources
    assert reaches(read_target(_effect(kind, target)), resource, server_places(_PLACES)) is expected


def test_governed_resources_include_what_a_governed_one_contains():
    governance = _governance(
        governed_by={"urn:payroll": ["no"], "file:///open": ["yes"], "fs::read_file": ["no"]},
        resource_containment=[
            {"parent": "urn:payroll", "child": "file:///pay"},
            {"parent": "file:///pay", "child": "file:///pay/2026"},
            {"parent": "file:///other", "child": "file:///other/a"},
        ],
    )
    found = {r.uri: r.deny for r in governed_resources(governance).resources}
    assert found == {
        "urn:payroll": True,
        "file:///pay": True,
        "file:///pay/2026": True,
        "file:///open": False,
    }


# --- rows ------------------------------------------------------------------


def test_the_rows_of_the_fixture_server():
    effect_map = load_effect_map(FIXTURE, {("npm", "@demo/server-files")})
    draft = build_draft([PINNED], _governance(), effect_map, None)
    rows = [
        (r.tool, r.mode, r.resource, r.provenance.confidence, r.provenance.evidence)
        for r in draft.rows
    ]
    package = "npm:@demo/server-files@1.2.3"
    assert rows == [
        (
            "fs::read_file",
            "READS",
            "file:///",
            "high",
            f"{package} dist/index.js:74 (file_read) [effects draft: complete]",
        ),
        (
            "fs::read_file",
            "READS",
            SECRET,
            "medium",
            f"{package} dist/index.js:74 (file_read; could reach this resource) "
            "[effects draft: complete]",
        ),
        (
            "fs::write_file",
            "WRITES",
            SECRET,
            "low",
            f"{package} dist/index.js:90 (file_write; could reach this resource) "
            "[effects draft: partial]",
        ),
        (
            "fs::add_numbers",
            "READS",
            "effect:///none",
            "medium",
            f"{package} no outside effect found [effects draft: complete]",
        ),
        (
            "fs::count_calls",
            "READS",
            "effect:///none",
            "medium",
            f"{package} no outside effect found [effects draft: complete]",
        ),
    ]
    assert {r.provenance.source for r in draft.rows} == {"inferred"}


def test_a_chosen_command_reaches_every_governed_resource():
    governance = _governance(governed_by={SECRET: ["no"], "urn:a": ["yes"]})
    draft = build_draft([_spec()], governance, _demo(_tool(_effect("exec", "*"))), None)
    assert _edges(draft) == [
        ("s::t", "WRITES", "exec:///"),
        ("s::t", "WRITES", SECRET),
        ("s::t", "WRITES", "urn:a"),
    ]


def test_two_effects_on_one_edge_make_one_row():
    effects = [
        _effect("net_read", "h.test").model_copy(update={"evidence": f"a:{i}"}) for i in range(5)
    ]
    (row,) = build_draft([_spec()], _governance(), _demo(_tool(*effects)), None).rows
    assert row.provenance.evidence == (
        "npm:demo@1.0.0 a:0, a:1, a:2 and 2 more (net_read) [effects draft: complete]"
    )


FULL = _tool(_effect("net_read", "h.test"), _effect("file_read", "{path}"))
NEW_KIND = FULL | {"effects": [*FULL["effects"], _effect("print", "*").model_dump()]}
# Every way a tool can fall short of "exactly this code, wholly known".
SHORT_OF_COMPLETE = {
    "partial": (_spec(), _demo(FULL | {"coverage": "partial", "gaps": ["x"]})),
    "unknown": (_spec(), _demo(FULL | {"coverage": "unknown"})),
    "gap in a complete tool": (_spec(), _demo(FULL | {"gaps": ["x"]})),
    "unknown kind": (_spec(), _demo(NEW_KIND)),
    "unknown record": (_spec(), _demo(FULL, status="unknown", reason="minified")),
    # The unchecked tier, even should its file call the tool complete.
    "unchecked": (_spec(), replace(_demo(FULL), unchecked=frozenset({("npm", "demo")}))),
    "unpinned": (_spec("demo"), _demo(FULL)),
    "tag": (_spec("demo@latest"), _demo(FULL)),
    "other version": (_spec("demo@1.0.1"), _demo(FULL)),
    "code from the environment": (_spec(env={"NODE_OPTIONS": "-r x"}), _demo(FULL)),
    "other command": (_spec(args=["-p", "demo@1.0.0", "other"]), _demo(FULL)),
}  # fmt: skip


@pytest.mark.parametrize("why", SHORT_OF_COMPLETE)
def test_a_tool_not_wholly_known_gets_only_rows_with_a_deny_behind_them(why):
    spec, effect_map = SHORT_OF_COMPLETE[why]
    governance = _governance(governed_by={SECRET: ["no"], "file:///open": ["yes"]})
    draft = build_draft([spec], governance, effect_map, None)
    assert _edges(draft) == [("s::t", "READS", SECRET)]
    assert draft.rows[0].provenance.confidence == "low"
    (tool,) = draft.report["servers"][0]["tools"]
    assert tool["outcome"] == "drafted_deny_only"
    assert tool["why_not_complete"]
    assert [e["resource"] for e in tool["effects"]][:2] == ["https://h.test/", "file:///"]

    ungoverned = build_draft([spec], _governance(governed_by={}), effect_map, None)
    assert ungoverned.rows == []
    assert ungoverned.report["servers"][0]["tools"][0]["outcome"] == "left_unmapped"


def test_what_no_reader_checked_says_so_everywhere():
    spec, effect_map = SHORT_OF_COMPLETE["unchecked"]
    draft = build_draft([spec], _governance(), effect_map, None)
    (row,) = draft.rows
    assert row.provenance.confidence == "low"
    assert row.provenance.evidence == (
        "npm:demo@1.0.0 a.js:1 (file_read; could reach this resource; "
        "not checked by a reader yet) [effects draft: partial]"
    )
    (server,) = draft.report["servers"]
    assert server["map_tier"] == "unchecked"
    assert server["reason"] == "not checked by a reader yet"

    # Pinning cannot make such a tool known, so it is not offered as a cure.
    (server,) = build_draft([_spec("demo")], _governance(), effect_map, None).report["servers"]
    assert server["pin"] is None
    assert server["reason"] == (
        "servers.yaml does not pin one exact version; not checked by a reader yet"
    )
    # A tool without a known effect is not called effect-free.
    pure = replace(_demo(_tool()), unchecked=effect_map.unchecked)
    assert build_draft([spec], _governance(), pure, None).rows == []


def test_a_partly_known_tool_with_no_known_effect_is_not_called_effect_free():
    draft = build_draft(
        [_spec()], _governance(), _demo(_tool(coverage="partial", gaps=["x"])), None
    )
    assert draft.rows == []


def test_the_report_names_the_newest_version_to_pin():
    effect_map = load_effect_map(FIXTURE, {("npm", "@demo/server-files")})
    spec = PINNED.model_copy(update={"args": ["-y", "@demo/server-files"]})
    (server,) = build_draft([spec], _governance(), effect_map, None).report["servers"]
    assert server["version_match"] == "unpinned"
    assert server["pin"] == "@demo/server-files@1.10.0"
    python = ServerSpec(name="web", command="uvx", args=["demo-mcp-web"])
    effect_map = load_effect_map(FIXTURE, {("pypi", "demo-mcp-web")})
    (server,) = build_draft([python], _governance(), effect_map, None).report["servers"]
    assert server["pin"] == "demo-mcp-web==0.4.0"


def test_tool_names_are_checked_against_the_crawl():
    effect_map = _demo(FULL, _tool(name="gone"))
    draft = build_draft([_spec()], _governance(), effect_map, {"s": frozenset({"t", "new"})})
    assert {row.tool for row in draft.rows} == {"s::t"}
    tools = {t["tool"]: t["outcome"] for t in draft.report["servers"][0]["tools"]}
    assert tools == {"t": "drafted", "gone": "not_exposed", "new": "left_unmapped"}


def test_a_server_without_a_name_gets_no_rows():
    draft = build_draft([_spec(name=None)], _governance(), _demo(FULL), None)
    assert draft.rows == []
    assert "no name:" in draft.report["servers"][0]["reason"]


def test_a_deny_no_effect_kind_stands_for_is_reported():
    governance = _governance(governed_by={"urn:payroll": ["no"], "urn:open": ["yes"]})
    report = build_draft([_spec()], governance, _demo(FULL), None).report
    assert report["deny_not_matched"] == ["urn:payroll"]


def test_files_in_a_folder_the_tool_also_uses_share_its_row():
    effects = [
        _effect("file_write", "~/.app"),
        _effect("file_write", "~/.app/token"),
        _effect("file_write", "~/.app/logs/*.log"),
        _effect("file_write", "~/.apple"),
        _effect("file_read", "~/.app/token"),
        _effect("file_write", "~/.app/keys/id"),
    ]
    governance = _governance(governed_by={"file:///~/.app/keys/id": ["no"]})
    draft = build_draft([_spec()], governance, _demo(_tool(*effects)), None)
    assert _edges(draft) == [
        ("s::t", "READS", "file:///~/.app/token"),
        ("s::t", "WRITES", "file:///~/.app"),
        ("s::t", "WRITES", "file:///~/.app/keys/id"),
        ("s::t", "WRITES", "file:///~/.apple"),
    ]


def test_variables_share_a_row_and_a_governed_one_has_its_own():
    effects = [_effect("env_read", name) for name in ("HOME", "API_KEY", "DEBUG")]
    governance = _governance(governed_by={"env:///API_KEY": ["no"]})
    draft = build_draft([_spec()], governance, _demo(_tool(*effects)), None)
    assert _edges(draft) == [
        ("s::t", "READS", "configured:///s/environment"),
        ("s::t", "READS", "env:///API_KEY"),
    ]
    assert "could reach" not in draft.rows[1].provenance.evidence


def test_a_working_folder_nothing_names_is_pointed_out():
    tools = _demo(_tool(_effect("file_read", "$CWD/*")))
    (server,) = build_draft([_spec()], _governance(), tools, None).report["servers"]
    assert "cwd: narrows this down" in server["tools"][0]["checks"][0]
    draft = build_draft([_spec(cwd="/work")], _governance(), tools, None)
    assert draft.report["servers"][0]["tools"][0]["checks"] == []
    assert _edges(draft) == [("s::t", "READS", "file:///$CWD")]


def test_startup_effects_are_shown_and_never_drafted():
    effect_map = _demo(FULL, startup=[_effect("file_read", "/private").model_dump()])
    (server,) = build_draft([_spec()], _governance(), effect_map, None).report["servers"]
    assert [e["could_reach_deny"] for e in server["startup"]] == [[SECRET]]


# --- the user's own rows ---------------------------------------------------


def test_the_users_rows_win(backend_graph):
    mine = [
        # The same edge as a drafted one, under the qualified and the bare name.
        {"tool": "s::t", "resource": "file:///", "mode": "READS"},
        {"tool": "t", "resource": SECRET, "mode": "READS", "provenance": {"evidence": "mine"}},
    ]
    governance = _governance(data_access=mine, grants=[{"agent": "bot", "tool": "t"}])
    draft = build_draft([_spec()], governance, _demo(FULL), None)
    assert _edges(draft) == [("s::t", "READS", SECRET), ("s::t", "READS", "https://h.test/")]
    _, merged, _ = merge_rows(
        yaml.safe_dump(governance.model_dump()), governance, draft.rows, set()
    )
    assert merged.data_access[-2:] == governance.data_access
    loader.load_crawl_result(CrawlResult(server_name="s", tools=[ToolRecord(name="t")]))
    assert ingest_governance(merged).applied
    with driver.session() as s:
        evidence = {
            r["uri"]: (r["source"], r["evidence"])
            for r in s.run(
                "MATCH (:Tool)-[e:READS]->(r:Resource) "
                "RETURN r.uri AS uri, e.source AS source, e.evidence AS evidence"
            )
        }
    assert evidence["file:///"] == ("operator_asserted", None)
    assert evidence[SECRET] == ("operator_asserted", "mine")
    assert evidence["https://h.test/"][0] == "inferred"


@pytest.mark.parametrize("ref", ["s::t", "t"])
def test_a_tool_the_user_mapped_is_not_called_effect_free(ref):
    governance = _governance(data_access=[{"tool": ref, "resource": "urn:x", "mode": "READS"}])
    draft = build_draft([_spec()], governance, _demo(_tool()), None)
    assert draft.rows == []
    assert draft.report["servers"][0]["tools"][0]["outcome"] == "your_rows"


def test_a_new_draft_replaces_the_old_one_and_only_that():
    first = build_draft([_spec()], _governance(), _demo(FULL), None)
    taken_over = first.rows[0].model_copy(
        update={
            "provenance": first.rows[0].provenance.model_copy(
                update={"source": "operator_asserted"}
            )
        }
    )
    elsewhere = first.rows[0].model_copy(update={"tool": "other::t"})
    governance = _governance()
    governance.data_access = [taken_over, *first.rows[1:], elsewhere]
    # The server moved to a version the map does not have.
    second = build_draft([_spec("demo@2.0.0")], governance, _demo(FULL), None)
    assert second.dropped == {1, 2}
    assert _edges(second) == [("s::t", "READS", SECRET)]


# --- the file --------------------------------------------------------------

ROW = DataAccess.model_validate(
    {
        "tool": "s::t",
        "resource": "file:///a",
        "mode": "READS",
        "provenance": {"source": "inferred", "confidence": "low", "evidence": 'x "y" \\ é\u2028'},
    }
)
MINE = "{tool: a, resource: 'urn:x', mode: READS}"


@pytest.mark.parametrize(
    "text,kept",
    [
        ("# note\nagents: [a]  # why\n", True),
        ("agents: [a]", True),
        ("", True),
        ("# only a note\n", True),
        (f"data_access:\n# about mine\n- {MINE}\nagents: [a]\n", True),
        (f"agents: [a]\ndata_access:\n    - {MINE}  # mine\n\n# after\npolicies: []\n", True),
        ("data_access: []  # none yet\nagents: [a]\n", True),
        ("agents: [a]\r\ndata_access: []\r\n", True),
        ("---\nagents: [a]\n", True),
        ("  agents: [a]\n", True),
        # Layouts the edit does not handle are written afresh.
        ("{agents: [a]}\n", False),
        (f"data_access: [{MINE}]\n", False),
        ("agents: [a]\n...\n", False),
    ],
)
def test_rows_are_added_to_the_users_text(text, kept):
    governance = Governance.model_validate(yaml.safe_load(text) or {})
    payload, merged, layout_kept = merge_rows(text, governance, [ROW], set())
    assert layout_kept is kept
    written = Governance.model_validate(yaml.safe_load(payload))
    assert written == merged
    assert written.data_access == [ROW, *governance.data_access]
    assert written.agents == governance.agents
    if kept:
        for comment in ("# note", "# why", "# about mine", "# mine", "# after", "# none yet"):
            assert payload.count(comment.encode()) == text.count(comment)
        # Drafting again on the result changes nothing.
        again, _, _ = merge_rows(payload.decode(), written, [ROW], {0})
        assert again == payload


def test_old_drafts_leave_the_text_without_a_trace():
    text = f"data_access:\n  - {MINE}\n  # after mine\nagents: [a]\n"
    governance = Governance.model_validate(yaml.safe_load(text))
    drafted, merged, _ = merge_rows(text, governance, [ROW, ROW], set())
    assert HEADER.encode() in drafted
    removed, _, kept = merge_rows(drafted.decode(), merged, [], {0, 1})
    assert (removed.decode(), kept) == (text, True)
    only, merged, _ = merge_rows("agents: [a]\n", Governance(agents=["a"]), [ROW], set())
    removed, _, kept = merge_rows(only.decode(), merged, [], {0})
    assert (removed.decode(), kept) == ("agents: [a]\ndata_access: []\n", True)


# --- safety, on a graph ----------------------------------------------------


def _load(names=("t",)):
    loader.load_crawl_result(
        CrawlResult(server_name="s", tools=[ToolRecord(name=name) for name in names])
    )


EXCEPTIONS = {
    "none": [],
    "any resource": [{"agent": "bot", "tool": "s::t", "policy": "no"}],
    "this resource": [{"agent": "bot", "tool": "s::t", "policy": "no", "resource": SECRET}],
}


@pytest.mark.parametrize("exception", EXCEPTIONS)
@pytest.mark.parametrize("inherited", [False, True], ids=["direct", "inherited"])
def test_no_profile_admits_a_partly_known_tool_it_would_have_rejected(
    backend_graph, exception, inherited
):
    _load()
    by = {"urn:vault" if inherited else SECRET: ["no"], "file:///open": ["yes"]}
    containment = [{"parent": "urn:vault", "child": SECRET}] if inherited else []
    governance = _governance(
        grants=[{"agent": "bot", "tool": "s::t"}],
        governed_by=by,
        resource_containment=containment,
        expected_exceptions=EXCEPTIONS[exception],
    )
    bare = governance.model_copy(update={"expected_exceptions": []})
    assert ingest_governance(bare).applied
    before = {p: selector.eligible_tools("bot", ["s::t"], p)["eligible"] for p in selector.PROFILES}
    assert before == {"strict": [], "review": ["s::t"], "explore": ["s::t"]}

    for spec, effect_map in SHORT_OF_COMPLETE.values():
        rows = build_draft([spec], governance, effect_map, None).rows
        merged = governance.model_copy(update={"data_access": rows})
        report = ingest_governance(merged)
        assert report.warnings == []
        after = {
            p: selector.eligible_tools("bot", ["s::t"], p)["rejected"] for p in selector.PROFILES
        }
        # strict still rejects it, now for the DENY; review rejects it unless
        # the operator declared the exception; explore never reads a DENY.
        excepted = exception != "none"
        reason = "DENY_GOVERNED" if excepted else "DENY_VIOLATION"
        assert [r["reason"] for r in after["strict"]] == [reason]
        assert [r["reason"] for r in after["review"]] == ([] if excepted else [reason])
        assert after["explore"] == []


def test_a_partial_row_cannot_outlive_its_deny(backend_graph):
    _load()
    spec, effect_map = SHORT_OF_COMPLETE["partial"]
    governance = _governance(grants=[{"agent": "bot", "tool": "s::t"}])
    rows = build_draft([spec], governance, effect_map, None).rows
    drafted = governance.model_copy(update={"data_access": rows})
    assert ingest_governance(drafted).applied

    # The operator drops the DENY, or turns it into an ALLOW, and keeps the row.
    for change in ({"governed_by": {}}, {"governed_by": {SECRET: ["yes"]}}):
        edited = drafted.model_copy(update=change)
        for warnings in (dry_run_ingest(edited).warnings, ingest_governance(edited).warnings):
            assert len(warnings) == 1
            assert "none leads to a DENY policy any more" in warnings[0]
        with pytest.raises(ValueError):
            build_policy_impact(edited, agent="bot", candidates=["s::t"], profile="strict")
        assert selector.eligible_tools("bot", ["s::t"])["eligible"] == []

    # A DENY on the tool, or a row the operator answers for, is enough.
    own = DataAccess(tool="t", resource="urn:mine", mode="READS")
    for change in (
        {"governed_by": {}, "governed_tools": {"t": ["no"]}},
        {"governed_by": {}, "data_access": [*rows, own]},
        {"governed_by": {}, "data_access": [*rows, own.model_copy(update={"resource": SECRET})]},
    ):
        assert ingest_governance(drafted.model_copy(update=change)).warnings == []


def test_a_wholly_known_tool_is_decided_by_policy_alone(backend_graph):
    names = ["quiet", "reader", "pure"]
    _load(names)
    effect_map = _demo(
        _tool(_effect("net_read", "h.test"), name="quiet"),
        _tool(_effect("file_read", "{path}"), name="reader"),
        _tool(name="pure"),
    )
    governance = _governance(grants=[{"agent": "bot", "tool": f"s::{n}"} for n in names])
    rows = build_draft([_spec()], governance, effect_map, None).rows
    assert ingest_governance(governance.model_copy(update={"data_access": rows})).applied
    result = selector.eligible_tools("bot", [f"s::{n}" for n in names])
    assert result["eligible"] == ["s::quiet", "s::pure"]
    assert [(r["tool_key"], r["reason"]) for r in result["rejected"]] == [
        ("s::reader", "DENY_VIOLATION")
    ]
    assert queries.unmapped_tools() == []


# --- the command -----------------------------------------------------------


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project directory with no graph configured."""
    for name in ("TOOLGRAPH_BACKEND", "TOOLGRAPH_DB_PATH", "TOOLGRAPH_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "_explicit_config_path", None)
    monkeypatch.delitem(vars(config), "settings", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "servers.yaml").write_text(
        yaml.safe_dump({"servers": [PINNED.model_dump(exclude_defaults=True)]}), encoding="utf-8"
    )
    (tmp_path / "governance.yaml").write_text(
        "# reviewed by ops\n"
        "agents: [bot]\n"
        "policies:\n  - {id: secrets-deny, effect: DENY}\n"
        "grants:\n"
        "  - {agent: bot, tool: read_file}\n"
        "  - {agent: bot, tool: write_file}\n"
        f'governed_by:\n  "{SECRET}": [secrets-deny]\n',
        encoding="utf-8",
    )
    yield tmp_path
    driver.close_driver()


def _invoke(*args: str):
    return CliRunner().invoke(cli.app, list(args))


def _draft(*args: str):
    return _invoke("effects", "draft", "--map", str(FIXTURE), "--output", "out.yaml", *args)


async def test_a_deny_is_found_with_a_file_and_line_and_no_typed_row(project):
    """End to end on Ladybug: crawl a real server, draft, ingest, ask."""
    sample = str(ROOT / "tests" / "fixtures" / "sample_server.py")
    crawled = await crawl_server(ServerSpec(name="fs", command=sys.executable, args=[sample]))
    assert _invoke("init").exit_code == 0
    loader.load_crawl_result(crawled)
    assert "data_access" not in (project / "governance.yaml").read_text(encoding="utf-8")

    unsafe = _invoke("unsafe-tools", "bot")
    assert "secrets" not in unsafe.stdout
    drafted = _draft("--json")
    assert drafted.exit_code == 0, drafted.output
    report = json.loads(drafted.stdout)
    assert report["names"] == {"checked": True, "source": "crawled graph"}
    assert {t["tool"]: t["outcome"] for t in report["servers"][0]["tools"]} == {
        "read_file": "drafted",
        "write_file": "drafted_deny_only",
        "add_numbers": "not_exposed",
        "count_calls": "not_exposed",
    }
    # The draft itself changed nothing.
    assert _invoke("unsafe-tools", "bot").stdout == unsafe.stdout

    assert _invoke("ingest-manifest", "--governance", "out.yaml").exit_code == 0
    rows = json.loads(_invoke("unsafe-tools", "bot").stdout)
    assert [
        (
            r["tool_key"],
            r["resource"],
            r["policy"],
            r["classification"],
            r["provenance"]["evidence"],
        )
        for r in rows
    ] == [
        (
            f"fs::{tool}",
            SECRET,
            "secrets-deny",
            "violation",
            f"npm:@demo/server-files@1.2.3 dist/index.js:{line} ({kind}; could reach this "
            f"resource) [effects draft: {coverage}]",
        )
        for tool, line, kind, coverage in (
            ("read_file", 74, "file_read", "complete"),
            ("write_file", 90, "file_write", "partial"),
        )
    ]
    eligible = json.loads(_invoke("eligible-tools", "bot", "read_file", "write_file").stdout)
    assert eligible["eligible"] == []


def test_the_report_for_a_person(project):
    result = _draft()
    assert result.exit_code == 0, result.output
    text = result.stdout
    package = "npm:@demo/server-files@1.2.3"
    assert "  tool names: not checked (no graph backend is configured)\n" in text
    assert (
        f"\nfs: {package}\n"
        "  4 tool(s), 3 fully known, 5 row(s)\n"
        f"  DENY {SECRET} <- 2 tool(s): read_file, write_file\n"
        f"      read_file: {package} dist/index.js:74 (file_read; could reach this resource) "
        "[effects draft: complete]\n"
        "  other resources (tools):\n"
        "      READS effect:///none (2)\n"
        "      READS file:/// (1)\n"
        "  partly known, only rows that lead to a DENY:\n"
        "      write_file\n"
        "          why: a dynamic import was not followed\n"
        "          known effects: file_write {path}\n"
        "  1 other effect(s) at startup, not drafted\n"
    ) in text
    assert "Nothing is in effect yet." in text
    assert not (project / ".toolgraph").exists()

    out = project / "out.yaml"
    assert out.read_text(encoding="utf-8").startswith("# reviewed by ops\n")
    if sys.platform != "win32":
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
    first = out.read_bytes()
    assert _invoke(
        *("effects", "draft", "--governance", "out.yaml", "--map", str(FIXTURE), "-o", "two.yaml")
    ).exit_code == 0  # fmt: skip
    assert (project / "two.yaml").read_bytes() == first


def test_a_long_report_stays_short(project):
    names = [f"t{i:03}" for i in range(300)]
    tools = [_tool(_effect("file_read", "{path}"), name=n) for n in names]
    record = {"ecosystem": "npm", "package": "demo", "version": "1.0.0", "status": "mapped"}
    (project / "map.jsonl").write_text(json.dumps(record | {"tools": tools}), encoding="utf-8")
    spec = _spec().model_dump(exclude_defaults=True)
    (project / "servers.yaml").write_text(yaml.safe_dump({"servers": [spec]}), encoding="utf-8")
    result = _invoke("effects", "draft", "--map", "map.jsonl", "--output", "out.yaml")
    assert result.exit_code == 0, result.output
    assert f"  DENY {SECRET} <- 300 tool(s): t000, t001, t002" in result.stdout
    assert " … 292 more\n" in result.stdout
    assert len(result.stdout.splitlines()) < 30
    drafted = (project / "out.yaml").read_text(encoding="utf-8")
    assert sum(line.startswith("  - {tool: ") for line in drafted.splitlines()) == 600


def test_a_server_from_the_unchecked_map_in_a_report(project):
    data = files("toolgraph.effects").joinpath("data", UNCHECKED_MAP)
    with data.open("rb") as handle:
        record = next(
            record
            for record in map(json.loads, map_lines(handle))
            if any(e["target"] == "{path}" for t in record["tools"] for e in t["effects"])
        )
    spec = {"name": "some", "command": "npx"}
    spec["args"] = ["-y", f"{record['package']}@{record['version']}"]
    (project / "servers.yaml").write_text(yaml.safe_dump({"servers": [spec]}), encoding="utf-8")
    result = _invoke("effects", "draft", "--output", "out.yaml")
    assert result.exit_code == 0, result.output
    assert "  from the unchecked map: a program read this package's code" in result.stdout
    assert " 0 of " in result.stdout.replace("\n", " ")
    rows = yaml.safe_load((project / "out.yaml").read_text(encoding="utf-8"))["data_access"]
    assert rows
    for row in rows:
        assert row["resource"] == SECRET
        assert row["provenance"]["confidence"] == "low"
        assert (
            "not checked by a reader yet) [effects draft: partial]" in row["provenance"]["evidence"]
        )

    # A map of the operator's own replaces both bundled ones.
    own = json.loads(_draft("--json").stdout)
    assert own["servers"][0]["version_match"] == "none"
    assert own["map"]["unchecked_digest"] is None


def test_the_bundled_map_is_the_default(project):
    result = _invoke("effects", "draft", "--output", "out.yaml", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["map"]["source"] == "bundled"


def test_an_unreadable_graph_does_not_stop_a_draft(project, monkeypatch):
    monkeypatch.setenv("TOOLGRAPH_BACKEND", "ladybug")
    names = json.loads(_draft("--json").stdout)["names"]
    assert names["checked"] is False
    assert not (project / ".toolgraph").exists()
    assert (
        "--no-check-names"
        in json.loads(_draft("--json", "--no-check-names").stdout)["names"]["source"]
    )


@pytest.mark.parametrize("name", ["governance.yaml", "servers.yaml"])
def test_an_input_is_never_overwritten(project, name):
    before = (project / name).read_bytes()
    result = _invoke("effects", "draft", "--output", f"./{name}")
    assert (result.exit_code, result.stderr) == (
        1,
        "ERROR: --output must not overwrite an input file\n",
    )
    assert (project / name).read_bytes() == before


@pytest.mark.parametrize(
    "name,text,message",
    [
        ("governance.yaml", "agents: hunter2\n", "agents"),
        ("servers.yaml", "servers: hunter2\n", "servers"),
        (
            "servers.yaml",
            "servers: [{name: a, command: x}, {name: a, command: y}]",
            "gives one name to more than one server",
        ),
    ],
)
def test_a_bad_input_is_one_error_line(project, name, text, message):
    (project / name).write_text(text, encoding="utf-8")
    result = _draft()
    assert result.exit_code == 1
    assert message in result.stderr
    assert "hunter2" not in result.output
    assert not (project / "out.yaml").exists()


def test_an_output_is_required(project):
    result = _invoke("effects", "draft")
    assert result.exit_code == 2
    assert "Missing option '--output'" in flat_output(result.stderr)


def test_secrets_in_servers_yaml_are_not_shown(project):
    spec = PINNED.model_dump(exclude_defaults=True) | {"env": {"API_KEY": "hunter2"}}
    spec["args"] = [*spec["args"], "--token", "hunter3"]
    (project / "servers.yaml").write_text(yaml.safe_dump({"servers": [spec]}), encoding="utf-8")
    for flags in ((), ("--json",)):
        result = _draft(*flags)
        assert result.exit_code == 0
        assert "hunter" not in result.output
    assert "hunter" not in Path("out.yaml").read_text(encoding="utf-8")


def test_the_mark_belongs_to_inferred_rows_only():
    marked = "npm:demo@1.0.0 a.js:1 (file_read) [effects draft: partial]"
    assert drafted_coverage("inferred", marked) == "partial"
    assert drafted_coverage("operator_asserted", marked) is None
    assert drafted_coverage("inferred", f"{marked} checked by hand") is None
    assert drafted_coverage("inferred", None) is None


def test_every_target_shape_makes_a_manifest_that_ingests():
    kinds = ("file_read", "file_write", "net_read", "net_write", "db_read", "db_write", "exec")
    targets = (
        "{path}",
        "*",
        "<configured>",
        "/a b",
        "x.test",
        "a\nb",
        "é",
        "",
        "http://u:p@h/",
        "~",
    )
    for kind, target in itertools.product((*kinds, "env_read"), targets):
        rows = build_draft([_spec()], _governance(), _demo(_tool(_effect(kind, target))), None).rows
        assert rows, (kind, target)
        for row in rows:
            assert containment_identity_error(row.resource) is None
