"""G2 advisory preflight artifact tests (hermetic query seams)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

from tests._helpers import mock_policy_review_inputs
from toolgraph import cli
from toolgraph.graph import queries
from toolgraph.policy_review import build_policy_review_plan
from toolgraph.preflight import build_preflight, redact

NOW = datetime(2026, 7, 11, tzinfo=UTC)


def _bracket(monkeypatch, payload, generation=42):
    monkeypatch.setattr(
        "toolgraph.preflight.queries.with_graph_state",
        lambda fetch, **kwargs: {
            **fetch(),
            "graph_generation": generation,
            "graph_instance_id": "test-instance",
            "graph_state": {"instance_id": "test-instance", "generation": generation},
        },
    )
    # The producer now evaluates once (rank_features) and filters purely
    # (filter_features); the filter seam carries each test's payload.
    monkeypatch.setattr(
        "toolgraph.preflight.selector.rank_features",
        lambda *a, **k: {
            "agent": payload["agent"],
            "agent_found": payload["agent_found"],
            "features": [],
        },
    )
    monkeypatch.setattr("toolgraph.preflight.selector.filter_features", lambda *a, **k: payload)


def test_allow_artifact_is_deterministic(monkeypatch):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": ["alpha::read"],
            "rejected": [],
        },
    )
    kwargs = dict(
        agent="codex", candidates=["alpha::read"], profile="review", run_id="run-1", created_at=NOW
    )
    assert build_preflight(**kwargs) == build_preflight(**kwargs)
    doc = build_preflight(**kwargs)
    assert doc["decision"] == "advisory_allow"
    assert doc["graph_generation"] == 42
    assert doc["graph_state"] == {"instance_id": "test-instance", "generation": 42}
    assert doc["created_at"] == "2026-07-11T00:00:00+00:00"


def test_unknown_agent_is_unresolved(monkeypatch):
    _bracket(
        monkeypatch,
        {
            "agent": "ghost",
            "agent_found": False,
            "profile": "review",
            "eligible": [],
            "rejected": [],
        },
    )
    doc = build_preflight(
        agent="ghost", candidates=[], profile="review", run_id="run-2", created_at=NOW
    )
    assert doc["decision"] == "unresolved_identity"


def test_allow_matches_committed_golden_except_timestamp(monkeypatch):
    golden = json.loads(
        (
            Path(__file__).parent.parent / "contracts" / "fixtures" / "preflight-allow.json"
        ).read_text()
    )
    _bracket(
        monkeypatch,
        {
            "agent": golden["agent"],
            "agent_found": True,
            "profile": golden["profile"],
            "eligible": golden["eligible"],
            "rejected": golden["rejected"],
        },
        generation=golden["graph_generation"],
    )
    doc = build_preflight(
        agent=golden["agent"],
        candidates=golden["eligible"],
        profile=golden["profile"],
        run_id=golden["run_id"],
        created_at=NOW,
    )
    assert doc == golden


def test_warn_and_recursive_redaction(monkeypatch):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": [],
            "rejected": [
                {
                    "candidate": "alpha::write",
                    "tool_key": "alpha::write",
                    "reason": "DENY_VIOLATION",
                    "paths": ["(write) -WRITES-> (https://user:secret@example.test/data?q=token)"],
                }
            ],
        },
    )
    doc = build_preflight(
        agent="codex", candidates=["alpha::write"], profile="review", run_id="run-3", created_at=NOW
    )
    assert doc["decision"] == "advisory_warn"
    path = doc["rejected"][0]["paths"][0]
    assert path == "(write) -WRITES-> (https://example.test/data)"
    assert "secret" not in json.dumps(doc)
    assert "q=token" not in json.dumps(doc)


def test_preflight_hides_quoted_userinfo_in_paths(monkeypatch):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": [],
            "rejected": [
                {
                    "candidate": "alpha::write",
                    "tool_key": "alpha::write",
                    "reason": "DENY_VIOLATION",
                    "paths": [
                        "(write) -WRITES-> (neo4j://u:'hunter 2'@Host/DB) -GOVERNED_BY-> (p:DENY)"
                    ],
                }
            ],
        },
    )
    doc = build_preflight(
        agent="codex", candidates=["alpha::write"], profile="review", run_id="r", created_at=NOW
    )
    assert doc["rejected"][0]["paths"] == ["(write) -WRITES-> (neo4j://<redacted-uri>"]
    assert "hunter" not in json.dumps(doc)


@pytest.mark.parametrize(
    ("agent", "candidates", "empty"),
    [
        ("", ["alpha::read"], "agent"),
        ("codex", [""], "candidate"),
        ("codex", ["alpha::read", ""], "candidate"),
    ],
)
def test_empty_name_is_refused_and_leaves_the_previous_artifact(
    monkeypatch, tmp_path, agent, candidates, empty
):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": [],
            "rejected": [{"candidate": "", "tool_key": None, "reason": "TOOL_NOT_FOUND"}],
        },
    )
    out = tmp_path / "preflight.json"
    out.write_text("previous")
    result = CliRunner().invoke(
        cli.app, ["preflight", agent, *candidates, "--run-id", "r", "--output", str(out)]
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == f"ERROR: {empty} must not be empty\n"
    assert out.read_text() == "previous"


def test_redaction_removes_fragment_and_preserves_surrounding_text():
    assert redact("x (mcp://user:pw@CaseHost:8080/r?a=b#frag) y") == ("x (mcp://CaseHost:8080/r) y")


def test_cli_writes_artifact(monkeypatch, tmp_path):
    artifact = {
        "schema_version": 1,
        "kind": "toolgraph.preflight",
        "run_id": "r",
        "created_at": "2026-07-11T00:00:00+00:00",
        "graph_generation": 1,
        "agent": "codex",
        "agent_found": True,
        "profile": "review",
        "mode": "advisory",
        "eligible": [],
        "rejected": [],
        "decision": "advisory_allow",
    }
    monkeypatch.setattr(cli, "build_preflight", lambda **kwargs: artifact)
    out = tmp_path / "nested" / "preflight.json"
    result = CliRunner().invoke(
        cli.app,
        [
            "preflight",
            "codex",
            "--profile",
            "review",
            "--run-id",
            "r",
            "--out",
            str(out),
            "alpha::read",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text()) == artifact


def test_cli_out_prints_digest_of_exact_file_bytes(monkeypatch, tmp_path):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": ["alpha::read"],
            "rejected": [],
        },
    )
    out = tmp_path / "preflight.json"
    result = CliRunner().invoke(
        cli.app,
        [
            "preflight",
            "codex",
            "alpha::read",
            "--profile",
            "review",
            "--run-id",
            "r",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.stdout)
    # SyncMill's artifact_digest contract is ^sha256:[0-9a-f]{64}$.
    assert envelope["artifact_digest"] == ("sha256:" + hashlib.sha256(out.read_bytes()).hexdigest())
    assert envelope["output"] == str(out)
    assert envelope["kind"] == "toolgraph.preflight"
    assert envelope["run_id"] == "r"
    assert envelope["graph_generation"] == 42
    assert envelope["decision"] == "advisory_allow"
    assert envelope["eligible"] == 1 and envelope["rejected"] == 0
    if os.name != "nt":
        assert out.stat().st_mode & 0o777 == 0o600
    # The indented on-disk representation is deliberate and digest-relevant.
    assert out.read_text(encoding="utf-8").startswith("{\n  ")


def test_cli_build_failure_reports_error_without_traceback(monkeypatch, tmp_path):
    def explode(**kwargs):
        raise RuntimeError("graph generation changed during read")

    monkeypatch.setattr(cli, "build_preflight", explode)
    out = tmp_path / "preflight.json"
    result = CliRunner().invoke(
        cli.app,
        ["preflight", "codex", "alpha::read", "--run-id", "r", "--out", str(out)],
    )
    assert result.exit_code == 1
    assert "ERROR: graph generation changed during read" in result.output
    assert not out.exists()


def test_cli_stdout_emits_json(monkeypatch):
    artifact = {"decision": "advisory_allow", "eligible": ["alpha::read"]}
    monkeypatch.setattr(cli, "build_preflight", lambda **kwargs: artifact)
    result = CliRunner().invoke(
        cli.app,
        ["preflight", "codex", "alpha::read", "--run-id", "r"],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == artifact


def test_cli_file_path_composes_producer_redaction(monkeypatch, tmp_path):
    _bracket(
        monkeypatch,
        {
            "agent": "codex",
            "agent_found": True,
            "profile": "review",
            "eligible": [],
            "rejected": [
                {
                    "candidate": "alpha::write",
                    "tool_key": "alpha::write",
                    "reason": "DENY_VIOLATION",
                    "paths": ["(write) -> (mcp://user:secret@CaseHost/data?token=bad)"],
                }
            ],
        },
    )
    out = tmp_path / "preflight.json"
    result = CliRunner().invoke(
        cli.app,
        [
            "preflight",
            "codex",
            "alpha::write",
            "--profile",
            "review",
            "--run-id",
            "r",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    raw = out.read_text()
    assert "secret" not in raw and "token=bad" not in raw
    assert "mcp://CaseHost/data" in raw


def test_cli_atomic_replace_failure_cleans_temporary(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "build_preflight", lambda **kwargs: {"decision": "advisory_allow"})
    monkeypatch.setattr(
        "toolgraph.artifacts.os.replace",
        lambda *args: (_ for _ in ()).throw(OSError("full")),
    )
    out = tmp_path / "preflight.json"
    result = CliRunner().invoke(
        cli.app,
        ["preflight", "codex", "alpha::read", "--run-id", "r", "--out", str(out)],
    )
    assert result.exit_code == 1
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


class NoOffset(tzinfo):
    def utcoffset(self, dt):
        return None


@pytest.mark.parametrize(
    "offset",
    [
        None,
        NoOffset(),
        timezone(timedelta(seconds=30)),
        UTC,
        timezone(timedelta(hours=5, minutes=30)),
    ],
)
@pytest.mark.parametrize("producer", ["preflight", "review"])
def test_timestamp_contract_before_io(monkeypatch, artifact_format_checker, offset, producer):
    now = datetime(2026, 9, 7, tzinfo=offset)
    invalid = (
        offset is None
        or isinstance(offset, NoOffset)
        or offset.utcoffset(None).total_seconds() % 60 != 0
    )
    if invalid:
        monkeypatch.setattr(
            queries, "with_graph_state", lambda *a, **kw: pytest.fail("graph accessed")
        )
        with pytest.raises((ValueError, RuntimeError), match="created_at"):
            if producer == "preflight":
                build_preflight(
                    agent="a",
                    candidates=[],
                    profile="review",
                    run_id="r",
                    created_at=now,
                )
            else:
                build_policy_review_plan(report=Path("nonexistent"), agent="a", created_at=now)
    elif producer == "preflight":
        _bracket(
            monkeypatch,
            {"agent": "a", "agent_found": True, "eligible": [], "rejected": []},
        )
        doc = build_preflight(
            agent="a", candidates=[], profile="review", run_id="r", created_at=now
        )
        schema_doc = json.loads(Path("contracts/preflight.schema.json").read_text())
        Draft202012Validator(schema_doc, format_checker=artifact_format_checker).validate(doc)
    else:
        mock_policy_review_inputs(monkeypatch)
        doc = build_policy_review_plan(report=Path("trace.json"), agent="planner", created_at=now)
        schema_doc = json.loads(Path("contracts/policy-review-plan.schema.json").read_text())
        Draft202012Validator(schema_doc, format_checker=artifact_format_checker).validate(doc)
