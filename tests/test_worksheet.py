"""`toolgraph worksheet` (#157): the crawled catalog and the authored coverage on it.

Expected documents and rows are written out here by hand. The command's fixed
text is repeated rather than imported, so a changed sentence fails a test.
"""

from __future__ import annotations

import itertools
import re
import sys
import unicodedata
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

import toolgraph
from toolgraph import cli
from toolgraph.crawler.client import crawl_server
from toolgraph.graph import driver, loader, queries
from toolgraph.graph.driver import BackendUnavailableError
from toolgraph.manifest.ingest import governance_counts, ingest_governance
from toolgraph.manifest.parser import load_governance
from toolgraph.models import CrawlResult, Governance, ResourceRecord, ServerSpec, ToolRecord
from toolgraph.redaction import display_path
from toolgraph.worksheet import worksheet_markdown
from toolgraph.yaml_loader import load_yaml_mapping

QUICKSTART_GOVERNANCE = Path(toolgraph.__file__).parent / "quickstart" / "governance.yaml"
ODD_NAMES_SERVER = Path(__file__).parent / "fixtures" / "odd_names_server.py"

BS = chr(92)  # spelled out wherever a literal would otherwise hold a backslash-u

HEAD = [
    "# toolgraph governance worksheet",
    "",
    "Crawled facts and the authored coverage on them. Tables escape the names they show: "
    "copy a resource URI or an unmapped tool key from the YAML blocks, quotes included.",
    "",
    "| Scope | Count |",
    "| --- | ---: |",
]
SERVERS_HEAD = [
    "| Server | Transport at last crawl | That transport starts a local process "
    "| Exposed tools | Provided resources |",
    "| --- | --- | --- | ---: | ---: |",
]
TOOLS_HEAD = [
    "| Tool key | Annotation hints (server self-claims, unverified) | Authored READS "
    "| Authored WRITES | Agents granted | Policies bound to the tool |",
    "| --- | --- | ---: | ---: | ---: | ---: |",
]
ROWS_INTRO = (
    "One row per tool, in the shape of a `data_access` entry. `resource` and `mode` are "
    "null, and `ingest-manifest` refuses a row until both are set, and "
    "a credential-shaped tool key even then. A manifest that ingests replaces all "
    "authored governance, so add completed rows to your whole `governance.yaml`."
)
NOT_SHOWN = (
    " resource(s) not shown: the URI holds userinfo, a query or a fragment, "
    "or is in a form Toolgraph does not display whole."
)

UNGOVERNED_QUICKSTART = "\n".join(
    [
        *HEAD,
        "| servers | 1 |",
        "| exposed tools | 2 |",
        "| exposed tools with no authored READS/WRITES | 2 |",
        "| exposed tools granted to no agent | 2 |",
        "| resources a server provides | 1 |",
        "| agents (whole graph) | 0 |",
        "| policies (whole graph) | 0 |",
        "",
        "## Servers",
        "",
        *SERVERS_HEAD,
        r"| policy\-gateway | stdio | yes | 2 | 1 |",
        "",
        "## Exposed tools",
        "",
        *TOOLS_HEAD,
        r"| policy\-gateway::publish\_note | destructiveHint: true | 0 | 0 | 0 | 0 |",
        r"| policy\-gateway::read\_note | readOnlyHint: true; idempotentHint: true "
        "| 0 | 0 | 0 | 0 |",
        "",
        "## Resources a server provides",
        "",
        "```yaml",
        '- resource: "file:///demo/notes"',
        "  provided_by:",
        '  - "policy-gateway"',
        "```",
        "",
        "## Exposed tools with no authored READS/WRITES",
        "",
        ROWS_INTRO,
        "",
        "```yaml",
        '- tool: "policy-gateway::publish_note"',
        "  resource: null",
        "  mode: null",
        '- tool: "policy-gateway::read_note"',
        "  resource: null",
        "  mode: null",
        "```",
        "",
    ]
)

EMPTY_GRAPH = "\n".join(
    [
        *HEAD,
        "| servers | 0 |",
        "| exposed tools | 0 |",
        "| exposed tools with no authored READS/WRITES | 0 |",
        "| exposed tools granted to no agent | 0 |",
        "| resources a server provides | 0 |",
        "| agents (whole graph) | 0 |",
        "| policies (whole graph) | 0 |",
        "",
        "## Servers",
        "",
        "None.",
        "",
        "## Exposed tools",
        "",
        "None.",
        "",
        "## Resources a server provides",
        "",
        "None.",
        "",
        "## Exposed tools with no authored READS/WRITES",
        "",
        "None.",
        "",
    ]
)

R1 = "file:///shared/a"
R2 = "file:///alpha/b"
R3 = "demo://u:QXZQ@h/x?k=QXZR#QXZS"
R9 = "file:///authored/only"

SEED = "\n".join(
    [
        *HEAD,
        "| servers | 2 |",
        "| exposed tools | 5 |",
        "| exposed tools with no authored READS/WRITES | 2 |",
        "| exposed tools granted to no agent | 3 |",
        "| resources a server provides | 3 |",
        "| agents (whole graph) | 4 |",
        "| policies (whole graph) | 3 |",
        "",
        "## Servers",
        "",
        *SERVERS_HEAD,
        "| alpha | stdio | yes | 4 | 2 |",
        r"| beta | streamable\-http | no | 1 | 2 |",
        "",
        "## Exposed tools",
        "",
        *TOOLS_HEAD,
        "| alpha::t1 | readOnlyHint: true; idempotentHint: false | 2 | 1 | 2 | 2 |",
        "| alpha::t2 | destructiveHint: true | 0 | 1 | 1 | 0 |",
        "| alpha::t3 | none | 0 | 0 | 0 | 0 |",
        "| alpha::t4 | none | 1 | 0 | 0 | 0 |",
        "| beta::u1 | openWorldHint: true | 0 | 0 | 0 | 0 |",
        "",
        "## Resources a server provides",
        "",
        "```yaml",
        '- resource: "file:///alpha/b"',
        "  provided_by:",
        '  - "alpha"',
        '- resource: "file:///shared/a"',
        "  provided_by:",
        '  - "alpha"',
        '  - "beta"',
        "```",
        "",
        "1" + NOT_SHOWN,
        "",
        "## Exposed tools with no authored READS/WRITES",
        "",
        ROWS_INTRO,
        "",
        "```yaml",
        '- tool: "alpha::t3"',
        "  resource: null",
        "  mode: null",
        '- tool: "beta::u1"',
        "  resource: null",
        "  mode: null",
        "```",
        "",
    ]
)


def _run() -> str:
    result = CliRunner().invoke(cli.app, ["worksheet"])
    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    return result.stdout


def _section(document: str, title: str) -> list[str]:
    """The lines under one ``## title`` heading, without the blank lines around them."""
    lines = document.split("\n")
    start = lines.index(f"## {title}") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = lines[start:end]
    while body and body[0] == "":
        body.pop(0)
    while body and body[-1] == "":
        body.pop()
    return body


def _payload(document: str) -> str:
    """The last YAML block's text, from a fence nothing inside it can close."""
    lines = document.split("\n")
    opening = [i for i, line in enumerate(lines) if re.fullmatch(r"`{3,}yaml", line)]
    start = opening[-1]
    fence = lines[start].removesuffix("yaml")
    closing = lines.index(fence, start + 1)
    assert lines[closing + 1 :] == [""], "the block ends the document"
    payload = "\n".join(lines[start + 1 : closing])
    assert len(fence) > max((len(run) for run in re.findall("`+", payload)), default=0)
    return payload


def _resources(document: str) -> list[dict]:
    """The resource block's entries; its fence must close and outlast its payload."""
    lines = _section(document, "Resources a server provides")
    fence = lines[0].removesuffix("yaml")
    assert set(fence) == {"`"}
    payload = "\n".join(lines[1 : lines.index(fence, 1)])
    assert len(fence) > max((len(run) for run in re.findall("`+", payload)), default=2)
    return yaml.safe_load(payload)


def _effects() -> list[tuple[str, str, str]]:
    with driver.read_session() as s:
        return sorted(
            (r["tool"], mode, r["uri"])
            for mode in ("READS", "WRITES")
            for r in s.run(
                f"MATCH (t:Tool)-[:{mode}]->(r:Resource) RETURN t.key AS tool, r.uri AS uri"
            )
        )


def _rows(document: str, tmp_path: Path) -> list[dict]:
    """The block's rows as the manifest loader reads them under ``data_access:``."""
    path = tmp_path / "pasted.yaml"
    path.write_bytes(f"data_access:\n{_payload(document)}\n".encode())
    return load_yaml_mapping(path)["data_access"]


def _null_rows(*keys: str) -> list[dict]:
    return [{"tool": key, "resource": None, "mode": None} for key in keys]


def _crawl_quickstart() -> None:
    """What the packaged quickstart server advertises (policy_gateway_server.py)."""
    loader.load_crawl_result(
        CrawlResult(
            server_name="policy-gateway",
            transport="stdio",
            endpoint="python policy_gateway_server.py",
            tools=[
                ToolRecord(name="read_note", read_only_hint=True, idempotent_hint=True),
                ToolRecord(name="publish_note", destructive_hint=True),
            ],
            resources=[ResourceRecord(uri="file:///demo/notes")],
        )
    )


def _govern_quickstart() -> None:
    report = ingest_governance(load_governance(QUICKSTART_GOVERNANCE))
    assert report.warnings == []


def _alpha(*names: str) -> CrawlResult:
    hints = {
        "t1": {"read_only_hint": True, "idempotent_hint": False},
        "t2": {"destructive_hint": True},
    }
    return CrawlResult(
        server_name="alpha",
        transport="stdio",
        endpoint="python server.py --flag",
        tools=[ToolRecord(name=name, **hints.get(name, {})) for name in names],
        resources=[ResourceRecord(uri=R1), ResourceRecord(uri=R2)],
    )


def _seed() -> None:
    """Two servers sharing a resource. alpha::t1 has two agents, three effect
    edges and two direct policies (a joined query would count 12 of each);
    t4 is mapped and ungranted; ``gone`` is granted, mapped and drifted; a3,
    a4, p3 and the authored-only R9 hang off nothing a server exposes."""
    loader.load_crawl_result(_alpha("t1", "t2", "t3", "t4", "gone"))
    loader.load_crawl_result(
        CrawlResult(
            server_name="beta",
            transport="streamable-http",
            endpoint="https://user:QXZP@beta.example/mcp?key=QXZO",
            tools=[ToolRecord(name="u1", open_world_hint=True)],
            resources=[ResourceRecord(uri=R1), ResourceRecord(uri=R3)],
        )
    )
    report = ingest_governance(
        Governance.model_validate(
            {
                "agents": ["a1", "a2", "a3", "a4"],
                "policies": [
                    {"id": "p1", "effect": "DENY"},
                    {"id": "p2", "effect": "ALLOW"},
                    {"id": "p3", "effect": "DENY"},
                ],
                "grants": [
                    {"agent": "a1", "tool": "alpha::t1"},
                    {"agent": "a2", "tool": "alpha::t1"},
                    {"agent": "a1", "tool": "alpha::t2"},
                    {"agent": "a2", "tool": "alpha::gone"},
                ],
                "data_access": [
                    {"tool": "alpha::t1", "resource": R1, "mode": "READS"},
                    {"tool": "alpha::t1", "resource": R2, "mode": "READS"},
                    {"tool": "alpha::t1", "resource": R2, "mode": "WRITES"},
                    {"tool": "alpha::t2", "resource": R1, "mode": "WRITES"},
                    {"tool": "alpha::t4", "resource": R9, "mode": "READS"},
                    {"tool": "alpha::gone", "resource": R1, "mode": "READS"},
                ],
                "governed_tools": {"alpha::t1": ["p1", "p2"]},
                "governed_resources": {R1: ["p1"]},
            }
        )
    )
    assert report.warnings == []
    loader.load_crawl_result(_alpha("t1", "t2", "t3", "t4"))


def _tool(key: str, servers: list[str] | None = None, **fields) -> dict:
    row = {
        "tool_key": key,
        "servers": servers if servers is not None else [key.split("::")[0]],
        "read_only_hint": None,
        "destructive_hint": None,
        "idempotent_hint": None,
        "open_world_hint": None,
        "reads": 0,
        "writes": 0,
        "agents": 0,
        "policies": 0,
    }
    return row | fields


def _catalog(**parts) -> dict:
    return {"servers": [], "tools": [], "resources": [], "agents": 0, "policies": 0} | parts


# --- whole documents ---------------------------------------------------------


def test_ungoverned_quickstart_graph_is_this_document(backend_graph):
    _crawl_quickstart()
    assert _run() == UNGOVERNED_QUICKSTART


def test_governed_quickstart_graph_counts_what_the_manifest_authored(backend_graph):
    _crawl_quickstart()
    _govern_quickstart()
    out = _run()
    assert _section(out, "Exposed tools") == [
        *TOOLS_HEAD,
        r"| policy\-gateway::publish\_note | destructiveHint: true | 0 | 1 | 1 | 0 |",
        r"| policy\-gateway::read\_note | readOnlyHint: true; idempotentHint: true "
        "| 1 | 0 | 1 | 0 |",
    ]
    assert _section(out, "Exposed tools with no authored READS/WRITES") == ["None."]
    assert out.count("```yaml") == 1  # the resources, and no rows to fill in
    # The DENY policy binds a resource the manifest names and no server
    # provides; it is governance, not catalog.
    assert _section(out, "Resources a server provides") == [
        "```yaml",
        '- resource: "file:///demo/notes"',
        "  provided_by:",
        '  - "policy-gateway"',
        "```",
    ]
    assert "file:///demo/drafts" not in out


def test_seed_graph_is_this_document(backend_graph):
    _seed()
    assert _run() == SEED
    assert queries.audit_coverage() == {
        "exposed_tools": 5,
        "mapped_tools": 3,
        "granted_tools": 3,
        "policies": 3,
    }
    assert [row["tool_key"] for row in queries.drifted_tools()] == ["alpha::gone"]


def test_empty_graph_is_this_document(backend_graph):
    assert _run() == EMPTY_GRAPH


@pytest.mark.parametrize("order", [("a", ":b", "a:", "b"), ("a:", "b", "a", ":b")])
def test_a_key_two_servers_expose_is_one_tool(backend_graph, order, tmp_path):
    """``a`` + ``:b`` and ``a:`` + ``b`` join to the same key, and the loader
    merges them into one Tool node with two EXPOSES edges."""
    for server, tool in (order[:2], order[2:]):
        loader.load_crawl_result(CrawlResult(server_name=server, tools=[ToolRecord(name=tool)]))
    out = _run()
    assert _section(out, "Servers") == [
        *SERVERS_HEAD,
        "| a | stdio | yes | 1 | 0 |",
        "| a: | stdio | yes | 1 | 0 |",
    ]
    assert _section(out, "Exposed tools") == [*TOOLS_HEAD, "| a:::b | none | 0 | 0 | 0 | 0 |"]
    assert _rows(out, tmp_path) == _null_rows("a:::b")
    assert "| exposed tools | 1 |" in out.split("\n")
    assert queries.audit_coverage()["exposed_tools"] == 1


def test_rows_are_in_code_point_order_whatever_order_they_were_loaded_in(backend_graph, tmp_path):
    """Loaded scrambled, so neither a backend's own order nor its reverse is
    the expected one. ``Z`` < ``a`` < e-acute by code point, which a
    case-folding collation would not give."""
    accented = chr(0xE9)
    for server in ("m", "Z", "a", accented):
        loader.load_crawl_result(
            CrawlResult(
                server_name=server,
                tools=[ToolRecord(name=name) for name in ("q", "B", accented, "c")],
                resources=[
                    ResourceRecord(uri=f"file:///r/{leaf}")
                    for leaf in ("n", "D", "x", "B", "q", "c")
                ],
            )
        )
    out = _run()
    servers = ["Z", "a", "m", accented]
    names = ["B", "c", "q", accented]
    assert _section(out, "Servers") == [
        *SERVERS_HEAD,
        *(f"| {server} | stdio | yes | 4 | 6 |" for server in servers),
    ]
    assert _section(out, "Exposed tools") == [
        *TOOLS_HEAD,
        *(f"| {server}::{name} | none | 0 | 0 | 0 | 0 |" for server in servers for name in names),
    ]
    assert _resources(out) == [
        {"resource": f"file:///r/{leaf}", "provided_by": servers}
        for leaf in ("B", "D", "c", "n", "q", "x")
    ]
    assert _rows(out, tmp_path) == _null_rows(
        *(f"{server}::{name}" for server in servers for name in names)
    )


# --- hints -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hints", "cell"),
    [
        ({}, "none"),
        ({"read_only_hint": True}, "readOnlyHint: true"),
        ({"read_only_hint": False}, "readOnlyHint: false"),
        (
            {
                "read_only_hint": False,
                "destructive_hint": True,
                "idempotent_hint": False,
                "open_world_hint": True,
            },
            "readOnlyHint: false; destructiveHint: true; idempotentHint: false; "
            "openWorldHint: true",
        ),
    ],
)
def test_a_hint_changes_its_cell_and_nothing_in_the_yaml_block(hints, cell, tmp_path):
    out = worksheet_markdown(_catalog(tools=[_tool("s::t", **hints)]))
    assert _section(out, "Exposed tools") == [*TOOLS_HEAD, f"| s::t | {cell} | 0 | 0 | 0 | 0 |"]
    assert _rows(out, tmp_path) == _null_rows("s::t")
    assert _payload(out) == '- tool: "s::t"\n  resource: null\n  mode: null'


def test_each_state_of_a_hint_survives_the_graph(backend_graph, tmp_path):
    fields = ("read_only_hint", "destructive_hint", "idempotent_hint", "open_world_hint")
    names = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
    for value, word in ((True, "true"), (False, "false"), (None, None)):
        tool = ToolRecord(name="t", **dict.fromkeys(fields, value))
        loader.load_crawl_result(CrawlResult(server_name="s", tools=[tool]))
        out = _run()
        cell = "; ".join(f"{name}: {word}" for name in names) if word else "none"
        assert _section(out, "Exposed tools")[-1] == f"| s::t | {cell} | 0 | 0 | 0 | 0 |"
        assert _rows(out, tmp_path) == _null_rows("s::t")


@pytest.mark.parametrize("value", ["true\n\n## Example\n\n", "a|b", 1])
def test_a_stored_hint_that_is_no_boolean_is_not_printed(value):
    out = worksheet_markdown(_catalog(tools=[_tool("s::t", read_only_hint=value)]))
    assert _section(out, "Exposed tools") == [
        *TOOLS_HEAD,
        "| s::t | readOnlyHint: invalid | 0 | 0 | 0 | 0 |",
    ]


# --- the YAML block as a copy source ----------------------------------------

KEYS = [
    "policy-gateway::publish_note",
    "a::b\nc",
    "a::b\r\n- tool: injected",
    'a::"quoted"',
    "a::'single'",
    "a::back`tick```run",
    "a::zero" + chr(0x200B) + "width",
    "a::emoji" + chr(0x1F600),
    "a::- leading dash",
    "a::key: value",
    "a::# hash",
    "yes::no",
    "null::~",
    "123::456",
    "a::" + "x" * 300,
    "a::" + "word " * 60,
    "a::trailing ",
    " a::leading",
    "a::tab\there",
    "a::" + chr(0) + "nul",
    "a::" + chr(0x85) + "nel",
    "a::" + chr(0x2028) + "ls",
    "a::%YAML",
    "a::{flow}",
    "a::[seq]",
    "a::!tag",
    "a::&anchor *alias",
    "a::|literal",
    "a::>folded",
    "a::<script>alert(1)</script>",
    "a::pipe|cell|break",
    "a::bidi" + chr(0x202E) + "evil",
    "a::del" + chr(0x7F),
    "a::esc" + chr(0x1B) + "[31m",
]


def test_every_key_reads_back_from_the_block_exactly(tmp_path):
    out = worksheet_markdown(_catalog(tools=[_tool(key) for key in KEYS]))
    assert _rows(out, tmp_path) == _null_rows(*KEYS)
    # The dumper escapes what a terminal or a renderer would act on.
    assert all(" " <= char <= "~" or char == "\n" for char in _payload(out))


async def test_keys_a_server_can_send_read_back_after_a_crawl(backend_graph, tmp_path):
    spec = ServerSpec(name="s", command=sys.executable, args=[str(ODD_NAMES_SERVER)])
    loader.load_crawl_result(await crawl_server(spec))
    assert _rows(_run(), tmp_path) == _null_rows(
        "s::b\nc", "s::back`tick```run", "s::emoji" + chr(0x1F600)
    )


# --- display -----------------------------------------------------------------

HOSTILE_SERVER = "evil|<b>" + chr(0x202E) + "x"
HOSTILE_KEY = HOSTILE_SERVER + "::t`1\n" + chr(0x1B) + "[31m"
HOSTILE_RESOURCE = "file:///x|<i>`"
# What the escaper printed for these values on main before it moved.
HOSTILE_SERVER_CELL = "evil" + BS + "|&lt;b&gt;" + BS + BS + "u202ex"
HOSTILE_KEY_CELL = (
    HOSTILE_SERVER_CELL + "::t" + BS + "`1" + BS + BS + "n" + BS + BS + "u001b" + BS + "[31m"
)


def test_hostile_values_stay_inside_their_cells(tmp_path):
    out = worksheet_markdown(
        _catalog(
            servers=[{"server": HOSTILE_SERVER, "transport": "stdio"}],
            tools=[_tool(HOSTILE_KEY, servers=[HOSTILE_SERVER])],
            resources=[{"resource": HOSTILE_RESOURCE, "provided_by": [HOSTILE_SERVER]}],
        )
    )
    dumped = '- tool: "evil|<b>' + BS + "u202Ex::t`1" + BS + "n" + BS + 'e[31m"'
    assert out == "\n".join(
        [
            *HEAD,
            "| servers | 1 |",
            "| exposed tools | 1 |",
            "| exposed tools with no authored READS/WRITES | 1 |",
            "| exposed tools granted to no agent | 1 |",
            "| resources a server provides | 1 |",
            "| agents (whole graph) | 0 |",
            "| policies (whole graph) | 0 |",
            "",
            "## Servers",
            "",
            *SERVERS_HEAD,
            f"| {HOSTILE_SERVER_CELL} | stdio | yes | 1 | 1 |",
            "",
            "## Exposed tools",
            "",
            *TOOLS_HEAD,
            f"| {HOSTILE_KEY_CELL} | none | 0 | 0 | 0 | 0 |",
            "",
            "## Resources a server provides",
            "",
            "```yaml",
            '- resource: "file:///x|<i>`"',
            "  provided_by:",
            '  - "evil|<b>' + BS + 'u202Ex"',
            "```",
            "",
            "## Exposed tools with no authored READS/WRITES",
            "",
            ROWS_INTRO,
            "",
            "```yaml",
            dumped,
            "  resource: null",
            "  mode: null",
            "```",
            "",
        ]
    )
    assert _rows(out, tmp_path) == _null_rows(HOSTILE_KEY)
    # Nothing a terminal or a renderer acts on survives anywhere in the document.
    assert [
        hex(ord(char))
        for char in out
        if char != "\n" and unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"}
    ] == []


def test_resources_and_providers_read_back_exactly():
    stored = [
        {"resource": "file:///demo/draft_v1.txt", "provided_by": ["alpha", " alpha"]},
        {"resource": "file:///x|<i>`", "provided_by": ["alpha, beta"]},
        {"resource": "file:///y", "provided_by": ["alpha", "beta", "a<br>b", "- c", "```"]},
    ]
    out = worksheet_markdown(_catalog(resources=stored))
    assert _resources(out) == stored
    assert "| resources a server provides | 3 |" in out.split("\n")


def _printed(document: str, field: str) -> list[str]:
    """The text after ``field:`` as printed, quotes and escapes included."""
    return re.findall(rf"^- {field}: (.+)$", document, flags=re.M)


@pytest.mark.parametrize("style", ["block", "flow"])
def test_identifiers_pasted_as_printed_name_what_was_crawled(backend_graph, tmp_path, style):
    """The text itself is pasted, not a decoded value. Unquoted, a name ending
    in ``,provenance`` loses that ending in a ``{...}`` row without an error."""
    uris = [
        "file:///a",
        "file:///a,provenance",
        "file:///demo/draft_v1.txt",
        "urn:test" + BS + "x41",
    ]
    loader.load_crawl_result(
        CrawlResult(
            server_name="s",
            tools=[ToolRecord(name=name) for name in ("t", "t,provenance", "w " * 60 + "w")],
            resources=[ResourceRecord(uri=uri) for uri in uris],
        )
    )
    stored = [row["resource"] for row in queries.catalog()["resources"]]
    assert len(stored) == 4
    out = _run()
    template = {
        "block": "- tool: {}\n  resource: {}\n  mode: READS",
        "flow": "- {{tool: {}, resource: {}, mode: READS}}",
    }[style]
    tools, resources = _printed(out, "tool"), _printed(out, "resource")
    assert (len(tools), len(resources)) == (3, 4)
    path = _manifest(
        tmp_path, "\n".join(template.format(tool, uri) for tool in tools for uri in resources)
    )
    result = CliRunner().invoke(cli.app, ["ingest-manifest", "--governance", str(path)])
    assert result.exit_code == 0, result.output
    keys = ("s::t", "s::t,provenance", "s::" + "w " * 60 + "w")
    assert _effects() == sorted((key, "READS", uri) for key in keys for uri in stored)
    assert loader.graph_counts()["resource"] == 4


def test_names_and_keys_print_as_stored_with_no_credential_rule(backend_graph, tmp_path):
    """The maintainer's choice for this command: a key joined from two accepted
    names (#281) prints as the other query commands print it."""
    loader.load_crawl_result(
        CrawlResult(server_name="https://u:QXZQ", tools=[ToolRecord(name="urn:x@host")])
    )
    out = _run()
    assert _section(out, "Servers")[2:] == ["| https://u:QXZQ | stdio | yes | 1 | 0 |"]
    assert _section(out, "Exposed tools")[2:] == [
        "| https://u:QXZQ::urn:x@host | none | 0 | 0 | 0 | 0 |"
    ]
    assert _rows(out, tmp_path) == _null_rows("https://u:QXZQ::urn:x@host")
    completed = _payload(out).replace("resource: null", "resource: file:///r")
    path = _manifest(tmp_path, completed.replace("mode: null", "mode: READS"))
    result = CliRunner().invoke(cli.app, ["ingest-manifest", "--governance", str(path)])
    assert _refused_fields(result) == [("0", "tool")]
    assert "QXZQ" not in result.output


@pytest.mark.parametrize(
    ("transport", "cells"),
    [
        ("stdio", "stdio | yes"),
        ("sse", "sse | no"),
        ("streamable-http", r"streamable\-http | no"),
        ("carrier-pigeon", r"carrier\-pigeon | unknown"),
    ],
)
def test_the_local_process_column_follows_the_stored_transport(transport, cells):
    out = worksheet_markdown(_catalog(servers=[{"server": "s", "transport": transport}]))
    assert _section(out, "Servers") == [*SERVERS_HEAD, f"| s | {cells} | 0 | 0 |"]


def test_stored_remote_transports_read_as_no_local_process(backend_graph):
    for name, transport in (("events", "sse"), ("web", "streamable-http")):
        loader.load_crawl_result(
            CrawlResult(server_name=name, transport=transport, endpoint=f"https://{name}.example")
        )
    assert _section(_run(), "Servers") == [
        *SERVERS_HEAD,
        "| events | sse | no | 0 | 0 |",
        r"| web | streamable\-http | no | 0 | 0 |",
    ]


def test_nothing_else_the_graph_holds_is_printed(backend_graph):
    """Every stored field the worksheet leaves out carries a marker here."""
    loader.load_crawl_result(
        CrawlResult(
            server_name="s",
            server_version="MARK_VERSION",
            transport="stdio",
            endpoint="MARK_ENDPOINT --MARK_ARGUMENT",
            tools=[
                ToolRecord(
                    name="t",
                    description="MARK_DESCRIPTION",
                    input_schema={"properties": {"MARK_SCHEMA": {"type": "string"}}},
                )
            ],
            resources=[
                ResourceRecord(
                    uri="file:///r",
                    name="MARK_RESOURCE_NAME",
                    mime_type="MARK/MIME",
                    description="MARK_RESOURCE_DESCRIPTION",
                )
            ],
        )
    )
    report = ingest_governance(
        Governance.model_validate(
            {
                "agents": ["MARK_AGENT"],
                "policies": [
                    {
                        "id": "MARK_POLICY",
                        "effect": "DENY",
                        "scope": "MARK_SCOPE",
                        "description": "MARK_POLICY_DESCRIPTION",
                    }
                ],
                "grants": [
                    {
                        "agent": "MARK_AGENT",
                        "tool": "s::t",
                        "granted_by": "MARK_GRANTER",
                        "provenance": {"evidence": "MARK_GRANT_EVIDENCE"},
                    }
                ],
                "data_access": [
                    {
                        "tool": "s::t",
                        "resource": "file:///r",
                        "mode": "READS",
                        "provenance": {"evidence": "MARK_EFFECT_EVIDENCE"},
                    }
                ],
                "governed_tools": {"s::t": ["MARK_POLICY"]},
            }
        )
    )
    assert report.warnings == []
    # The markers are in the graph: the contract query returns two of them.
    contract = queries.exposed_tool_contracts()[0]
    assert contract["description"] == "MARK_DESCRIPTION"
    assert "MARK_SCHEMA" in contract["input_schema"]["properties"]
    with driver.session() as s:
        s.run("MATCH (m:GraphMeta {id:'singleton'}) SET m.generation = 987654321")
    state = queries.graph_state()
    assert state.generation == 987654321

    out = _run()
    assert _section(out, "Exposed tools") == [*TOOLS_HEAD, "| s::t | none | 1 | 0 | 1 | 1 |"]
    assert "MARK" not in out
    assert state.instance_id not in out
    assert "987654321" not in out
    assert state.governance_digest not in out


# --- resources ---------------------------------------------------------------


def test_a_resource_prints_whole_or_is_counted(backend_graph):
    loader.load_crawl_result(
        CrawlResult(
            server_name="s",
            resources=[
                ResourceRecord(uri=R3),
                ResourceRecord(uri="file:///a/b?x=1"),
                ResourceRecord(uri="file:///demo/notes"),
                ResourceRecord(uri="mailto:someone@example.com"),
            ],
        )
    )
    out = _run()
    assert _section(out, "Resources a server provides") == [
        "```yaml",
        '- resource: "file:///demo/notes"',
        "  provided_by:",
        '  - "s"',
        '- resource: "mailto:someone@example.com"',
        "  provided_by:",
        '  - "s"',
        "```",
        "",
        "2" + NOT_SHOWN,
    ]
    assert "| resources a server provides | 4 |" in out.split("\n")
    assert "| s | stdio | yes | 0 | 4 |" in out.split("\n")
    assert [planted for planted in ("QXZQ", "QXZR", "QXZS") if planted in out] == []


@pytest.mark.parametrize(
    "uri",
    ["http://u@h/x", "http://h/x?q=1", "file:///a#frag", "neo4j%3A%2F%2Fu:p@h", "123://u:p@h"],
    ids=["userinfo", "query", "fragment", "encoded-scheme", "no-letter-scheme"],
)
def test_a_resource_that_would_not_print_whole_is_counted_alone(uri):
    out = worksheet_markdown(_catalog(resources=[{"resource": uri, "provided_by": ["s"]}]))
    assert _section(out, "Resources a server provides") == ["1" + NOT_SHOWN]
    assert "| resources a server provides | 1 |" in out.split("\n")


@pytest.mark.parametrize("uri", ["http://h:8080/x", "urn:x?sig=QXZQ", "file:///x/token=QXZQ"])
def test_the_resource_rule_is_a_display_rule_not_a_secret_filter(uri):
    """A port, an opaque URI's query and a path segment print as stored: the
    graph stores resource URIs as written (SECURITY.md)."""
    out = worksheet_markdown(_catalog(resources=[{"resource": uri, "provided_by": ["s"]}]))
    assert _section(out, "Resources a server provides") == [
        "```yaml",
        f'- resource: "{uri}"',
        "  provided_by:",
        '  - "s"',
        "```",
    ]


# --- what the fixed sentence above the block says ---------------------------


def _manifest(tmp_path: Path, payload: str) -> Path:
    path = tmp_path / "governance.yaml"
    path.write_text(f"data_access:\n{payload}\n", encoding="utf-8")
    return path


def _refused_fields(result) -> list[tuple[str, str]]:
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert len(result.stderr.splitlines()) == 1
    return re.findall(r"data_access\.(\d+)\.(\w+): ", result.stderr)


@pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["ingest", "dry-run"])
def test_ingest_refuses_a_pasted_row_until_both_fields_are_set(backend_graph, tmp_path, extra):
    _crawl_quickstart()
    payload = _payload(_run())
    before = (loader.graph_counts(), governance_counts(), queries.graph_state())

    def ingest(text: str):
        path = _manifest(tmp_path, text)
        result = CliRunner().invoke(cli.app, ["ingest-manifest", "--governance", str(path), *extra])
        assert display_path(path) in result.stderr or result.exit_code == 0
        return result

    assert _refused_fields(ingest(payload)) == [
        ("0", "resource"),
        ("0", "mode"),
        ("1", "resource"),
        ("1", "mode"),
    ]
    moded = payload.replace("mode: null", "mode: READS")
    assert _refused_fields(ingest(moded)) == [("0", "resource"), ("1", "resource")]
    resourced = payload.replace("resource: null", "resource: file:///demo/notes")
    assert _refused_fields(ingest(resourced)) == [("0", "mode"), ("1", "mode")]
    assert (loader.graph_counts(), governance_counts(), queries.graph_state()) == before

    completed = moded.replace("resource: null", "resource: file:///demo/notes")
    assert ingest(completed).exit_code == 0


def test_a_manifest_of_completed_rows_alone_replaces_all_governance(backend_graph, tmp_path):
    _crawl_quickstart()
    _govern_quickstart()
    assert governance_counts() == {
        "agent": 1,
        "policy": 1,
        "can_call": 2,
        "reads": 1,
        "writes": 1,
        "governed_by": 1,
        "contains": 0,
        "expected_exception": 0,
    }
    path = _manifest(
        tmp_path,
        "- tool: policy-gateway::publish_note\n  resource: file:///demo/other\n  mode: WRITES",
    )
    result = CliRunner().invoke(cli.app, ["ingest-manifest", "--governance", str(path)])
    assert result.exit_code == 0, result.output
    assert governance_counts() == {
        "agent": 0,
        "policy": 0,
        "can_call": 0,
        "reads": 0,
        "writes": 1,
        "governed_by": 0,
        "contains": 0,
        "expected_exception": 0,
    }
    assert _effects() == [("policy-gateway::publish_note", "WRITES", "file:///demo/other")]


# --- reading -----------------------------------------------------------------


def test_the_graph_is_the_same_after_the_command(backend_graph):
    _seed()
    before = (loader.graph_counts(), governance_counts(), queries.graph_state())
    _run()
    assert (loader.graph_counts(), governance_counts(), queries.graph_state()) == before


def _failed(result) -> str:
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.exception is None or isinstance(result.exception, SystemExit)
    return result.stderr


def test_a_graph_that_keeps_changing_is_one_error_line(backend_graph, monkeypatch):
    _crawl_quickstart()
    generation = itertools.count(1)
    monkeypatch.setattr(queries, "graph_state", lambda: queries.GraphState("i", next(generation)))
    monkeypatch.setattr(queries, "_bracket_backoff", lambda _: None)
    assert _failed(CliRunner().invoke(cli.app, ["worksheet"])) == (
        "ERROR: graph state changed during every read attempt\n"
    )


def test_a_reset_marker_is_one_error_line(backend_graph, monkeypatch):
    _crawl_quickstart()
    marked = queries.GraphState("i", 1, reset_in_progress=True)
    monkeypatch.setattr(queries, "graph_state", lambda: marked)
    assert _failed(CliRunner().invoke(cli.app, ["worksheet"])) == (
        "ERROR: a graph reset is in progress or did not finish; retry after it finishes, "
        "or run toolgraph reset --yes once no reset process is left\n"
    )


def test_a_read_the_graph_changed_under_is_thrown_away_whole(monkeypatch):
    generations = iter([2, 3, 3, 3])
    monkeypatch.setattr(queries, "graph_state", lambda: queries.GraphState("i", next(generations)))
    monkeypatch.setattr(queries, "_bracket_backoff", lambda _: None)
    catalogs = iter(
        [
            _catalog(
                servers=[{"server": "first", "transport": "stdio"}],
                tools=[_tool("first::t")],
                resources=[{"resource": "file:///first", "provided_by": ["first"]}],
                agents=7,
                policies=7,
            ),
            _catalog(
                servers=[{"server": "second", "transport": "sse"}],
                tools=[_tool("second::t")],
                resources=[{"resource": "file:///second", "provided_by": ["second"]}],
                agents=2,
                policies=2,
            ),
        ]
    )
    monkeypatch.setattr(queries, "catalog", lambda: next(catalogs))
    out = _run()
    assert _section(out, "Servers") == [*SERVERS_HEAD, "| second | sse | no | 1 | 1 |"]
    assert _section(out, "Exposed tools") == [
        *TOOLS_HEAD,
        "| second::t | none | 0 | 0 | 0 | 0 |",
    ]
    assert _section(out, "Resources a server provides") == [
        "```yaml",
        '- resource: "file:///second"',
        "  provided_by:",
        '  - "second"',
        "```",
    ]
    assert _payload(out) == '- tool: "second::t"\n  resource: null\n  mode: null'
    assert "| agents (whole graph) | 2 |" in out.split("\n")
    assert "| policies (whole graph) | 2 |" in out.split("\n")
    assert "first" not in out and "7" not in out
    assert next(catalogs, None) is None


def test_an_unreachable_backend_is_one_error_line(monkeypatch):
    def outage():
        raise BackendUnavailableError(
            "Couldn't connect to bolt://neo4j:supersecret@graph.internal:7687"
        )

    monkeypatch.setattr(queries, "graph_state", outage)
    stderr = _failed(CliRunner().invoke(cli.app, ["worksheet"]))
    assert len(stderr.splitlines()) == 1
    assert stderr.startswith("ERROR: backend unavailable: ")
    assert "supersecret" not in stderr
