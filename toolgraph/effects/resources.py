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
from functools import lru_cache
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
_CONFIGURED_LEAF = {
    "file": "file",
    "net": "host",
    "db": "database",
    "exec": "program",
    "env": "environment",
}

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

_HOST = re.compile(r"(?:\[::1\]|[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?::\d{1,5})?")
_HOST_PATTERN = re.compile(r"[A-Za-z0-9.*_-]*[A-Za-z0-9_-]\.[A-Za-z0-9-]+")
_AWS_DOMAINS = (".amazonaws.com", ".amazonaws.com.cn", ".api.aws")
_AWS_REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-\d")
_PROGRAM = re.compile(r"(?=.{1,100}$)[A-Za-z0-9][A-Za-z0-9._+-]*(?: [A-Za-z0-9][A-Za-z0-9._+-]*)*")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,199}")
# A parameter inside a path. The value may hold `..`, so the fixed part around
# it promises nothing. (A `*` without a parameter is a name the code makes up,
# and stays where the path says.)
_CHOSEN = re.compile(r"[{}<>%\x00-\x1f\x7f]")
_ANCHOR = re.compile(r"(?:~|\$[A-Za-z_][A-Za-z0-9_]*)(?=/|$)")
_LOOPBACK = re.compile(r"^(?:127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?=:|$)")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "0.0.0.0", "::1"})
# Directories a symbolic start can stand for, or lie in, on a usual system.
# "*" is any one segment.
_HOMES = (("home", "*"), ("users", "*"), ("root",))
_MAC_TEMPORARY = ("var", "folders", "*", "*", "t")
_TEMPORARY = (("tmp",), ("var", "tmp"), _MAC_TEMPORARY, ("private", *_MAC_TEMPORARY))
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
    program or variable name; in a host or a path, ``*`` stands for any text.
    """

    family: str
    wide: bool = False
    configured: bool = False
    value: str = ""


def is_program_name(text: str) -> bool:
    """Whether *text* names one program, by its name or its path."""
    return _PROGRAM.fullmatch(re.split(r"[/\\]", text)[-1]) is not None


def read_target(effect: Effect) -> Target:
    return _read_target(effect.kind, effect.target.strip(), effect.param is not None)


@lru_cache(maxsize=4096)
def _read_target(kind: str, raw: str, has_param: bool) -> Target:
    family = _FAMILY[kind]
    if raw == CONFIGURED or (family == "file" and re.match(rf"{CONFIGURED}/[^{{]*$", raw)):
        return Target(family, wide=family == "env", configured=family != "env")
    if family == "db" and re.match(r"[~$/]", raw):
        family = "file"  # a database that is one local file
    # With a parameter, a pattern is only as narrow as its caller.
    pattern = "*" in raw and not has_param
    value = ""
    if family == "net":
        if _HOST.fullmatch(raw) or (pattern and _HOST_PATTERN.fullmatch(raw)):
            value = _LOOPBACK.sub("localhost", raw.lower())
    elif family == "file":
        path = raw.replace("\\", "/")
        if not _CHOSEN.search(path) and (pattern or "*" not in path) and path.strip("*/"):
            value = path
    elif family == "exec":
        program = re.split(r"[/\\]", raw)[-1]
        # The map writes "*" when a parameter chooses the command. A parameter
        # beside an interpreter's name says as much.
        if _PROGRAM.fullmatch(program) and not (has_param and program.lower() in _INTERPRETERS):
            value = program
    elif family == "env" and _ENV_NAME.fullmatch(raw):
        value = raw
    return Target(family, value=value) if value else Target(family, wide=True)


@lru_cache(maxsize=4096)
def exact_uri(target: Target) -> str:
    """The URI of a fixed target; of a path pattern, the folder it is in."""
    value = target.value
    if target.family == "net":
        if "*" in value:
            return ROOTS["net"] + value
        return canonical_for_lookup(f"https://{value}/")
    if target.family == "file":
        if not value.startswith("/") and not _ANCHOR.match(value):
            value = value if re.match(r"[A-Za-z]:/", value) else f"$CWD/{value}"
        # An identity holds no `@`, which npm scopes have, so such a path is
        # named by the folder above it too.
        if cut := re.search(r"[*@]", value):
            value = value[: cut.start()].rpartition("/")[0]
        value = quote(value.lstrip("/"), safe="/~$:._-+,=")
    elif target.family == "exec":
        value = quote(value, safe="._+-")
    return canonical_for_lookup(ROOTS[target.family] + value)


@lru_cache(maxsize=4096)
def effect_resource(target: Target, server: str) -> str:
    """The resource *target* itself is drafted on."""
    if target.wide:
        return ROOTS[target.family]
    if target.configured or target.family == "env":
        # Named after the server: the map cannot say which file, host or
        # database it is, and two servers' configurations are two things.
        # Variables are settings too: a server reads some on almost every
        # call, and a row for each name would bury the rows that matter. A
        # variable the operator governs still gets its own row.
        name = quote(server.replace("@", "~"), safe="~")
        uri = f"configured:///{name}/{_CONFIGURED_LEAF[target.family]}"
    else:
        uri = exact_uri(target)
    # A URI toolgraph would store in another form, or refuse as an identity,
    # must not be drafted; the kind's root always passes.
    return uri if containment_identity_error(uri) is None else ROOTS[target.family]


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
    if host in _LOOPBACK_HOSTS:
        host = "localhost"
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


def _matches(text: str, pattern: str) -> bool:
    """Equality, where ``*`` in *pattern* stands for any text."""
    if "*" not in pattern:
        return text == pattern
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), text, re.S) is not None


def _aws_service(host: str) -> tuple[tuple[str, ...], str] | None:
    """An AWS host as (labels without the region, region or ``""``), else None.

    One service answers at an address per region. The map names the service
    (`guardduty.amazonaws.com`), an operator the address
    (`guardduty.eu-west-1.amazonaws.com`).
    """
    for domain in _AWS_DOMAINS:
        if host.endswith(domain):
            labels = re.sub(
                r"^s3-(?=[a-z]{2}-)|(?<=\.)s3-(?=[a-z]{2}-)", "s3.", host[: -len(domain)]
            )
            parts = [part for part in labels.split(".") if part != "dualstack"]
            region = next((part for part in parts if _AWS_REGION.fullmatch(part)), "")
            return tuple(p.removesuffix("-fips") for p in parts if p != region), region
    return None


def _host_reaches(host: str, governed: str) -> bool:
    # `*.example.com` stands for the service, its bare name included.
    if _matches(governed, host) or f"*.{governed}" == host:
        return True
    if "*" in host or (touched := _aws_service(host)) is None:
        return False
    if (kept := _aws_service(governed)) is None:
        return False
    # A service also answers for what is in it: `bucket.s3.` belongs to `s3.`.
    same_service = kept[0][-len(touched[0]) :] == touched[0]
    return same_service and (not touched[1] or not kept[1] or touched[1] == kept[1])


def _related(governed: tuple[str, ...], touched: tuple[str, ...]) -> bool:
    """Whether one path is the other or holds it, by whole segments."""
    return all(map(_matches, governed, touched))


def _anchored_related(governed: tuple[str, ...], value: str, places: ServerPlaces) -> bool:
    """`_related` for a path whose start is symbolic (`~/a`, `$TMPDIR/b`)."""
    anchor = value.partition("/")[0]
    rest = value[len(anchor) :]
    if ".." in rest.split("/"):
        return True
    if anchor == "$CWD" and places.cwd is not None:
        return _related(governed, places.cwd + _segments(rest))
    suffix = _segments(rest)
    fronts = [(anchor.casefold(),), *_ANCHOR_PLACES.get(anchor, ())]
    if any(_related(governed, front + suffix) for front in fronts):
        return True
    if not suffix or not suffix[0].strip("*"):
        # Nothing but the folder itself narrows this down.
        return anchor not in _ANCHOR_PLACES
    # The folder in front is unknown, so any one will do.
    return any(_related(governed[at:], suffix) for at in range(len(governed)))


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
        return resource.uri == exact_uri(target) or _at_configured_place(resource, places)
    if not in_kind:
        return False
    if target.family == "net":
        host = target.value if "*" in target.value else _parsed(exact_uri(target), deny=False).host
        return _host_reaches(host, resource.host)
    if target.family == "file":
        return _file_reaches(target.value, resource.path, places)
    return resource.uri == exact_uri(target)


def _file_reaches(value: str, governed: tuple[str, ...], places: ServerPlaces) -> bool:
    if value.startswith("/") or re.match(r"[A-Za-z]:/", value):
        return _related(governed, _segments(value))
    if not _ANCHOR.match(value):
        value = f"$CWD/{value}"
    return _anchored_related(governed, value, places)
