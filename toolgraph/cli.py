"""toolgraph command line — grows one command per phase."""

from __future__ import annotations

import functools
import json
import os
import shutil
import sys
from contextlib import contextmanager
from enum import StrEnum
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any, NoReturn

import typer
import yaml
from pydantic import BaseModel, ValidationError

# Typer vendors Click; this is the class its main loop catches and prints.
from typer._click.exceptions import ClickException
from typer.core import TyperGroup

from toolgraph import __version__, config, log_safety
from toolgraph.artifact_safety import redact
from toolgraph.artifacts import (
    ArtifactDurabilityWarning,
    atomic_write_private,
    canonical_json_bytes,
    sha256_prefixed,
)
from toolgraph.control_plan import (
    MAX_PLAN_BYTES,
    ControlPlanError,
    build_control_preflight,
)
from toolgraph.crawler.client import (
    DEFAULT_MAX_CATALOG_BYTES,
    DEFAULT_MAX_CATALOG_RECORDS,
    CatalogBudget,
)
from toolgraph.crawler.crawl import (
    DEFAULT_TIMEOUT,
    crawl_all,
    duplicate_identities,
    duplicate_name_overrides,
    fleet_keep_names,
    load_servers_config,
    spec_label,
)
from toolgraph.effects.workflow import DraftRequest, draft_text, run_draft
from toolgraph.error_text import describe_error
from toolgraph.errors import ContractError
from toolgraph.graph import driver, loader, queries, schema, selector
from toolgraph.health import run_doctor
from toolgraph.manifest.ingest import dry_run_ingest, governance_counts, ingest_governance
from toolgraph.manifest.parser import load_governance
from toolgraph.models import Governance, ServersConfig
from toolgraph.policy_bundle import PolicyBundleError, build_policy_bundle
from toolgraph.policy_impact import (
    build_policy_impact,
    check_markdown,
    check_policy_impact,
    impact_markdown,
    load_impact,
)
from toolgraph.policy_propose import PolicyProposeError, run_propose
from toolgraph.policy_review import PolicyReviewPlanError, build_policy_review_plan
from toolgraph.preflight import build_preflight
from toolgraph.redaction import WITHHELD, display_path, is_credential_shaped, redact_text
from toolgraph.review_candidates import (
    ReviewCandidateDurabilityWarning,
    ReviewCandidateError,
    annotate_candidate,
    list_candidates,
    normalize_note,
    normalize_reviewer,
)
from toolgraph.worksheet import build_worksheet, worksheet_markdown


class AuditReportFormat(StrEnum):
    json = "json"
    markdown = "markdown"


class BlastRadiusKind(StrEnum):
    resource = "resource"
    policy = "policy"


class ReviewDisposition(StrEnum):
    open = "open"
    accepted = "accepted"
    dismissed = "dismissed"


_ARGV = "toolgraph.argv"

# Raised only when the caller escalated the warning to an error: the write is
# already published, so the CLI reports one line instead of a traceback.
_DURABILITY_WARNINGS = (ArtifactDurabilityWarning, ReviewCandidateDurabilityWarning)


def _credential_shaped_argument(args: list[str]) -> bool:
    """Whether any command-line token is credential-shaped (the refusal rule).

    Checked on the tokens as typed, before Click and Typer quote or escape
    them (`\\x09`, `\\xa0`) in the message. The
    tokens joined by spaces are checked too: Click prints unexpected extra
    arguments that way, so `password` and `<TAB>=value` make one assignment.
    """
    return any(is_credential_shaped(arg) for arg in args) or is_credential_shaped(" ".join(args))


@contextmanager
def _redacted_usage_errors(args: list[str]):
    try:
        yield
    except ClickException as exc:
        exc.message = WITHHELD if _credential_shaped_argument(args) else redact_text(exc.message)
        raise


class _RedactingGroup(TyperGroup):
    """The root command group, through which every usage error passes.

    Click and Typer build usage errors from what was typed (`No such command
    '<arg>'`, `'<value>' is not a valid float`), and so do Toolgraph's own
    ``BadParameter`` messages. Parsing the root options, running the root
    callback, and resolving, parsing and running every subcommand all happen
    inside these two calls. When any token on the command line is
    credential-shaped, the error's message is withheld whole; otherwise it
    goes through ``redact_text``, once, before Typer prints it.

    A durability warning that ``-W error`` escalated is raised after the file
    or event was published; it exits 1 with its own fixed text on one line.
    """

    def make_context(self, info_name, args, parent=None, **extra):
        # A copy: Click's parser consumes the list it is given.
        typed = list(args)
        with _redacted_usage_errors(typed):
            ctx = super().make_context(info_name, args, parent=parent, **extra)
        ctx.meta[_ARGV] = typed
        return ctx

    def invoke(self, ctx):
        try:
            with _redacted_usage_errors(ctx.meta.get(_ARGV, [])):
                return super().invoke(ctx)
        except _DURABILITY_WARNINGS as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from exc


app = typer.Typer(
    cls=_RedactingGroup,
    add_completion=False,
    help="Graph-native MCP/tool registry for advisory governance analysis.",
)
review_candidates_app = typer.Typer(
    add_completion=False,
    help="List and annotate Tracegraph governance review candidates.",
)
policy_app = typer.Typer(
    add_completion=False,
    help="Preview and gate governance changes; compile, review and propose policy artifacts.",
)
example_app = typer.Typer(
    add_completion=False,
    help="Create a self-contained local quickstart.",
)
effects_app = typer.Typer(
    add_completion=False,
    help="Draft data_access rows from a map of what public MCP servers do.",
)
app.add_typer(review_candidates_app, name="review-candidates")
app.add_typer(policy_app, name="policy")
app.add_typer(example_app, name="example")
app.add_typer(effects_app, name="effects")


def _os_reason(exc: OSError) -> str:
    """An OSError's reason without the file names its text repeats."""
    return exc.strerror or type(exc).__name__


def _fail(exc: BaseException, model: type[BaseModel] | None = None) -> NoReturn:
    """Report *exc* on stderr with credentials scrubbed, and exit 1.

    Pass ``model`` only when *exc* comes from validating that model.

    A backend outage is printed on one line: the Neo4j driver writes one line
    per address it tried. Other errors keep their line breaks, since some are
    multi-line guidance (``policy propose`` without an envelope).
    """
    if isinstance(exc, driver.BackendUnavailableError):
        lines = (line.strip() for line in redact_text(exc).splitlines())
        folded = " ".join(line for line in lines if line)
        typer.echo(f"ERROR: backend unavailable: {folded}", err=True)
        # Not chained: the driver's own text can carry the connection URI.
        raise typer.Exit(code=1) from None
    typer.echo(f"ERROR: {describe_error(exc, model)}", err=True)
    raise typer.Exit(code=1) from exc


def _reports_backend_outage(fn):
    """Convert a typed backend outage into the CLI's single-line ERROR contract.

    Without this, an unreachable backend surfaces as a raw traceback whose
    driver message can carry the connection URI. The MCP surface already
    types and redacts this failure (server/app.py); the CLI must match.
    Applied below ``@app.command`` so Typer registers the wrapped function
    (``functools.wraps`` preserves the signature Typer introspects).
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (
            config.RuntimeConfigurationError,
            driver.BackendConfigurationError,
            driver.BackendUnavailableError,
        ) as exc:
            _fail(exc)

    return wrapper


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"toolgraph {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    config_path: Path | None = typer.Option(
        None,
        "--config",
        help="Runtime config path (overrides TOOLGRAPH_CONFIG and cwd .env).",
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the installed version and exit.",
    ),
) -> None:
    """Configure Toolgraph before running a command."""
    del version
    # The CLI configures no log handler, so a library's record (the MCP SDK
    # client's, during crawl) reaches Python's last-resort handler with its
    # full traceback, and the Neo4j driver's routing-failure record would
    # normally repeat the ERROR line. Filter that handler first: loading .env
    # can log too.
    log_safety.install_on_last_resort()
    config.load_dotenv_file()
    if config_path is not None:
        try:
            config.configure(config_path)
        except RuntimeError as exc:
            raise typer.BadParameter(str(exc), param_hint=["--config"]) from None


@example_app.command("init")
def example_init(
    destination: Path = typer.Argument(
        Path("toolgraph-quickstart"), help="New directory for quickstart files."
    ),
) -> None:
    """Create an install-only quickstart without cloning the repository."""
    destination = destination.expanduser().resolve()
    if destination.exists():
        raise typer.BadParameter(
            f"destination already exists: {display_path(destination)}", param_hint=["DESTINATION"]
        )
    source = files("toolgraph").joinpath("quickstart")
    # Stage next to the destination and rename once complete: a failure
    # mid-copy must not leave a half-populated quickstart that blocks the
    # "destination already exists" guard on the next run.
    staging = destination.parent / f".{destination.name}.tmp-{os.getpid()}"
    try:
        with as_file(source) as source_path:
            # A wheel installed by pip holds bytecode next to the server
            # script: pip compiles it at install time.
            shutil.copytree(
                source_path, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
            )
        servers_path = staging / "servers.yaml"
        servers_path.write_text(
            servers_path.read_text(encoding="utf-8").replace(
                "__TOOLGRAPH_PYTHON__", json.dumps(sys.executable)
            ),
            encoding="utf-8",
        )
        os.rename(staging, destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    typer.echo(f"Created Toolgraph quickstart at {display_path(destination)}")
    typer.echo(f"Next: cd {display_path(destination)} && toolgraph init")


@app.command()
@_reports_backend_outage
def check() -> None:
    """Verify the configured graph backend."""
    # Read-only: a mistyped db_path must fail, not leave a new empty database
    # behind and report "OK".
    driver.verify_connectivity(read_only=True)
    if driver.backend_name() == "ladybug":
        typer.echo(f"OK: backend=ladybug path={display_path(config.settings.db_path)}")
    else:
        typer.echo(f"OK: backend=neo4j uri={redact_text(config.settings.neo4j_uri)}")


@app.command("init")
@_reports_backend_outage
def init_backend(
    backend: str = typer.Option(
        "ladybug", "--backend", help="Local backend: ladybug (default) or neo4j."
    ),
    state_dir: Path = typer.Option(
        Path(".toolgraph"), "--state-dir", help="Local config/database directory."
    ),
) -> None:
    """Initialize a versioned local backend configuration."""
    normalized = backend.lower().strip()
    if normalized not in {"ladybug", "neo4j"}:
        raise typer.BadParameter("expected ladybug or neo4j", param_hint=["--backend"])
    state_dir = state_dir.expanduser().resolve()
    runtime_path = state_dir / "config.json"
    db_path = state_dir / "toolgraph.lbug"
    # Look at the singleton without building it: building it from ambient
    # sources would refuse an env/config conflict, and init is how an
    # operator writes the config that resolves one.
    previous = vars(config).get("settings")
    db_existed = db_path.exists()
    config.settings = config.Settings(backend=normalized, db_path=db_path)
    driver.close_driver()
    try:
        schema.init_schema()
        payload = canonical_json_bytes(
            {
                "schema_version": 1,
                "backend": normalized,
                "db_path": str(db_path),
            }
        )
        atomic_write_private(runtime_path, payload)
    except _DURABILITY_WARNINGS:
        # The config is published and names the database just created; a
        # rollback would leave it pointing at a deleted file.
        raise
    except Exception as exc:
        if previous is None:
            vars(config).pop("settings", None)
        else:
            config.settings = previous
        driver.close_driver()
        # Clean up only a database this invocation plausibly created.
        # BACKEND_LOCKED means another process owns it — it may have created
        # the file after our db_existed check, and deleting here would
        # destroy the winner's database.
        if not db_existed and not isinstance(exc, driver.BackendLockedError):
            for leftover in (db_path, Path(f"{db_path}.wal")):
                if leftover.is_dir():
                    shutil.rmtree(leftover, ignore_errors=True)
                else:
                    # An unreachable parent raises NotADirectoryError, not
                    # FileNotFoundError; a cleanup failure must not replace
                    # the error that brought us here, but it must be said.
                    try:
                        leftover.unlink(missing_ok=True)
                    except NotADirectoryError:
                        pass
                    except OSError as cleanup_error:
                        typer.echo(
                            f"WARNING: could not remove partial database {display_path(leftover)}: "
                            f"{redact_text(_os_reason(cleanup_error))}",
                            err=True,
                        )
        if isinstance(exc, OSError):
            typer.echo(
                f"ERROR: cannot initialize {display_path(state_dir)}: "
                f"{redact_text(_os_reason(exc))}",
                err=True,
            )
            raise typer.Exit(code=1) from None
        raise
    typer.echo(f"Initialized backend={normalized} config={display_path(runtime_path)}")


@app.command("init-schema")
@_reports_backend_outage
def init_schema() -> None:
    """Create uniqueness constraints (idempotent)."""
    schema.init_schema()
    names = [c.get("name") for c in schema.list_constraints()]
    typer.echo("Constraints present: " + ", ".join(sorted(n for n in names if n)))


@app.command("doctor")
def doctor(
    as_json: bool = typer.Option(False, "--json", help="Emit structured JSON diagnosis report."),
) -> None:
    """Diagnose local configuration, database connectivity, and schema integrity."""
    report = run_doctor()
    if as_json:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        typer.echo(report.summary_text())
    if not report.healthy:
        raise typer.Exit(code=1)


def _positive_seconds(value: float) -> float:
    # Not `min=`: a range check lets NaN through, as every comparison with it
    # is false. inf passes and leaves the crawl without a timeout.
    if not value > 0:
        raise typer.BadParameter("must be a positive number of seconds")
    return value


@app.command()
@_reports_backend_outage
def crawl(
    servers: Path = typer.Option(None, help="Path to servers.yaml (defaults to config)."),
    timeout: float = typer.Option(
        DEFAULT_TIMEOUT,
        callback=_positive_seconds,
        help="Per-server crawl timeout in seconds, above 0; inf for none.",
    ),
    max_catalog_bytes: int = typer.Option(
        DEFAULT_MAX_CATALOG_BYTES,
        min=1,
        help="Per-server cap on retained catalog data: UTF-8 bytes of the JSON of "
        "every tool and resource record kept (ADR-0016). A server over it fails "
        "and is not loaded. Bounds retained data, not transport buffering.",
    ),
    max_catalog_records: int = typer.Option(
        DEFAULT_MAX_CATALOG_RECORDS,
        min=1,
        help="Per-server cap on retained tool and resource records combined (ADR-0016).",
    ),
    prune: bool = typer.Option(
        True,
        "--prune/--no-prune",
        help="Fleet reconciliation (ADR-0007): after loading, retire crawled "
        "subgraphs of servers no longer in servers.yaml. Pass --no-prune "
        "when crawling a subset file that does not declare the whole fleet. "
        "`servers: []` declares an empty fleet; a file without the servers "
        "key is rejected (ADR-0014).",
    ),
) -> None:
    """Crawl every server in servers.yaml and load its tools/resources into the graph.

    servers.yaml declares the fleet: by default a successful pass also retires
    servers (and their crawl-owned subgraphs) that are no longer listed, so
    stale EXPOSES edges cannot defeat the drift checks. Failed servers are
    protected by their ``name`` override; an unnamed failure skips the prune.
    The ``servers`` key is required: ``servers: []`` is the explicit empty
    fleet, while a blank file or a file without the key exits 1 before any
    server is contacted (ADR-0014).
    """
    budget = CatalogBudget(max_records=max_catalog_records, max_bytes=max_catalog_bytes)
    path = servers or config.settings.servers_config
    try:
        specs = load_servers_config(path)
    except Exception as exc:  # config errors share one CLI contract
        typer.echo(
            f"Invalid servers config at {display_path(path)}: {describe_error(exc, ServersConfig)}",
            err=True,
        )
        raise typer.Exit(code=1) from None
    dupes = duplicate_name_overrides(specs)
    if dupes:
        # Two specs claiming one name would MERGE into one MCPServer node and
        # last-load-wins reconcile each other's tools away — reject before
        # connecting to anything.
        typer.echo(
            f"  [error] duplicate name override(s) in {display_path(path)}: "
            f"{redact_text(', '.join(sorted(dupes)))}",
            err=True,
        )
        raise typer.Exit(code=1)
    # Before any server is launched: a backend that cannot be used would
    # otherwise be found only after every server had been crawled.
    driver.check_backend_selected()
    typer.echo(f"Crawling {len(specs)} server(s) from {display_path(path)} ...")

    results, failures = crawl_all(specs, timeout=timeout, budget=budget)
    dupes = duplicate_identities(results, failures)
    if dupes:
        typer.echo(
            "  [error] multiple servers claim the same graph identity: "
            f"{', '.join(sorted(dupes))} — add distinct `name:` overrides in "
            f"{display_path(path)}; nothing was loaded",
            err=True,
        )
        raise typer.Exit(code=1)
    schema.init_schema()
    for result in results:
        warnings = loader.load_crawl_result(result)
        version = f" v{result.server_version}" if result.server_version else ""
        typer.echo(
            f"  [ok] {result.server_name}{version} "
            f"({len(result.tools)} tools, {len(result.resources)} resources)"
        )
        for w in warnings:
            typer.echo(f"    [warn] {w}", err=True)
    for spec, error in failures:
        typer.echo(f"  [error] {spec_label(spec)}: {error}", err=True)

    if prune:
        keep, blockers = fleet_keep_names(specs, results, failures)
        if blockers:
            typer.echo(
                "  [warn] fleet reconciliation skipped: failed server(s) "
                f"{', '.join(sorted(blockers))} have no `name:` override in "
                f"{display_path(path)}, so a crawl failure cannot be told apart from a "
                "removed server — add `name:` to keep reconciliation running "
                "through failures",
                err=True,
            )
        else:
            retired, warnings = loader.retire_unlisted_servers(keep)
            for name in retired:
                typer.echo(f"  retired {name!r}: no longer in {display_path(path)}")
            for w in warnings:
                typer.echo(f"    [warn] {w}", err=True)

    counts = loader.graph_counts()
    typer.echo(f"Graph now: {counts}")
    if failures:
        raise typer.Exit(code=1)


@app.command("ingest-manifest")
@_reports_backend_outage
def ingest_manifest(
    governance: Path = typer.Option(None, help="Path to governance.yaml (defaults to config)."),
    strict_drift: bool = typer.Option(
        False,
        "--strict-drift",
        help="Treat drifted tool refs (no live EXPOSES edge) as errors that "
        "reject the manifest. Default: non-fatal notice.",
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Emit the complete dry-run delta as JSON; requires --dry-run."
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Analyze and display proposed graph changes without modifying the database.",
    ),
) -> None:
    """Ingest authored governance (agents, policies, ACL, data access, GOVERNED_BY)."""
    if json_output and not dry_run:
        raise typer.BadParameter("requires --dry-run", param_hint=["--json"])
    path = governance or config.settings.governance_config
    try:
        gov = load_governance(path)
    except Exception as exc:  # config errors share one CLI contract
        typer.echo(
            f"Invalid governance config at {display_path(path)}: {describe_error(exc, Governance)}",
            err=True,
        )
        raise typer.Exit(code=1) from None
    if dry_run:
        try:
            report = dry_run_ingest(gov, strict_drift=strict_drift)
        except queries.GraphStateChurnError as exc:
            # A reset in progress, or churn on every retry: one line, no report.
            _fail(exc)
        if json_output:
            # A display-only delta, not a replay artifact: scrub every string,
            # including URI lists and free-text warnings/reasons.
            try:
                delta = redact(report.to_dict())
            except ValueError as exc:
                _fail(exc)
            typer.echo(json.dumps(delta, indent=2))
            if report.warnings:
                raise typer.Exit(code=1)
            return
        if report.warnings:
            typer.echo(
                f"DRY-RUN REJECTED — manifest at {display_path(path)} would not apply "
                "(graph unchanged)",
                err=True,
            )
            for w in report.warnings:
                typer.echo(f"  [warn] {redact_text(w)}", err=True)
            for n in report.notices:
                typer.echo(f"  [info] {redact_text(n)}", err=True)
            raise typer.Exit(code=1)
        for n in report.notices:
            typer.echo(f"  [info] {redact_text(n)}", err=True)
        typer.echo(f"DRY-RUN: manifest at {display_path(path)} would apply cleanly")
        typer.echo(report.summary_text())
        return
    schema.init_schema()
    report = ingest_governance(gov, strict_drift=strict_drift)
    if report.warnings:
        # Ingest is atomic: any warning rejects the whole manifest. Reflect
        # that in the headline so an operator with a typo doesn't read
        # "Ingested" as success.
        typer.echo(
            f"REJECTED — manifest at {display_path(path)} not applied (graph unchanged)",
            err=True,
        )
        for w in report.warnings:
            typer.echo(f"  [warn] {redact_text(w)}", err=True)
        for n in report.notices:
            typer.echo(f"  [info] {redact_text(n)}", err=True)
        raise typer.Exit(code=1)
    for n in report.notices:
        typer.echo(f"  [info] {redact_text(n)}", err=True)
    typer.echo(f"Ingested governance from {display_path(path)}")
    typer.echo(f"Governance now: {governance_counts()}")


@app.command()
@_reports_backend_outage
def reset(
    yes: bool = typer.Option(False, "--yes", help="Confirm deletion of ALL graph data."),
) -> None:
    """Delete every node and relationship (keeps constraints). Destructive.

    Not atomic: deletion runs in batches, so run it inside a maintenance
    window on a shared backend, one reset at a time — a concurrent writer can
    interleave. While it runs, reads return graph_state_verified false and
    artifact commands refuse. An outage mid-way leaves the graph partially
    erased and still marked; once no reset process is left, re-run to finish.
    """
    if not yes:
        typer.echo("Refusing to wipe the graph without --yes", err=True)
        raise typer.Exit(code=1)
    schema.reset_graph()
    typer.echo("Graph cleared.")


@app.command()
def serve(
    http: bool = typer.Option(False, "--http", help="Serve over streamable-http instead of stdio."),
) -> None:
    """Run toolgraph as an MCP server exposing the governance queries as tools."""
    from toolgraph.server.app import configuration_error, mcp

    if error := configuration_error():
        typer.echo(error, err=True)
        raise typer.Exit(code=1)
    mcp.run(transport="streamable-http") if http else mcp.run()


@app.command("check-access")
@_reports_backend_outage
def check_access(
    agent: str,
    tool: str,
    fail_on_deny: bool = typer.Option(
        False,
        "--fail-on-deny",
        help="CI gate (ADR-0003): exit 1 on a DENY that isn't fully covered "
        "by operator exceptions, 2 on a not-found/ambiguous verdict. "
        "Default: always exit 0.",
    ),
) -> None:
    """Is AGENT allowed to call TOOL, and does the call cross a DENY policy?

    Exit codes are advisory (always 0) unless ``--fail-on-deny`` is passed.
    """
    result = queries.check_access(agent, tool)
    typer.echo(json.dumps(result, indent=2))
    if not fail_on_deny:
        return
    if result["verdict"] in ("AGENT_NOT_FOUND", "TOOL_NOT_FOUND", "AMBIGUOUS_TOOL"):
        # A typo'd name must not pass a CI gate as a clean run.
        raise typer.Exit(code=2)
    if result["verdict"] == "DENY" and not result["all_authorized"]:
        raise typer.Exit(code=1)


@app.command("unsafe-tools")
@_reports_backend_outage
def unsafe_tools(
    agent: str,
    all: bool = typer.Option(
        False,
        "--all",
        help="Include authorized_but_governed rows (operator-declared exceptions).",
    ),
    fail_on_violation: bool = typer.Option(
        False,
        "--fail-on-violation",
        help="CI gate (ADR-0003): exit 1 when any violation row remains in "
        "the output. Default: exit 0 regardless of findings.",
    ),
) -> None:
    """Tools AGENT can call that touch a DENY-governed resource.

    Defaults to ``classification='violation'`` only — operator-declared
    exceptions (``authorized_but_governed``) are filtered out so reviewers
    don't drown in by-design grants. Pass ``--all`` to see both.

    A typo'd agent prints AGENT_NOT_FOUND on stderr and exits 1 — not
    silently empty. Stdout carries only the JSON (ADR-0003).
    """
    _require_agent(agent)
    rows = queries.unsafe_callable_tools(agent)
    if not all:
        rows = [r for r in rows if r.get("classification") == "violation"]
    typer.echo(json.dumps(rows, indent=2))
    if fail_on_violation and any(r.get("classification") == "violation" for r in rows):
        raise typer.Exit(code=1)


@app.command("blast-radius")
@_reports_backend_outage
def blast_radius(
    node: str,
    kind: BlastRadiusKind | None = typer.Option(
        None,
        "--kind",
        help="What NODE is; required when NODE names both a resource and a policy.",
    ),
) -> None:
    """Agents/tools affected if NODE (a resource or policy id) changes."""
    try:
        result = queries.blast_radius(node, kind.value if kind else None)
    except ContractError as exc:
        raise typer.BadParameter(str(exc), param_hint=["--kind"]) from None
    typer.echo(json.dumps(result, indent=2))


@app.command("unmapped-tools")
@_reports_backend_outage
def unmapped_tools(
    all: bool = typer.Option(False, "--all", help="Include tools with no CAN_CALL grant."),
) -> None:
    """Tools whose data-flow effects (READS/WRITES) are not yet authored."""
    typer.echo(json.dumps(queries.unmapped_tools(only_granted=not all), indent=2))


@app.command("orphan-policies")
@_reports_backend_outage
def orphan_policies() -> None:
    """Policies no agent currently reaches — likely obsolete or over-narrow."""
    typer.echo(json.dumps(queries.orphan_policies(), indent=2))


@app.command("unbacked-edges")
@_reports_backend_outage
def unbacked_edges(
    include_grants: bool = typer.Option(
        False,
        "--include-grants",
        help="Include CAN_CALL grants (intent declarations) — usually noise.",
    ),
) -> None:
    """Authored edges with no evidence pointer — unsupported claims.

    Default scope is READS/WRITES/GOVERNED_BY/CONTAINS (factual / load-bearing claims).
    CAN_CALL grants are excluded by default — a grant is intent, not a
    factual claim, so requiring evidence on every grant pollutes the audit.
    """
    typer.echo(json.dumps(queries.unbacked_edges(include_grants=include_grants), indent=2))


@app.command("drift")
@_reports_backend_outage
def drift() -> None:
    """Tools with authored governance but no live EXPOSES edge (re-ingest needed)."""
    typer.echo(json.dumps(queries.drifted_tools(), indent=2))


@app.command("destructive-unsafeguarded")
@_reports_backend_outage
def destructive_unsafeguarded() -> None:
    """Destructive-hinted tools with no GOVERNED_BY path (direct or via any resource).

    The hint is the server's self-claim (crawled/medium, ADR-0006) — these rows
    are an authoring priority queue, not violations.
    """
    typer.echo(json.dumps(queries.destructive_unsafeguarded(), indent=2))


@app.command("annotation-contradictions")
@_reports_backend_outage
def annotation_contradictions() -> None:
    """Authored WRITES on tools hinting readOnlyHint: true — one side is wrong.

    Both sides cite their provenance; the operator picks the stronger evidence.
    """
    typer.echo(json.dumps(queries.annotation_contradictions(), indent=2))


def _audit_report_markdown(report: dict) -> str:
    """Render ``report`` plus its ``coverage`` counts for a human reader.

    The counts say what stood behind the status. They are shown only for a
    verified read: an unverified one pairs findings and counts that may come
    from two graph states.
    """
    coverage = report["coverage"]
    status = f"Status: **{report['status'].upper()}**"
    lines = ["# toolgraph audit report", ""]
    if report["graph_state_verified"]:
        if report["status"] == "pass" and coverage["granted_tools"] == 0:
            status += " (no tool is granted to any agent)"
        lines += [
            status,
            "",
            "| Evaluated | Count |",
            "| --- | ---: |",
            f"| agents | {report['summary']['agents']} |",
            f"| tools granted to an agent | {coverage['granted_tools']} |",
            f"| exposed tools | {coverage['exposed_tools']} |",
            f"| exposed tools with authored READS/WRITES | {coverage['mapped_tools']} |",
            f"| policies | {coverage['policies']} |",
        ]
    else:
        lines += [
            status,
            "",
            "Graph state was not verified for this read; evaluated counts are not shown.",
        ]
    lines += [
        "",
        "| Finding | Count | Blocking |",
        "| --- | ---: | --- |",
    ]
    blocking = set(report["summary"]["blocking_findings"])
    for name, count in report["summary"]["counts"].items():
        lines.append(f"| `{name}` | {count} | {'yes' if name in blocking else 'no'} |")
    lines.append("")
    for name, rows in report["findings"].items():
        if not rows:
            continue
        lines.extend(
            [
                f"## {name.replace('_', ' ').title()}",
                "",
                "```json",
                json.dumps(rows, indent=2),
                "```",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


@app.command("audit-report")
@_reports_backend_outage
def audit_report(
    format: AuditReportFormat = typer.Option(
        AuditReportFormat.json,
        "--format",
        help="Output format: json (automation) or markdown (human review).",
    ),
    include_grants: bool = typer.Option(
        False,
        "--include-grants",
        help="Include CAN_CALL grants in the unbacked-edge evidence audit.",
    ),
    fail_on_blocking: bool = typer.Option(
        False,
        "--fail-on-blocking",
        help="CI gate: exit 1 when blocking findings remain. Default: exit 0.",
    ),
) -> None:
    """Whole-graph operational audit summary."""
    if format is AuditReportFormat.markdown:
        # The counts ride in the same bracket as the findings, so a verified
        # result shows both from one graph state. JSON does not carry them.
        report = queries.with_graph_state(
            lambda: {
                **queries.audit_report(include_grants=include_grants),
                "coverage": queries.audit_coverage(),
            }
        )
        typer.echo(_audit_report_markdown(report), nl=False)
    else:
        report = queries.with_graph_state(
            lambda: queries.audit_report(include_grants=include_grants)
        )
        typer.echo(json.dumps(report, indent=2))
    if fail_on_blocking and report["status"] == "fail":
        raise typer.Exit(code=1)


@app.command("worksheet")
@_reports_backend_outage
def worksheet() -> None:
    """Crawled servers, tools and resources with the authored coverage on them, as Markdown.

    For writing governance.yaml: every exposed tool with its annotation hints
    (the server's self-claims, ADR-0006) and how much is authored on it, and
    a `data_access` row to fill in for each tool with no READS/WRITES yet.
    No credential rule withholds a server name or tool key. Tables escape what
    they show; the YAML blocks hold exact values. A resource URI prints whole
    or is only counted: a `scheme://` URI with userinfo, a query or a fragment
    is not shown. That is a display rule, not a secret filter.
    """
    try:
        document = worksheet_markdown(build_worksheet())
    except queries.GraphStateChurnError as exc:
        # A reset in progress, or churn on every retry: one line, no worksheet.
        _fail(exc)
    typer.echo(document, nl=False)


_PROFILE_HELP = "Named selector profile: strict (production default) / review / explore."


def _profile_option() -> Any:
    return typer.Option(selector.DEFAULT_PROFILE, "--profile", help=_PROFILE_HELP)


def _resolve_output_option(output: Path | None, out_alias: Path | None) -> Path | None:
    if output is not None and out_alias is not None:
        raise typer.BadParameter("cannot be combined with --output", param_hint=["--out"])
    return output if output is not None else out_alias


def _emit_receipt(
    *,
    kind: str,
    output: Path,
    digest_key: str,
    digest: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit the canonical indented JSON receipt on stdout for a written file.

    Always passes ``output`` through ``display_path`` so a credential-shaped
    destination path never leaks into the receipt (ADR-0003 Decision 5).
    """
    receipt: dict[str, Any] = {
        "kind": kind,
        "output": display_path(output),
        digest_key: digest,
    }
    if extra:
        receipt.update(extra)
    typer.echo(json.dumps(receipt, indent=2))


def _selector_profile(profile: str) -> str:
    if problem := selector.profile_error(profile):
        # A list hint is quoted ('--profile'), like the hints Click derives.
        raise typer.BadParameter(problem, param_hint=["--profile"])
    return profile


# The binding bound lives in the selector (every surface shares it); the CLI
# pre-checks only to produce a usage error instead of a traceback.
MAX_CLI_CANDIDATES = selector.MAX_CANDIDATES


def _bounded_candidates(candidates: list[str]) -> list[str]:
    if len(candidates) > MAX_CLI_CANDIDATES:
        raise typer.BadParameter(
            f"{len(candidates)} candidates exceed the {MAX_CLI_CANDIDATES} limit",
            param_hint=["CANDIDATES"],
        )
    return candidates


def _require_agent(agent: str) -> None:
    """Selection with an unknown agent is a context-construction error, not an
    empty result — mirror unsafe-tools: diagnostic to stderr, exit 1."""
    if not queries.agent_exists(agent):
        typer.echo(
            f"AGENT_NOT_FOUND: no agent named {redact_text(repr(agent))} in the graph", err=True
        )
        raise typer.Exit(code=1)


@app.command("rank-features")
@_reports_backend_outage
def rank_features(agent: str, candidates: list[str]) -> None:
    """Batch selection features for CANDIDATES (ADR-0005), in input order.

    Facts only — resolution, grant, DENY classification + paths, drift,
    mapping, evidence coverage, annotation self-claims — plus the rule-based
    risk_score from the published fixed table. No relevance, no learning.
    """
    _bounded_candidates(candidates)
    _require_agent(agent)
    typer.echo(json.dumps(selector.rank_features(agent, candidates), indent=2))


@app.command("eligible-tools")
@_reports_backend_outage
def eligible_tools(
    agent: str,
    candidates: list[str],
    profile: str = _profile_option(),
) -> None:
    """Hard-filter CANDIDATES with reject reasons + policy-evidence paths.

    A learned consumer may rerank the eligible list but may never resurrect
    a rejected row (ADR-0005).
    """
    _selector_profile(profile)
    _bounded_candidates(candidates)
    _require_agent(agent)
    typer.echo(json.dumps(selector.eligible_tools(agent, candidates, profile=profile), indent=2))


@app.command("selection-explain")
@_reports_backend_outage
def selection_explain(
    agent: str,
    tool: str,
    profile: str = _profile_option(),
) -> None:
    """Compact human-readable reasons why TOOL is eligible/rejected for AGENT."""
    _selector_profile(profile)
    _require_agent(agent)
    typer.echo(json.dumps(selector.selection_explain(agent, tool, profile=profile), indent=2))


@app.command("preflight")
@_reports_backend_outage
def preflight(
    agent: str,
    candidates: list[str],
    profile: str = _profile_option(),
    run_id: str = typer.Option(..., "--run-id", help="Stable ecosystem run identifier."),
    features: bool = typer.Option(False, "--features", help="Include selector feature rows."),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the JSON artifact to this path."
    ),
    out: Path | None = typer.Option(None, "--out", hidden=True),
) -> None:
    """Produce an advisory preflight artifact for a candidate tool batch."""
    _selector_profile(profile)
    _bounded_candidates(candidates)
    target = _resolve_output_option(output, out)
    try:
        artifact = build_preflight(
            agent=agent,
            candidates=candidates,
            profile=profile,
            run_id=run_id,
            include_features=features,
        )
        # Indented rather than canonical bytes: this artifact is read by operators
        # as often as by consumers. The digest covers the exact bytes on disk, so a
        # consumer can verify it with sha256sum without re-serializing.
        payload = json.dumps(artifact, indent=2) + "\n"
        if target is None:
            typer.echo(payload, nl=False)
            return
        payload_bytes = payload.encode("utf-8")
        atomic_write_private(target, payload_bytes)
    except (RuntimeError, OSError, ValueError) as exc:
        _fail(exc)
    _emit_receipt(
        kind=artifact["kind"],
        output=target,
        digest_key="artifact_digest",
        digest=sha256_prefixed(payload_bytes),
        extra={
            "run_id": artifact["run_id"],
            "graph_generation": artifact["graph_generation"],
            "agent": artifact["agent"],
            "profile": artifact["profile"],
            "decision": artifact["decision"],
            "eligible": len(artifact["eligible"]),
            "rejected": len(artifact["rejected"]),
        },
    )


@app.command("control-preflight")
@_reports_backend_outage
def control_preflight(
    plan: Path = typer.Argument(..., help="Body-free toolgraph.control-plan JSON file."),
    profile: str = _profile_option(),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the private canonical JSON artifact to this path."
    ),
    out: Path | None = typer.Option(None, "--out", hidden=True),
) -> None:
    """Validate and evaluate one bounded orchestration control plan."""
    _selector_profile(profile)
    target = _resolve_output_option(output, out)
    try:
        # Bounded read: MAX_PLAN_BYTES must limit memory, not just validation
        # cost, and a stat-then-read pair would be a TOCTOU.
        with plan.open("rb") as handle:
            raw_plan = handle.read(MAX_PLAN_BYTES + 1)
        if len(raw_plan) > MAX_PLAN_BYTES:
            raise ControlPlanError(f"control plan exceeds the {MAX_PLAN_BYTES}-byte input limit")
        artifact = build_control_preflight(raw_plan, profile=profile)
        payload = canonical_json_bytes(artifact)
        if target is not None:
            atomic_write_private(target, payload)
    except (ControlPlanError, RuntimeError, OSError, ValueError) as exc:
        _fail(exc)
    if target is None:
        typer.echo(payload.decode(), nl=False)
        return
    _emit_receipt(
        kind=artifact["kind"],
        output=target,
        digest_key="artifact_digest",
        digest=sha256_prefixed(payload),
        extra={
            "plan_digest": artifact["plan_digest"],
            "run_id": artifact["run_id"],
            "graph_state": artifact["graph_state"],
            "profile": artifact["profile"],
            "decision": artifact["decision"],
            "findings": len(artifact["findings"]),
            "evaluations": len(artifact["evaluations"]),
        },
    )


@policy_app.command("impact")
@_reports_backend_outage
def policy_impact(
    governance: Path = typer.Argument(..., help="Candidate replacement governance manifest."),
    candidates: list[str] = typer.Argument(
        ..., help="Explicit tool refs; qualified keys preferred."
    ),
    agent: str = typer.Option(..., "--agent", help="Agent whose selector decisions are compared."),
    profile: str = _profile_option(),
    format: AuditReportFormat = typer.Option(
        AuditReportFormat.markdown,
        "--format",
        help="Output format: json (automation) or markdown (human review).",
    ),
    output: Path | None = typer.Option(None, "--output", "-o", help="Private report destination."),
    strict_drift: bool = typer.Option(
        False,
        "--strict-drift",
        help="Treat drifted tool refs (no live EXPOSES edge) as errors that "
        "reject the manifest. Default: non-fatal notice.",
    ),
) -> None:
    """Compare current and proposed selector decisions without applying policy."""
    _selector_profile(profile)
    try:
        if output is not None and (
            output.resolve() == governance.resolve()
            or (output.exists() and governance.exists() and output.samefile(governance))
        ):
            raise ValueError("report output must not overwrite the input manifest")
        gov = load_governance(governance)
    except ValidationError as exc:
        _fail(exc, Governance)
    except (RuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
        _fail(exc)
    try:
        report = build_policy_impact(
            gov,
            agent=agent,
            candidates=candidates,
            profile=profile,
            strict_drift=strict_drift,
        )
        payload = (
            canonical_json_bytes(report)
            if format is AuditReportFormat.json
            else impact_markdown(report).encode("utf-8")
        )
        if output is None:
            typer.echo(payload.decode("utf-8"), nl=False)
            return
        atomic_write_private(output, payload)
    except (RuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
        _fail(exc)
    _emit_receipt(
        kind=report["kind"],
        output=output,
        digest_key="artifact_digest",
        digest=sha256_prefixed(payload),
        extra={
            "graph_state": report["graph_state"],
            "agent": report["agent"],
            "profile": report["profile"],
            "format": format.value,
        },
    )


@policy_app.command("check")
@_reports_backend_outage
def policy_check(
    impact: Path = typer.Argument(..., help="JSON impact report with proposed-side expectations."),
    format: AuditReportFormat = typer.Option(
        AuditReportFormat.markdown,
        "--format",
        help="Output format: json (automation) or markdown (human review).",
    ),
) -> None:
    """Explicit regression gate against the current graph; never applies a manifest."""
    try:
        result = check_policy_impact(load_impact(impact))
    except (RuntimeError, OSError, ValueError) as exc:
        _fail(exc)
    if format is AuditReportFormat.json:
        typer.echo(json.dumps(result, indent=2))
    else:
        typer.echo(check_markdown(result), nl=False)
    if not result["passed"]:
        raise typer.Exit(code=1)


@policy_app.command("compile")
@_reports_backend_outage
def policy_compile(
    agent: str = typer.Option(..., "--agent", help="Authored agent identity."),
    profile: str = _profile_option(),
    output: Path = typer.Option(..., "--output", "-o", help="Private policy bundle path."),
) -> None:
    """Compile a product-neutral policy bundle for an enforcement gateway."""
    _selector_profile(profile)
    try:
        artifact = build_policy_bundle(agent=agent, profile=profile)
        payload = canonical_json_bytes(artifact)
        digest = atomic_write_private(output, payload)
    except (PolicyBundleError, RuntimeError, OSError, ValueError) as exc:
        _fail(exc)
    _emit_receipt(
        kind=artifact["kind"],
        output=output,
        digest_key="bundle_digest",
        digest=digest,
        extra={
            "graph_state": artifact["graph_state"],
            "agent": artifact["agent"],
            "profile": artifact["profile"],
            "eligible": sum(t["decision"] == "eligible" for t in artifact["tools"]),
            "rejected": sum(t["decision"] == "rejected" for t in artifact["tools"]),
        },
    )


@policy_app.command("review-plan")
@_reports_backend_outage
def policy_review_plan(
    report: Path = typer.Argument(..., help="Tracegraph review-candidate report."),
    agent: str = typer.Option(..., "--agent", help="Authored agent identity."),
    profile: str = _profile_option(),
    annotations: Path | None = typer.Option(
        None,
        "--annotations",
        help="Annotation sidecar (default: REPORT.toolgraph-review.json).",
    ),
    output: Path = typer.Option(..., "--output", "-o", help="Private review-plan artifact path."),
) -> None:
    """Project accepted trace evidence into a human-required policy work plan."""
    _selector_profile(profile)
    try:
        artifact = build_policy_review_plan(
            report=report,
            agent=agent,
            profile=profile,
            annotations=annotations,
        )
        payload = canonical_json_bytes(artifact)
        atomic_write_private(output, payload)
    except (PolicyReviewPlanError, RuntimeError, OSError, ValueError) as exc:
        _fail(exc)
    _emit_receipt(
        kind=artifact["kind"],
        output=output,
        digest_key="artifact_digest",
        digest=sha256_prefixed(payload),
        extra={
            "graph_state": artifact["graph_state"],
            "agent": artifact["agent"],
            "profile": artifact["profile"],
            "candidates": len(artifact["candidates"]),
            "decision_mode": artifact["decision_mode"],
        },
    )


@policy_app.command("propose")
@_reports_backend_outage
def policy_propose(
    governance: Path = typer.Argument(..., help="Path to governance.yaml manifest."),
    observed: Path = typer.Argument(..., help="Path to observed JSONL export."),
    min_would_block: int = typer.Option(
        3, "--min-would-block", min=1, help="Minimum would_block_calls to propose a grant."
    ),
    window_label: str = typer.Option(
        "unspecified", "--window-label", help="Descriptive label for the observation window."
    ),
    unverified_provenance: bool = typer.Option(
        False,
        "--unverified-provenance",
        help="Allow missing envelope/identity with explicitly unverified provenance; "
        "contradictions still fail.",
    ),
    revalidate_current: bool = typer.Option(
        False,
        "--revalidate-current",
        help="Check proposed additions against the current strict catalog, even at the same "
        "generation.",
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write proposal markdown to file instead of stdout."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit raw proposal dictionary as JSON."),
) -> None:
    """Propose governance.yaml grant changes from observed gateway usage."""
    if json_output and output is not None:
        raise typer.BadParameter("--json and --output cannot be combined")
    try:
        proposal, rendered = run_propose(
            governance,
            observed,
            min_would_block=min_would_block,
            window_label=window_label,
            unverified_provenance=unverified_provenance,
            revalidate_current=revalidate_current,
        )
    except (PolicyProposeError, ValueError, OSError, yaml.YAMLError) as exc:
        _fail(exc)

    if json_output:
        typer.echo(json.dumps(proposal, indent=2))
    elif output is not None:
        rendered_bytes = rendered.encode("utf-8")
        try:
            atomic_write_private(output, rendered_bytes)
        except OSError as exc:
            _fail(exc)
        _emit_receipt(
            kind="toolgraph.policy-proposal",
            output=output,
            digest_key="artifact_digest",
            digest=sha256_prefixed(rendered_bytes),
            # ``get`` tolerates test stubs that omit ``additions`` while real
            # ``run_propose`` output always populates the list.
            extra={"additions": len(proposal.get("additions", []))},
        )
    else:
        typer.echo(rendered, nl=False)


@effects_app.command("draft")
def effects_draft(
    servers: Path = typer.Option(None, help="Path to servers.yaml (defaults to config)."),
    governance: Path = typer.Option(None, help="Path to governance.yaml (defaults to config)."),
    output: Path = typer.Option(
        ..., "--output", "-o", help="Private destination for the complete drafted manifest."
    ),
    map_path: Path | None = typer.Option(
        None, "--map", help="Effect map (JSON Lines) to use instead of the bundled one."
    ),
    check_names: bool = typer.Option(
        True,
        "--check-names/--no-check-names",
        help="Check tool names against the crawled graph when one is configured.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit the report as JSON."),
) -> None:
    """Draft data_access rows for known servers; writes a file, never the graph.

    The output is your whole governance file plus rows with provenance
    `source: inferred`. Review it, then run `ingest-manifest` on it: nothing
    counts until you do. A tool the map knows only in part gets no row, unless
    the row leads to one of your DENY policies.
    """
    # Not ``config.settings``: reading it needs a backend, and a draft does not.
    defaults = config.Settings(backend="ladybug", db_path=Path())
    request = DraftRequest(
        servers=servers or defaults.servers_config,
        governance=governance or defaults.governance_config,
        output=output,
        map_path=map_path,
        check_names=check_names,
    )
    try:
        report = run_draft(request)
    except ValidationError as exc:
        # Only the two operator files are validated here; their errors name a
        # field and never a value, whichever model they come from.
        _fail(exc, Governance if exc.title == Governance.__name__ else ServersConfig)
    except (RuntimeError, OSError, ValueError, yaml.YAMLError) as exc:
        _fail(exc)
    if json_output:
        typer.echo(json.dumps(report, indent=2))
    else:
        typer.echo(draft_text(report), nl=False)


@review_candidates_app.command("list")
def review_candidates_list(
    report: Path = typer.Argument(..., help="Tracegraph review-candidate report."),
    annotations: Path | None = typer.Option(
        None,
        "--annotations",
        help="Annotation sidecar path (default: REPORT.toolgraph-review.json).",
    ),
    status: ReviewDisposition | None = typer.Option(
        None,
        "--status",
        help="Filter by current disposition: open / accepted / dismissed.",
    ),
) -> None:
    """List validated candidates merged with Toolgraph's local review history."""
    try:
        payload = list_candidates(
            report,
            annotations_path=annotations,
            status=status.value if status is not None else None,
        )
    except ReviewCandidateError as exc:
        _fail(exc)
    typer.echo(json.dumps(payload, indent=2))


@review_candidates_app.command("annotate")
def review_candidates_annotate(
    report: Path = typer.Argument(..., help="Tracegraph review-candidate report."),
    candidate_id: str = typer.Argument(
        ..., help="Stable UUIDv5 candidate id printed by `review-candidates list`."
    ),
    status: ReviewDisposition = typer.Option(
        ...,
        "--status",
        help="New disposition: open / accepted / dismissed.",
    ),
    reviewer: str = typer.Option(..., "--reviewer", help="Human reviewer identity."),
    note: str | None = typer.Option(
        None,
        "--note",
        help="Optional local review note (single line, at most 500 characters).",
    ),
    annotations: Path | None = typer.Option(
        None,
        "--annotations",
        help="Annotation sidecar path (default: REPORT.toolgraph-review.json).",
    ),
) -> None:
    """Append a human disposition; never change graph policy or manifests."""
    try:
        reviewer = normalize_reviewer(reviewer)
    except ReviewCandidateError as exc:
        raise typer.BadParameter(str(exc), param_hint=["--reviewer"]) from exc
    try:
        note = normalize_note(note)
    except ReviewCandidateError as exc:
        raise typer.BadParameter(str(exc), param_hint=["--note"]) from exc
    try:
        payload = annotate_candidate(
            report,
            candidate_id,
            disposition=status.value,
            reviewer=reviewer,
            note=note,
            annotations_path=annotations,
        )
    except ReviewCandidateError as exc:
        _fail(exc)
    typer.echo(json.dumps(payload, indent=2))


if __name__ == "__main__":
    app()
