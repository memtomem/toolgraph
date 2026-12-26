#!/usr/bin/env python3
"""Check an effect map and write it as the bundled ``effect-map.jsonl.gz``.

    uv run python scripts/build_effect_map.py merged.jsonl
    uv run python scripts/build_effect_map.py merged.jsonl --output my-map.jsonl.gz

Input is JSON Lines, plain or gzip. Every record is checked against
``contracts/effect-map.schema.json`` and by the loader's own rules. What those
would refuse is repaired where the repair is certain, made *less* certain where
it is not (a tool goes from complete to partial, never the other way), and
dropped last. Every change is counted by rule and printed; ``--list`` prints
each one. The output is sorted and has no timestamp, so the same input gives
the same file with the same Python.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from toolgraph.artifacts import sha256_prefixed
from toolgraph.effects.effect_map import (
    BUNDLED_MAP,
    LOCAL_STATE,
    MODES,
    WITHHELD_EVIDENCE,
    EffectMapError,
    PackageRecord,
    load_effect_map,
    map_lines,
    version_order,
)
from toolgraph.effects.launch import normalize_package
from toolgraph.effects.resources import is_program_name

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "contracts" / "effect-map.schema.json"
DEFAULT_OUTPUT = ROOT / "toolgraph" / "effects" / "data" / BUNDLED_MAP
UNREAD_PROGRAM = "starts a program whose name was not read"
_FIXED_HOST = re.compile(r"(.+):(?:undefined|nan|null)", re.IGNORECASE)
_NO_SLASH = re.compile(r"(\$(?:TMPDIR|CWD|HOME))(?=[*])")


class Build:
    """The records kept so far and a count of every change, by rule."""

    def __init__(self) -> None:
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.fields = list(schema["properties"])
        self.tool_fields = list(schema["$defs"]["Tool"]["properties"])
        self.effect_fields = list(schema["$defs"]["Effect"]["properties"])
        self.record_check = Draft202012Validator(
            schema | {"properties": schema["properties"] | {"tools": {"type": "array"}}}
        )
        self.tool_check = Draft202012Validator(
            {"$ref": "#/$defs/Tool", "$defs": schema["$defs"], "$schema": schema["$schema"]}
        )
        self.changes: Counter[str] = Counter()
        self.places: defaultdict[str, list[str]] = defaultdict(list)

    def note(self, rule: str, place: str) -> None:
        self.changes[rule] += 1
        self.places[rule].append(place)

    # --- effects -----------------------------------------------------------

    def effect(self, effect: dict, place: str) -> dict | None:
        """The effect to keep, or None when its program name is unreadable."""
        effect = {name: effect[name] for name in self.effect_fields if name in effect}
        kind, target = effect.get("kind"), effect.get("target")
        if kind not in MODES and kind != LOCAL_STATE or not isinstance(target, str):
            return effect  # the schema check reports it
        if kind.startswith("file_") and (fixed := _NO_SLASH.sub(r"\1/", target)) != target:
            self.note("repaired: a folder name ran into the pattern after it", place)
            effect["target"] = fixed
        elif kind.startswith("net_") and (match := _FIXED_HOST.fullmatch(target)):
            self.note("repaired: a port that was never a number", place)
            effect["target"] = match.group(1)
        elif not target.strip() and kind != LOCAL_STATE:
            self.note("widened: an empty target means any", place)
            effect["target"] = "*"
        elif kind == "exec" and target not in ("*", "<configured>") and not is_program_name(target):
            # A line continuation, or a statement or prompt text taken for a
            # program by the analyser.
            if is_program_name(cleaned := target.removesuffix("^").strip()):
                self.note("repaired: a line continuation after a program name", place)
                effect["target"] = cleaned
            else:
                return None
        return effect

    def tool(self, tool: dict, place: str) -> dict | None:
        tool = {name: tool[name] for name in self.tool_fields if name in tool}
        place = f"{place} {tool.get('name')}"
        effects, gaps = [], list(tool.get("gaps") or [])
        for raw in tool.get("effects") or []:
            effect = self.effect(raw, place) if isinstance(raw, dict) else raw
            if effect is None:
                self.note("made partial: a program name that is not one", place)
                if UNREAD_PROGRAM not in gaps:
                    gaps.append(UNREAD_PROGRAM)
            elif effect not in effects:
                effects.append(effect)
        tool |= {"gaps": gaps, "effects": effects}
        if gaps and tool.get("coverage") == "complete":
            if UNREAD_PROGRAM not in gaps:
                self.note("made partial: marked complete with gaps", place)
            tool["coverage"] = "partial"
        if problem := next(self.tool_check.iter_errors(tool), None):
            self.note(f"dropped tool: {_rule(problem)}", place)
            return None
        return tool

    # --- records -----------------------------------------------------------

    def record(self, record: dict) -> dict | None:
        place = f"{record.get('package')}@{record.get('version')}"
        record = {name: record[name] for name in self.fields if name in record}
        startup = []
        for raw in record.get("startup") or []:
            effect = self.effect(raw, f"{place} startup") if isinstance(raw, dict) else raw
            if effect is None:
                self.note("widened: an unreadable program at startup means any", place)
                effect = {**raw, "target": "*"}
            startup.append(effect)
        raw_tools = record.get("tools")
        if isinstance(raw_tools, list):
            tools = [self.tool(t, place) if isinstance(t, dict) else None for t in raw_tools]
            record["tools"] = [tool for tool in tools if tool is not None]
        record["startup"] = startup
        if problem := next(self.record_check.iter_errors(record), None):
            self.note(f"dropped package: {_rule(problem)}", place)
            return None
        while True:
            try:
                model = PackageRecord.model_validate(record)
                break
            except ValidationError as exc:
                # The loader refuses what no schema states, such as a
                # credential-shaped tool name.
                error = exc.errors(include_input=False, include_url=False)[0]
                at = error["loc"]
                if len(at) > 1 and at[0] == "tools" and isinstance(at[1], int):
                    self.note(f"dropped tool: {error['msg']}", place)
                    del record["tools"][at[1]]
                    continue
                self.note(f"dropped package: {error['msg']}", place)
                return None
        for tool in model.tools:
            for effect in tool.effects:
                if effect.evidence == WITHHELD_EVIDENCE:
                    self.note("kept: evidence the loader withholds", f"{place} {tool.name}")
        return record


def _rule(problem) -> str:
    path = ".".join(str(part) for part in problem.absolute_path if not isinstance(part, int))
    return f"{path or 'object'} fails `{problem.validator}` in the schema"


def _identity(record: dict) -> tuple[str, str, str]:
    ecosystem = record["ecosystem"]
    return ecosystem, normalize_package(ecosystem, record["package"]), record["version"]


def build(source: Path) -> tuple[list[dict], Build, int]:
    state, seen = Build(), 0
    kept: dict[tuple[str, str, str], dict | None] = {}
    with source.open("rb") as handle:
        for line in map_lines(handle):
            if not line.strip():
                continue
            seen += 1
            record = state.record(json.loads(line))
            if record is None:
                continue
            identity = _identity(record)
            if identity in kept:
                # Which one is right cannot be told, so neither is kept.
                state.note("dropped package: one version given more than once", str(identity))
                record = None
            kept[identity] = record
    records = [record for record in kept.values() if record is not None]
    records.sort(key=lambda r: (*_identity(r)[:2], version_order(r["version"])))
    return records, state, seen


def encode(records: list[dict]) -> bytes:
    """Gzip bytes with no file name and no time in the header."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as out:
        for record in records:
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            out.write(line.encode("utf-8") + b"\n")
    return buffer.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="JSON Lines map, plain or gzip")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--list", action="store_true", help="print every change, not only counts")
    args = parser.parse_args()
    try:
        records, state, seen = build(args.source)
    except (EffectMapError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if not records:
        print("ERROR: no record is left; nothing written", file=sys.stderr)
        return 1
    payload = encode(records)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(payload)

    # The proof that the loader takes all of it.
    wanted = {_identity(record)[:2] for record in records}
    loaded = load_effect_map(args.output, wanted)
    if loaded.unreadable or loaded.records.keys() != wanted:
        print("ERROR: the loader refuses part of the written map", file=sys.stderr)
        return 1

    tools = [tool for record in records for tool in record["tools"]]
    coverage = Counter(tool["coverage"] for tool in tools)
    print(f"read {seen} record(s), wrote {len(records)} to {args.output}")
    print(f"  packages: {dict(Counter(record['status'] for record in records))}")
    print(f"  tools: {len(tools)} {dict(coverage)}")
    print(f"  {len(payload)} bytes, {sha256_prefixed(payload)}")
    print("changes:" if state.changes else "changes: none")
    for rule, count in state.changes.most_common():
        places = list(dict.fromkeys(state.places[rule]))
        print(f"  {count:6} {rule}")
        for place in places if args.list else places[:3]:
            print(f"           {place}")
        if not args.list and len(places) > 3:
            print(f"           … {len(places) - 3} more (--list)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
