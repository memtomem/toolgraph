"""CLI backend-outage contract: redacted single-line ERROR, never a traceback.

The MCP surface already types outages as a redacted ``backend_unavailable``
envelope (test_server_errors.py); these tests pin the same guarantee for the
CLI, where an unhandled ``BackendUnavailableError`` used to escape as a raw
traceback carrying the driver's connection URI.
"""

from __future__ import annotations

import errno
import json
import os
import socket
import stat
import subprocess
import sys
import traceback
import warnings
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from neo4j._sync.io._bolt import Bolt
from neo4j.exceptions import AuthError, ClientError, ConfigurationError, Neo4jError
from typer.testing import CliRunner

from toolgraph import cli, config
from toolgraph.artifacts import ArtifactDurabilityWarning, atomic_write_private
from toolgraph.graph import driver as driver_mod
from toolgraph.graph import schema as schema_mod
from toolgraph.graph.driver import (
    BackendConfigurationError,
    BackendUnavailableError,
    is_backend_unavailable,
)

# A message shaped like the neo4j driver's: one line per address it tried, here
# with the full connection URI and its userinfo. The CLI must never print the
# credential part back.
OUTAGE = BackendUnavailableError(
    "Couldn't connect to bolt://neo4j:supersecret@graph.internal:7687 (resolved to 2 addresses):\n"
    "Failed to establish connection to 10.0.0.1 (reason [Errno 61] Connection refused)\n"
    "Failed to establish connection to 10.0.0.2 (reason [Errno 61] Connection refused)"
)
OUTAGE_LINE = (
    "ERROR: backend unavailable: "
    "Couldn't connect to bolt://graph.internal:7687 (resolved to 2 addresses): "
    "Failed to establish connection to 10.0.0.1 (reason [Errno 61] Connection refused) "
    "Failed to establish connection to 10.0.0.2 (reason [Errno 61] Connection refused)"
)


def _raise_outage(*args, **kwargs):
    raise OUTAGE


def _assert_one_outage_line(result) -> None:
    assert result.exit_code == 1
    # CliRunner reports exit code 1 for an uncaught exception too.
    assert isinstance(result.exception, SystemExit)
    assert result.stdout == ""
    assert result.stderr.splitlines() == [OUTAGE_LINE]
    # The unredacted driver text must not hang off the exit either.
    assert "supersecret" not in "".join(traceback.format_exception(result.exception))


def _all_output(result) -> str:
    """stdout+stderr across click versions (older click mixes them)."""
    try:
        return result.output + result.stderr
    except ValueError:  # click < 8.2 with mixed streams
        return result.output


@pytest.mark.parametrize(
    ("argv", "attr"),
    [
        (["check"], ("toolgraph.cli.driver.verify_connectivity",)),
        (["init-schema"], ("toolgraph.cli.schema.init_schema",)),
        (["drift"], ("toolgraph.cli.queries.drifted_tools",)),
        (
            ["audit-report"],
            ("toolgraph.cli.queries.graph_state", "toolgraph.cli.queries.audit_report"),
        ),
        (["worksheet"], ("toolgraph.cli.queries.graph_state",)),
        (["check-access", "planner", "sample::read_file"], ("toolgraph.cli.queries.check_access",)),
        (["unsafe-tools", "planner"], ("toolgraph.cli.queries.agent_exists",)),
        (
            ["rank-features", "planner", "sample::read_file"],
            ("toolgraph.cli.queries.agent_exists",),
        ),
        (["blast-radius", "file:///data/customers.csv"], ("toolgraph.cli.queries.blast_radius",)),
        (
            ["policy", "propose", "governance.yaml", "observed.jsonl"],
            ("toolgraph.cli.run_propose",),
        ),
    ],
)
def test_backend_outage_is_one_redacted_error_line(monkeypatch, argv, attr):
    for target in attr:
        monkeypatch.setattr(target, _raise_outage)
    result = CliRunner().invoke(cli.app, argv)

    _assert_one_outage_line(result)


@pytest.mark.parametrize(
    ("argv", "builder"),
    [
        (["preflight", "planner", "sample::read_file", "--run-id", "r1"], "build_preflight"),
        (["control-preflight", "input.json"], "build_control_preflight"),
        (
            ["policy", "impact", "input.json", "sample::read_file", "--agent", "planner"],
            "build_policy_impact",
        ),
        (["policy", "check", "input.json"], "check_policy_impact"),
        (["policy", "compile", "--agent", "planner", "-o", "out.json"], "build_policy_bundle"),
        (
            ["policy", "review-plan", "input.json", "--agent", "planner", "-o", "out.json"],
            "build_policy_review_plan",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_outage_in_a_command_that_catches_runtime_errors_is_one_error_line(
    monkeypatch, tmp_path, argv, builder
):
    """These catch RuntimeError, an outage's base class, before the decorator can."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "input.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "load_impact", lambda *_a, **_k: {})
    monkeypatch.setattr(cli, builder, _raise_outage)

    result = CliRunner().invoke(cli.app, argv)

    _assert_one_outage_line(result)
    assert not (tmp_path / "out.json").exists()


def test_outage_line_folds_every_line_separator(monkeypatch):
    def outage():
        raise BackendUnavailableError("one\r\n\n  two  words \rthree\x85four\u2028\tfive\n")

    monkeypatch.setattr("toolgraph.cli.queries.drifted_tools", outage)

    result = CliRunner().invoke(cli.app, ["drift"])

    assert result.exit_code == 1
    assert result.stderr == "ERROR: backend unavailable: one two  words three four five\n"


def test_real_driver_connection_failure_is_one_error_line(monkeypatch, tmp_path):
    """The installed driver's own message, from a local port nothing listens on."""
    monkeypatch.chdir(tmp_path)  # no .env or runtime config of the checkout
    with socket.socket() as unused:
        # Bound but not listening: connections are refused, and no other
        # process can take the port during the test.
        unused.bind(("127.0.0.1", 0))
        uri = f"bolt://127.0.0.1:{unused.getsockname()[1]}"
        settings = config.Settings(
            backend="neo4j",
            db_path=str(tmp_path / "unused.db"),
            neo4j_uri=uri,
            neo4j_password=FAKE_PASSWORD,
        )
        monkeypatch.setitem(vars(config), "settings", settings)
        monkeypatch.setattr(driver_mod, "_driver", None)
        try:
            result = CliRunner().invoke(cli.app, ["check"])
        finally:
            if driver_mod._driver is not None:
                driver_mod._driver.close()

    assert result.exit_code == 1
    assert result.stdout == ""
    (line,) = result.stderr.splitlines()
    assert line.startswith("ERROR: backend unavailable: Couldn't connect to 127.0.0.1:")
    assert FAKE_PASSWORD not in line


def test_failed_routing_lookup_is_one_error_line(tmp_path):
    """The driver logs the routing failure before it raises the same text (#328).

    A subprocess: pytest puts handlers on the root logger, so Python's
    last-resort handler, which printed the record, is never used in-process.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("TOOLGRAPH_", "NEO4J_"))
    }
    with socket.socket() as unused:
        # Bound but not listening, as above.
        unused.bind(("127.0.0.1", 0))
        env |= {
            "TOOLGRAPH_BACKEND": "neo4j",
            "NEO4J_URI": f"neo4j://127.0.0.1:{unused.getsockname()[1]}",
            "NEO4J_PASSWORD": FAKE_PASSWORD,
        }
        proc = subprocess.run(
            [sys.executable, "-m", "toolgraph.cli", "check"],
            capture_output=True,
            text=True,
            check=False,
            cwd=tmp_path,
            env=env,
            timeout=120,
        )

    assert (proc.returncode, proc.stdout) == (1, "")
    assert proc.stderr.splitlines() == [
        "ERROR: backend unavailable: Unable to retrieve routing information"
    ]


def test_multi_line_guidance_keeps_its_lines(tmp_path):
    """Only an outage is folded: this error shows an example line to copy."""
    governance = tmp_path / "governance.yaml"
    governance.write_text("agents: []\n", encoding="utf-8")
    observed = tmp_path / "observed.jsonl"
    observed.write_text("", encoding="utf-8")

    result = CliRunner().invoke(cli.app, ["policy", "propose", str(governance), str(observed)])

    assert result.exit_code == 1
    lines = result.stderr.splitlines()
    assert lines[0].startswith("ERROR: this export carries no envelope")
    assert lines[2].startswith('  {"envelope": ')
    assert len(lines) == 5


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is POSIX-only")
def test_atomic_write_warns_but_publishes_when_directory_fsync_fails(monkeypatch, tmp_path):
    """A dir-fsync I/O failure after os.replace must not fail the write."""
    real_fsync = os.fsync

    def failing_directory_fsync(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(5, "injected directory I/O failure")
        return real_fsync(descriptor)

    monkeypatch.setattr("toolgraph.artifacts.os.fsync", failing_directory_fsync)
    target = tmp_path / "artifact.json"
    with pytest.warns(ArtifactDurabilityWarning, match="crash durability"):
        digest = atomic_write_private(target, b"{}\n")

    assert target.read_bytes() == b"{}\n"
    assert len(digest) == 64


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is POSIX-only")
def test_atomic_write_tolerates_unsupported_directory_fsync(monkeypatch, tmp_path):
    """EINVAL-style unsupported dir fsync stays silent (network mounts)."""
    real_fsync = os.fsync

    def unsupported_directory_fsync(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "directory fsync unsupported")
        return real_fsync(descriptor)

    monkeypatch.setattr("toolgraph.artifacts.os.fsync", unsupported_directory_fsync)
    target = tmp_path / "artifact.json"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        digest = atomic_write_private(target, b"{}\n")

    assert target.read_bytes() == b"{}\n"
    assert len(digest) == 64


# --- rejected Neo4j credentials (#133) -------------------------------------
#
# The native error is raised BELOW the driver seam (from a fake neo4j driver
# and session), so these tests exercise the translation itself rather than
# injecting an already-typed error.


FAKE_PASSWORD = "hunter2-not-real"

_AUTH_CODES = [
    "Neo.ClientError.Security.Unauthorized",
    "Neo.ClientError.Security.TokenExpired",
    "Neo.ClientError.Security.CredentialsExpired",
    "Neo.ClientError.Security.AuthenticationRateLimit",
    # Not in Neo4j's current status-code list, but neo4j 6.4 still hydrates
    # it as AuthError, so it takes the same path.
    "Neo.ClientError.Security.AuthorizationFailed",
]


def _native(code: str) -> Neo4jError:
    """A driver error hydrated the way neo4j 6.x builds it from a server reply.

    The message carries a fake password, so a test can prove the CLI never
    echoes the driver's text.
    """
    return Neo4jError._hydrate_neo4j(
        code=code, message=f"auth failed for neo4j/{FAKE_PASSWORD} at bolt://graph:7687"
    )


class _FailingSession:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, *_a, **_k):
        raise self._error


class _FailingDriver:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def verify_connectivity(self):
        raise self._error

    def session(self, **_kw):
        return _FailingSession(self._error)


@pytest.fixture
def neo4j_failing_with(monkeypatch):
    def install(error: Exception) -> None:
        monkeypatch.setitem(vars(config), "settings", config.Settings(backend="neo4j"))
        monkeypatch.setattr(driver_mod, "backend_name", lambda: "neo4j")
        monkeypatch.setattr(driver_mod, "get_driver", lambda: _FailingDriver(error))

    return install


@pytest.mark.parametrize("code", _AUTH_CODES)
@pytest.mark.parametrize("argv", [["check"], ["drift"]], ids=["connectivity", "mid-query"])
def test_rejected_credentials_are_one_error_line(neo4j_failing_with, code, argv):
    neo4j_failing_with(_native(code))

    result = CliRunner().invoke(cli.app, argv)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        f"ERROR: Neo4j refused authentication ({code}); check NEO4J_USER, NEO4J_PASSWORD "
        "and the account's auth provider"
    ]
    assert "Traceback" not in _all_output(result)
    assert FAKE_PASSWORD not in _all_output(result)


@pytest.mark.parametrize("code", _AUTH_CODES)
def test_seam_types_rejected_credentials_as_non_retryable_configuration(neo4j_failing_with, code):
    native = _native(code)
    neo4j_failing_with(native)

    with (
        pytest.raises(BackendConfigurationError) as info,
        driver_mod.acquire_readonly_session() as current,
    ):
        current.run("RETURN 1")

    assert info.value.__cause__ is native
    assert not is_backend_unavailable(info.value)
    assert FAKE_PASSWORD not in str(info.value)


@pytest.mark.parametrize(
    "code",
    ["Neo.ClientError.Statement.SyntaxError", "Neo.ClientError.Security.Forbidden"],
)
def test_other_client_errors_pass_the_seam_untouched(neo4j_failing_with, code):
    native = _native(code)
    assert isinstance(native, ClientError) and not isinstance(native, AuthError)
    neo4j_failing_with(native)

    with pytest.raises(ClientError) as info, driver_mod.session() as current:
        current.run("RETURN 1")

    assert info.value is native


_DATABASE_NOT_FOUND = "Neo.ClientError.Database.DatabaseNotFound"


_MISSING_DATABASE_LINE = (
    "ERROR: Neo4j database named by NEO4J_DATABASE does not exist on the server"
)


@pytest.fixture
def neo4j_missing_database(neo4j_failing_with, monkeypatch):
    def install(name: str) -> Exception:
        native = _native(_DATABASE_NOT_FOUND)
        neo4j_failing_with(native)
        monkeypatch.setitem(
            vars(config), "settings", config.Settings(backend="neo4j", neo4j_database=name)
        )
        return native

    return install


@pytest.mark.parametrize("argv", [["check"], ["drift"]], ids=["connectivity", "mid-query"])
def test_missing_database_is_one_error_line(neo4j_missing_database, argv):
    neo4j_missing_database("nosuchdb")

    result = CliRunner().invoke(cli.app, argv)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [_MISSING_DATABASE_LINE]
    assert "Traceback" not in _all_output(result)
    assert FAKE_PASSWORD not in _all_output(result)


@pytest.mark.parametrize(
    "name",
    [
        "two\nlines\x1b[31m",
        "neo4j://admin:s3cr3t-name@graph.internal",
        "neo4j://admin:'s3cr3t-name'@graph.internal",
        'neo4j://admin:"s3cr3t-name"@graph.internal',
    ],
)
def test_missing_database_never_echoes_the_configured_name(neo4j_missing_database, name):
    neo4j_missing_database(name)

    for argv in (["check"], ["doctor", "--json"]):
        result = CliRunner().invoke(cli.app, argv)

        assert result.exit_code == 1
        assert "s3cr3t-name" not in _all_output(result)
        assert "\x1b" not in _all_output(result)
        assert FAKE_PASSWORD not in _all_output(result)


def test_seam_types_a_missing_database_as_non_retryable_configuration(neo4j_missing_database):
    native = neo4j_missing_database("nosuchdb")

    with (
        pytest.raises(BackendConfigurationError) as info,
        driver_mod.acquire_readonly_session() as current,
    ):
        current.run("RETURN 1")

    assert info.value.__cause__ is native
    assert not is_backend_unavailable(info.value)


class _RecordingResult:
    def __init__(self, sessions: list, error: Exception | None) -> None:
        self._sessions = sessions
        self._error = error

    def single(self):
        self._sessions[-1]["consumed"] = True
        if self._error is not None:
            raise self._error
        return {"ok": 1}


class _RecordingDriver:
    """Records how connectivity is checked; fails only when the result is read."""

    def __init__(self, error: Exception | None = None) -> None:
        self.sessions: list[dict] = []
        self._error = error

    def verify_connectivity(self):
        raise AssertionError("the driver-level check never selects NEO4J_DATABASE")

    @contextmanager
    def session(self, **kwargs):
        record = {"kwargs": kwargs, "queries": [], "consumed": False, "closed": False}
        self.sessions.append(record)
        outer = self

        class _Session:
            def run(self, query, *_a, **_k):
                record["queries"].append(query)
                return _RecordingResult(outer.sessions, outer._error)

        try:
            yield _Session()
        finally:
            record["closed"] = True


@pytest.mark.parametrize("read_only", [True, False])
def test_neo4j_connectivity_reads_the_configured_database(monkeypatch, read_only):
    from neo4j import READ_ACCESS

    recording = _RecordingDriver()
    monkeypatch.setitem(
        vars(config), "settings", config.Settings(backend="neo4j", neo4j_database="tenant")
    )
    monkeypatch.setattr(driver_mod, "backend_name", lambda: "neo4j")
    monkeypatch.setattr(driver_mod, "get_driver", lambda: recording)

    driver_mod.verify_connectivity(read_only=read_only)

    assert recording.sessions == [
        {
            "kwargs": {"database": "tenant", "default_access_mode": READ_ACCESS},
            "queries": ["RETURN 1 AS ok"],
            "consumed": True,
            "closed": True,
        }
    ]


def test_missing_database_reported_when_the_result_is_read(monkeypatch):
    native = _native(_DATABASE_NOT_FOUND)
    monkeypatch.setitem(
        vars(config), "settings", config.Settings(backend="neo4j", neo4j_database="nosuchdb")
    )
    monkeypatch.setattr(driver_mod, "backend_name", lambda: "neo4j")
    monkeypatch.setattr(driver_mod, "get_driver", lambda: _RecordingDriver(native))

    with pytest.raises(BackendConfigurationError) as info:
        driver_mod.verify_connectivity(read_only=True)

    assert info.value.__cause__ is native


@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_doctor_fails_connectivity_for_a_missing_database(neo4j_missing_database, as_json):
    neo4j_missing_database("nosuchdb")

    result = CliRunner().invoke(cli.app, ["doctor"] + (["--json"] if as_json else []))

    assert result.exit_code == 1
    message = _MISSING_DATABASE_LINE.removeprefix("ERROR: ")
    if as_json:
        checks = {c["name"]: c for c in json.loads(result.stdout)["checks"]}
        assert checks["Connectivity"]["status"] == "FAIL"
        assert checks["Connectivity"]["details"]["error"] == message
        assert "Schema Integrity" not in checks and "Graph State" not in checks
    else:
        assert f"[FAIL] Connectivity: Failed to connect to backend 'neo4j': {message}" in (
            result.stdout
        )
        assert "Schema Integrity" not in result.stdout
        assert "Graph State" not in result.stdout
    assert FAKE_PASSWORD not in _all_output(result)


@pytest.mark.parametrize(
    ("argv", "missing_line"),
    [(["check"], True), (["drift"], True), (["doctor"], False)],
)
def test_missing_database_on_a_real_server(graph, monkeypatch, argv, missing_line):
    existing = CliRunner().invoke(cli.app, argv)
    if missing_line:
        assert existing.exit_code == 0, existing.output
    else:
        # The graph fixture empties the database, so only connectivity passes.
        assert "[PASS] Connectivity" in existing.stdout
    monkeypatch.setitem(
        vars(config), "settings", replace(config.settings, neo4j_database="nosuchdb")
    )
    driver_mod.close_driver()

    result = CliRunner().invoke(cli.app, argv)

    assert result.exit_code == 1
    assert "Traceback" not in _all_output(result)
    if missing_line:
        assert result.stderr.splitlines() == [_MISSING_DATABASE_LINE]
    else:
        assert "[FAIL] Connectivity" in result.stdout
        assert "Schema Integrity" not in result.stdout


def _too_old_server() -> ConfigurationError:
    """The error neo4j 6.x raises on a Bolt 4.4 connection asked to filter
    notifications, produced by the driver's own check so its text stays real."""
    connection = SimpleNamespace(
        supports_notification_filtering=False,
        PROTOCOL_VERSION=(4, 4),
        server_info=SimpleNamespace(agent="Neo4j/4.4.48"),
    )
    try:
        Bolt.assert_notification_filtering_support(connection)
    except ConfigurationError as exc:
        return exc
    raise AssertionError("the driver accepted notification filtering on Bolt 4.4")


@pytest.mark.parametrize("argv", [["check"], ["drift"]], ids=["connectivity", "mid-query"])
def test_server_older_than_the_minimum_is_one_error_line(neo4j_failing_with, argv):
    neo4j_failing_with(_too_old_server())

    result = CliRunner().invoke(cli.app, argv)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        "ERROR: Neo4j server is older than 5.7, the minimum Toolgraph supports; upgrade the server"
    ]


def test_seam_types_a_server_older_than_the_minimum_as_configuration(neo4j_failing_with):
    native = _too_old_server()
    neo4j_failing_with(native)

    with pytest.raises(BackendConfigurationError) as info, driver_mod.session() as current:
        current.run("RETURN 1")

    assert info.value.__cause__ is native
    assert not is_backend_unavailable(info.value)


@pytest.mark.parametrize(
    "message",
    [
        "User switching is not supported for Bolt Protocol 4.4.",
        # neo4j 6.4's refusal over the Query API, whatever the server version.
        "Notification filtering is not supported via the Query API/HTTP.",
    ],
)
def test_other_driver_configuration_errors_pass_the_seam_untouched(neo4j_failing_with, message):
    native = ConfigurationError(message)
    neo4j_failing_with(native)

    with pytest.raises(ConfigurationError) as info, driver_mod.session() as current:
        current.run("RETURN 1")

    assert info.value is native


class _CatalogRejects:
    """Version read succeeds; the constraint catalog read is rejected."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def run(self, query, *_a, **_k):
        if "SHOW CONSTRAINTS" in query:
            raise self._error

        class _Row:
            def single(self):
                return {"version": schema_mod.BACKEND_SCHEMA_VERSION}

        return _Row()


def test_schema_inspection_keeps_the_credentials_diagnostic(monkeypatch):
    """The catalog read has a catch-all that rewords failures as a catalog
    permission problem; a rejected credential must keep its own message."""
    monkeypatch.setattr(schema_mod, "backend_name", lambda: "neo4j")
    code = "Neo.ClientError.Security.CredentialsExpired"

    with pytest.raises(BackendConfigurationError, match="Neo4j refused authentication"):
        schema_mod.inspect_backend_schema(_CatalogRejects(_native(code)))
