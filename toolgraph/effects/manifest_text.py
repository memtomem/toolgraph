"""Put drafted rows into a governance file without losing what a person wrote.

The rows are inserted into the original text, so comments and layout survive.
The edited text is then parsed, and it is used only if it says exactly what was
intended; a layout the edit does not handle (a flow-style document, an alias)
is written out afresh instead, without its comments.
"""

from __future__ import annotations

import json
from typing import Any

import yaml
from pydantic import ValidationError

from toolgraph.models import DataAccess, Governance
from toolgraph.yaml_loader import MAX_YAML_BYTES, UniqueKeySafeLoader

HEADER = "# Drafted by `toolgraph effects draft`: review these rows before ingest-manifest."


class ManifestTextError(ValueError):
    """The complete file cannot be written."""


# The C parser reads a large draft about ten times faster. It only checks and
# locates here; ingest reads the file with its own loader.
_Loader: Any = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _CheckLoader(_Loader):
    """The fast loader with ingest's refusal of duplicate keys."""


_CheckLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    UniqueKeySafeLoader.yaml_constructors[yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG],
)


def _quoted(value: str) -> str:
    """*value* as a double-quoted YAML scalar on one line."""
    if value.isascii() and value.isprintable():
        return json.dumps(value)  # the two formats agree on these characters
    return yaml.dump(value, Dumper=yaml.SafeDumper, default_style='"', width=float("inf")).strip()


def _row_text(row: DataAccess) -> str:
    # One line a row: a fleet drafts hundreds, and a line can be searched,
    # sorted, compared and deleted.
    text = f"tool: {_quoted(row.tool)}, resource: {_quoted(row.resource)}, mode: {row.mode}"
    if (source := row.provenance) is not None:
        text += (
            f", provenance: {{source: {source.source}, confidence: {source.confidence}, "
            f"evidence: {_quoted(source.evidence or '')}}}"
        )
    return f"- {{{text}}}"


def _block(rows: list[DataAccess], column: int) -> str:
    pad = " " * column
    lines = [HEADER, *map(_row_text, rows)] if rows else []
    return "".join(f"{pad}{line}\n" for line in lines)


def _parse(text: str) -> dict[str, Any] | None:
    loader = _CheckLoader(text)
    try:
        value = loader.get_single_data()
    finally:
        loader.dispose()
    return {} if value is None else value


def _edited(text: str, rows: list[DataAccess], dropped: set[int]) -> str | None:
    """*text* with *rows* first in ``data_access`` and the *dropped* items cut."""
    root = yaml.compose(text, Loader=_Loader)
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    if root is None:
        return "".join(lines) + "data_access:\n" + _block(rows, 2)
    if not isinstance(root, yaml.MappingNode) or root.flow_style:
        return None
    found = [(k, v) for k, v in root.value if k.value == "data_access"]
    if not found:
        pad = " " * root.start_mark.column
        return "".join(lines) + f"{pad}data_access:\n" + _block(rows, root.start_mark.column + 2)
    key, sequence = found[0]
    if not isinstance(sequence, yaml.SequenceNode):
        return None
    start = key.start_mark.line
    if not sequence.value:
        if sequence.start_mark.line != sequence.end_mark.line:
            return None
        line = lines[start]
        lines[start] = (
            line[: sequence.start_mark.column].rstrip()
            + line[sequence.end_mark.column :].rstrip()
            + "\n"
            + _block(rows, key.start_mark.column + 2)
        )
        return "".join(lines)
    if sequence.flow_style:
        return None
    for index in dropped:
        item = sequence.value[index]
        first, last = item.start_mark.line, max(item.end_mark.line, item.start_mark.line + 1)
        # A block item's end mark is at the next token; the blank and comment
        # lines before that belong to whatever follows.
        while last > first + 1 and (
            not lines[last - 1].strip() or lines[last - 1].lstrip().startswith("#")
        ):
            last -= 1
        lines[first:last] = [""] * (last - first)
    lines = [line if line.strip() != HEADER else "" for line in lines]
    if len(dropped) == len(sequence.value) and not rows:
        lines[start] = lines[start].rstrip() + " []\n"
    # The rows go first. Ingest keeps the last of two entries for one
    # (tool, mode, resource), so a person's row always wins.
    lines.insert(start + 1, _block(rows, sequence.start_mark.column))
    return "".join(lines)


def merge_rows(
    text: str, governance: Governance, rows: list[DataAccess], dropped: set[int]
) -> tuple[bytes, Governance, bool]:
    """The complete file, the governance it states, and whether the layout was kept.

    *dropped* indexes ``governance.data_access``: rows an earlier draft wrote.
    """
    kept = [row for i, row in enumerate(governance.data_access) if i not in dropped]
    expected = governance.model_copy(update={"data_access": [*rows, *kept]})
    if not rows and not dropped:
        return text.encode("utf-8"), expected, True
    candidate = None
    try:
        candidate = _edited(text, rows, dropped)
    except (yaml.YAMLError, IndexError):
        candidate = None
    if candidate is None or not _states(candidate, expected):
        candidate = None
        data = _parse(text) or {}
        items = data.get("data_access") or []
        data["data_access"] = [
            *(row.model_dump() for row in rows),
            *(item for i, item in enumerate(items) if i not in dropped),
        ]
        rewritten = yaml.safe_dump(data, sort_keys=False, width=float("inf"), allow_unicode=True)
        if not _states(rewritten, expected):
            raise ManifestTextError("the drafted rows could not be merged into the governance file")
        payload = rewritten.encode("utf-8")
    else:
        payload = candidate.encode("utf-8")
    if len(payload) > MAX_YAML_BYTES:
        raise ManifestTextError(
            f"the complete file would exceed the {MAX_YAML_BYTES}-byte limit of ingest-manifest; "
            "draft for fewer servers, or govern a containing resource"
        )
    return payload, expected, candidate is not None


def _states(text: str, expected: Governance) -> bool:
    try:
        return Governance.model_validate(_parse(text)) == expected
    except (yaml.YAMLError, ValidationError, ValueError):
        return False
