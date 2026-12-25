"""Read-only authoring worksheet: the crawled catalog and the authored coverage on it.

Three kinds of graph string are printed: server names, tool keys and resource
URIs. Names and keys are identities and print as stored, as the query
commands print them. Everything else in the document is fixed text, a
transport value or a count.
"""

from __future__ import annotations

from collections import Counter

import yaml

from toolgraph.artifact_safety import display_resource
from toolgraph.graph import queries
from toolgraph.markdown_display import display, fenced_block

# MCP's own spelling, as the annotation audit rows print a claim.
_HINTS = (
    ("read_only_hint", "readOnlyHint"),
    ("destructive_hint", "destructiveHint"),
    ("idempotent_hint", "idempotentHint"),
    ("open_world_hint", "openWorldHint"),
)
_LOCAL_PROCESS = {"stdio": "yes", "streamable-http": "no", "sse": "no"}
_RESOURCES_NOT_SHOWN = (
    "{count} resource(s) not shown: the URI holds userinfo, a query or a fragment, "
    "or is in a form Toolgraph does not display whole."
)
_ROWS_INTRO = (
    "One row per tool, in the shape of a `data_access` entry. `resource` and `mode` are "
    "null, and `ingest-manifest` refuses a row until both are set. A manifest that ingests "
    "replaces all authored governance, so add completed rows to your whole `governance.yaml`."
)


def build_worksheet() -> dict:
    """The catalog read at one graph state, or ``GraphStateChurnError``."""
    return queries.with_graph_state(queries.catalog, strict=True)


def _hints(tool: dict) -> str:
    # Fixed words only: the graph schema does not force these to be booleans.
    claims = [
        f"{name}: {'true' if tool[key] is True else 'false' if tool[key] is False else 'invalid'}"
        for key, name in _HINTS
        if tool[key] is not None
    ]
    return "; ".join(claims) or "none"


def _prints_whole(uri: str) -> bool:
    # Whole or not at all: a URI shown without its userinfo or query would
    # read as a resource the graph does not hold.
    return display_resource(uri) == uri


def _table(head: list[str], rows: list[str]) -> list[str]:
    return [*head, *rows] if rows else ["None."]


def worksheet_markdown(worksheet: dict) -> str:
    servers, tools, resources = worksheet["servers"], worksheet["tools"], worksheet["resources"]
    unmapped = [t for t in tools if t["reads"] + t["writes"] == 0]
    shown = [r for r in resources if _prints_whole(r["resource"])]
    exposed = Counter(name for t in tools for name in t["servers"])
    provided = Counter(name for r in resources for name in r["provided_by"])
    lines = [
        "# toolgraph governance worksheet",
        "",
        "Crawled facts and the authored coverage on them.",
        "",
        "| Scope | Count |",
        "| --- | ---: |",
        f"| servers | {len(servers)} |",
        f"| exposed tools | {len(tools)} |",
        f"| exposed tools with no authored READS/WRITES | {len(unmapped)} |",
        f"| exposed tools granted to no agent | {sum(t['agents'] == 0 for t in tools)} |",
        f"| resources a server provides | {len(resources)} |",
        f"| agents (whole graph) | {worksheet['agents']} |",
        f"| policies (whole graph) | {worksheet['policies']} |",
        "",
        "## Servers",
        "",
        *_table(
            [
                "| Server | Transport at last crawl | That crawl started a local process "
                "| Exposed tools | Provided resources |",
                "| --- | --- | --- | ---: | ---: |",
            ],
            [
                f"| {display(s['server'])} | {display(s['transport'])} "
                f"| {_LOCAL_PROCESS.get(s['transport'], 'unknown')} "
                f"| {exposed[s['server']]} "
                f"| {provided[s['server']]} |"
                for s in servers
            ],
        ),
        "",
        "## Exposed tools",
        "",
        *_table(
            [
                "| Tool key | Annotation hints (server self-claims, unverified) | Authored READS "
                "| Authored WRITES | Agents granted | Policies bound to the tool |",
                "| --- | --- | ---: | ---: | ---: | ---: |",
            ],
            [
                f"| {display(t['tool_key'])} | {_hints(t)} | {t['reads']} | {t['writes']} "
                f"| {t['agents']} | {t['policies']} |"
                for t in tools
            ],
        ),
        "",
        "## Resources a server provides",
        "",
    ]
    if shown or not resources:
        lines += _table(
            ["| Resource | Provided by |", "| --- | --- |"],
            # A row per provider: any separator inside one cell could be part
            # of a server's name.
            [
                f"| {display(r['resource'])} | {display(name)} |"
                for r in shown
                for name in r["provided_by"]
            ],
        )
    if len(shown) < len(resources):
        if shown:
            lines.append("")
        lines.append(_RESOURCES_NOT_SHOWN.format(count=len(resources) - len(shown)))
    lines += ["", "## Exposed tools with no authored READS/WRITES", ""]
    if unmapped:
        rows = [{"tool": t["tool_key"], "resource": None, "mode": None} for t in unmapped]
        # The dumper's own escaping is what makes a key read back exactly,
        # so nothing rewrites the dumped text.
        block = yaml.safe_dump(rows, sort_keys=False).rstrip("\n")
        lines += [_ROWS_INTRO, "", fenced_block(block, "yaml")]
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"
