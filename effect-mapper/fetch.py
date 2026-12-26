#!/usr/bin/env python3
"""fetch.py names.txt [--limit N]

Downloads the latest version of each npm package named in the file (one a line),
checks the archive against the registry's sha512, unpacks it into work/pkgs/ and
writes work/corpus.json. Nothing is installed and no package code runs.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import shutil
import tarfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from work import WORK, slug

MAX_UNPACKED = 120_000_000
NAME = re.compile(r"(@[a-z0-9_~-][a-z0-9._~-]*/)?[A-Za-z0-9~-][A-Za-z0-9._~-]*")


def get(url: str, limit: int = 200_000_000) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("too large")
    return body


def unpack(archive: bytes, target: Path) -> None:
    """The archive's one top folder as ``target/package``."""
    staging = target.with_name(target.name + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        if sum(member.size for member in tar) > MAX_UNPACKED:
            raise ValueError("too large unpacked")
        tar.extractall(staging, filter="data")
    top = [path for path in staging.iterdir() if path.is_dir()]
    if len(top) != 1:
        raise ValueError("the archive has no single top folder")
    if top[0].name != "package":
        top[0].rename(staging / "package")
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)


def weekly_downloads(name: str) -> int | None:
    query = urllib.parse.urlencode({"text": name, "size": 8})
    try:
        found = json.loads(get(f"https://registry.npmjs.org/-/v1/search?{query}"))["objects"]
        return next(o["downloads"]["weekly"] for o in found if o["package"]["name"] == name)
    except (OSError, ValueError, KeyError, StopIteration):
        return None


def fetch(name: str) -> dict:
    row = {"name": name}
    try:
        quoted = name.replace("/", "%2f")
        meta = json.loads(get(f"https://registry.npmjs.org/{quoted}/latest"))
        row |= {"version": meta["version"], "integrity": meta["dist"].get("integrity")}
        row["weekly"] = weekly_downloads(name)
        archive = get(meta["dist"]["tarball"])
        digest = "sha512-" + base64.b64encode(hashlib.sha512(archive).digest()).decode()
        if row["integrity"] != digest:
            raise ValueError("the archive does not match the registry's digest")
        unpack(archive, WORK / "pkgs" / slug(name))
    except (OSError, ValueError, KeyError, tarfile.TarError) as exc:
        row["skip"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument("names", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    names = list(dict.fromkeys(args.names.read_text(encoding="utf-8").split()))[: args.limit]
    if bad := [name for name in names if not NAME.fullmatch(name)]:
        raise SystemExit(f"not npm package names: {bad[:5]}")
    corpus = WORK / "corpus.json"
    rows = {}
    if corpus.exists():
        rows = {row["name"]: row for row in json.loads(corpus.read_text(encoding="utf-8"))}
    with ThreadPoolExecutor(8) as pool:
        for row in pool.map(fetch, names):
            rows[row["name"]] = row
            if "skip" in row:
                print(f"skipped {row['name']}: {row['skip']}")
    WORK.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows.values(), key=lambda row: -(row.get("weekly") or 0))
    corpus.write_text(json.dumps(ordered, indent=1), encoding="utf-8")
    print(f"{sum('skip' not in rows[n] for n in names)} of {len(names)} fetched")


if __name__ == "__main__":
    main()
