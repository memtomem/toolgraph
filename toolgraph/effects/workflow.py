"""Read the inputs, draft, write the file, and render the report."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from toolgraph import config
from toolgraph.artifacts import atomic_write_private, sha256_prefixed
from toolgraph.crawler.crawl import duplicate_name_overrides, load_servers_config
from toolgraph.effects.draft import build_draft
from toolgraph.effects.effect_map import load_effect_map
from toolgraph.effects.launch import read_launch
from toolgraph.effects.manifest_text import merge_rows
from toolgraph.graph import queries
from toolgraph.manifest.parser import load_governance
from toolgraph.markdown_display import visible_controls
from toolgraph.models import ServerSpec
from toolgraph.redaction import display_path


@dataclass(frozen=True)
class DraftRequest:
    servers: Path
    governance: Path
    output: Path
    map_path: Path | None = None
    check_names: bool = True


def _same_file(one: Path, other: Path) -> bool:
    if one.resolve() == other.resolve():
        return True
    return one.exists() and other.exists() and one.samefile(other)


def _exposed_tools(check_names: bool) -> tuple[dict[str, frozenset[str]] | None, str]:
    """Tool names by crawled server, or None and why they were not read."""
    if not check_names:
        return None, "turned off with --no-check-names"
    if config.backend_source() == "none" and "settings" not in vars(config):
        return None, "no graph backend is configured"
    try:
        crawled = queries.with_graph_state(queries.catalog, strict=True)
    except Exception:
        # A draft needs no graph, so an unreadable one is not an error. The
        # reason is fixed text: a driver's own message can hold its URI.
        return None, "the configured graph could not be read; `toolgraph doctor` says why"
    names: dict[str, set[str]] = {server["server"]: set() for server in crawled["servers"]}
    for tool in crawled["tools"]:
        for server in tool["servers"]:
            if tool["tool_key"].startswith(f"{server}::"):
                names[server].add(tool["tool_key"][len(server) + 2 :])
    if not names:
        return None, "the graph holds no crawled server"
    return {server: frozenset(tools) for server, tools in names.items()}, "crawled graph"


def _specs(path: Path) -> list[ServerSpec]:
    specs = load_servers_config(path)
    if duplicate_name_overrides(specs):
        raise ValueError("servers.yaml gives one name to more than one server")
    return specs


def run_draft(request: DraftRequest) -> dict[str, Any]:
    """Write the drafted manifest and return its report. Never opens a server."""
    inputs = [request.servers, request.governance]
    if request.map_path is not None:
        inputs.append(request.map_path)
    if any(_same_file(request.output, path) for path in inputs):
        raise ValueError("--output must not overwrite an input file")
    specs = _specs(request.servers)
    governance = load_governance(request.governance)
    text = request.governance.read_text(encoding="utf-8-sig")
    launches = [read_launch(spec) for spec in specs]
    effect_map = load_effect_map(
        request.map_path, {(x.ecosystem, x.package) for x in launches if x.package}
    )
    exposed, names_note = _exposed_tools(request.check_names)
    draft = build_draft(specs, governance, effect_map, exposed)
    payload, _, layout_kept = merge_rows(text, governance, draft.rows, draft.dropped)
    atomic_write_private(request.output, payload)
    return {
        **draft.report,
        "names": {"checked": exposed is not None, "source": names_note},
        "output": display_path(request.output),
        "artifact_digest": sha256_prefixed(payload),
        "comments_kept": layout_kept,
    }


_NAMES_SHOWN = 8


def _names(names: list[str]) -> str:
    more = len(names) - _NAMES_SHOWN
    return ", ".join(names[:_NAMES_SHOWN]) + (f" … {more} more" if more > 0 else "")


def _deny_lines(tools: list[dict[str, Any]]) -> list[str]:
    """What a review starts with: each DENY, who reaches it, and one proof."""
    reached: dict[str, dict[str, str]] = {}
    for tool in tools:
        for row in tool["rows"]:
            if row["deny"]:
                reached.setdefault(row["resource"], {}).setdefault(tool["tool"], row["evidence"])
    lines = []
    for resource, by_tool in reached.items():
        name, evidence = next(iter(by_tool.items()))
        lines.append(f"  DENY {resource} <- {len(by_tool)} tool(s): {_names(list(by_tool))}")
        lines.append(f"      {name}: {evidence}")
    return lines


def _touches_lines(tools: list[dict[str, Any]]) -> list[str]:
    """The resources the fully known tools use most."""
    counts = Counter(
        f"{row['mode']} {row['resource']}"
        for tool in tools
        if tool["fully_known"]
        for row in tool["rows"]
        if not row["deny"]
    )
    lines = [f"      {what} ({count})" for what, count in counts.most_common(_NAMES_SHOWN)]
    if len(counts) > _NAMES_SHOWN:
        lines.append(f"      … {len(counts) - _NAMES_SHOWN} more")
    return ["  other resources (tools):", *lines] if lines else []


def _unknown_lines(
    tools: list[dict[str, Any]], outcome: str, title: str, server_reason: str | None
) -> list[str]:
    """Tools of one *outcome*, those with the same reasons together."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for tool in tools:
        if tool["outcome"] == outcome:
            why = [reason for reason in tool["why_not_complete"] if reason != server_reason]
            groups.setdefault("; ".join(why), []).append(tool)
    lines = []
    for why, members in groups.items():
        lines.append(f"      {_names([tool['tool'] for tool in members])}")
        if why:
            lines.append(f"          why: {why}")
        known = list(
            dict.fromkeys(f"{e['kind']} {e['target']}" for t in members for e in t["effects"])
        )
        if known:
            lines.append(f"          known effects: {_names(known)}")
    return [f"  {title}:", *lines] if lines else []


def _server_lines(server: dict[str, Any]) -> list[str]:
    version = f"@{server['version']}" if server["version"] else ""
    package = f"{server['package']}{version}" if server["package"] else "no package"
    lines = ["", f"{server['server'] or '(unnamed server)'}: {package}"]
    reason = server["reason"]
    if reason:
        lines.append(f"  not fully known: {reason}")
    if server["map_tier"] == "unchecked":
        lines.append(
            "  from the unchecked map: a program read this package's code and nobody has checked "
            f"it (version {server['map_version']}). Tools and effects may be missing or wrong"
        )
    if server["pin"]:
        lines.append(f"  pin it: run {server['pin']} in servers.yaml, the newest version mapped")
    tools = [tool for tool in server["tools"] if tool["outcome"] != "not_exposed"]
    skipped = len(server["tools"]) - len(tools)
    if server["tools"]:
        lines.append(
            f"  {len(tools)} tool(s), {sum(t['fully_known'] for t in tools)} fully known, "
            f"{sum(len(t['rows']) for t in tools)} row(s)"
            + (f"; {skipped} more in the map that this server does not expose" if skipped else "")
        )
    lines += _deny_lines(tools)
    lines += _touches_lines(tools)
    lines += _unknown_lines(
        tools, "drafted_deny_only", "partly known, only rows that lead to a DENY", reason
    )
    lines += _unknown_lines(
        tools, "left_unmapped", "no row, stays UNMAPPED (strict rejects it)", reason
    )
    if yours := [tool["tool"] for tool in tools if tool["outcome"] == "your_rows"]:
        lines.append(f"  no new row, yours stand: {_names(yours)}")
    for effect in server["startup"]:
        if effect["could_reach_deny"]:
            lines.append(
                f"  DENY {', '.join(effect['could_reach_deny'])} <- the server itself, at "
                f"startup: {effect['kind']} {effect['target']} ({effect['evidence']}); there is "
                "no tool to draft it on"
            )
    if others := sum(not effect["could_reach_deny"] for effect in server["startup"]):
        lines.append(f"  {others} other effect(s) at startup, not drafted")
    programs = Counter(program for tool in tools for program in tool["programs"])
    if programs:
        started = _names([f"{name} ({count})" for name, count in programs.most_common()])
        lines.append(f"  starts {started}; what a program opens by itself is not known here")
    checks = Counter(check for tool in tools for check in tool["checks"])
    lines += [f"  check ({count} tool(s)): {check}" for check, count in checks.most_common()]
    return lines


def draft_text(report: dict[str, Any]) -> str:
    """The report for a person: a summary for each server. ``--json`` has every effect.

    Every map string in it is already scrubbed.
    """
    summary, names = report["summary"], report["names"]
    lines = [
        f"Drafted {summary['rows_drafted']} data_access row(s) into {report['output']}",
        f"  {summary['tools_fully_known']} of {summary['tools']} tool(s) fully known, "
        f"{summary['tools_left_unmapped']} left UNMAPPED; {summary['rows_kept']} row(s) of "
        f"yours kept, {summary['earlier_drafts_replaced']} earlier draft row(s) replaced",
        f"  map: {report['map']['source']} ({report['map']['digest']})",
        *(
            [f"  unchecked map, for packages it has no record of ({unchecked})"]
            if (unchecked := report["map"]["unchecked_digest"])
            else []
        ),
        f"  tool names: {'checked' if names['checked'] else 'not checked'} ({names['source']})",
    ]
    if not report["comments_kept"]:
        lines.append("  the governance file's layout could not be kept: comments are lost")
    for server in report["servers"]:
        lines += _server_lines(server)
    if report["deny_not_matched"]:
        lines += ["", "Governed by a DENY, but of a kind no mapped effect names; check by hand:"]
        lines += [f"  {uri}" for uri in report["deny_not_matched"]]
    if not names["checked"]:
        lines += ["", "ingest-manifest refuses a file that names a tool no crawl has seen."]
    output = report["output"]
    lines += [
        "",
        "Nothing is in effect yet. --json lists every tool. Review the file, then:",
        f"  toolgraph ingest-manifest --governance {output} --dry-run",
        f"  toolgraph ingest-manifest --governance {output}",
    ]
    return "\n".join(visible_controls(line) for line in lines) + "\n"
