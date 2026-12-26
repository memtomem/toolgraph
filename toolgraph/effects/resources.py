"""Resources for mapped effects, and which governed resources an effect can reach.

Two separate questions:

- Which resource does an effect itself get? A small fixed set of URIs, so the
  same effect always names the same node and an operator can govern it.
- Which resources the manifest already governs could the effect touch? This is
  a judgement for one draft, over-approximated and shown for review. It is not
  containment: ADR-0018 takes none from URI paths, and nothing here changes
  how a DENY is inherited in the graph.

An unreadable target counts as the widest target of its kind.
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit

from toolgraph.effects.effect_map import Effect
from toolgraph.models import Governance, GovernedByBinding, ServerSpec
from toolgraph.uris import (
    canonical_for_lookup,
    containment_identity_error,
    is_resource_ref,
)

NO_EFFECT = "effect:///none"
CONFIGURED = "<configured>"

# The root of each kind: "any file", "any host", "any program" and so on.
ROOTS = {
    "file": "file:///",
    "net": "net:///",
    "db": "database:///",
    "exec": "exec:///",
    "env": "env:///",
}
_FAMILY = {
    "file_read": "file",
    "file_write": "file",
    "net_read": "net",
    "net_write": "net",
    "db_read": "db",
    "db_write": "db",
    "exec": "exec",
    "env_read": "env",
}
_CONFIGURED_LEAF = {"file": "file", "net": "host", "db": "database", "exec": "program"}

# Schemes a governed resource may have to count as this kind.
_FILE_DATABASES = frozenset({"sqlite", "sqlite3", "duckdb"})
_SCHEMES = {
    "file": frozenset({"file"}) | _FILE_DATABASES,
    "net": frozenset({"net", "http", "https", "ws", "wss", "ftp", "ftps", "sftp"}),
    "db": frozenset(
        {"database", "db", "sql", "jdbc", "postgres", "postgresql", "mysql", "mariadb"}
        | {"mongodb", "mongodb+srv", "redis", "rediss", "mssql", "sqlserver", "oracle"}
        | {"clickhouse", "snowflake", "bigquery", "redshift", "cassandra", "cockroachdb"}
        | {"neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc"}
    )
    | _FILE_DATABASES,
    "exec": frozenset({"exec"}),
    "env": frozenset({"env"}),
}
KNOWN_SCHEMES = frozenset().union(*_SCHEMES.values())

_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?::\d{1,5})?")
_PROGRAM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,199}")
# A parameter or pattern inside a path. The value may hold `..`, so the fixed
# part around it promises nothing.
_PATTERN = re.compile(r"[{}*<>%\x00-\x1f\x7f]")
_ANCHOR = re.compile(r"(?:~|\$[A-Za-z_][A-Za-z0-9_]*)(?=/|$)")
# Directories a symbolic start can stand for, or lie in, on a usual system.
# "*" is any one segment.
_HOMES = (("home", "*"), ("users", "*"), ("root",))
_TEMPORARY = (("tmp",), ("var", "tmp"), ("var", "folders"), ("private", "tmp"), ("private", "var"))
_ANCHOR_PLACES = {"~": _HOMES, "$HOME": _HOMES, "$TMPDIR": _TEMPORARY}
# Programs whose arguments are themselves commands or code.
_INTERPRETERS = frozenset(
    {"sh", "bash", "zsh", "dash", "fish", "ksh", "cmd", "powershell", "pwsh", "env", "xargs"}
    | {"python", "python3", "node", "deno", "bun", "npx", "bunx", "uvx", "uv", "ruby", "perl"}
    | {"php", "osascript", "sudo", "ssh", "docker", "make"}
)


@dataclass(frozen=True)
class Target:
    """One effect's target, reduced to what this module can act on.

    ``wide`` means anything of the kind. ``configured`` means one thing that
    the operator's configuration picks. Otherwise ``value`` is the host, path,
    program or variable name.
    """

    family: str
    wide: bool = False
    configured: bool = False
    value: str = ""


def read_target(effect: Effect) -> Target:
    family, raw = _FAMILY[effect.kind], effect.target.strip()
    wide = Target(family, wide=True)
    if raw == CONFIGURED:
        return wide if family == "env" else Target(family, configured=True)
    if family == "net" and _HOST.fullmatch(raw):
        value = raw.lower()
    elif family == "file" and raw and not _PATTERN.search(raw):
        value = raw.replace("\\", "/")
    elif (
        _PROGRAM.fullmatch(raw) and raw.lower() not in _INTERPRETERS
        if family == "exec"
        else family == "env" and _ENV_NAME.fullmatch(raw)
    ):
        value = raw
    else:
        return wide
    target = Target(family, value=value)
    # A URI toolgraph would store in another form, or refuse as an identity,
    # must not be drafted; the kind's root always passes.
    return target if containment_identity_error(_fixed_uri(target)) is None else wide


def _fixed_uri(target: Target) -> str:
    if target.family == "net":
        return canonical_for_lookup(f"https://{target.value}/")
    path = target.value
    if target.family == "file":
        if not path.startswith("/") and not _ANCHOR.match(path):
            path = path if re.match(r"[A-Za-z]:/", path) else f"$CWD/{path}"
        path = quote(path.lstrip("/"), safe="/~$:._-+,=")
    return canonical_for_lookup(ROOTS[target.family] + path)


def effect_resource(target: Target, server: str) -> str:
    """The resource *target* itself is drafted on."""
    if target.wide:
        return ROOTS[target.family]
    if target.configured:
        # Named after the server: the map cannot say which file, host or
        # database it is, and two servers' configurations are two things.
        uri = f"configured:///{quote(server, safe='')}/{_CONFIGURED_LEAF[target.family]}"
        return uri if containment_identity_error(uri) is None else ROOTS[target.family]
    return _fixed_uri(target)


# --- what the manifest governs -------------------------------------------


@dataclass(frozen=True)
class GovernedResource:
    uri: str
    deny: bool  # itself or an authored container has a DENY policy
    scheme: str
    host: str
    path: tuple[str, ...]


@dataclass(frozen=True)
class GovernedResources:
    resources: tuple[GovernedResource, ...]

    def deny_uris(self) -> frozenset[str]:
        return frozenset(r.uri for r in self.resources if r.deny)

    def unmatched_deny(self) -> list[str]:
        """DENY resources no effect kind stands for: only exec ``*`` reaches them."""
        return [r.uri for r in self.resources if r.deny and r.scheme not in KNOWN_SCHEMES]


def _segments(path: str) -> tuple[str, ...]:
    """A path as comparable parts: dot segments resolved, case and form folded.

    Folding makes two paths that differ only in case count as one, which on
    some systems they are; it can only add rows to a draft.
    """
    plain = posixpath.normpath("/" + unquote(path).replace("\\", "/"))
    folded = unicodedata.normalize("NFC", plain).casefold()
    return tuple(part for part in folded.split("/") if part)


def _parsed(uri: str, *, deny: bool) -> GovernedResource:
    scheme = uri.partition(":")[0].lower() if is_resource_ref(uri) else ""
    try:
        parts = urlsplit(uri)
        host, path = parts.hostname or "", parts.path
    except ValueError:
        host, path = "", ""
    return GovernedResource(uri, deny, scheme, host.lower(), _segments(path))


def governed_resources(governance: Governance) -> GovernedResources:
    """Every resource the manifest governs, directly or through containment."""
    deny_policies = {p.id for p in governance.policies if p.effect == "DENY"}
    bound: dict[str, bool] = {}
    for mapping, resources_only in (
        (governance.governed_by, False),
        (governance.governed_resources, True),
    ):
        for ref, bindings in mapping.items():
            if not resources_only and not is_resource_ref(ref):
                continue
            policies = {b.policy if isinstance(b, GovernedByBinding) else b for b in bindings}
            if policies:
                uri = canonical_for_lookup(ref)
                bound[uri] = bound.get(uri, False) or bool(policies & deny_policies)
    children: dict[str, list[str]] = {}
    for pair in governance.resource_containment:
        children.setdefault(pair.parent, []).append(pair.child)
    # Ingest refuses a cycle, a second parent or a chain past the depth limit,
    # so a plain walk that visits each (resource, deny) once is enough.
    pending = list(bound.items())
    while pending:
        parent, deny = pending.pop()
        for child in children.get(parent, ()):
            if child not in bound or (deny and not bound[child]):
                bound[child] = deny
                pending.append((child, deny))
    return GovernedResources(tuple(_parsed(uri, deny=bound[uri]) for uri in sorted(bound)))


# --- reach ----------------------------------------------------------------


@dataclass(frozen=True)
class ServerPlaces:
    """The absolute paths and hosts named in one ``servers.yaml`` entry."""

    paths: tuple[tuple[str, ...], ...] = ()
    anchored: tuple[str, ...] = ()  # paths with a symbolic start, such as `~/notes`
    hosts: frozenset[str] = field(default_factory=frozenset)
    cwd: tuple[str, ...] | None = None


def server_places(spec: ServerSpec) -> ServerPlaces:
    values = [*spec.args, *spec.env.values(), *([spec.cwd] if spec.cwd else [])]
    paths, anchored, hosts = [], [], set()
    for raw in values:
        for value in {raw, raw.partition("=")[2]}:
            for piece in re.split(r"[,;]", value):
                piece = piece.strip()
                if "://" in piece:
                    try:
                        parts = urlsplit(piece)
                        hosts.add((parts.hostname or "").lower())
                    except ValueError:
                        continue
                    if parts.scheme.lower() in _SCHEMES["file"]:
                        paths.append(_segments(parts.path))
                elif _ANCHOR.match(piece):
                    anchored.append(piece)
                elif re.match(r"[A-Za-z]:[\\/]", piece):
                    paths.append(_segments(piece))
                elif piece.startswith("/"):
                    paths.extend(_segments(p) for p in piece.split(":"))
                elif _HOST.fullmatch(piece):
                    hosts.add(piece.lower().partition(":")[0])
    return ServerPlaces(
        tuple(paths),
        tuple(anchored),
        frozenset(hosts - {""}),
        _segments(spec.cwd) if spec.cwd else None,
    )


def _related(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Whether one path is the other or holds it, by whole segments."""
    size = min(len(one), len(other))
    return one[:size] == other[:size]


def _anchored_related(governed: tuple[str, ...], value: str, places: ServerPlaces) -> bool:
    """`_related` for a path whose start is symbolic (`~/a`, `$TMPDIR/b`)."""
    anchor = value.partition("/")[0]
    rest = value[len(anchor) :]
    if ".." in rest.split("/"):
        return True
    if anchor == "$CWD" and places.cwd is not None:
        return _related(governed, places.cwd + _segments(rest))
    suffix = _segments(rest)
    # The directory in front of the suffix is unknown, so any one will do.
    if not suffix or any(_related(governed[at:], suffix) for at in range(len(governed))):
        return True
    return any(
        len(governed) <= len(place)
        and all(want in ("*", got) for want, got in zip(place, governed, strict=False))
        for place in _ANCHOR_PLACES.get(anchor, ())
    )


def _at_configured_place(resource: GovernedResource, places: ServerPlaces) -> bool:
    if resource.host and resource.host in places.hosts:
        return True
    if resource.scheme not in _SCHEMES["file"]:
        return False
    return any(_related(resource.path, p) for p in places.paths) or any(
        _anchored_related(resource.path, value, places) for value in places.anchored
    )


_DB_FILE = ("db", "file")  # a database can be a plain file


def reaches(target: Target, resource: GovernedResource, places: ServerPlaces) -> bool:
    """Whether an effect on *target* could touch *resource*."""
    if target.family == "exec" and target.wide:
        return True  # a chosen command can do anything
    in_kind = resource.scheme in _SCHEMES[target.family]
    if in_kind and resource.uri == ROOTS[target.family]:
        return True
    if target.wide:
        # A chosen connection string can also open a database file.
        return in_kind or (target.family, resource.scheme) == _DB_FILE
    if target.configured:
        # One database per server is the rule, and connection strings differ
        # in too many ways to compare, so a governed database counts.
        return (target.family == "db" and in_kind) or (
            _at_configured_place(resource, places)
            and (in_kind or target.family == "exec" or (target.family, resource.scheme) == _DB_FILE)
        )
    if target.family == "exec":
        # The program is known, what it opens is not: the places this server
        # is pointed at are within its reach.
        return resource.uri == _fixed_uri(target) or _at_configured_place(resource, places)
    if not in_kind:
        return False
    if target.family == "net":
        return resource.host == _parsed(_fixed_uri(target), deny=False).host
    if target.family == "file":
        return _file_reaches(target.value, resource.path, places)
    return resource.uri == _fixed_uri(target)


def _file_reaches(value: str, governed: tuple[str, ...], places: ServerPlaces) -> bool:
    if value.startswith("/") or re.match(r"[A-Za-z]:/", value):
        return _related(governed, _segments(value))
    if not _ANCHOR.match(value):
        value = f"$CWD/{value}"
    return _anchored_related(governed, value, places)
