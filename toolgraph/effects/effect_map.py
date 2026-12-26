"""Read an effect map: what each tool of a published MCP server does, with evidence.

A map is JSON Lines, one object per package version
(``contracts/effect-map.schema.json``). It can hold thousands of packages and a
fleet names a few, so a line is parsed only when it holds a wanted name.

A map is data from someone else's analysis of third-party code. Every string in
it is untrusted: names and versions must match a strict form, and evidence and
notes are refused or scrubbed by the repository's credential rules before they
are shown or stored.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import zlib
from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from importlib.resources import as_file, files
from pathlib import Path
from typing import BinaryIO, Literal
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from toolgraph.effects.launch import NPM_NAME, PYPI_NAME, normalize_package
from toolgraph.errors import ValueFreeError
from toolgraph.markdown_display import visible_controls
from toolgraph.models import refuse_credential_identity
from toolgraph.redaction import display_path, is_credential_shaped, redact_text

# Both limits count decompressed bytes, so a small archive cannot unpack into
# more than a plain map may hold. Lines are read one at a time and never kept.
MAX_RECORD_BYTES = 16_000_000
MAX_MAP_BYTES = 512_000_000
BUNDLED_MAP = "effect-map.jsonl.gz"
_GZIP_MAGIC = b"\x1f\x8b"
WITHHELD_EVIDENCE = "evidence withheld"
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+!_-]{0,99}")
_MAX_TEXT = 300

# READS or WRITES for each kind of outside effect. ``local_state`` stays in the
# server's memory and gets no row.
MODES: dict[str, Literal["READS", "WRITES"]] = {
    "file_read": "READS",
    "net_read": "READS",
    "db_read": "READS",
    "env_read": "READS",
    "file_write": "WRITES",
    "net_write": "WRITES",
    "db_write": "WRITES",
    "exec": "WRITES",
}
LOCAL_STATE = "local_state"


class EffectMapError(ValueError):
    """The map cannot be used; the message quotes none of it."""


def safe_text(value: str | None) -> str | None:
    """Map free text for a report: scrubbed, on one line, bounded."""
    if value is None:
        return None
    text = visible_controls(redact_text(value))
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1] + "…"


class _MapModel(BaseModel):
    # Fields a newer map adds are ignored; a value of the wrong type is not.
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


class Effect(_MapModel):
    kind: str
    target: str
    param: str | None = None
    evidence: str
    how: str
    note: str | None = None

    @field_validator("evidence")
    @classmethod
    def _evidence_is_storable(cls, value: str) -> str:
        # It becomes an edge's evidence in the manifest and the graph, so a
        # credential-shaped value is withheld whole rather than scrubbed. It
        # names a file and a line, so a URI has no place in it either: one that
        # does not parse would make later reports refuse the whole graph.
        if (
            not value.strip()
            or len(value) > _MAX_TEXT
            or "://" in unquote(value)
            or is_credential_shaped(value)
            or redact_text(value) != value
        ):
            return WITHHELD_EVIDENCE
        return visible_controls(value)


class MappedTool(_MapModel):
    name: str
    coverage: Literal["complete", "partial", "unknown"]
    gaps: list[str] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name_is_key_safe(cls, value: str) -> str:
        if not value or "::" in value or visible_controls(value) != value:
            raise ValueFreeError("tool name cannot be part of a tool key")
        return refuse_credential_identity("tool name", value)

    @property
    def readable(self) -> bool:
        """Whether every recorded effect has a kind this release understands."""
        return all(e.kind in MODES or e.kind == LOCAL_STATE for e in self.effects)


class PackageRecord(_MapModel):
    ecosystem: Literal["npm", "pypi"]
    package: str
    version: str
    status: Literal["mapped", "unknown"]
    reason: str | None = None
    startup: list[Effect] = Field(default_factory=list)
    tools: list[MappedTool] = Field(default_factory=list)

    @field_validator("package")
    @classmethod
    def _package_is_a_registry_name(cls, value: str) -> str:
        if not (NPM_NAME.fullmatch(value) or PYPI_NAME.fullmatch(value)):
            raise ValueFreeError("package is not a registry name")
        return value

    @field_validator("version")
    @classmethod
    def _version_is_plain(cls, value: str) -> str:
        if not _VERSION.fullmatch(value):
            raise ValueFreeError("version is not a plain version")
        return value

    @field_validator("tools")
    @classmethod
    def _tools_are_unique(cls, value: list[MappedTool]) -> list[MappedTool]:
        if len({tool.name for tool in value}) != len(value):
            raise ValueFreeError("a tool is listed twice")
        return value


PackageKey = tuple[str, str]  # (ecosystem, normalized package name)


@dataclass(frozen=True)
class EffectMap:
    """The records of the wanted packages, and the digest of the whole map."""

    source: str
    digest: str
    records: dict[PackageKey, dict[str, PackageRecord]] = field(default_factory=dict)
    # Packages with a record that is malformed or given twice. Nothing about
    # them is used: which half is right cannot be told.
    unreadable: frozenset[PackageKey] = frozenset()

    def versions(self, key: PackageKey) -> dict[str, PackageRecord]:
        return self.records.get(key, {})


def version_order(version: str) -> tuple:
    """Newest last, well enough to suggest which mapped version to pin."""
    release, _, _ = version.partition("+")
    numbers = re.match(r"\d+(?:\.\d+)*", release)
    if numbers is None:
        return ((), 0, version)
    return (
        tuple(int(part) for part in numbers.group().split(".")),
        int(numbers.end() == len(release)),  # 1.0.0-rc.1 sorts before 1.0.0
        version,
    )


_PACKAGE_KEY = b'"package"'
_PACKAGE_VALUE = re.compile(rb'\s*:\s*("(?:[^"\\]|\\.)*")')


def _may_describe(line: bytes, names: frozenset[str]) -> bool:
    """Whether *line* gives a ``package`` key one of the normalized *names*.

    Inside a JSON string the quotes are escaped, so the key's bytes are only
    ever found at a key, or at a value that no colon follows.
    """
    at = line.find(_PACKAGE_KEY)
    while at != -1:
        at += len(_PACKAGE_KEY)
        if match := _PACKAGE_VALUE.match(line, at):
            try:
                name = json.loads(match.group(1))
            except ValueError:
                return True  # let the full parse report it
            if name in names or normalize_package("pypi", name) in names:
                return True
        at = line.find(_PACKAGE_KEY, at)
    return False


def map_lines(handle: BinaryIO) -> Iterator[bytes]:
    """The map's lines, plain or gzip, within the size limits.

    The first bytes decide, not the file name: a plain map named ``.gz`` and
    an archive without the suffix both read.
    """
    compressed = handle.read(2) == _GZIP_MAGIC
    handle.seek(0)
    source = gzip.GzipFile(fileobj=handle, mode="rb") if compressed else handle
    total = 0
    try:
        while line := source.readline(MAX_RECORD_BYTES + 1):
            total += len(line)
            if len(line) > MAX_RECORD_BYTES or total > MAX_MAP_BYTES:
                raise EffectMapError("the effect map exceeds its size limit")
            yield line
    except (EOFError, gzip.BadGzipFile, zlib.error):
        raise EffectMapError("the effect map is a damaged gzip file") from None


def load_effect_map(path: Path | None, wanted: Iterable[PackageKey]) -> EffectMap:
    """The *wanted* packages' records from *path*, or from the bundled map.

    The other lines are only counted, so an error in them goes unseen here; the
    schema is for whoever publishes a map.
    """
    wanted = frozenset(wanted)
    bundled = files("toolgraph.effects").joinpath("data", BUNDLED_MAP)
    source = "bundled" if path is None else display_path(path)
    names = frozenset(name for _, name in wanted)
    records: dict[PackageKey, dict[str, PackageRecord]] = {}
    unreadable: set[PackageKey] = set()
    with (
        as_file(bundled) if path is None else nullcontext(path) as location,
        location.open("rb") as handle,
    ):
        # Of the file as it is stored, so `sha256sum` gives the same value.
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
        handle.seek(0)
        for line in map_lines(handle):
            if not _may_describe(line, names):
                continue
            try:
                value = json.loads(line)
            except (ValueError, RecursionError):
                raise EffectMapError("the effect map holds a line that is not valid JSON") from None
            if not isinstance(value, dict):
                raise EffectMapError("the effect map holds a line that is not a JSON object")
            ecosystem, package = value.get("ecosystem"), value.get("package")
            if not isinstance(ecosystem, str) or not isinstance(package, str):
                continue
            key = (ecosystem, normalize_package(ecosystem, package))
            if key not in wanted:
                continue  # another package's record that mentions a wanted name
            try:
                record = PackageRecord.model_validate(value)
            except ValidationError:
                unreadable.add(key)
                continue
            if record.version in records.setdefault(key, {}):
                unreadable.add(key)
            records[key][record.version] = record
    for key in unreadable:
        records.pop(key, None)
    return EffectMap(source, f"sha256:{digest}", records, frozenset(unreadable))
