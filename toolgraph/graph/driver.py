"""Backend lifecycle and transaction/session compatibility helpers.

The public module seam is intentionally small while graph services migrate to
domain-level ports. The backend is always chosen explicitly (ADR-0017): Ladybug
is the embedded local backend and never runs in the gateway call path; Neo4j
is the shared backend, behind the ``neo4j`` extra.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from toolgraph import config
from toolgraph.models import TOOL_HINT_FIELDS
from toolgraph.redaction import display_path

if TYPE_CHECKING:
    from neo4j import Driver, Session

_driver: Driver | None = None
_ladybug_database: Any | None = None
# Serializes lazy backend construction. The streamable-HTTP MCP server can run
# two first-requests concurrently; an unguarded check-then-set would leak one
# Neo4j driver, or open a second Ladybug Database that trips the file lock and
# misreports a spurious BACKEND_LOCKED.
_backend_lock = threading.RLock()


class ConfigurationCause(StrEnum):
    """Operator-fixable backend conditions the MCP server reports by name.

    Only producers an MCP tool call can reach carry one. The MCP server never
    forwards the exception text, which may hold a path or a status detail; it
    answers each cause with its own fixed message.
    """

    NEO4J_EXTRA_MISSING = "neo4j_extra_missing"
    NEO4J_CREDENTIALS_REJECTED = "neo4j_credentials_rejected"
    NEO4J_DATABASE_NOT_FOUND = "neo4j_database_not_found"
    NEO4J_SERVER_TOO_OLD = "neo4j_server_too_old"
    NEO4J_URI_INVALID = "neo4j_uri_invalid"
    LADYBUG_MISSING = "ladybug_missing"
    BACKEND_CORRUPT = "backend_corrupt"
    SCHEMA_NOT_INITIALIZED = "schema_not_initialized"
    SCHEMA_VERSION_MISMATCH = "schema_version_mismatch"


class BackendConfigurationError(RuntimeError):
    def __init__(self, message: str, *, cause: ConfigurationCause | None = None) -> None:
        super().__init__(message)
        self.cause = cause


class BackendUnavailableError(RuntimeError):
    """A known transient backend outage, raised at the backend boundary.

    Callers above the driver classify on this type alone — the native
    neo4j/Ladybug taxonomy stays private to this module.
    """


class BackendLockedError(BackendUnavailableError):
    pass


def _neo4j() -> Any:
    """Import the Neo4j driver; the only runtime import of ``neo4j``.

    The driver is the ``[neo4j]`` extra, so every Neo4j path starts here and a
    missing extra is one configuration error rather than an ``ImportError``.
    Ladybug paths never call it.
    """
    try:
        import neo4j
        import neo4j.exceptions
    except ImportError as exc:
        raise BackendConfigurationError(
            "backend=neo4j requires the 'neo4j' extra: "
            "install with `uv sync --extra neo4j` or `pip install toolgraph[neo4j]`",
            cause=ConfigurationCause.NEO4J_EXTRA_MISSING,
        ) from exc
    return neo4j


# Rejected credentials that the driver hydrates as a plain ClientError rather
# than an AuthError subclass (neo4j 6.4). Matched by exact code: a broader
# ``Security.*`` match would swallow query-level Forbidden errors.
_NATIVE_AUTH_CLIENT_CODES = frozenset(
    {
        "Neo.ClientError.Security.CredentialsExpired",
        "Neo.ClientError.Security.AuthenticationRateLimit",
    }
)


# Toolgraph's queries name labels, properties and relationship types that a
# graph holds only once something was crawled or authored (an empty database,
# no expected exceptions). The server reports each as an UNRECOGNIZED
# notification and the driver logs it at WARNING, which the CLI would print
# to stderr: 92 lines across a README walkthrough on Neo4j 5.26. Other
# classifications (deprecation, performance) still arrive. The disabled
# classification is applied in get_driver().

# Notification filtering needs Bolt 5.2 (Neo4j 5.7). Older servers fail every
# query with this driver message, so it is the minimum server version. The
# Query API/HTTP refusal reads differently and is not a server-version problem.
_NO_NOTIFICATION_FILTERING = "Notification filtering is not supported for the Bolt "


# A NEO4J_DATABASE the server does not have. Neo4j 5.7 and 5.26 send this
# code over bolt:// and neo4j:// alike, and the driver hydrates it as a plain
# ClientError.
_DATABASE_NOT_FOUND = "Neo.ClientError.Database.DatabaseNotFound"


def _database_not_found() -> BackendConfigurationError:
    # Fixed text only: neither the driver's message nor the configured name,
    # which redact_text cannot be trusted to scrub (a credential-shaped value
    # with embedded quotes survives it).
    return BackendConfigurationError(
        "Neo4j database named by NEO4J_DATABASE does not exist on the server",
        cause=ConfigurationCause.NEO4J_DATABASE_NOT_FOUND,
    )


def _server_too_old() -> BackendConfigurationError:
    return BackendConfigurationError(
        "Neo4j server is older than 5.7, the minimum Toolgraph supports; upgrade the server",
        cause=ConfigurationCause.NEO4J_SERVER_TOO_OLD,
    )


# The schemes Toolgraph can use. The driver also takes http(s):// (its Query
# API), but get_driver() always asks for notification filtering, which the
# Query API refuses for every query.
_NEO4J_SCHEMES = frozenset({"bolt", "bolt+s", "bolt+ssc", "neo4j", "neo4j+s", "neo4j+ssc"})


def _uri_invalid() -> BackendConfigurationError:
    # Fixed text only: the driver's own errors and warnings about a URI quote
    # all of it, user name and password included.
    return BackendConfigurationError(
        "NEO4J_URI is not a URI Toolgraph can use: use bolt:// or neo4j:// (or their "
        "+s / +ssc forms) with no path or fragment, keep the user name and password "
        "in NEO4J_USER and NEO4J_PASSWORD, and name the database in NEO4J_DATABASE",
        cause=ConfigurationCause.NEO4J_URI_INVALID,
    )


def _check_neo4j_uri(uri: str) -> None:
    """Refuse a ``NEO4J_URI`` Toolgraph cannot use, without building a driver.

    Besides the scheme, it refuses the parts the driver warns about and then
    ignores, a path other than ``/`` and a fragment: the driver's warning
    quotes the whole URI, so the URI must not reach it. User info is refused
    here as well as by the driver, so ``crawl`` refuses it before launching
    any server. Everything else is left to the driver, whose refusals
    ``get_driver()`` turns into the same error.
    """
    try:
        parts = urlsplit(uri)
    except ValueError as exc:  # an unclosed IPv6 bracket
        raise _uri_invalid() from exc
    if (
        parts.scheme not in _NEO4J_SCHEMES
        or parts.path not in ("", "/")
        or parts.fragment
        or "@" in parts.netloc
    ):
        raise _uri_invalid()


def _credentials_rejected(code: str | None) -> BackendConfigurationError:
    # Built from the server's status code and fixed text only. The driver's
    # message is never echoed, so no credential or URI can reach the output.
    # The wording stays neutral: the AuthError family also covers an expired
    # auth-provider token and the legacy AuthorizationFailed code, so the
    # status code, not the sentence, says which case this is.
    return BackendConfigurationError(
        f"Neo4j refused authentication ({code}); check NEO4J_USER, NEO4J_PASSWORD "
        "and the account's auth provider",
        cause=ConfigurationCause.NEO4J_CREDENTIALS_REJECTED,
    )


@contextmanager
def _translating_backend_errors() -> Iterator[None]:
    """Type native Neo4j failures at the driver seam.

    The outage taxonomy becomes ``BackendUnavailableError`` (retryable).
    Rejected credentials, a configured database the server does not have and
    a server older than the supported minimum become
    ``BackendConfigurationError``: loud and not retryable, but one diagnostic
    line rather than a native traceback. Every other client error (Cypher,
    permissions) passes through untouched. Neo4j paths only: it imports the
    driver, and Ladybug raises none of these.
    """
    errors = _neo4j().exceptions
    unavailable = (
        errors.ServiceUnavailable,
        errors.SessionExpired,
        errors.ConnectionAcquisitionTimeoutError,
        errors.DatabaseUnavailable,
    )
    try:
        yield
    except unavailable as exc:
        raise BackendUnavailableError(str(exc)) from exc
    except errors.AuthError as exc:
        raise _credentials_rejected(exc.code) from exc
    except errors.ClientError as exc:
        if exc.code in _NATIVE_AUTH_CLIENT_CODES:
            raise _credentials_rejected(exc.code) from exc
        if exc.code == _DATABASE_NOT_FOUND:
            raise _database_not_found() from exc
        raise
    except errors.ConfigurationError as exc:
        if str(exc).startswith(_NO_NOTIFICATION_FILTERING):
            raise _server_too_old() from exc
        raise


def _visible_chain(exc: BaseException) -> Iterator[BaseException]:
    """*exc* and the exceptions it was raised from, outermost first.

    MCPServer wraps tool exceptions, so classifiers walk the chain.
    ``__context__`` is followed only when Python did not suppress it: a
    deliberate ``raise ... from None`` is the author saying the outer error is
    the real one.
    """
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        yield current
        seen.add(id(current))
        if current.__cause__ is not None:
            current = current.__cause__
        elif not current.__suppress_context__:
            current = current.__context__
        else:
            current = None


def is_backend_unavailable(exc: BaseException) -> bool:
    """Whether *exc* was caused by a backend outage typed at the driver seam.

    A suppressed context is not followed, so an outage the author replaced
    with ``raise ... from None`` is not reclassified as retryable.
    """
    return any(isinstance(current, BackendUnavailableError) for current in _visible_chain(exc))


def backend_misconfiguration(exc: BaseException) -> BackendConfigurationError | None:
    """The first ``BackendConfigurationError`` with a cause in *exc*'s chain.

    Untagged configuration errors answer None: they keep the generic
    handling every unexpected error gets.
    """
    for current in _visible_chain(exc):
        if isinstance(current, BackendConfigurationError) and current.cause is not None:
            return current
    return None


class _LadybugResult:
    def __init__(self, result: Any) -> None:
        self._rows: list[dict[str, Any]] = result.rows_as_dict().get_all()

    def __iter__(self):
        return iter(self._rows)

    def single(self) -> dict[str, Any] | None:
        if not self._rows:
            return None
        if len(self._rows) > 1:
            raise RuntimeError(f"expected at most one row, received {len(self._rows)}")
        return self._rows[0]


_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_DATETIME_CALL = re.compile(r"(?<![A-Za-z0-9_])datetime\s*\(\s*\)")
_TYPE_CALL = re.compile(rf"(?<![A-Za-z0-9_])type\s*\(\s*({_IDENTIFIER})\s*\)")
_LABELS_HEAD = re.compile(rf"(?<![A-Za-z0-9_])labels\s*\(\s*({_IDENTIFIER})\s*\)\s*\[\s*0\s*\]")
_NODE_PROP_COMPREHENSION = re.compile(
    rf"\[\s*({_IDENTIFIER})\s+IN\s+nodes\s*\(\s*({_IDENTIFIER})\s*\)\s*\|\s*\1\.({_IDENTIFIER})\s*\]"
)
_UNSUPPORTED_NEO4J_EXPRESSION = re.compile(r"(?<![A-Za-z0-9_])(?:datetime|type|labels)\s*\(")


def _ladybug_query(query: str) -> str:
    """Translate only the explicitly supported Neo4j expression shapes.

    This is intentionally a narrow dialect contract, not a Cypher parser.
    Identifier boundaries prevent incidental substrings from being rewritten;
    a remaining Neo4j-only function fails fast instead of reaching Ladybug as
    a subtly different query.
    """
    translated = _DATETIME_CALL.sub("current_timestamp()", query)
    translated = _TYPE_CALL.sub(r"label(\1)", translated)
    translated = _LABELS_HEAD.sub(r"label(\1)", translated)
    translated = _NODE_PROP_COMPREHENSION.sub(r"list_transform(nodes(\2), \1 -> \1.\3)", translated)
    for field in TOOL_HINT_FIELDS:
        translated = re.sub(
            rf"\btool\.{field}\s*=\s*t\.{field}\b",
            f"tool.{field}=CAST(t.{field} AS BOOLEAN)",
            translated,
        )
    if match := _UNSUPPORTED_NEO4J_EXPRESSION.search(translated):
        raise BackendConfigurationError(
            f"unsupported Neo4j expression for Ladybug near {match.group(0)!r}"
        )
    return translated


class LadybugSession:
    """Minimal transaction facade used during the domain-port migration."""

    def __init__(self, database: Any) -> None:
        import ladybug as lb

        self._connection = lb.Connection(database)

    def run(self, query: str, **parameters: Any) -> _LadybugResult:
        result = self._connection.execute(_ladybug_query(query), parameters)
        return _LadybugResult(result)

    def execute_write(self, fn, *args):
        self._connection.execute("BEGIN TRANSACTION")
        try:
            value = fn(self, *args)
            self._connection.execute("COMMIT")
            return value
        except BaseException:
            # Ladybug aborts the explicit transaction immediately on some
            # binder/runtime errors; in that case there is nothing left to
            # roll back. Preserve the original exception.
            try:
                self._connection.execute("ROLLBACK")
            except RuntimeError as rollback_error:
                if "No active transaction" not in str(rollback_error):
                    raise
            raise

    def close(self) -> None:
        self._connection.close()


def backend_name() -> str:
    backend = config.settings.backend.lower().strip()
    if backend not in {"neo4j", "ladybug"}:
        raise BackendConfigurationError(
            f"unknown TOOLGRAPH_BACKEND {backend!r}; expected 'neo4j' or 'ladybug'"
        )
    return backend


def check_backend_selected() -> str:
    """Refuse a backend selection that cannot work, without opening the backend.

    Reads the settings (refusing no backend, a configuration conflict or an
    unreadable runtime config), checks the backend name, and for Neo4j checks
    that the ``neo4j`` extra imports and that ``NEO4J_URI`` has a scheme,
    shape and parts Toolgraph can use. It creates no driver or database handle
    and contacts nothing, so an unreachable server, rejected credentials or a
    URI only the driver refuses still surface when the graph is first opened.
    Ladybug is a core dependency and is not import-checked here.
    """
    backend = backend_name()
    if backend == "neo4j":
        _neo4j()
        _check_neo4j_uri(config.settings.neo4j_uri)
    return backend


def get_driver() -> Driver:
    """Return the process-wide Neo4j driver."""
    if backend_name() != "neo4j":
        raise BackendConfigurationError("Neo4j driver requested while backend=ladybug")
    global _driver
    if _driver is None:
        with _backend_lock:
            if _driver is None:
                neo4j = _neo4j()
                _check_neo4j_uri(config.settings.neo4j_uri)
                # The other arguments are fixed, so a ConfigurationError while
                # building the driver is about the URI (neo4j 6.2 and 6.4).
                try:
                    _driver = neo4j.GraphDatabase.driver(
                        config.settings.neo4j_uri,
                        auth=(config.settings.neo4j_user, config.settings.neo4j_password),
                        notifications_disabled_classifications=[
                            neo4j.NotificationDisabledClassification.UNRECOGNIZED
                        ],
                    )
                except (neo4j.exceptions.ConfigurationError, ValueError) as exc:
                    raise _uri_invalid() from exc
    return _driver


# Ladybug is a core dependency, so a missing one is a broken installation;
# there is no extra left to install.
_LADYBUG_MISSING = (
    "Ladybug is not importable, but it is a core dependency of Toolgraph; "
    "reinstall Toolgraph to repair the installation"
)

# Ladybug's only signal for a file that is not one of its databases. Measured
# on 0.18.2 and 0.18.3 for garbage and zero-filled files; an empty file opens.
_NOT_A_DATABASE = "not a valid Lbug database file"


def _not_a_database(path: Path) -> BackendConfigurationError:
    # Not retryable: waiting does not turn a foreign or corrupt file into a
    # database, so this must not read as an outage.
    return BackendConfigurationError(
        f"BACKEND_CORRUPT: {display_path(path)} is not a valid Ladybug database file; "
        "check file integrity and format",
        cause=ConfigurationCause.BACKEND_CORRUPT,
    )


def _missing_database(path: Path) -> BackendUnavailableError:
    return BackendUnavailableError(
        f"BACKEND_UNAVAILABLE: Ladybug database {display_path(path)} "
        "does not exist or is not a file"
    )


def _open_ladybug_database(path: Path, *, create: bool) -> Any:
    """Open *path* writable. Ladybug creates the file when it is missing.

    ``create`` makes the parent directory, after the dependency is resolved,
    so a broken installation leaves the filesystem untouched.
    """
    try:
        import ladybug as lb
    except ImportError as exc:  # environment dependent
        raise BackendConfigurationError(
            _LADYBUG_MISSING, cause=ConfigurationCause.LADYBUG_MISSING
        ) from exc
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return lb.Database(path)
    except RuntimeError as exc:
        message = str(exc)
        if "lock" in message.lower() or "another process" in message.lower():
            raise BackendLockedError(
                f"BACKEND_LOCKED: Ladybug database {display_path(path)} already has an owner"
            ) from exc
        if _NOT_A_DATABASE in message:
            raise _not_a_database(path) from exc
        raise


def _get_ladybug_database() -> Any:
    global _ladybug_database
    if _ladybug_database is not None:
        return _ladybug_database
    with _backend_lock:
        if _ladybug_database is None:
            _ladybug_database = _open_ladybug_database(Path(config.settings.db_path), create=True)
        return _ladybug_database


def verify_connectivity(*, read_only: bool = False) -> None:
    # A query rather than the driver's verify_connectivity(), which never
    # selects NEO4J_DATABASE. Neo4j always reads, like the driver's check;
    # read_only only stops Ladybug creating a missing file.
    if backend_name() == "neo4j" or read_only:
        session_factory = acquire_readonly_session
    else:
        session_factory = session
    with session_factory() as current:
        current.run("RETURN 1 AS ok").single()


@contextmanager
def session() -> Iterator[Session | LadybugSession]:
    """Yield a backend session, typing outage failures at this seam.

    The translation wraps the ``yield`` too: a driver outage that surfaces
    mid-query is thrown back in here by the caller's ``with`` block, so one
    boundary covers acquisition and execution alike.
    """
    if backend_name() == "neo4j":
        with (
            _translating_backend_errors(),
            get_driver().session(database=config.settings.neo4j_database) as current,
        ):
            yield current
        return
    current = LadybugSession(_get_ladybug_database())
    try:
        yield current
    finally:
        current.close()


@contextmanager
def read_session() -> Iterator[Session | LadybugSession]:
    """Yield a session for a pure read; on Ladybug it never creates a database.

    Neo4j gets exactly ``session()``. Ladybug shares the process's writable
    handle, as ``session()`` does, so a serving process still owns the file
    (ADR-0011): a read-only handle would let another process write under it.
    Opening that handle per read instead costs about 24 ms each time.

    A missing file is refused rather than created. Every read first checks
    the schema, so an empty or foreign-version file fails with one
    configuration error instead of a native binder error. A handle this read
    opened is published only after the check passes, and closed when it
    fails, so the process does not keep the lock on a database that an
    operator must initialize from another process.

    Ladybug's writable open has no "must exist" mode: if another process
    deletes the file between the existence check and the open, Ladybug
    creates it empty again. The schema check then fails loudly and the
    handle is closed.
    """
    if backend_name() == "neo4j":
        with session() as current:
            yield current
        return
    from toolgraph.graph.schema import check_backend_schema_version  # schema imports this module

    global _ladybug_database
    with _backend_lock:
        database = _ladybug_database
        opened = database is None
        if opened:
            path = Path(config.settings.db_path)
            if not path.is_file():
                raise _missing_database(path)
            database = _open_ladybug_database(path, create=False)
        current = None
        try:
            current = LadybugSession(database)
            check_backend_schema_version(current)
        except BaseException:
            try:
                if current is not None:
                    current.close()
            finally:
                if opened:
                    database.close()
            raise
        if opened:
            _ladybug_database = database
    try:
        yield current
    finally:
        current.close()


@contextmanager
def acquire_readonly_session() -> Iterator[Session | LadybugSession]:
    """Borrow an open database or open an existing embedded file read-only.

    An owned read-only handle is never installed as the global writable handle.
    Its native read_only flag also prevents creation if the file vanishes after
    the existence check. The lifecycle lock prevents another thread from closing
    a borrowed handle before this session exits. Reentrancy allows nested reads.
    Callers issue only reads and bracket graph changes separately.
    Owned reads also serialize the first writable open. Callers must not close
    the driver reentrantly from inside their own active session.
    Ladybug deliberately serializes all acquisitions through this helper across
    threads for the entire context, including any graph-state retry backoff.
    It is intended for diagnostics and previews, not parallel request serving.
    The Neo4j branch opens the session in READ access mode, so the server
    rejects an auto-commit write instead of relying on callers to issue only
    reads. It is an access mode, not access control: ``execute_write``
    overrides it, and it does not replace a read-only database role.
    """
    if backend_name() != "ladybug":
        with (
            _translating_backend_errors(),
            get_driver().session(
                database=config.settings.neo4j_database,
                default_access_mode=_neo4j().READ_ACCESS,
            ) as current,
        ):
            yield current
        return
    path = Path(config.settings.db_path)
    if not path.is_file():
        raise _missing_database(path)
    owned = None
    with _backend_lock:
        database = _ladybug_database
        if database is None:
            try:
                import ladybug as lb
            except ImportError as exc:
                raise BackendConfigurationError(
                    _LADYBUG_MISSING, cause=ConfigurationCause.LADYBUG_MISSING
                ) from exc
            try:
                owned = database = lb.Database(path, read_only=True)
            except RuntimeError as exc:
                if "lock" in str(exc).lower() or "another process" in str(exc).lower():
                    raise BackendLockedError(
                        f"BACKEND_LOCKED: Ladybug database {display_path(path)} "
                        "already has an owner"
                    ) from exc
                if not path.is_file():
                    raise BackendUnavailableError(
                        f"BACKEND_UNAVAILABLE: Ladybug database {display_path(path)} does not exist"
                    ) from exc
                if _NOT_A_DATABASE in str(exc):
                    raise _not_a_database(path) from exc
                # Unclassified open failures stay retryable: they may be
                # transient (I/O, resources), and a typed outage is still
                # handled by every caller.
                raise BackendUnavailableError(
                    "BACKEND_UNAVAILABLE: cannot open Ladybug database read-only; check file "
                    "integrity and format"
                ) from exc
        try:
            current = LadybugSession(database)
            try:
                yield current
            finally:
                current.close()
        finally:
            if owned is not None:
                owned.close()


def close_driver() -> None:
    """Close the process's backend handles.

    Call it only when no session is open, on any thread including the
    calling one. ``session()``, ``read_session()`` and the Neo4j branch of
    ``acquire_readonly_session()`` release the lifecycle lock before
    yielding, so a close does not wait for them: on Ladybug the session's
    next query fails with ``Database is closed``, and the Neo4j driver
    documents using a session while the driver closes as unspecified
    behavior. Only
    a Ladybug ``acquire_readonly_session()`` holds the lock for its whole
    context, so a close from another thread waits for it; the lock is
    reentrant, so it does not stop the same thread.

    Toolgraph calls this only from single-threaded CLI code with no session
    open (``config.configure()`` for ``--config``, and ``toolgraph init``),
    and ``serve`` never calls it, which is why sessions are not
    reference-counted.
    """
    global _driver, _ladybug_database
    with _backend_lock:
        if _driver is not None:
            _driver.close()
            _driver = None
        if _ladybug_database is not None:
            _ladybug_database.close()
            _ladybug_database = None
