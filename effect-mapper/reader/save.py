#!/usr/bin/env python3
"""save.py <package> <fixes.json> [--on-read]

Applies a reader's verdicts and writes work/maps/read/<slug>.json. The starting
point is the static record, or with --on-read the record a reader saved before.

fixes.json:
    {"status": "mapped" | "unknown", "reason": null,
     "tools": {"<name or shell pattern>": {
         "add": [EFFECT], "drop": [{"kind": K, "target": T}],
         "set": [EFFECT],                       replaces all effects
         "coverage": "complete" | "partial" | "unknown", "gaps": [...]}},
     "startup": {"add": [...], "drop": [...], "set": [...]},
     "remove_tools": [names],
     "checked": [names or patterns read and confirmed as they are]}

A pattern applies to every tool it matches; exact names are applied after
patterns. A new name creates a tool. Nothing is saved when an effect has no
target or kind, or cites a line that does not exist.
"""

import argparse
import fnmatch
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from records import KINDS, current_record, load_json, static_record
from work import WORK, slug


class Verdicts:
    def __init__(self, package: str, record: dict) -> None:
        self.code = WORK / "pkgs" / slug(package) / "package"
        self.tools = {tool["name"]: tool for tool in record["tools"]}
        self.problems: list[str] = []

    def effect(self, given: dict) -> dict:
        effect = {"param": None, "note": None, **given, "how": "read"}
        if effect.get("kind") not in KINDS or not effect.get("target"):
            self.problems.append(f"kind or target: {given}")
        match = re.fullmatch(r"(.+):(\d+)", effect.get("evidence") or "")
        if match is None:
            self.problems.append(f"evidence must be file:line: {given}")
        elif not match[1].startswith(("node_modules/", "site-packages/")):
            path = self.code / match[1]
            text = path.read_bytes() if path.is_file() else b""
            if len(text.splitlines()) < int(match[2]):
                self.problems.append(f"evidence line does not exist: {effect['evidence']}")
        return effect

    def blank(self, name: str) -> dict:
        blank = {"name": name, "coverage": "unknown", "gaps": ["not read"], "effects": []}
        return self.tools.setdefault(name, blank)

    def changed(self, effects: list[dict], fix: dict) -> list[dict]:
        if "set" in fix:
            effects = [self.effect(effect) for effect in fix["set"]]
        for drop in fix.get("drop", []):
            effects = [
                effect
                for effect in effects
                if effect["kind"] != drop["kind"]
                or drop.get("target") not in (None, effect["target"])
            ]
        for given in fix.get("add", []):
            effect = self.effect(given)
            same = [effect.get(key) for key in ("kind", "target", "param")]
            effects = [
                other
                for other in effects
                if [other["kind"], other["target"], other.get("param")] != same
            ] + [effect]
        return effects

    def apply(self, name: str, fix: dict) -> None:
        tool = self.blank(name)
        tool["effects"] = self.changed(tool["effects"], fix)
        tool["coverage"] = fix.get("coverage", tool["coverage"])
        if "gaps" in fix or fix.get("coverage") == "complete":
            tool["gaps"] = fix.get("gaps", [])
        tool["reader"] = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument("package")
    parser.add_argument("fixes", type=Path)
    parser.add_argument("--on-read", action="store_true")
    args = parser.parse_args()
    record = (current_record if args.on_read else static_record)(args.package)
    if record is None:
        raise SystemExit("no record to start from")
    fixes = json.loads(args.fixes.read_text(encoding="utf-8"))
    verdicts = Verdicts(args.package, record)
    tools = verdicts.tools
    for tool in load_json(WORK / "lists" / f"{slug(args.package)}.json").get("tools") or []:
        verdicts.blank(tool["name"])

    given = fixes.get("tools", {})
    exact = {name for name in given if name in tools or not re.search(r"[*?\[]", name)}
    for pattern in [name for name in given if name not in exact]:
        names = fnmatch.filter(tools, pattern)
        if not names:
            verdicts.problems.append(f"no tool matches {pattern}")
        for name in names:
            verdicts.apply(name, given[pattern])
    for name in exact:
        verdicts.apply(name, given[name])
    for pattern in fixes.get("checked", []):
        for name in fnmatch.filter(tools, pattern):
            tools[name]["reader"] = True
    for name in fixes.get("remove_tools", []):
        tools.pop(name, None)
    verdicts.problems += [
        f"{tool['name']}: complete with gaps"
        for tool in tools.values()
        if tool["coverage"] == "complete" and tool.get("gaps")
    ]
    record["startup"] = verdicts.changed(record.get("startup") or [], fixes.get("startup", {}))
    if verdicts.problems:
        raise SystemExit("NOT SAVED:\n" + "\n".join(verdicts.problems[:20]))

    record["tools"] = list(tools.values())
    record["status"] = fixes.get("status", record["status"])
    record["reason"] = fixes.get("reason") if record["status"] == "unknown" else None
    output = WORK / "maps" / "read" / f"{slug(args.package)}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    coverage = dict(Counter(tool["coverage"] for tool in tools.values()))
    unread = sum(not tool.get("reader") for tool in tools.values())
    print(
        f"saved {args.package}: {record['status']}, {len(tools)} tools {coverage}, {unread} unread"
    )


if __name__ == "__main__":
    main()
