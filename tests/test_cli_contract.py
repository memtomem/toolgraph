"""ADR-0003 CLI contract (issue #12).

Query commands reserve stdout for their JSON — the unsafe-tools
AGENT_NOT_FOUND diagnostic moves to stderr. Exit codes stay advisory
(0) by default; ``check-access --fail-on-deny`` and ``unsafe-tools
--fail-on-violation`` opt a CI pipeline into gating, with exit 2 on
not-found/ambiguous verdicts so a typo can't pass as a clean run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from tests._helpers import CSV, flat_output, load_crawl, seed_basic, usage_error_text
from toolgraph import __version__, cli
from toolgraph.cli import app
from toolgraph.graph import driver, loader, queries
from toolgraph.manifest.ingest import governance_counts, ingest_governance
from toolgraph.models import (
    AccessGrant,
    CrawlResult,
    DataAccess,
    ExpectedException,
    Governance,
    Policy,
    Provenance,
    ResourceRecord,
    ToolRecord,
)
from toolgraph.redaction import PATH_WITHHELD, WITHHELD, display_path


def _seed(exceptions: list[ExpectedException] | None = None) -> None:
    """planner: read_file DENY-governed, free_tool ungoverned; loner: no grants."""
    loader.load_crawl_result(
        CrawlResult(
            server_name="sample",
            transport="stdio",
            tools=[ToolRecord(name="read_file"), ToolRecord(name="free_tool")],
            resources=[ResourceRecord(uri=CSV)],
        )
    )
    report = ingest_governance(
        Governance(
            agents=["planner", "loner"],
            policies=[Policy(id="pii-deny", effect="DENY")],
            grants=[
                AccessGrant(agent="planner", tool="sample::read_file"),
                AccessGrant(agent="planner", tool="sample::free_tool"),
            ],
            data_access=[DataAccess(tool="sample::read_file", resource=CSV, mode="READS")],
            governed_by={CSV: ["pii-deny"]},
            expected_exceptions=exceptions or [],
        )
    )
    assert report.warnings == []


@pytest.fixture
def violating(backend_graph):
    """planner -> read_file is a DENY violation (no exception declared)."""
    _seed()


@pytest.fixture
def authorized(backend_graph):
    """The only DENY evidence is covered by an operator exception."""
    _seed(
        exceptions=[
            ExpectedException(
                agent="planner",
                tool="sample::read_file",
                policy="pii-deny",
                resource=CSV,
                reason="by design",
            )
        ]
    )


# --- check-access --fail-on-deny ----------------------------------------


def test_fail_on_deny_exits_1_on_real_violation(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planner", "read_file", "--fail-on-deny"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)  # JSON printed before the gate fires
    assert payload["verdict"] == "DENY"
    assert payload["all_authorized"] is False


def test_fail_on_deny_exits_0_on_allow(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planner", "free_tool", "--fail-on-deny"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["verdict"] == "ALLOW"


def test_fail_on_deny_exits_0_on_not_granted(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "loner", "read_file", "--fail-on-deny"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["verdict"] == "NOT_GRANTED"


def test_fail_on_deny_exits_0_when_deny_is_all_authorized(authorized):
    """An operator-declared exception is by-design — it must not trip the gate."""
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planner", "read_file", "--fail-on-deny"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["verdict"] == "DENY"
    assert payload["all_authorized"] is True


def test_fail_on_deny_exits_2_on_unknown_tool(violating):
    """A typo'd tool must not pass a CI gate as a clean run."""
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planner", "no_such_tool", "--fail-on-deny"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["verdict"] == "TOOL_NOT_FOUND"


def test_fail_on_deny_exits_2_on_unknown_agent(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planer", "read_file", "--fail-on-deny"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["verdict"] == "AGENT_NOT_FOUND"


def test_check_access_without_flag_still_exits_0_on_deny(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["check-access", "planner", "read_file"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["verdict"] == "DENY"


# --- unsafe-tools --fail-on-violation -----------------------------------


def test_fail_on_violation_exits_1_with_violation(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planner", "--fail-on-violation"])
    assert result.exit_code == 1
    rows = json.loads(result.stdout)  # JSON printed before the gate fires
    assert any(r["classification"] == "violation" for r in rows)


def test_fail_on_violation_with_all_still_gates(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planner", "--all", "--fail-on-violation"])
    assert result.exit_code == 1


def test_fail_on_violation_exits_0_when_clean(authorized):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planner", "--fail-on-violation"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == []

    # --all surfaces the authorized_but_governed row, but it's not a violation.
    full = runner.invoke(cli.app, ["unsafe-tools", "planner", "--all", "--fail-on-violation"])
    assert full.exit_code == 0
    assert all(r["classification"] == "authorized_but_governed" for r in json.loads(full.stdout))


def test_unsafe_tools_without_flag_still_exits_0_on_violation(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planner"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)


# --- audit-report --------------------------------------------------------


def test_audit_report_stdout_is_json_by_default(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["audit-report"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "fail"
    assert payload["summary"]["counts"]["unsafe_violations"] == 1


def test_audit_report_markdown_format(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["audit-report", "--format", "markdown"])
    assert result.exit_code == 0
    assert result.stdout.startswith("# toolgraph audit report")
    assert "| `unsafe_violations` | 1 | yes |" in result.stdout


def test_audit_report_fail_on_blocking(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["audit-report", "--fail-on-blocking"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "fail"


# What the Markdown report says it evaluated (#156). Every expected string
# and number below is written out by hand.

EMPTY_GRAPH_MARKDOWN = """\
# toolgraph audit report

Status: **PASS** (no tool is granted to any agent)

| Evaluated | Count |
| --- | ---: |
| agents | 0 |
| tools granted to an agent | 0 |
| exposed tools | 0 |
| exposed tools with authored READS/WRITES | 0 |
| policies | 0 |

| Finding | Count | Blocking |
| --- | ---: | --- |
| `unsafe_violations` | 0 | no |
| `authorized_but_governed` | 0 | no |
| `drifted_tools` | 0 | no |
| `unmapped_tools` | 0 | no |
| `unbacked_edges` | 0 | no |
| `orphan_policies` | 0 | no |
| `destructive_unsafeguarded` | 0 | no |
| `annotation_contradictions` | 0 | no |
"""

OUT_CSV = "file:///data/out.csv"
BACKED = Provenance(evidence="tests/test_cli_contract.py")


def _markdown_report() -> str:
    result = CliRunner().invoke(cli.app, ["audit-report", "--format", "markdown"])
    assert result.exit_code == 0
    return result.stdout


def test_audit_report_markdown_on_an_empty_graph(backend_graph):
    assert _markdown_report() == EMPTY_GRAPH_MARKDOWN


def test_audit_report_markdown_qualifies_a_pass_with_an_agent_but_no_grant(backend_graph):
    """An agent exists, so a suffix keyed on the agent count would stay off."""
    load_crawl("sample", ["read_file", "free_tool", "other_tool"])
    ingest_governance(
        Governance(
            agents=["loner"],
            data_access=[
                DataAccess(tool="sample::read_file", resource=CSV, mode="READS", provenance=BACKED)
            ],
        )
    )
    out = _markdown_report()
    assert "Status: **PASS** (no tool is granted to any agent)\n" in out
    assert "| agents | 1 |\n" in out
    assert "| tools granted to an agent | 0 |\n" in out
    assert "| exposed tools | 3 |\n" in out
    assert "| exposed tools with authored READS/WRITES | 1 |\n" in out
    assert "| policies | 0 |\n" in out


def test_audit_report_markdown_leaves_a_pass_with_a_grant_unqualified(backend_graph):
    load_crawl("sample", ["read_file", "other_tool"])
    ingest_governance(
        Governance(
            agents=["planner"],
            grants=[AccessGrant(agent="planner", tool="sample::read_file")],
            data_access=[
                DataAccess(tool="sample::read_file", resource=CSV, mode="READS", provenance=BACKED)
            ],
        )
    )
    out = _markdown_report()
    assert "Status: **PASS**\n\n| Evaluated | Count |\n" in out
    assert "| tools granted to an agent | 1 |\n" in out


def test_audit_report_markdown_leaves_a_warn_without_grants_unqualified(backend_graph):
    """The unbacked READS row makes this WARN; the suffix belongs to PASS only."""
    load_crawl("sample", ["read_file"])
    ingest_governance(
        Governance(data_access=[DataAccess(tool="sample::read_file", resource=CSV, mode="READS")])
    )
    out = _markdown_report()
    assert "Status: **WARN**\n\n| Evaluated | Count |\n" in out
    assert "| tools granted to an agent | 0 |\n" in out
    assert "| `unbacked_edges` | 1 | no |\n" in out


def test_audit_report_markdown_counts_tools_not_edges(backend_graph):
    """Five different numbers, so a swapped or mis-defined row cannot pass.

    t1 is granted to two agents and has two effects (counting edges gives 5
    granted and 3 mapped). t5 is granted and t6 is mapped, and both have
    drifted (granted-if-exposed gives 3, mapped-anywhere gives 3). t3 is
    mapped by a WRITES alone and has no grant (READS-only gives 1). loner
    has no grant.
    """
    load_crawl("sample", ["t1", "t2", "t3", "t4", "t5", "t6", "t7"])
    ingest_governance(
        Governance(
            agents=["a1", "a2", "loner"],
            policies=[Policy(id="pii-deny", effect="DENY")],
            grants=[
                AccessGrant(agent="a1", tool="sample::t1"),
                AccessGrant(agent="a2", tool="sample::t1"),
                AccessGrant(agent="a1", tool="sample::t2"),
                AccessGrant(agent="a1", tool="sample::t4"),
                AccessGrant(agent="a1", tool="sample::t5"),
            ],
            data_access=[
                DataAccess(tool="sample::t1", resource=CSV, mode="READS"),
                DataAccess(tool="sample::t1", resource=OUT_CSV, mode="WRITES"),
                DataAccess(tool="sample::t3", resource=OUT_CSV, mode="WRITES"),
                DataAccess(tool="sample::t6", resource=CSV, mode="READS"),
            ],
            governed_by={CSV: ["pii-deny"]},
        )
    )
    load_crawl("sample", ["t1", "t2", "t3", "t4", "t7"])
    out = _markdown_report()
    assert "Status: **FAIL**\n\n| Evaluated | Count |\n" in out
    assert (
        "| Evaluated | Count |\n"
        "| --- | ---: |\n"
        "| agents | 3 |\n"
        "| tools granted to an agent | 4 |\n"
        "| exposed tools | 5 |\n"
        "| exposed tools with authored READS/WRITES | 2 |\n"
        "| policies | 1 |\n"
        "\n"
        "| Finding | Count | Blocking |\n"
    ) in out


def test_audit_report_markdown_after_the_server_is_retired(violating):
    """Nothing is exposed, and the grants and their DENY path are still there."""
    assert loader.retire_unlisted_servers(set())[0] == ["sample"]
    out = _markdown_report()
    assert "Status: **FAIL**\n\n| Evaluated | Count |\n" in out
    assert "| agents | 2 |\n" in out
    assert "| tools granted to an agent | 2 |\n" in out
    assert "| exposed tools | 0 |\n" in out
    assert "| exposed tools with authored READS/WRITES | 0 |\n" in out
    assert "| policies | 1 |\n" in out
    assert "| `unsafe_violations` | 1 | yes |\n" in out


UNVERIFIED_HEAD = """\
# toolgraph audit report

Status: **PASS**

Graph state was not verified for this read; evaluated counts are not shown.

| Finding | Count | Blocking |
"""


def test_audit_report_markdown_hides_the_counts_when_every_bracket_fails(
    backend_graph, monkeypatch
):
    seq = iter(queries.GraphState("test-instance", n) for n in range(20))
    monkeypatch.setattr(queries, "graph_state", lambda: next(seq))
    monkeypatch.setattr(queries, "_bracket_backoff", lambda _: None)
    out = _markdown_report()
    assert out.startswith(UNVERIFIED_HEAD)
    assert "| Evaluated |" not in out
    assert "| `unsafe_violations` | 0 | no |\n" in out


def test_audit_report_markdown_hides_the_counts_under_a_reset_marker(backend_graph, monkeypatch):
    """A marker left by an interrupted reset: nothing is changing, and the
    read is still unverified."""
    marked = queries.GraphState("test-instance", 1, reset_in_progress=True)
    monkeypatch.setattr(queries, "graph_state", lambda: marked)
    out = _markdown_report()
    assert out.startswith(UNVERIFIED_HEAD)
    assert "| Evaluated |" not in out


def test_audit_report_markdown_reads_the_counts_again_on_a_retry(violating, monkeypatch):
    """Findings and counts share the bracket: a discarded attempt discards both."""
    seq = iter([2, 3, 3, 3])
    monkeypatch.setattr(
        queries, "graph_state", lambda: queries.GraphState("test-instance", next(seq))
    )
    monkeypatch.setattr(queries, "_bracket_backoff", lambda _: None)
    calls = {"audit_report": 0, "audit_coverage": 0}
    real_report, real_coverage = queries.audit_report, queries.audit_coverage

    def counting_report(**kwargs):
        calls["audit_report"] += 1
        return real_report(**kwargs)

    def counting_coverage():
        calls["audit_coverage"] += 1
        return real_coverage()

    monkeypatch.setattr(queries, "audit_report", counting_report)
    monkeypatch.setattr(queries, "audit_coverage", counting_coverage)
    out = _markdown_report()
    assert calls == {"audit_report": 2, "audit_coverage": 2}
    assert "| tools granted to an agent | 2 |\n" in out
    assert "not verified" not in out


def test_audit_report_json_does_not_carry_the_counts(violating):
    result = CliRunner().invoke(cli.app, ["audit-report"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert set(payload) == {
        "findings",
        "graph_generation",
        "graph_instance_id",
        "graph_state",
        "graph_state_verified",
        "status",
        "summary",
    }
    assert set(payload["summary"]) == {"agents", "counts", "blocking_findings", "include_grants"}


# --- stdout purity (ADR-0003 §1) ----------------------------------------


def test_unsafe_tools_unknown_agent_keeps_stdout_json_pure(violating):
    """`toolgraph unsafe-tools bot | jq` must not choke on the diagnostic:
    stdout is empty (no JSON was produced), AGENT_NOT_FOUND goes to stderr."""
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planer"])
    assert result.exit_code == 1
    assert result.stdout.strip() == ""
    assert "AGENT_NOT_FOUND" in result.stderr


def test_unsafe_tools_known_agent_stdout_is_json_only(violating):
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planner"])
    assert result.exit_code == 0
    json.loads(result.stdout)  # the whole stream parses
    assert result.stderr == ""


def test_check_never_prints_neo4j_credentials(monkeypatch):
    from toolgraph import config
    from toolgraph.graph import driver

    monkeypatch.setitem(
        vars(config),
        "settings",
        config.Settings(
            backend="neo4j",
            neo4j_uri="neo4j+s://neo4j:hunter2@db.example:7687?token=abc",
        ),
    )
    monkeypatch.setattr(driver, "verify_connectivity", lambda **_: None)

    result = CliRunner().invoke(cli.app, ["check"])

    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "OK: backend=neo4j uri=neo4j+s://db.example:7687"


def test_init_reports_unusable_state_dir_without_traceback(tmp_path):
    pytest.importorskip("ladybug")
    blocker = tmp_path / "a-file"
    blocker.write_text("")

    result = CliRunner().invoke(cli.app, ["init", "--state-dir", str(blocker / "state")])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.stderr.startswith(f"ERROR: cannot initialize {blocker / 'state'}: ")
    assert not (blocker / "state").exists()


def test_init_warns_when_a_partial_database_cannot_be_removed(tmp_path, monkeypatch):
    from pathlib import Path

    from toolgraph.graph import schema

    state_dir = tmp_path / "state"
    db_path = state_dir / "toolgraph.lbug"

    def half_created():
        state_dir.mkdir(parents=True, exist_ok=True)
        db_path.write_bytes(b"partial")
        raise RuntimeError("schema failed")

    real_unlink = Path.unlink

    def refuse(self, *args, **kwargs):
        if self == db_path:
            raise PermissionError(13, "Permission denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(schema, "init_schema", half_created)
    monkeypatch.setattr(Path, "unlink", refuse)

    result = CliRunner().invoke(cli.app, ["init", "--state-dir", str(state_dir)])

    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert result.stderr.splitlines() == [
        f"WARNING: could not remove partial database {db_path}: Permission denied"
    ]
    assert db_path.exists()


def test_cli_ingest_manifest_says_rejected_on_warnings(backend_graph, tmp_path):
    """The CLI must NOT say 'Ingested' when ingest rejected the manifest —
    that contradicts the atomicity guarantee directly to the user."""
    loader.load_crawl_result(
        CrawlResult(
            server_name="sample",
            transport="stdio",
            tools=[ToolRecord(name="read_file")],
            resources=[ResourceRecord(uri=CSV)],
        )
    )
    manifest_path = tmp_path / "governance.yaml"
    manifest_path.write_text(
        yaml.safe_dump(
            {
                "agents": ["planner"],
                "policies": [{"id": "real", "effect": "DENY"}],
                "grants": [{"agent": "planner", "tool": "sample::read_file"}],
                "governed_by": {CSV: ["typo-policy"]},  # forces rejection
            }
        )
    )
    runner = CliRunner()
    result = runner.invoke(cli.app, ["ingest-manifest", "--governance", str(manifest_path)])
    assert result.exit_code == 1
    assert "REJECTED" in result.output
    assert "graph unchanged" in result.output
    assert "Ingested governance from" not in result.output
    # And the graph was NOT mutated — counts stay zero
    assert governance_counts()["governed_by"] == 0


def test_cli_unsafe_tools_default_filters_to_violations(backend_graph):
    """`toolgraph unsafe-tools agent` defaults to violation-only output;
    --all surfaces authorized_but_governed rows alongside."""
    loader.load_crawl_result(
        CrawlResult(
            server_name="sample",
            transport="stdio",
            tools=[ToolRecord(name="read_file"), ToolRecord(name="write_file")],
            resources=[ResourceRecord(uri=CSV)],
        )
    )
    ingest_governance(
        Governance(
            agents=["planner"],
            policies=[Policy(id="pii-deny", effect="DENY")],
            grants=[
                AccessGrant(agent="planner", tool="sample::read_file"),
                AccessGrant(agent="planner", tool="sample::write_file"),
            ],
            data_access=[
                DataAccess(tool="sample::read_file", resource=CSV, mode="READS"),
                DataAccess(tool="sample::write_file", resource=CSV, mode="WRITES"),
            ],
            governed_by={CSV: ["pii-deny"]},
            expected_exceptions=[
                ExpectedException(
                    agent="planner",
                    tool="sample::read_file",
                    policy="pii-deny",
                    resource=CSV,
                    reason="by design",
                )
            ],
        )
    )
    runner = CliRunner()

    def classified(*args):
        result = runner.invoke(cli.app, ["unsafe-tools", "planner", *args])
        assert result.exit_code == 0, result.output
        return {(row["tool_key"], row["classification"]) for row in json.loads(result.stdout)}

    assert classified() == {("sample::write_file", "violation")}
    assert classified("--all") == {
        ("sample::write_file", "violation"),
        ("sample::read_file", "authorized_but_governed"),
    }


def test_cli_unsafe_tools_unknown_agent_emits_agent_not_found(backend_graph):
    """A typo'd agent at the CLI must NOT silently return [] — that's the
    exact false-clean the analyzer is supposed to prevent."""
    seed_basic(backend_graph)
    runner = CliRunner()
    result = runner.invoke(cli.app, ["unsafe-tools", "planer"])
    assert result.exit_code == 1
    assert "AGENT_NOT_FOUND" in result.output


def test_cli_unbacked_edges_default_excludes_can_call(backend_graph):
    """`toolgraph unbacked-edges` defaults to READS/WRITES/GOVERNED_BY;
    --include-grants widens to CAN_CALL too."""
    seed_basic(backend_graph)
    runner = CliRunner()

    def edge_types(*args):
        result = runner.invoke(cli.app, ["unbacked-edges", *args])
        assert result.exit_code == 0, result.output
        return {row["edge_type"] for row in json.loads(result.stdout)}

    assert edge_types() == {"READS", "GOVERNED_BY"}
    assert edge_types("--include-grants") == {"READS", "GOVERNED_BY", "CAN_CALL"}


def test_invalid_governance_cli_is_concise_and_does_not_mutate_graph(backend_graph, tmp_path):
    path = tmp_path / "governance.yaml"
    path.write_text("agents: [existing]\nagents: [replacement]\n")
    with driver.session() as current:
        before = current.run("MATCH (n) RETURN count(n) AS count").single()["count"]

    result = CliRunner().invoke(app, ["ingest-manifest", "--governance", str(path)])

    assert result.exit_code == 1
    assert result.output.strip().endswith(
        "governance.yaml: invalid YAML at line 2, column 1: duplicate key"
    )
    assert "Traceback" not in result.output
    with driver.session() as current:
        after = current.run("MATCH (n) RETURN count(n) AS count").single()["count"]
    assert after == before


def test_example_init_leaves_compiled_bytecode_behind(tmp_path, monkeypatch):
    """A wheel installed by pip holds `quickstart/__pycache__/*.pyc` (measured);
    the copy must not."""
    package = tmp_path / "package"
    shutil.copytree(Path(cli.__file__).parent / "quickstart", package / "quickstart")
    cache = package / "quickstart" / "__pycache__"
    cache.mkdir(exist_ok=True)
    (cache / "policy_gateway_server.cpython-312.pyc").write_bytes(b"\0")
    (package / "quickstart" / "stray.pyc").write_bytes(b"\0")
    monkeypatch.setattr(cli, "files", lambda _name: package)
    destination = tmp_path / "quickstart"

    created = CliRunner().invoke(app, ["example", "init", str(destination)])

    assert created.exit_code == 0, created.output
    assert sorted(str(path.relative_to(destination)) for path in destination.rglob("*")) == [
        "README.md",
        "governance.yaml",
        "policy_gateway_server.py",
        "servers.yaml",
    ]


def test_example_init_creates_self_contained_assets_and_refuses_collision(tmp_path):
    destination = tmp_path / "quickstart"
    runner = CliRunner()

    created = runner.invoke(app, ["example", "init", str(destination)])
    assert created.exit_code == 0, created.output
    assert sorted(path.name for path in destination.iterdir()) == [
        "README.md",
        "governance.yaml",
        "policy_gateway_server.py",
        "servers.yaml",
    ]
    # The generated directory is the only guidance a PyPI user has on disk:
    # `docs/` is excluded from the sdist, so the beginner guide is a URL away.
    readme = (destination / "README.md").read_text()
    assert "toolgraph init" in readme
    assert "docs/beginner-guide.md" in readme
    # The guide claims `unbacked-edges` comes back empty for this fixture; that
    # only holds while every authored edge carries a non-blank evidence
    # pointer. Counting the string would pass on an empty value, so parse it.
    governance = yaml.safe_load((destination / "governance.yaml").read_text())
    authored = [
        *governance["grants"],
        *governance["data_access"],
        *(binding for bindings in governance["governed_by"].values() for binding in bindings),
    ]
    assert len(authored) == 5
    for edge in authored:
        evidence = edge["provenance"]["evidence"]
        assert isinstance(evidence, str) and evidence.strip(), edge

    servers = (destination / "servers.yaml").read_text()
    assert json.dumps(sys.executable) in servers
    assert "__TOOLGRAPH_PYTHON__" not in servers
    assert f"Next: cd {destination} && toolgraph init" in created.output

    collision = runner.invoke(app, ["example", "init", str(destination)])
    assert collision.exit_code != 0
    assert "already exists" in collision.output


def test_version_flag_uses_package_version():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"toolgraph {__version__}"


def test_json_options_are_rejected_before_graph_or_file_access(monkeypatch):
    monkeypatch.setattr(
        cli, "run_propose", lambda *a, **k: pytest.fail("must reject before graph access")
    )
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        ["policy", "propose", "missing.yaml", "missing.jsonl", "--json", "--output", "unused.md"],
    )
    assert result.exit_code == 2
    assert "cannot be combined" in re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    result = runner.invoke(cli.app, ["ingest-manifest", "--json"])
    assert result.exit_code == 2
    assert flat_output(result.stderr) == usage_error_text(
        "ingest-manifest [OPTIONS]", "Invalid value for '--json': requires --dry-run"
    )


@pytest.mark.parametrize("dry_run", [False, True])
def test_manifest_text_warnings_are_redacted(monkeypatch, tmp_path, dry_run):
    from toolgraph.manifest.ingest import GovernanceDiffReport

    report = GovernanceDiffReport(
        applied=False, warnings=["resource https://user:password@host/x?token=secret"]
    )
    monkeypatch.setattr(
        cli, "dry_run_ingest" if dry_run else "ingest_governance", lambda *a, **k: report
    )
    monkeypatch.setattr(cli.schema, "init_schema", lambda: None)
    path = tmp_path / "governance.yaml"
    path.write_text("agents: [bot]\n")
    result = CliRunner().invoke(
        cli.app, ["ingest-manifest", "--governance", str(path)] + (["--dry-run"] if dry_run else [])
    )
    assert result.exit_code == 1
    assert "password" not in result.output and "secret" not in result.output
    assert "https://host" in result.output


@pytest.mark.parametrize(
    ("document", "detail"),
    [
        (
            "agents: [existing]\n'?%74oken=SECRET': 1\n'?%74oken=SECRET': 2\n",
            "invalid YAML at line 3, column 1: duplicate key",
        ),
        (
            "agents: [existing]\n'?%74oken=SECRET': 1\n",
            "1 validation error for Governance: <key>: unknown field [type=extra_forbidden]",
        ),
    ],
    ids=["duplicate-key", "unknown-key"],
)
def test_invalid_governance_error_never_quotes_a_credential_key(tmp_path, document, detail):
    path = tmp_path / "governance.yaml"
    path.write_text(document)

    result = CliRunner().invoke(app, ["ingest-manifest", "--governance", str(path)])

    assert result.exit_code == 1
    assert result.output.strip().endswith(f"governance.yaml: {detail}")
    assert "SECRET" not in result.output


# --- flag values and the backend are checked before any work -------------

UNKNOWN_PROFILE = (
    "Invalid value for '--profile': unknown profile 'bogus' "
    "— expected one of ['explore', 'review', 'strict']"
)


@pytest.mark.parametrize(
    ("args", "usage"),
    [
        (["eligible-tools", "a", "x"], "eligible-tools [OPTIONS] {agent} {candidates}..."),
        (["selection-explain", "a", "x"], "selection-explain [OPTIONS] {agent} {tool}"),
        (["preflight", "a", "x", "--run-id", "r"], "preflight [OPTIONS] {agent} {candidates}..."),
        (["control-preflight", "plan.json"], "control-preflight [OPTIONS] {plan}"),
        (
            ["policy", "impact", "g.yaml", "x", "--agent", "a"],
            "policy impact [OPTIONS] {governance} {candidates}...",
        ),
        (["policy", "compile", "--agent", "a", "--output", "b.json"], "policy compile [OPTIONS]"),
        (
            ["policy", "review-plan", "report.json", "--agent", "a", "--output", "plan.json"],
            "policy review-plan [OPTIONS] {report}",
        ),
    ],
    ids=[
        "eligible-tools",
        "selection-explain",
        "preflight",
        "control-preflight",
        "policy-impact",
        "policy-compile",
        "policy-review-plan",
    ],
)
def test_an_unknown_profile_names_its_flag(args, usage):
    result = CliRunner().invoke(cli.app, [*args, "--profile", "bogus"])

    assert result.exit_code == 2
    assert result.stdout == ""
    assert flat_output(result.stderr) == usage_error_text(usage, UNKNOWN_PROFILE)


@pytest.mark.parametrize(
    ("args", "usage", "message"),
    [
        (
            ["--config", "missing.json", "check"],
            "[OPTIONS] COMMAND [ARGS]...",
            "Invalid value for '--config': Toolgraph runtime config does not exist: {missing}",
        ),
        (
            ["example", "init", "exists"],
            "example init [OPTIONS] [destination]",
            "Invalid value for 'DESTINATION': destination already exists: {exists}",
        ),
        (
            ["init", "--backend", "bogus"],
            "init [OPTIONS]",
            "Invalid value for '--backend': expected ladybug or neo4j",
        ),
        (
            ["eligible-tools", "a", *["x"] * 4097],
            "eligible-tools [OPTIONS] {{agent}} {{candidates}}...",
            "Invalid value for 'CANDIDATES': 4097 candidates exceed the 4096 limit",
        ),
        (
            ["review-candidates", "annotate", "r.json", "c", "--status", "accepted"]
            + ["--reviewer", "   "],
            "review-candidates annotate [OPTIONS] {{report}} {{candidate_id}}",
            "Invalid value for '--reviewer': "
            "reviewer must be a non-empty single line of at most 256 characters",
        ),
        (
            ["review-candidates", "annotate", "r.json", "c", "--status", "accepted"]
            + ["--reviewer", "operator", "--note", "a\nb"],
            "review-candidates annotate [OPTIONS] {{report}} {{candidate_id}}",
            "Invalid value for '--note': "
            "note must be a non-empty single line of at most 500 characters",
        ),
    ],
    ids=["config", "destination", "backend", "candidates", "reviewer", "note"],
)
def test_a_parameter_named_in_a_usage_error_is_quoted(
    tmp_path, monkeypatch, fresh_settings, args, usage, message
):
    """Toolgraph's own BadParameter hints read like the ones Click derives."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "exists").mkdir()
    paths = {
        "missing": display_path((tmp_path / "missing.json").resolve()),
        "exists": display_path((tmp_path / "exists").resolve()),
    }

    result = CliRunner().invoke(cli.app, args)

    assert result.exit_code == 2
    assert result.stdout == ""
    # A long path wraps inside a word in the error box (#250): compare
    # without whitespace.
    expected = usage_error_text(usage.format(**paths), message.format(**paths))
    assert "".join(flat_output(result.stderr).split()) == "".join(expected.split())


@pytest.mark.parametrize("value", ["0", "-1", "nan", "-inf", "1e-400"])
def test_a_crawl_timeout_not_above_zero_is_a_usage_error(monkeypatch, value):
    monkeypatch.setattr(cli, "crawl_all", lambda *a, **k: pytest.fail("must not crawl"))

    result = CliRunner().invoke(cli.app, ["crawl", "--timeout", value])

    assert result.exit_code == 2
    assert result.stdout == ""
    assert flat_output(result.stderr) == usage_error_text(
        "crawl [OPTIONS]", "Invalid value for '--timeout': must be a positive number of seconds"
    )


def test_a_crawl_timeout_of_inf_crawls_without_one(backend_graph, tmp_path, monkeypatch):
    servers = tmp_path / "servers.yaml"
    servers.write_text("servers: []\n", encoding="utf-8")
    seen = []

    def crawl_all(specs, *, timeout, budget):
        seen.append(timeout)
        return [], []

    monkeypatch.setattr(cli, "crawl_all", crawl_all)
    result = CliRunner().invoke(
        cli.app, ["crawl", "--servers", str(servers), "--timeout", "inf", "--no-prune"]
    )

    assert result.exit_code == 0, result.output
    assert seen == [math.inf]


@pytest.mark.parametrize("force_color", [False, True])
@pytest.mark.parametrize(
    ("args", "flag"),
    [(["--timeout", "-1"], "--timeout"), (["--max-catalog-records", "0"], "--max-catalog-records")],
)
def test_a_range_error_is_withheld_whole_beside_a_credential(monkeypatch, args, flag, force_color):
    """The value is a plain number, but another token is credential-shaped, so
    the message is withheld whole, as for every other usage error."""
    if force_color:
        monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setattr(cli, "crawl_all", lambda *a, **k: pytest.fail("must not crawl"))

    result = CliRunner().invoke(cli.app, ["crawl", "--servers", "password=QXZQ", *args])

    assert result.exit_code == 2
    assert flat_output(result.stderr) == usage_error_text(
        "crawl [OPTIONS]", f"Invalid value for '{flag}': {WITHHELD}"
    )
    assert "QXZQ" not in result.output


@pytest.fixture
def no_backend(tmp_path, monkeypatch, fresh_settings):
    """A working directory where nothing names a backend: no runtime config,
    no `.env`, no TOOLGRAPH_* variables, no cached settings."""
    for name in ("TOOLGRAPH_BACKEND", "TOOLGRAPH_DB_PATH", "TOOLGRAPH_CONFIG", "TOOLGRAPH_SERVERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    driver.close_driver()
    yield tmp_path
    driver.close_driver()


NO_BACKEND = (
    "ERROR: no backend configured: run `toolgraph init`, or set TOOLGRAPH_BACKEND "
    "to ladybug or neo4j\n"
)
UNKNOWN_BACKEND = "ERROR: unknown TOOLGRAPH_BACKEND 'bogus'; expected 'neo4j' or 'ladybug'\n"
NO_NEO4J_EXTRA = (
    "ERROR: backend=neo4j requires the 'neo4j' extra: "
    "install with `uv sync --extra neo4j` or `pip install toolgraph[neo4j]`\n"
)


@pytest.mark.parametrize(
    ("backend", "expected"),
    [(None, NO_BACKEND), ("bogus", UNKNOWN_BACKEND), ("neo4j", NO_NEO4J_EXTRA)],
    ids=["none", "unknown", "neo4j-without-extra"],
)
def test_crawl_refuses_an_unusable_backend_before_crawling(
    no_backend, monkeypatch, backend, expected
):
    if backend is not None:
        monkeypatch.setenv("TOOLGRAPH_BACKEND", backend)
    # A None entry makes `import neo4j` raise ImportError.
    monkeypatch.setitem(sys.modules, "neo4j", None)
    monkeypatch.setattr(cli, "crawl_all", lambda *a, **k: pytest.fail("must not crawl"))
    servers = no_backend / "fleet.yaml"
    servers.write_text("servers: []\n", encoding="utf-8")

    result = CliRunner().invoke(cli.app, ["crawl", "--servers", str(servers)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == expected


@pytest.mark.parametrize(
    ("backend", "servers_flag", "first"),
    [
        # A servers file named on the command line is read first ...
        (None, True, "Invalid servers config at "),
        # ... while the default one is found through the settings, so a
        # backend that cannot be resolved is refused before it is read ...
        (None, False, NO_BACKEND),
        # ... but an unknown name resolves, and is refused after the file.
        ("bogus", False, "Invalid servers config at "),
    ],
    ids=["servers-flag", "default-servers", "default-servers-unknown-name"],
)
def test_crawl_error_precedence_is_unchanged(no_backend, monkeypatch, backend, servers_flag, first):
    if backend is not None:
        monkeypatch.setenv("TOOLGRAPH_BACKEND", backend)
    monkeypatch.setattr(cli, "crawl_all", lambda *a, **k: pytest.fail("must not crawl"))
    args = ["crawl", "--servers", str(no_backend / "missing.yaml")] if servers_flag else ["crawl"]

    result = CliRunner().invoke(cli.app, args)

    assert result.exit_code == 1
    assert result.stderr.startswith(first)


def test_crawl_launches_no_server_when_the_backend_is_unusable(tmp_path):
    """Run as a real process: a server writes a marker when it is launched."""
    marker = tmp_path / "launched"
    servers = tmp_path / "servers.yaml"
    probe = {
        "name": "probe",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-c", f"open({str(marker)!r}, 'w').close()"],
    }
    servers.write_text(yaml.safe_dump({"servers": [probe]}), encoding="utf-8")
    base = {key: value for key, value in os.environ.items() if not key.startswith("TOOLGRAPH_")}

    def crawl(env):
        return subprocess.run(
            [sys.executable, "-m", "toolgraph.cli", "crawl", "--servers", str(servers)]
            + ["--timeout", "20", "--no-prune"],
            capture_output=True,
            text=True,
            check=False,
            cwd=tmp_path,
            env=env,
            timeout=120,
        )

    refused = crawl({**base, "TOOLGRAPH_BACKEND": "bogus"})
    assert refused.returncode == 1
    assert refused.stdout == ""
    assert refused.stderr == UNKNOWN_BACKEND
    assert not marker.exists()

    # Control: the same file does launch the server once the backend is usable.
    launched = crawl(
        {**base, "TOOLGRAPH_BACKEND": "ladybug", "TOOLGRAPH_DB_PATH": str(tmp_path / "g.lbug")}
    )
    assert launched.stdout.startswith("Crawling 1 server(s)"), launched.stderr
    assert marker.exists()


# --- ADR-0003 Decisions 4-6 (#272, #273, #274) --------------------------


def test_crawl_sends_errors_and_warnings_to_stderr(backend_graph, tmp_path, monkeypatch):
    """#272 / ADR-0003 Decision 4: crawl diagnostics stay off stdout."""
    from toolgraph.models import ServerSpec

    _seed()
    servers = tmp_path / "servers.yaml"
    servers.write_text(
        yaml.safe_dump(
            {
                "servers": [
                    {"name": "sample", "transport": "stdio", "command": "echo"},
                    {"transport": "stdio", "command": "broken-cmd"},
                ]
            }
        ),
        encoding="utf-8",
    )
    # sample drops read_file (still governed -> orphan warning) and broken-cmd fails unnamed
    # (triggers both [error] and "fleet reconciliation skipped" [warn]).
    monkeypatch.setattr(
        cli,
        "crawl_all",
        lambda specs, *, timeout, budget: (
            [
                CrawlResult(
                    server_name="sample", transport="stdio", tools=[ToolRecord(name="free_tool")]
                )
            ],
            [(ServerSpec(transport="stdio", command="broken-cmd"), "RuntimeError: boom")],
        ),
    )

    result = CliRunner().invoke(cli.app, ["crawl", "--servers", str(servers)])

    assert result.exit_code == 1
    assert "[ok] sample" in result.stdout
    assert "Graph now:" in result.stdout
    assert "[error]" not in result.stdout
    assert "[warn]" not in result.stdout
    assert "[error]" in result.stderr
    assert "[warn]" in result.stderr
    assert "sample::read_file" in result.stderr
    assert "fleet reconciliation skipped" in result.stderr


@pytest.mark.parametrize("dry_run", [False, True], ids=["ingest", "dry-run"])
def test_ingest_manifest_sends_rejections_and_notices_to_stderr(backend_graph, tmp_path, dry_run):
    """#272 / ADR-0003 Decision 4: rejections, warnings, and drift notices go to stderr."""
    _seed()
    # 1. Rejection: stdout stays empty, headline + warnings go to stderr.
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "agents": ["planner"],
                "policies": [{"id": "pii-deny", "effect": "DENY"}],
                "grants": [{"agent": "planner", "tool": "sample::no_such_tool"}],
            }
        ),
        encoding="utf-8",
    )
    args = ["ingest-manifest", "--governance", str(bad)] + (["--dry-run"] if dry_run else [])
    rejected = CliRunner().invoke(cli.app, args)
    assert rejected.exit_code == 1
    assert rejected.stdout == ""
    assert "REJECTED" in rejected.stderr
    assert "[warn]" in rejected.stderr

    # 2. Clean apply with a drift notice: notice goes to stderr, summary stays on stdout.
    loader.load_crawl_result(
        CrawlResult(server_name="sample", transport="stdio", tools=[ToolRecord(name="free_tool")])
    )
    drifted = tmp_path / "drifted.yaml"
    drifted.write_text(
        yaml.safe_dump(
            {
                "agents": ["planner"],
                "policies": [{"id": "pii-deny", "effect": "DENY"}],
                "grants": [{"agent": "planner", "tool": "sample::read_file"}],
                "data_access": [
                    {"tool": "sample::read_file", "resource": CSV, "mode": "READS"},
                ],
                "governed_by": {CSV: ["pii-deny"]},
            }
        ),
        encoding="utf-8",
    )
    args = ["ingest-manifest", "--governance", str(drifted)] + (["--dry-run"] if dry_run else [])
    applied = CliRunner().invoke(cli.app, args)
    assert applied.exit_code == 0, applied.output
    assert "[info]" not in applied.stdout
    assert "DRIFT" not in applied.stdout
    assert "[info]" in applied.stderr
    assert "DRIFT" in applied.stderr


def test_reset_without_yes_sends_refusal_to_stderr(backend_graph):
    """#272 / ADR-0003 Decision 4: reset refusal goes to stderr, not stdout."""
    result = CliRunner().invoke(cli.app, ["reset"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.strip() == "Refusing to wipe the graph without --yes"


@pytest.mark.parametrize(
    ("cmd", "extra_args"),
    [
        (["preflight"], ["planner", "sample::free_tool", "--run-id", "r1"]),
        (["control-preflight"], ["{plan}"]),
    ],
    ids=["preflight", "control-preflight"],
)
def test_canonical_output_flag_and_hidden_out_alias(violating, tmp_path, cmd, extra_args):
    """#273 / ADR-0003 Decision 5: --output/-o are canonical; --out is a hidden alias."""
    from tests._helpers import control_plan_raw

    plan = tmp_path / "plan.json"
    plan.write_bytes(control_plan_raw())
    resolved = [arg.replace("{plan}", str(plan)) for arg in extra_args]
    runner = CliRunner()

    help_res = runner.invoke(cli.app, [*cmd, "--help"])
    assert help_res.exit_code == 0
    help_text = flat_output(help_res.stdout)
    assert "--output" in help_text and "-o" in help_text
    assert "--out " not in help_text and "--out\n" not in help_text

    # Canonical --output, short -o, and deprecated hidden --out all work.
    for flag, name in (("--output", "a.json"), ("-o", "b.json"), ("--out", "c.json")):
        dest = tmp_path / name
        res = runner.invoke(cli.app, [*cmd, *resolved, flag, str(dest)])
        assert res.exit_code == 0, res.output
        assert dest.exists()
        assert res.stdout.startswith("{\n  ")
        receipt = json.loads(res.stdout)
        assert receipt["output"] == str(dest)
        assert (
            receipt["artifact_digest"] == "sha256:" + hashlib.sha256(dest.read_bytes()).hexdigest()
        )
        assert res.stderr == ""

    # Combining --output and --out is a usage error (exit 2).
    conflict = runner.invoke(
        cli.app,
        [*cmd, *resolved, "--output", str(tmp_path / "x.json"), "--out", str(tmp_path / "y.json")],
    )
    assert conflict.exit_code == 2
    assert conflict.stdout == ""
    assert "Invalid value for '--out': cannot be combined with --output" in flat_output(
        conflict.stderr
    )


def _accepted_review_report(path: Path) -> Path:
    from toolgraph.review_candidates import annotate_candidate, list_candidates

    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "tracegraph.review-candidates",
                "candidates": [
                    {
                        "run_id": "run-1",
                        "pattern_id": "repeated-failure",
                        "pattern_version": 1,
                        "tool_key": "sample::read_file",
                        "artifact_digest": f"sha256:{'b' * 64}",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    cid = list_candidates(path)["candidates"][0]["candidate_id"]
    annotate_candidate(path, cid, disposition="accepted", reviewer="ops")
    return path


def test_file_writing_receipts_are_indented_json_and_hide_secret_paths(
    violating, tmp_path, monkeypatch
):
    """#273 / ADR-0003 Decision 5: all six user-named output-file commands share indented
    JSON receipts and pass `output` through `display_path` so credential-shaped paths never leak."""
    from tests._helpers import control_plan_raw

    secret_dir = tmp_path / "token=QXZQ"
    secret_dir.mkdir()
    runner = CliRunner()

    plan = tmp_path / "plan.json"
    plan.write_bytes(control_plan_raw())
    manifest = tmp_path / "proposed.yaml"
    manifest.write_text(
        yaml.safe_dump(
            {
                "agents": ["planner", "loner"],
                "policies": [{"id": "pii-deny", "effect": "DENY"}],
                "grants": [{"agent": "planner", "tool": "sample::free_tool"}],
                "data_access": [{"tool": "sample::read_file", "resource": CSV, "mode": "READS"}],
                "governed_by": {CSV: ["pii-deny"]},
            }
        ),
        encoding="utf-8",
    )
    review_report = _accepted_review_report(tmp_path / "candidates.json")
    monkeypatch.setattr(
        cli,
        "run_propose",
        lambda *a, **k: (
            {"additions": [{"agent": "planner", "tool": "sample::free_tool"}]},
            "# P\n",
        ),
    )

    cases = [
        (
            "preflight",
            ["preflight", "planner", "sample::free_tool", "--run-id", "r1", "-o"],
            secret_dir / "preflight.json",
            "artifact_digest",
            True,
        ),
        (
            "control-preflight",
            ["control-preflight", str(plan), "-o"],
            secret_dir / "control.json",
            "artifact_digest",
            True,
        ),
        (
            "policy-impact",
            [
                "policy",
                "impact",
                str(manifest),
                "sample::free_tool",
                "--agent",
                "planner",
                "--format",
                "json",
                "-o",
            ],
            secret_dir / "impact.json",
            "artifact_digest",
            True,
        ),
        (
            "policy-compile",
            ["policy", "compile", "--agent", "planner", "-o"],
            secret_dir / "bundle.json",
            "bundle_digest",
            False,
        ),
        (
            "policy-review-plan",
            ["policy", "review-plan", str(review_report), "--agent", "planner", "-o"],
            secret_dir / "review-plan.json",
            "artifact_digest",
            True,
        ),
        (
            "policy-propose",
            ["policy", "propose", str(manifest), str(plan), "-o"],
            secret_dir / "proposal.md",
            "artifact_digest",
            True,
        ),
    ]

    for label, base_args, dest, digest_key, prefixed in cases:
        res = runner.invoke(cli.app, [*base_args, str(dest)])
        assert res.exit_code == 0, f"{label}: {res.output}"
        assert dest.exists(), label
        assert res.stdout.startswith("{\n  "), f"{label}: receipt must be indented JSON"
        assert "QXZQ" not in res.stdout and "QXZQ" not in res.stderr, label
        receipt = json.loads(res.stdout)
        assert receipt["output"] == PATH_WITHHELD, label
        expected_hex = hashlib.sha256(dest.read_bytes()).hexdigest()
        expected_digest = f"sha256:{expected_hex}" if prefixed else expected_hex
        assert receipt[digest_key] == expected_digest, label
        if label == "policy-impact":
            assert "graph_state" in receipt
            assert receipt["agent"] == "planner"
            assert receipt["format"] == "json"
        if label == "policy-propose":
            assert receipt["kind"] == "toolgraph.policy-proposal"
            assert receipt["additions"] == 1


def test_profile_option_help_is_shared_across_all_commands():
    """#273 / ADR-0003 Decision 5: every --profile command shares one help string."""
    runner = CliRunner()
    commands = [
        ["eligible-tools"],
        ["selection-explain"],
        ["preflight"],
        ["control-preflight"],
        ["policy", "impact"],
        ["policy", "compile"],
        ["policy", "review-plan"],
    ]
    for cmd in commands:
        res = runner.invoke(cli.app, [*cmd, "--help"])
        assert res.exit_code == 0, cmd
        text = " ".join(flat_output(res.stdout).split())
        assert cli._PROFILE_HELP in text, (cmd, text)


def test_unknown_agent_contract_matrix(violating, tmp_path):
    """#274 / ADR-0003 Decision 6: pin default exit-1 rule and explicit exit-0 exceptions."""
    runner = CliRunner()
    report = _accepted_review_report(tmp_path / "candidates.json")
    manifest = tmp_path / "proposed.yaml"
    manifest.write_text(yaml.safe_dump({"agents": ["planner"]}), encoding="utf-8")

    # Default rule: direct agent queries and compilers exit 1, stderr diagnostic, empty stdout.
    fail_cases = [
        ["unsafe-tools", "ghost"],
        ["rank-features", "ghost", "sample::free_tool"],
        ["eligible-tools", "ghost", "sample::free_tool"],
        ["selection-explain", "ghost", "sample::free_tool"],
        ["policy", "compile", "--agent", "ghost", "-o", str(tmp_path / "b.json")],
        [
            "policy",
            "review-plan",
            str(report),
            "--agent",
            "ghost",
            "-o",
            str(tmp_path / "rp.json"),
        ],
    ]
    for args in fail_cases:
        res = runner.invoke(cli.app, args)
        assert res.exit_code == 1, (args, res.output)
        assert res.stdout == "", (args, res.stdout)
        assert res.stderr.strip() != "", (args, res.stderr)

    # Explicit exceptions: exit 0 with structured unresolved/not-found output.
    ca = runner.invoke(cli.app, ["check-access", "ghost", "sample::free_tool"])
    assert ca.exit_code == 0 and json.loads(ca.stdout)["verdict"] == "AGENT_NOT_FOUND"
    ca_gate = runner.invoke(
        cli.app, ["check-access", "ghost", "sample::free_tool", "--fail-on-deny"]
    )
    assert ca_gate.exit_code == 2

    pf = runner.invoke(cli.app, ["preflight", "ghost", "sample::free_tool", "--run-id", "r1"])
    assert pf.exit_code == 0 and json.loads(pf.stdout)["decision"] == "unresolved_identity"

    imp = runner.invoke(
        cli.app,
        [
            "policy",
            "impact",
            str(manifest),
            "sample::free_tool",
            "--agent",
            "ghost",
            "--format",
            "json",
        ],
    )
    assert imp.exit_code == 0
    imp_data = json.loads(imp.stdout)
    assert imp_data["regression_ready"] is False
    assert imp_data["rows"][0]["change"] == "unresolved"
