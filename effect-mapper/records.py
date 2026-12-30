"""Reading and naming records in the work folder."""

import json
from pathlib import Path

from work import WORK, slug

KINDS = frozenset(
    {"file_read", "file_write", "net_read", "net_write", "db_read", "db_write"}
    | {"exec", "local_state", "env_read"}
)


def load_json(path: Path) -> dict:
    """The object in *path*, or an empty one when there is no such file."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def static_record(package: str) -> dict | None:
    """The record a reader starts from: the package's own file, else the analyser's."""
    if own := load_json(WORK / "maps" / "static" / f"{slug(package)}.json"):
        return own
    path = WORK / "maps" / "static.jsonl"
    if path.exists():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if package in line[:300] and (record := json.loads(line))["package"] == package:
                    return record
    return None


def current_record(package: str) -> dict | None:
    """The reader's record when there is one, else the static one."""
    return load_json(WORK / "maps" / "read" / f"{slug(package)}.json") or static_record(package)
