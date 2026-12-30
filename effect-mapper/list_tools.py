#!/usr/bin/env python3
"""list_tools.py [--limit N]

Starts each package of work/corpus.json in the sandbox, asks for its tool list
and saves the answer in work/lists/. Packages that already have one are skipped.
"""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

from work import WORK, slug

RECORDER = Path(__file__).resolve().parent / "sandbox" / "run.py"


def ask(row: dict) -> str:
    output = WORK / "lists" / f"{slug(row['name'])}.json"
    if output.exists():
        return "had a list"
    source = "pypi:" if row.get("ecosystem") == "pypi" else ""
    command = [sys.executable, RECORDER, "--package", f"{source}{row['name']}@{row['version']}"]
    with suppress(subprocess.TimeoutExpired):
        subprocess.run(
            [*command, "--list", "--clean", "--out", output], capture_output=True, timeout=170
        )
    if not output.exists():
        output.write_text(json.dumps({"status": "error", "error": "timeout"}), encoding="utf-8")
    return json.loads(output.read_text(encoding="utf-8"))["status"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    rows = json.loads((WORK / "corpus.json").read_text(encoding="utf-8"))
    rows = [row for row in rows if "skip" not in row][: args.limit]
    (WORK / "lists").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        for row, status in zip(rows, pool.map(ask, rows), strict=True):
            print(row["name"], status)


if __name__ == "__main__":
    main()
