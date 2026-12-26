"""Graph schema: uniqueness constraints.

Single-property uniqueness only — these work on Neo4j Community (node-key and
composite-key constraints are Enterprise-only). Tools therefore carry a synthetic
``key`` (``"<server>::<tool>"``) so identity is a single indexed property and
MERGE stays idempotent. No vector index in this MVP.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from toolgraph.graph.driver import (
    BackendConfigurationError,
    BackendUnavailableError,
    ConfigurationCause,
    _translating_backend_errors,
    acquire_readonly_session,
    backend_name,
    session,
)

# Version of the physical backend schema this code understands. Bumped only
# when a table/constraint shape changes incompatibly. IF NOT EXISTS silently
# skips outdated tables, so without this gate an old database meets new code
# only as confusing query-time errors.
BACKEND_SCHEMA_VERSION = 1

# Maximum authored Resource-[:CONTAINS]->Resource tree depth (ADR-0018).
# Shared by ingest validation and every query so a manifest accepted at ingest
# can never place a governed ancestor beyond any query's traversal bound.
MAX_CONTAINMENT_DEPTH = 16

CONSTRAINTS: list[str] = [
    "CREATE CONSTRAINT mcpserver_name IF NOT EXISTS FOR (s:MCPServer) REQUIRE s.name IS UNIQUE",
    "CREATE CONSTRAINT tool_key IF NOT EXISTS FOR (t:Tool) REQUIRE t.key IS UNIQUE",
    "CREATE CONSTRAINT resource_uri IF NOT EXISTS FOR (r:Resource) REQUIRE r.uri IS UNIQUE",
    "CREATE CONSTRAINT agent_id IF NOT EXISTS FOR (a:Agent) REQUIRE a.id IS UNIQUE",
    "CREATE CONSTRAINT policy_id IF NOT EXISTS FOR (p:Policy) REQUIRE p.id IS UNIQUE",
    "CREATE CONSTRAINT exception_key IF NOT EXISTS FOR (e:ExpectedException) REQUIRE e.key IS "
    "UNIQUE",
    "CREATE CONSTRAINT graphmeta_id IF NOT EXISTS FOR (m:GraphMeta) REQUIRE m.id IS UNIQUE",
]

# ADR-0004: run in the SAME transaction as every successful crawl load and
# manifest ingest, so generation and graph state can never be observed out of
# sync. It is an invalidation token, not a semantic version — a crawl of N
# servers bumps N times. Rejected ingests return before reaching this.
BUMP_GENERATION = (
    "MERGE (m:GraphMeta {id:'singleton'}) "
    "SET m.instance_id = coalesce(m.instance_id, $graph_instance_id), "
    "m.generation = coalesce(m.generation, 0) + 1, m.updated_at = datetime()"
)

ENSURE_GRAPH_META = (
    "MERGE (m:GraphMeta {id:'singleton'}) "
    "SET m.instance_id = coalesce(m.instance_id, $graph_instance_id), "
    "m.generation = coalesce(m.generation, 0)"
)

LADYBUG_SCHEMA: list[str] = [
    "CREATE NODE TABLE IF NOT EXISTS MCPServer("
    "name STRING PRIMARY KEY, version STRING, transport STRING, endpoint STRING, "
    "last_crawled_at TIMESTAMP)",
    "CREATE NODE TABLE IF NOT EXISTS Tool("
    "key STRING PRIMARY KEY, name STRING, server STRING, description STRING, "
    "input_schema STRING, read_only_hint BOOL, destructive_hint BOOL, "
    "idempotent_hint BOOL, open_world_hint BOOL)",
    "CREATE NODE TABLE IF NOT EXISTS Resource("
    "uri STRING PRIMARY KEY, name STRING, mime_type STRING, description STRING)",
    "CREATE NODE TABLE IF NOT EXISTS Agent(id STRING PRIMARY KEY)",
    "CREATE NODE TABLE IF NOT EXISTS Policy("
    "id STRING PRIMARY KEY, effect STRING, scope STRING, description STRING, "
    "prov_source STRING, prov_confidence STRING, prov_evidence STRING)",
    "CREATE NODE TABLE IF NOT EXISTS ExpectedException("
    "key STRING PRIMARY KEY, agent STRING, tool_key STRING, resource STRING, "
    "policy STRING, reason STRING)",
    "CREATE NODE TABLE IF NOT EXISTS GraphMeta("
    "id STRING PRIMARY KEY, instance_id STRING, generation INT64, updated_at TIMESTAMP, "
    "governance_digest STRING, last_policy_change_id STRING, backend_schema_version INT64)",
    "CREATE REL TABLE IF NOT EXISTS EXPOSES("
    "FROM MCPServer TO Tool, source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS PROVIDES("
    "FROM MCPServer TO Resource, source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS CAN_CALL("
    "FROM Agent TO Tool, granted_by STRING, source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS READS("
    "FROM Tool TO Resource, source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS WRITES("
    "FROM Tool TO Resource, source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS GOVERNED_BY("
    "FROM Resource TO Policy, FROM Tool TO Policy, "
    "source STRING, confidence STRING, evidence STRING)",
    "CREATE REL TABLE IF NOT EXISTS CONTAINS("
    "FROM Resource TO Resource, source STRING, confidence STRING, evidence STRING)",
]


def exception_key(agent: str, tool_key: str, resource: str | None, policy: str) -> str:
    """Collision-safe identity; null denotes an exception for any resource."""
    from toolgraph.artifacts import canonical_json_bytes, sha256_bytes
    from toolgraph.uris import normalize_resource_uri

    resource = normalize_resource_uri(resource) if resource is not None else None
    return "v2:" + sha256_bytes(canonical_json_bytes([agent, tool_key, resource, policy]))


def tool_key(server_name: str, tool_name: str) -> str:
    """Stable identity for a Tool node.

    Components must not contain the delimiter: (server="a", tool="b::c") and
    (server="a::b", tool="c") would otherwise collapse onto one key and MERGE
    the same node. So would (server="a", tool=":b") and (server="a:",
    tool="b"), so a server name must not end with ":" either. Model validation
    enforces this at the crawl boundary; this check covers programmatic callers.
    """
    if "::" in server_name or "::" in tool_name:
        raise ValueError("server and tool names must not contain '::' (the tool-key delimiter)")
    if server_name.endswith(":"):
        raise ValueError("server name must not end with ':' (it runs into the tool-key delimiter)")
    return f"{server_name}::{tool_name}"


def _stored_backend_schema_version(s) -> int | None:
    try:
        record = s.run(
            "MATCH (m:GraphMeta {id:'singleton'}) RETURN m.backend_schema_version AS version"
        ).single()
    except RuntimeError as exc:
        # Fresh embedded database: Ladybug has no typed error for a missing
        # table, only this binder message. Anything else -- a translated
        # outage, a configuration error, a corrupt file -- must surface:
        # treating it as "fresh" would skip the version gate below.
        if isinstance(exc, (BackendUnavailableError, BackendConfigurationError)):
            raise
        if "Table GraphMeta does not exist" not in str(exc):
            raise
        return None
    return record["version"] if record else None


def _refuse_version_mismatch(stored: int | None) -> None:
    if stored is not None and stored != BACKEND_SCHEMA_VERSION:
        raise BackendConfigurationError(
            f"backend schema version {stored} does not match this build's "
            f"{BACKEND_SCHEMA_VERSION} — "
            + (
                "upgrade toolgraph to a version that understands it"
                if stored > BACKEND_SCHEMA_VERSION
                else "migrate the database (no automatic migration exists)"
            ),
            cause=ConfigurationCause.SCHEMA_VERSION_MISMATCH,
        )


def check_backend_schema_version(s: Any = None) -> None:
    """Require an initialized compatible schema for non-mutating readers."""
    if s is None:
        with acquire_readonly_session() as current:
            check_backend_schema_version(current)
        return
    version = _stored_backend_schema_version(s)
    _refuse_version_mismatch(version)
    info = inspect_backend_schema(s)
    # A missing legacy version stamp is still readable when the physical schema
    # exists. Do not migrate it from a reader, or confuse it with missing tables.
    if info["missing_tables"] or info["missing_constraints"]:
        raise BackendConfigurationError(
            "backend schema is not initialized or incomplete — run 'toolgraph init-schema'",
            cause=ConfigurationCause.SCHEMA_NOT_INITIALIZED,
        )


def init_schema() -> None:
    """Create all constraints (idempotent) and gate on the schema version."""
    with session() as s:
        # Gate BEFORE running any version-specific DDL: an incompatible client
        # must not mutate the database on its way to the mismatch error.
        _refuse_version_mismatch(_stored_backend_schema_version(s))
        for stmt in LADYBUG_SCHEMA if backend_name() == "ladybug" else CONSTRAINTS:
            s.run(stmt)
        # Backfill databases created before the graph-state contract without
        # invalidating caches: no authored or crawled graph fact changed.
        s.run(ENSURE_GRAPH_META, graph_instance_id=str(uuid4()))
        # Stamp without clobbering: coalesce keeps whatever version a
        # concurrent initializer already wrote; every shipped database has the
        # v1 shape, so a null stamp is always safe to fill.
        s.run(
            "MATCH (m:GraphMeta {id:'singleton'}) "
            "SET m.backend_schema_version = "
            "coalesce(m.backend_schema_version, $version)",
            version=BACKEND_SCHEMA_VERSION,
        )
        # Re-read: if a different-version initializer won the coalesce race,
        # refuse now instead of proceeding against its database.
        _refuse_version_mismatch(_stored_backend_schema_version(s))


# `reset` (#271). A second GraphMeta row marks a reset in progress: reads
# that see it are unverified (queries.with_graph_state). A new row needs no
# schema change on either backend, where a new GraphMeta column would need a
# Ladybug migration. It exists from the reset's first transaction to its
# last, so no reader sees the half-erased graph, or the empty graph before
# its new instance id, as a verified state. One reset at a time: a second
# reset running beside the first is writer concurrency, like a crawl during a
# reset, and is out of scope (the command's help says so).
RESET_BATCH_SIZE = 10_000

_BEGIN_RESET = (
    "MATCH (m:GraphMeta {id:'singleton'}) "
    "SET m.generation = coalesce(m.generation, 0) + 1, m.updated_at = datetime() "
    "MERGE (r:GraphMeta {id:'reset'})"
)

# Every node but GraphMeta (the singleton and the marker). Ladybug has no
# `NOT n:Label` predicate (parser error) and Neo4j's labels(n)[0] reads only
# the first label, so each backend gets its own form.
_DELETE_BATCH = {
    "neo4j": (
        "MATCH (n) WHERE NOT n:GraphMeta WITH n LIMIT $limit "
        "DETACH DELETE n RETURN count(n) AS deleted"
    ),
    "ladybug": (
        "MATCH (n) WHERE label(n) <> 'GraphMeta' WITH n LIMIT $limit "
        "DETACH DELETE n RETURN count(n) AS deleted"
    ),
}

# A reset may reuse generation numbers but must never reuse an external
# graph-state key, so the singleton gets a fresh instance id.
_FINISH_RESET = (
    "MATCH (m:GraphMeta {id:'singleton'}) "
    "SET m.instance_id = $graph_instance_id, m.generation = 0, "
    "m.governance_digest = NULL, m.last_policy_change_id = NULL, "
    "m.updated_at = datetime() "
    "WITH m MATCH (r:GraphMeta {id:'reset'}) DELETE r"
)


def reset_graph() -> None:
    """Delete every node and relationship but GraphMeta, then give it a new identity.

    Not atomic: the deletion runs in batches of ``RESET_BATCH_SIZE``. While it
    runs, and after an interrupted run, the reset marker makes every graph
    state read unverified; running the reset again finishes it.
    """
    # Enforce the schema-version gate BEFORE touching anything: an older
    # binary must not erase a newer database and then re-stamp it as its own.
    # It also creates the singleton on a database that lost it.
    init_schema()
    statement = _DELETE_BATCH[backend_name()]
    with session() as s:
        s.execute_write(_run, _BEGIN_RESET, {})
        # Batched: one unbounded DETACH DELETE builds a transaction holding
        # every node and can OOM the server on a large graph.
        while s.execute_write(_deleted, statement, RESET_BATCH_SIZE):
            pass
        s.execute_write(_run, _FINISH_RESET, {"graph_instance_id": str(uuid4())})


def _run(tx, statement: str, params: dict) -> None:
    tx.run(statement, **params)


def _deleted(tx, statement: str, limit: int) -> int:
    record = tx.run(statement, limit=limit).single()
    return record["deleted"] if record else 0


def list_constraints() -> list[dict]:
    if backend_name() == "ladybug":
        return [
            {"name": statement.split("EXISTS", 1)[1].split("(", 1)[0].strip()}
            for statement in LADYBUG_SCHEMA
        ]
    with session() as s:
        return [dict(r) for r in s.run("SHOW CONSTRAINTS")]


def inspect_backend_schema(s: Any = None) -> dict[str, Any]:
    """Inspect physical schema integrity via live catalog queries."""

    def _inspect(sess: Any) -> dict[str, Any]:
        backend = backend_name()
        version = _stored_backend_schema_version(sess)
        version_ok = version == BACKEND_SCHEMA_VERSION
        missing_tables: list[str] = []
        live_tables: list[str] = []
        missing_constraints: list[str] = []
        live_constraints: list[str] = []

        if backend == "ladybug":
            expected_node_tables = {
                "MCPServer",
                "Tool",
                "Resource",
                "Agent",
                "Policy",
                "ExpectedException",
                "GraphMeta",
            }
            expected_rel_tables = {
                "EXPOSES",
                "PROVIDES",
                "CAN_CALL",
                "READS",
                "WRITES",
                "GOVERNED_BY",
                "CONTAINS",
            }
            expected_all = expected_node_tables | expected_rel_tables
            # No _translating_backend_errors here: it imports the Neo4j driver,
            # and Ladybug raises none of the errors it types.
            try:
                rows = sess.run("CALL show_tables() RETURN *")
                live_tables = sorted([r.get("name") for r in rows if r.get("name")])
            except (BackendUnavailableError, BackendConfigurationError):
                raise  # already typed
            except Exception as exc:
                raise BackendConfigurationError(
                    "cannot inspect backend schema catalog; check connectivity and catalog read "
                    "permissions"
                ) from exc
            missing_tables = sorted(expected_all - set(live_tables))
            healthy = version_ok and not missing_tables
        else:  # neo4j
            expected_constraints = {
                "mcpserver_name",
                "tool_key",
                "resource_uri",
                "agent_id",
                "policy_id",
                "exception_key",
                "graphmeta_id",
            }
            try:
                with _translating_backend_errors():
                    rows = sess.run("SHOW CONSTRAINTS")
                    live_constraints = sorted([r.get("name") for r in rows if r.get("name")])
            except (BackendUnavailableError, BackendConfigurationError):
                raise  # typed at the seam: an outage, or rejected credentials
            except Exception as exc:
                raise BackendConfigurationError(
                    "cannot inspect backend schema catalog; check connectivity and catalog read "
                    "permissions"
                ) from exc
            missing_constraints = sorted(expected_constraints - set(live_constraints))
            healthy = version_ok and not missing_constraints

        return {
            "backend": backend,
            "schema_version": version,
            "expected_version": BACKEND_SCHEMA_VERSION,
            "version_ok": version_ok,
            "live_tables": live_tables,
            "missing_tables": missing_tables,
            "live_constraints": live_constraints,
            "missing_constraints": missing_constraints,
            "healthy": healthy,
        }

    if s is not None:
        return _inspect(s)
    with acquire_readonly_session() as sess:
        return _inspect(sess)


def bump_generation(tx) -> None:
    tx.run(BUMP_GENERATION, graph_instance_id=str(uuid4()))
