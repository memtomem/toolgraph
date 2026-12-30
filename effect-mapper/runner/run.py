#!/usr/bin/env python3
"""run.py <package> [plan.json]

Runs the plan in the sandbox and saves work/outs/<slug>.json (more runs:
<slug>.2.json and so on). Then prints, for all runs of the package, what they
SAW THAT THE MAP LACKS, and the calls that did nothing useful. Without a plan it
only compares the runs there are.
"""

import argparse
import fnmatch
import glob
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from records import current_record
from work import WORK, slug

RECORDER = HERE.parent / "sandbox" / "run.py"
_ANCHOR = re.compile(r"\$(CWD|PKG|TMPDIR)|~|<package>")


def covers(mapped: dict, seen: dict) -> bool:
    """Whether a map entry accounts for an effect the sandbox saw."""
    if mapped["kind"] != seen["kind"]:
        return False
    target, actual = str(mapped["target"]), str(seen["target"])
    if target == actual or target in ("*", "<configured>") or target.startswith("{"):
        return True
    if mapped["kind"].startswith("file"):
        # The map may name a folder and the run a file in it, or the reverse.
        one, other = _ANCHOR.sub("", target).rstrip("/*"), _ANCHOR.sub("", actual)
        if one and (one in other or other in one):
            return True
    return fnmatch.fnmatch(actual, target)


def compare(package: str, outputs: list[Path]) -> None:
    record = current_record(package)
    if record is None:
        raise SystemExit("no record to compare with")
    tools = {tool["name"]: tool for tool in record["tools"]}
    missing: dict[tuple, list[str]] = {}
    failed, called = {}, set()
    for path in outputs:
        run = json.loads(path.read_text(encoding="utf-8"))
        if not run.get("calls"):
            tail = (run.get("stderr_tail") or "")[-300:]
            print(path.name, "status", run.get("status"), run.get("error"), tail)
        for call in run.get("calls") or []:
            name, tool = call["tool"], tools.get(call["tool"])
            called.add(name)
            if call["outcome"] != "ok":
                failed[name] = (call["outcome"], str(call.get("response"))[:160])
            for effect in call.get("effects") or []:
                if effect.get("minor") or effect["kind"] in ("env_read", "local_state"):
                    continue
                if tool and any(covers(mapped, effect) for mapped in tool["effects"]):
                    continue
                detail = str((effect.get("detail") or [""])[0])[:110]
                key = (effect["kind"], str(effect["target"]), effect.get("param"), detail)
                missing.setdefault(key, []).append(name)
    print(f"{package}: {len(called)}/{len(tools)} tools called")
    print("NOT IN THE MAP:" if missing else "nothing missing from the map in these runs")
    for key, names in sorted(missing.items(), key=lambda item: -len(item[1])):
        where = [
            f"{name}[{tools[name]['coverage'] if name in tools else 'tool not in map'}]"
            for name in dict.fromkeys(names)
        ]
        print("  ", *key, "<-", len(where), "tools:", ", ".join(where[:12]))
    if failed:
        print("not ok:")
        for name, (outcome, response) in list(failed.items())[:25]:
            print("  ", name, outcome, response)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument("package")
    parser.add_argument("plan", type=Path, nargs="?")
    args = parser.parse_args()
    folder, name = WORK / "outs", slug(args.package)
    folder.mkdir(parents=True, exist_ok=True)
    outputs = [
        folder / f"{name}.json",
        *map(Path, glob.glob(f"{glob.escape(str(folder / name))}.[0-9]*.json")),
    ]
    outputs = [path for path in outputs if path.exists()]
    if args.plan:
        record = current_record(args.package)
        if record is None:
            raise SystemExit("no record: the sandbox runs the version that is mapped")
        output = folder / f"{name}{f'.{len(outputs) + 1}' if outputs else ''}.json"
        source = "pypi:" if record.get("ecosystem") == "pypi" else ""
        spec = f"{source}{args.package}@{record['version']}"
        command = [sys.executable, RECORDER, "--package", spec]
        try:
            # No --clean: the next run of this package reuses the install.
            run = subprocess.run(
                [*command, "--plan", args.plan, "--out", output],
                capture_output=True,
                text=True,
                timeout=170,
            )
            print((run.stdout + run.stderr)[-400:])
        except subprocess.TimeoutExpired:
            print("timeout")
        if output.exists():
            outputs.append(output)
    compare(args.package, outputs)


if __name__ == "__main__":
    main()
