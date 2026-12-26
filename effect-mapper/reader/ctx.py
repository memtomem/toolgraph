#!/usr/bin/env python3
"""ctx.py <package>            the real tool list, the static result for each tool, where to look
ctx.py <package> --tool N…     the code followed for those tools (names or shell patterns)
"""

import argparse
import fnmatch
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from records import load_json, static_record
from work import WORK, slug


def shown(effect: dict) -> str:
    text = f"{effect['kind']} {effect['target']}"
    if effect.get("param"):
        text += f" param={effect['param']}"
    text += f" @{effect.get('evidence')}"
    return text + (f" ({effect['note'][:60]})" if effect.get("note") else "")


def print_code(path: Path, patterns: list[str]) -> None:
    for part in re.split(r"(?m)^(?=## )", path.read_text(encoding="utf-8")):
        head = part.split("\n", 1)[0]
        names = re.findall(r"[\w./:-]+", head)[1:2] or [head]
        if any(fnmatch.fnmatch(name, pattern) for pattern in patterns for name in names):
            print(part[:9000])


def main() -> None:
    parser = argparse.ArgumentParser(description="What is known about one package so far")
    parser.add_argument("package")
    parser.add_argument("--tool", nargs="+")
    args = parser.parse_args()
    name = slug(args.package)
    slices = WORK / "slices" / f"{name}.txt"
    if args.tool:
        print_code(slices, args.tool)
        return

    answer = load_json(WORK / "lists" / f"{name}.json")
    real = {tool["name"]: tool for tool in answer.get("tools") or []}
    if answer:
        print("sandbox list:", answer["status"], answer.get("error") or "", len(real), "tools")
    print("code:", WORK / "pkgs" / name / "package")
    print("slices:", slices, slices.stat().st_size if slices.exists() else "none")
    record = static_record(args.package)
    if record is None:
        print("no static record")
        return
    print(*(record.get(key) for key in ("package", "version", "status", "reason", "entry")))
    startup = [shown(e) for e in record.get("startup", []) if e["kind"] != "env_read"]
    print("startup:", startup[:12], "gaps:", (record.get("startup_gaps") or [])[:6])
    found = {tool["name"] for tool in record["tools"]}
    print("IN THE REAL LIST, NOT FOUND:", [tool for tool in real if tool not in found])
    if real:
        print("FOUND, NOT IN THE REAL LIST:", [tool for tool in found if tool not in real])
    for tool in record["tools"]:
        listed = real.get(tool["name"]) or {}
        hints = {k: v for k, v in (listed.get("annotations") or {}).items() if k.endswith("Hint")}
        about = (listed.get("description") or "")[:140]
        print(f"\n- {tool['name']} [{tool['coverage']}] hints:{hints} {about!r}")
        for effect in tool["effects"]:
            if effect["kind"] != "env_read":
                print("   ", shown(effect))
        for gap in (tool.get("gaps") or [])[:6]:
            print("    gap:", str(gap)[:170])


if __name__ == "__main__":
    main()
