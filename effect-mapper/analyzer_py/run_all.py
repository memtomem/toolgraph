#!/usr/bin/env python3
"""run_all.py [--limit N] [--jobs N] [--out FILE] [--no-slices] [--force] [--deps]

Analyses the PyPI packages of work/corpus.json, most downloaded first, and appends one record a line
to work/maps/static.jsonl. The code followed for each tool goes to work/slices/, where
reader/ctx.py looks. Versions already in the output are skipped, so a run can be stopped and
started again. Each package has a process of its own, with a limit on time and memory.

With --deps, calls are followed into dependencies too, when the sandbox has installed the package
(work/sandbox/installs/).
"""

import argparse
import json
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from analyze import unknown
from work import WORK, slug

SECONDS = 40


def limit_memory(megabytes: int = 1300) -> None:
    """In the child, before it starts. 256 MB of it is the room for a deep stack."""
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (megabytes << 20, megabytes << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def installed(name: str) -> Path | None:
    """The site-packages folder the sandbox made for the package, when there is one."""
    base = WORK / "sandbox" / "installs"
    for d in sorted(base.glob(f"pypi*{slug(name)}*")) if base.is_dir() else ():
        for site in (
            d,
            *d.glob("lib/python3*/site-packages"),
            *d.glob("*/lib/python3*/site-packages"),
        ):
            if any(site.glob("*.dist-info")):
                return site
    return None


def analyse(row: dict, slices: Path | None, deps: bool) -> dict:
    name = slug(row["name"])
    folder = WORK / "pkgs" / name / "package"
    command = [sys.executable, "-I", str(HERE / "analyze.py"), str(folder), "--compact"]
    command += ["--meta", json.dumps(row)]
    if slices is not None:
        command += ["--slices", str(slices), "--slice-name", name]
    listed = WORK / "lists" / f"{name}.json"
    if listed.exists():
        found = json.loads(listed.read_text(encoding="utf-8"))
        if found.get("tools"):
            command += ["--list", str(listed)]
    if deps and (site := installed(row["name"])):
        command += ["--deps", str(site)]
    began = time.monotonic()
    try:
        done = subprocess.run(
            command, capture_output=True, timeout=SECONDS, preexec_fn=limit_memory, cwd="/"
        )
        record = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        record = unknown(folder, row, "analysis hard time limit reached")
    except ValueError:
        said = done.stderr.decode("utf-8", "replace")
        why = "analysis ran out of memory" if "Memory" in said else "analyzer process stopped"
        record = unknown(folder, row, why)
    record["ms"] = round((time.monotonic() - began) * 1000)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--out", type=Path, default=WORK / "maps" / "static.jsonl")
    parser.add_argument("--no-slices", action="store_true")
    parser.add_argument("--force", action="store_true", help="start the output file again")
    parser.add_argument("--deps", action="store_true")
    args = parser.parse_args()

    rows = json.loads((WORK / "corpus.json").read_text(encoding="utf-8"))
    rows = [r for r in rows if r.get("ecosystem") == "pypi" and "skip" not in r]
    done = set()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.force:
        args.out.unlink(missing_ok=True)
    if args.out.exists():
        with args.out.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                    done.add((record["package"], record["version"]))
                except (ValueError, KeyError):
                    continue  # the line a stopped run was writing
        if not args.out.read_bytes().endswith(b"\n") and args.out.stat().st_size:
            with args.out.open("a", encoding="utf-8") as handle:
                handle.write("\n")
    todo = [r for r in rows if (r["name"], r["version"]) not in done]
    todo = [r for r in todo if (WORK / "pkgs" / slug(r["name"]) / "package").is_dir()]
    todo.sort(key=lambda r: -(r.get("weekly") or 0))
    todo = todo[: args.limit]
    print(f"{len(done)} done, {len(todo)} to do", flush=True)
    slices = None if args.no_slices else WORK / "slices"
    if slices is not None:
        slices.mkdir(parents=True, exist_ok=True)
    lock, tally = threading.Lock(), Counter()

    def one(row: dict) -> None:
        record = analyse(row, slices, args.deps)
        with lock:
            with args.out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            tally[record["status"]] += 1
            if tally.total() % 25 == 0:
                print(tally.total(), dict(tally), flush=True)

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(one, todo))
    print("finished", tally.total(), dict(tally))


if __name__ == "__main__":
    main()
