"""Draft a complete governance file from an effect map (ADR-0019).

The one rule everything here serves: a tool known in part must never look like
a known tool. ``strict`` rejects a tool with no READS/WRITES row, so the first
row anyone writes for a tool takes that protection away. A tool whose effects
are all known gets a row for each; any other tool gets a row only where a DENY
stands behind it, which can reject the tool and never admit it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from toolgraph.artifact_safety import display_resource
from toolgraph.effects.effect_map import (
    MODES,
    UNCHECKED,
    Effect,
    EffectMap,
    MappedTool,
    PackageRecord,
    safe_text,
    version_order,
)
from toolgraph.effects.evidence import COMPLETE, PARTIAL, drafted_coverage, drafted_evidence
from toolgraph.effects.launch import Launch, pin_hint, read_launch
from toolgraph.effects.resources import (
    NO_EFFECT,
    GovernedResources,
    ServerPlaces,
    Target,
    effect_resource,
    exact_uri,
    governed_resources,
    reaches,
    read_target,
    server_places,
)
from toolgraph.models import DataAccess, Governance, Provenance, ServerSpec
from toolgraph.uris import canonical_for_lookup

REPORT_KIND = "toolgraph.effects-draft-report"

UNNAMED = "the entry has no name:, so its tool keys are not known; add one"
NOT_IN_MAP = "the package is not in the effect map"
UNREADABLE = "the map's record of this package is malformed or given twice"
NOT_PINNED = "servers.yaml does not pin one exact version"
OTHER_VERSION = "the map has another version of this package"
NOT_IN_RECORD = "the crawled server exposes this tool and the map does not describe it"
NOT_EXPOSED = "the crawled server does not expose this tool"
UNREADABLE_EFFECT = "the map gives an effect of a kind this release does not know"
BAD_KEY = "the tool key cannot be written in a manifest"
CHECK_CONFIGURED = (
    "uses a {what} that this server's configuration picks; if you govern that {what}, "
    "check that a row names it"
)
CHECK_FOLDER = (
    "works in the folder the server starts in, which servers.yaml does not set, so it could be "
    "any folder; cwd: narrows this down"
)
_CONFIGURED_WORD = {"file": "file", "net": "host", "db": "database", "exec": "program"}


@dataclass(frozen=True)
class Draft:
    rows: list[DataAccess]
    dropped: set[int]  # positions in the input's data_access that an earlier draft wrote
    report: dict[str, Any]


@dataclass
class _Entry:
    """One row in the making: every effect that leads to it."""

    effects: list[Effect]
    reached: bool = True  # only through a chosen or configured target


def _version_match(launch: Launch, versions: Mapping[str, PackageRecord]) -> str:
    if not versions:
        return "none"
    if launch.version is None:
        return "unpinned"
    return "exact" if launch.version in versions else "different"


def _entries(
    tool: MappedTool, server: str, governed: GovernedResources, places: ServerPlaces
) -> tuple[dict[tuple[str, str], _Entry], list[str]]:
    entries: dict[tuple[str, str], _Entry] = {}
    checks: list[str] = []

    def add(mode: str, uri: str, effect: Effect, *, reached: bool) -> None:
        entry = entries.setdefault((mode, uri), _Entry([]))
        entry.effects.append(effect)
        entry.reached = entry.reached and reached

    for effect in tool.effects:
        if effect.kind not in MODES:
            continue
        mode, target = MODES[effect.kind], read_target(effect)
        exact = exact_uri(target) if target.value else None
        add(mode, effect_resource(target, server), effect, reached=False)
        for resource in governed.resources:
            if reaches(target, resource, places):
                add(mode, resource.uri, effect, reached=resource.uri != exact)
        if (check := _check(target, places)) and check not in checks:
            checks.append(check)
    _fold_into_folders(entries, {resource.uri for resource in governed.resources})
    return entries, checks


def _fold_into_folders(entries: dict[tuple[str, str], _Entry], governed: set[str]) -> None:
    """Move a file's effects to the row of a folder the same tool uses the same way.

    `~/.config/x`, `~/.config/x/token` and `~/.config/x/log` say one thing. A
    governed resource keeps its row, and the root is not such a folder.
    """
    for mode, uri in sorted(entries, reverse=True):
        if not uri.startswith("file:///") or uri in governed:
            continue
        folder = uri.rpartition("/")[0]
        while len(folder) > len("file:///"):
            if (mode, folder) in entries:
                entries[mode, folder].effects += entries.pop((mode, uri)).effects
                break
            folder = folder.rpartition("/")[0]


def _check(target: Target, places: ServerPlaces) -> str | None:
    if places.cwd is None and re.fullmatch(r"\$CWD(/\**)?", target.value):
        return CHECK_FOLDER
    if target.configured:
        return CHECK_CONFIGURED.format(what=_CONFIGURED_WORD[target.family])
    return None


def _evidence(
    record: PackageRecord, entry: _Entry | None, coverage: str, *, unchecked: bool
) -> str:
    effects = entry.effects if entry else []
    places = list(dict.fromkeys(e.evidence for e in effects)) or ["no outside effect found"]
    shown = ", ".join(places[:3])
    if len(places) > 3:
        shown += f" and {len(places) - 3} more"
    about = list(dict.fromkeys(e.kind for e in effects))
    about = [", ".join(about)] if about else []
    text = f"{record.ecosystem}:{record.package}@{record.version} {shown}"
    if entry and entry.reached:
        about.append("could reach this resource")
    if unchecked:
        about.append(UNCHECKED)
    if about:
        text += f" ({'; '.join(about)})"
    return drafted_evidence(text, coverage)


def _confidence(entry: _Entry | None, coverage: str) -> str:
    # `high` is kept for what someone saw happen. An analysis of code, and a
    # guess at which governed resource a chosen target could be, are not that.
    if coverage == PARTIAL:
        return "low"
    if entry and not entry.reached and any(e.how == "observed" for e in entry.effects):
        return "high"
    return "medium"


def _row(key: str, mode: str, uri: str, evidence: str, confidence: str) -> DataAccess | None:
    try:
        return DataAccess(
            tool=key,
            resource=uri,
            mode=mode,
            provenance=Provenance(source="inferred", confidence=confidence, evidence=evidence),
        )
    except ValidationError:
        return None


def _effect_report(effect: Effect, server: str) -> dict[str, Any]:
    known = effect.kind in MODES
    return {
        "kind": safe_text(effect.kind),
        "target": safe_text(effect.target),
        "param": safe_text(effect.param),
        "resource": effect_resource(read_target(effect), server) if known else None,
        "evidence": effect.evidence,
        "how": safe_text(effect.how),
        "note": safe_text(effect.note),
    }


def _startup_report(
    record: PackageRecord, server: str, governed: GovernedResources, places: ServerPlaces
) -> list[dict[str, Any]]:
    # Startup happens whichever tool is called, or none, and a row needs a
    # tool, so this is shown and never drafted.
    shown = []
    for effect in record.startup:
        deny = []
        if effect.kind in MODES:
            target = read_target(effect)
            own = effect_resource(target, server)
            deny = [
                r.uri
                for r in governed.resources
                if r.deny and (r.uri == own or reaches(target, r, places))
            ]
        shown.append(
            _effect_report(effect, server)
            | {"could_reach_deny": [display_resource(u) for u in deny]}
        )
    return shown


def _tool_report(name: str, key: str, tool: MappedTool | None, server: str) -> dict[str, Any]:
    return {
        "tool_key": key,
        "tool": name,
        "coverage": tool.coverage if tool else "unknown",
        "fully_known": False,
        "outcome": "left_unmapped",
        "rows": [],
        "why_not_complete": [],
        "checks": [],
        "programs": sorted(
            {
                target.value
                for effect in (tool.effects if tool else ())
                if effect.kind == "exec" and (target := read_target(effect)).value
            }
        ),
        "effects": [_effect_report(e, server) for e in tool.effects] if tool else [],
    }


def build_draft(
    specs: list[ServerSpec],
    governance: Governance,
    effect_map: EffectMap,
    exposed: Mapping[str, frozenset[str]] | None,
) -> Draft:
    """Rows for every server in *specs*, and the report that explains them.

    *exposed* maps a crawled server's name to its tool names, or is None when
    there is no crawl to check names against.
    """
    fleet = {spec.name for spec in specs if spec.name}
    dropped = {
        i
        for i, row in enumerate(governance.data_access)
        if row.provenance is not None
        and drafted_coverage(row.provenance.source, row.provenance.evidence)
        and "::" in row.tool
        and row.tool.partition("::")[0] in fleet
    }
    kept = [row for i, row in enumerate(governance.data_access) if i not in dropped]
    written = {(row.tool, row.mode, canonical_for_lookup(row.resource)) for row in kept}
    mapped_refs = {row.tool for row in kept}
    governed = governed_resources(governance)
    rows: list[DataAccess] = []
    servers = []
    for spec in specs:
        server_rows, report = _draft_server(
            spec, effect_map, governed, exposed, written, mapped_refs
        )
        rows.extend(server_rows)
        servers.append(report)
    found = [tool for server in servers for tool in server["tools"]]
    tools = [tool for tool in found if tool["outcome"] != "not_exposed"]
    report = {
        "schema_version": 1,
        "kind": REPORT_KIND,
        "decision_mode": "human_required",
        "automatic_change": False,
        "map": {
            "source": effect_map.source,
            "digest": effect_map.digest,
            "unchecked_digest": effect_map.unchecked_digest,
        },
        "summary": {
            "servers": len(servers),
            "tools": len(tools),
            "tools_fully_known": sum(tool["fully_known"] for tool in tools),
            "tools_not_exposed": len(found) - len(tools),
            "tools_left_unmapped": sum(tool["outcome"] == "left_unmapped" for tool in tools),
            "rows_drafted": len(rows),
            "rows_kept": len(kept),
            "earlier_drafts_replaced": len(dropped),
        },
        "servers": servers,
        "deny_not_matched": [display_resource(uri) for uri in governed.unmatched_deny()],
    }
    return Draft(rows, dropped, report)


def _draft_server(
    spec: ServerSpec,
    effect_map: EffectMap,
    governed: GovernedResources,
    exposed: Mapping[str, frozenset[str]] | None,
    written: set[tuple[str, str, str]],
    mapped_refs: set[str],
) -> tuple[list[DataAccess], dict[str, Any]]:
    launch = read_launch(spec)
    report: dict[str, Any] = {
        "server": spec.name,
        "package": f"{launch.ecosystem}:{launch.package}" if launch.package else None,
        "version": launch.version,
        "map_tier": None,
        "map_version": None,
        "version_match": "none",
        "pin": None,
        "reason": launch.reason,
        "startup": [],
        "tools": [],
    }
    crawled = None if exposed is None or spec.name is None else exposed.get(spec.name)
    report["names_checked"] = crawled is not None
    if spec.name is None:
        report["reason"] = UNNAMED
        return [], report
    record, unchecked = None, False
    if launch.package is not None:
        key = (launch.ecosystem, launch.package)
        versions = effect_map.versions(key)
        report["version_match"] = match = _version_match(launch, versions)
        if match == "none":
            report["reason"] = UNREADABLE if key in effect_map.unreadable else NOT_IN_MAP
        else:
            # Without the exact version, the newest mapped one: its effects
            # can only add rejections, and it is the one worth pinning.
            mapped = [v for v, r in versions.items() if r.status == "mapped"]
            newest = max(mapped or versions, key=version_order)
            record = versions[launch.version if match == "exact" else newest]
            report["map_version"] = record.version
            if match != "exact":
                report["reason"] = NOT_PINNED if match == "unpinned" else OTHER_VERSION
                # Pinning helps only where the map can then vouch for a tool.
                if mapped and key not in effect_map.unchecked:
                    report["pin"] = pin_hint(launch, newest)
            elif record.status == "unknown":
                report["reason"] = safe_text(record.reason) or "the map marks it unknown"
            else:
                report["reason"] = launch.caveat
            if unchecked := key in effect_map.unchecked:
                report["map_tier"] = "unchecked"
                report["reason"] = "; ".join(filter(None, (report["reason"], UNCHECKED)))
            else:
                report["map_tier"] = "checked"
    rows: list[DataAccess] = []
    described: dict[str, MappedTool] = {}
    if record is not None:
        places = server_places(spec)
        report["startup"] = _startup_report(record, spec.name, governed, places)
        described = {tool.name: tool for tool in record.tools}
        # Whether this very code is what the map describes.
        same_code = (
            report["version_match"] == "exact"
            and record.status == "mapped"
            and launch.caveat is None
            and not unchecked
        )
        for tool in record.tools:
            drafted, shown = _draft_tool(
                tool, record, spec.name, governed, places, written, mapped_refs,
                why_not_same=None if same_code else report["reason"],
                exposed=crawled is None or tool.name in crawled,
                unchecked=unchecked,
            )  # fmt: skip
            rows.extend(drafted)
            report["tools"].append(shown)
    for name in sorted((crawled or frozenset()) - described.keys()):
        key = f"{spec.name}::{name}"
        shown = _tool_report(name, key, None, spec.name)
        shown["why_not_complete"] = [NOT_IN_RECORD if record is not None else report["reason"]]
        if key in mapped_refs or name in mapped_refs:
            shown["outcome"] = "your_rows"
        report["tools"].append(shown)
    return rows, report


def _draft_tool(
    tool: MappedTool,
    record: PackageRecord,
    server: str,
    governed: GovernedResources,
    places: ServerPlaces,
    written: set[tuple[str, str, str]],
    mapped_refs: set[str],
    *,
    why_not_same: str | None,
    exposed: bool,
    unchecked: bool,
) -> tuple[list[DataAccess], dict[str, Any]]:
    key = f"{server}::{tool.name}"
    shown = _tool_report(tool.name, key, tool, server)
    if not exposed:
        shown["outcome"] = "not_exposed"
        shown["why_not_complete"] = [NOT_EXPOSED]
        return [], shown
    why = [why_not_same] if why_not_same else []
    why.extend(filter(None, (safe_text(gap) for gap in tool.gaps if gap != UNCHECKED)))
    if tool.coverage != "complete" and not tool.gaps:
        why.append(f"the map marks this tool {tool.coverage}")
    if not tool.readable:
        why.append(UNREADABLE_EFFECT)
    coverage = PARTIAL if why else COMPLETE
    shown["fully_known"] = coverage == COMPLETE
    shown["why_not_complete"] = why
    entries, shown["checks"] = _entries(tool, server, governed, places)
    deny = governed.deny_uris()
    if coverage == PARTIAL:
        entries = {at: entry for at, entry in entries.items() if at[1] in deny}
    has_own_rows = key in mapped_refs or tool.name in mapped_refs
    rows = []
    for (mode, uri), entry in sorted(entries.items()):
        if (key, mode, uri) not in written:
            evidence = _evidence(record, entry, coverage, unchecked=unchecked)
            rows.append(_row(key, mode, uri, evidence, _confidence(entry, coverage)))
    if not entries and coverage == COMPLETE and not has_own_rows:
        # Nothing outside the server is touched. With no row the tool would
        # read as unexamined forever, so the finding itself is recorded.
        evidence = _evidence(record, None, coverage, unchecked=unchecked)
        rows.append(_row(key, "READS", NO_EFFECT, evidence, _confidence(None, coverage)))
    if None in rows:
        shown["fully_known"] = False
        shown["why_not_complete"] = [*why, BAD_KEY]
        return [], shown
    shown["rows"] = [
        {
            "mode": row.mode,
            "resource": display_resource(row.resource),
            "deny": row.resource in deny,
            "confidence": row.provenance.confidence,
            "evidence": row.provenance.evidence,
        }
        for row in rows
    ]
    if rows:
        shown["outcome"] = "drafted" if coverage == COMPLETE else "drafted_deny_only"
    elif has_own_rows:
        shown["outcome"] = "your_rows"
    return rows, shown
