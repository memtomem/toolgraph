#!/usr/bin/env python3
"""lint.py map.jsonl

Looks at each cited line (and two around it): does it exist, and does a
file_write cite something that can write? Prints totals and writes the doubtful
entries to work/maps/lint.json. A hint for a reader, not a verdict.
"""

import json
import re
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

from work import WORK, slug

READ_ONLY = re.compile(r"O_RDONLY|readFlags|open(?:Sync)?\([^)]*[\"']r[\"']")
WRITES = re.compile(r"O_CREAT|O_WRONLY|O_RDWR|writeFile")
WRITE_WORDS = re.compile(
    r"write|append|mkdir|unlink|rm\b|rmdir|rename|copy|save|create|chmod|utimes|touch|truncate"
    r"|symlink|download|toFile|path:|output|O_WRONLY|O_CREAT|db|open",
    re.IGNORECASE,
)


@lru_cache(maxsize=400)
def lines_of(path: Path) -> list[str] | None:
    return path.read_text(errors="ignore").split("\n") if path.is_file() else None


def judge(effect: dict, code: Path) -> str:
    match = re.fullmatch(r"(.+):(\d+)", effect.get("evidence") or "")
    if match is None or match[1].startswith("node_modules"):
        return "not checked"
    lines, number = lines_of(code / match[1]), int(match[2])
    if lines is None or number > len(lines):
        return "missing line"
    line = lines[number - 1]
    if len(line) > 1500:
        return "minified"
    if effect["kind"] == "file_write":
        if READ_ONLY.search(line) and not WRITES.search(line):
            return "a read-only open cited for a write"
        if not WRITE_WORDS.search("\n".join(lines[max(0, number - 3) : number + 2])):
            return "no word for writing near the line"
    return "ok"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    totals, doubtful = Counter(), []
    with open(sys.argv[1], encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            code = WORK / "pkgs" / slug(record["package"]) / "package"
            for tool in record["tools"]:
                for effect in tool["effects"]:
                    verdict = judge(effect, code)
                    totals[verdict] += 1
                    if verdict not in ("ok", "minified", "not checked"):
                        entry = [effect[key] for key in ("kind", "target", "evidence")]
                        doubtful.append([record["package"], tool["name"], *entry, verdict])
    (WORK / "maps" / "lint.json").write_text(json.dumps(doubtful, indent=1), encoding="utf-8")
    print(dict(totals))
    for (package, verdict), count in Counter((d[0], d[-1]) for d in doubtful).most_common(25):
        print(f"  {count:5} {package}: {verdict}")


if __name__ == "__main__":
    main()
