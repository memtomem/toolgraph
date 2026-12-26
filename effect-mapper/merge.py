#!/usr/bin/env python3
"""merge.py

Puts the readers' records (work/maps/read/) over the analyser's
(work/maps/static.jsonl) and writes work/maps/merged.jsonl, the input of
scripts/build_effect_map.py.

Only a reader makes a tool complete: one that the analyser alone called complete
is written as partial. Startup effects of the analyser are left out, because
nobody checks them.
"""

import json
from collections import Counter

from work import WORK

FIELDS = ("ecosystem", "package", "version", "integrity", "weekly_downloads", "status", "reason")
EFFECT_FIELDS = ("kind", "target", "param", "evidence", "how", "note")
UNCHECKED = "not yet checked by a reader"


def clean(record: dict, *, read: bool) -> dict:
    result = {name: record.get(name) for name in FIELDS} | {"startup": [], "tools": []}
    for tool in record["tools"]:
        gaps = [str(gap)[:200] for gap in tool.get("gaps") or []]
        coverage = tool["coverage"]
        if coverage == "complete" and not read:
            gaps = gaps or [UNCHECKED]
        if coverage == "complete" and gaps:
            coverage = "partial"
        effects = {}
        for effect in tool["effects"]:
            key = (effect["kind"], effect["target"], effect.get("param"))
            effects.setdefault(key, {name: effect.get(name) for name in EFFECT_FIELDS})
        result["tools"].append(
            {
                "name": tool["name"],
                "coverage": coverage,
                "gaps": gaps,
                "effects": list(effects.values()),
            }
        )
    if result["status"] != "mapped" or not result["tools"]:
        result |= {"status": "unknown", "reason": result["reason"] or "no tools found"}
    return result


def main() -> None:
    maps = WORK / "maps"
    static = {}
    with (maps / "static.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            static[record["package"]] = record
    read = {}
    for path in sorted((maps / "read").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        read[record["package"]] = record
    records = [
        clean(read.get(name, record), read=name in read) for name, record in (static | read).items()
    ]
    with (maps / "merged.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    coverage = Counter(tool["coverage"] for record in records for tool in record["tools"])
    print(f"{len(records)} packages, {len(read)} read by a reader, tools: {dict(coverage)}")


if __name__ == "__main__":
    main()
