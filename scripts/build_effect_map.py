#!/usr/bin/env python3
"""Check an effect map and write it as a bundled file.

    uv run python scripts/build_effect_map.py merged.jsonl
    uv run python scripts/build_effect_map.py merged.jsonl --output my-map.jsonl.gz
    uv run python scripts/build_effect_map.py --unchecked static*.jsonl

Input is JSON Lines, plain or gzip. Every record is checked against
``contracts/effect-map.schema.json`` and by the loader's own rules. What those
would refuse is repaired where the repair is certain, made *less* certain where
it is not (a tool goes from complete to partial, never the other way), and
dropped last. Every change is counted by rule and printed; ``--list`` prints
each one. The output is sorted and has no timestamp, so the same input gives
the same file with the same Python.

``--unchecked`` writes the second tier, from records no reader has checked. No
tool in it is complete. It leaves out what a draft does not need (variables,
memory-only state, startup, notes, archive digests), leaves out packages the bundled
checked map already has, so build that one first, and writes an index beside
the map.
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
    UNCHECKED,
    UNCHECKED_MAP,
    WITHHELD_EVIDENCE,
    EffectMapError,
    PackageKey,
    PackageRecord,
    load_effect_map,
    map_lines,
    read_indexed,
    version_order,
)
from toolgraph.effects.launch import normalize_package
from toolgraph.effects.resources import is_program_name

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "contracts" / "effect-map.schema.json"
DATA = ROOT / "toolgraph" / "effects" / "data"
# Raw bytes in a block of the unchecked tier: reading one package costs one.
BLOCK = 512_000
MAX_UNCHECKED_RECORD = 150_000
MAX_GAPS = 2
MAX_GAP_TEXT = 200
_AT_LINE = re.compile(r" at [^ ]+:\d+(?::\d+)?$")
TRIMMED = "some effects were left out for size"
UNREAD_PROGRAM = "starts a program whose name was not read"
# boto3 clients whose name is not the first part of the address they call.
_AWS_ADDRESS = {
    "accessanalyzer": "access-analyzer",
    "cloudwatch": "monitoring",
    "cloudwatch-logs": "logs",
    "efs": "elasticfilesystem",
    "elb": "elasticloadbalancing",
    "elbv2": "elasticloadbalancing",
    "sagemaker": "api.sagemaker",
    "ses": "email",
    "sesv2": "email",
    "sso-oidc": "oidc",
    "stepfunctions": "states",
}
_AWS_HOST = re.compile(rf"({'|'.join(_AWS_ADDRESS)})((?:\.[a-z0-9-]+)?\.amazonaws\.com)")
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
        elif kind.startswith("net_") and (name := _AWS_HOST.fullmatch(target)):
            self.note("repaired: an AWS client name, not the service's address", place)
            effect["target"] = f"{_AWS_ADDRESS[name.group(1)]}{name.group(2)}"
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


# --- the unchecked tier ----------------------------------------------------


def _openness(effect: dict) -> tuple[bool, bool, bool]:
    """Sorts first the effects that reach the most, which a DENY is likeliest to meet."""
    target = effect.get("target")
    return (target not in ("*", "{path}"), target != "<configured>", effect.get("kind") != "exec")


def slim(record: dict, state: Build) -> dict:
    """*record* with only what a draft uses, and no tool complete."""

    def effects_of(raw: object) -> object:
        if not isinstance(raw, list):
            return raw  # the schema check reports it
        kept: dict[str, dict] = {}
        for effect in raw:
            if not isinstance(effect, dict):
                return raw
            if effect.get("kind") in ("env_read", LOCAL_STATE):
                state.changes[f"left out: {effect['kind']} effects"] += 1
                continue
            if effect.get("note"):
                state.changes["left out: notes"] += 1
            slimmed = {k: v for k, v in effect.items() if k != "note" and v is not None}
            key = json.dumps([slimmed.get(name) for name in ("kind", "target", "param")])
            if key in kept:
                state.changes["left out: the same effect at another line"] += 1
            kept.setdefault(key, slimmed)
        return list(kept.values())

    record = {k: v for k, v in record.items() if k not in ("integrity", "weekly_downloads")}
    # As merge.py does for the checked map: the analyser often takes what a call
    # does for startup and the reverse, and a draft never makes a row from it.
    state.changes["left out: effects at startup"] += len(record.get("startup") or [])
    record["startup"] = []
    tools = []
    for tool in record.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        # The line a gap is at says nothing to someone reading a draft.
        gaps = [_AT_LINE.sub("", str(gap))[:MAX_GAP_TEXT] for gap in tool.get("gaps") or []]
        gaps = list(dict.fromkeys(gaps))
        state.changes["left out: gaps after the second"] += max(0, len(gaps) - MAX_GAPS)
        gaps = gaps[:MAX_GAPS]
        coverage = tool.get("coverage")
        if coverage == "complete":
            state.changes["made partial: no reader has checked it"] += 1
            coverage, gaps = "partial", gaps or [UNCHECKED]
        tools.append(
            tool | {"coverage": coverage, "gaps": gaps, "effects": effects_of(tool.get("effects"))}
        )
    return record | {"tools": tools}


def trim(record: dict, state: Build) -> dict:
    """A very large record with fewer effects per tool, the widest ones kept."""
    if len(_line(record)) <= MAX_UNCHECKED_RECORD:
        return record
    place = f"{record['package']}@{record['version']}"
    for most in (40, 10, 3):
        for tool in record["tools"]:
            if (extra := len(tool["effects"]) - most) > 0:
                state.changes["left out: effects of very large records"] += extra
                tool["effects"] = sorted(tool["effects"], key=_openness)[:most]
                tool["gaps"] = [*tool["gaps"][: MAX_GAPS - 1], TRIMMED]
        if len(_line(record)) <= MAX_UNCHECKED_RECORD:
            state.note("trimmed: a very large record", place)
            return record
    state.note("tools left out: a record too large even when trimmed", place)
    return record | {"status": "unknown", "reason": "too large to keep", "tools": []}


def build_unchecked(sources: list[Path], checked: set[PackageKey]) -> tuple[list[dict], Build, int]:
    state, seen = Build(), 0
    kept: dict[PackageKey, dict] = {}
    for source in sources:
        with source.open("rb") as handle:
            for line in map_lines(handle):
                if not line.strip():
                    continue
                seen += 1
                try:
                    value = json.loads(line)
                    where = (
                        value["ecosystem"],
                        normalize_package(value["ecosystem"], value["package"]),
                    )
                except (ValueError, KeyError, TypeError):
                    # Also the last line of a file that is still being written.
                    state.note("dropped line: not a record", f"{source.name}, line {seen}")
                    continue
                if where in checked:
                    state.note("left out: packages the checked map has", value["package"])
                    continue
                record = state.record(slim(value, state))
                if record is None:
                    continue
                record = trim(record, state)
                key = _identity(record)[:2]
                if (other := kept.get(key)) is not None:
                    record = _better(other, record, state)
                kept[key] = record
    return sorted(kept.values(), key=lambda r: _identity(r)[:2]), state, seen


def _better(one: dict, other: dict, state: Build) -> dict:
    """The record to keep of two for one package."""
    if one == other:
        state.note("left out: the same record twice", one["package"])
        return one
    if one["version"] != other["version"]:
        state.note("left out: an older version of the same package", one["package"])
        return max(one, other, key=lambda r: version_order(r["version"]))
    # Two runs of the analyser on the same code; a time limit can cut one short.
    # Every tool here is partial, so the longer answer can only reject more.
    state.note("left out: the shorter of two answers for one version", one["package"])
    return max(one, other, key=lambda r: (r["status"] == "mapped", len(_line(r))))


# --- output ----------------------------------------------------------------


def _line(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def encode(records: list[dict]) -> bytes:
    """Gzip bytes with no file name and no time in the header."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as out:
        for record in records:
            out.write(_line(record))
    return buffer.getvalue()


def encode_blocks(records: list[dict]) -> tuple[bytes, bytes]:
    """The map as gzip blocks, which any gzip reader reads as one file, and its index."""
    payload, index = b"", []
    block: list[dict] = []
    size = 0
    for number, record in enumerate(records):
        block.append(record)
        size += len(_line(record))
        last = number + 1 == len(records)
        # A package never spans two blocks: the index names each block's first.
        if last or (size >= BLOCK and _identity(record)[:2] != _identity(records[number + 1])[:2]):
            index.append([*_identity(block[0])[:2], len(payload)])
            payload += encode(block)
            block, size = [], 0
    lines = {"schema_version": 1, "digest": sha256_prefixed(payload), "blocks": index}
    return payload, json.dumps(lines, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def report(records: list[dict], state: Build, seen: int, payload: bytes, *, full: bool) -> None:
    tools = [tool for record in records for tool in record["tools"]]
    coverage = Counter(tool["coverage"] for tool in tools)
    print(f"read {seen} record(s), wrote {len(records)}")
    print(f"  packages: {dict(Counter(record['status'] for record in records))}")
    print(f"  tools: {len(tools)} {dict(coverage)}")
    print(f"  {len(payload)} bytes, {sha256_prefixed(payload)}")
    changes = +state.changes
    print("changes:" if changes else "changes: none")
    for rule, count in changes.most_common():
        places = list(dict.fromkeys(state.places[rule]))
        print(f"  {count:6} {rule}")
        for place in places if full else places[:3]:
            print(f"           {place}")
        if not full and len(places) > 3:
            print(f"           … {len(places) - 3} more (--list)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, nargs="+", help="JSON Lines maps, plain or gzip")
    parser.add_argument("--unchecked", action="store_true", help="write the second tier")
    parser.add_argument("--output", type=Path, help="default: the bundled file")
    parser.add_argument("--list", action="store_true", help="print every change, not only counts")
    args = parser.parse_args()
    if not args.unchecked and len(args.source) > 1:
        parser.error("only --unchecked takes more than one source")
    output = args.output or DATA / (UNCHECKED_MAP if args.unchecked else BUNDLED_MAP)
    try:
        if args.unchecked:
            records, state, seen = build_unchecked(args.source, checked_packages())
        else:
            records, state, seen = build(args.source[0])
    except (EffectMapError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if not records:
        print("ERROR: no record is left; nothing written", file=sys.stderr)
        return 1
    # The proof that the loader takes all of it.
    wanted = frozenset(_identity(record)[:2] for record in records)
    output.parent.mkdir(parents=True, exist_ok=True)
    if args.unchecked:
        payload, index = encode_blocks(records)
        index_path = output.with_name(output.name.removesuffix(".jsonl.gz") + ".index.json")
        output.write_bytes(payload)
        index_path.write_bytes(index)
        loaded, unreadable, _ = read_indexed(output, index_path, wanted)
    else:
        payload = encode(records)
        output.write_bytes(payload)
        whole = load_effect_map(output, wanted)
        loaded, unreadable = whole.records, whole.unreadable
    if unreadable or loaded.keys() != wanted:
        print("ERROR: the loader refuses part of the written map", file=sys.stderr)
        return 1
    report(records, state, seen, payload, full=args.list)
    print(f"written to {output}")
    return 0


def checked_packages() -> set[PackageKey]:
    with (DATA / BUNDLED_MAP).open("rb") as handle:
        return {_identity(json.loads(line))[:2] for line in map_lines(handle)}


if __name__ == "__main__":
    sys.exit(main())
