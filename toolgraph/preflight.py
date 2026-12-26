"""Deterministic advisory preflight artifact production."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from toolgraph.artifact_safety import redact as redact
from toolgraph.artifact_safety import safe_artifact, validate_identity
from toolgraph.artifacts import rfc3339_offset_error
from toolgraph.graph import queries, selector

SCHEMA_VERSION = 1
KIND = "toolgraph.preflight"
# `qualifiedToolKey` in contracts/preflight.schema.json: every key `tool_key`
# builds from two non-empty names. The graph also holds keys with an empty name,
# and one crawled by 0.5.0 or older can hold a second "::" (`a::::b`).
_TOOL_KEY = re.compile(r":?[^:]+(?::[^:]+)*::(?::|:?[^:]+(?::[^:]+)*:?)")


def build_preflight(
    *,
    agent: str,
    candidates: list[str],
    profile: str,
    run_id: str,
    include_features: bool = False,
    created_at: datetime | None = None,
) -> dict:
    """Build one schema-v1 advisory verdict over a bracketed graph state."""
    for identity in [agent, run_id, *candidates]:
        validate_identity(identity)
    if created_at is not None and (problem := rfc3339_offset_error(created_at)):
        raise ValueError(problem)
    if not run_id:
        raise ValueError("run_id must not be empty")
    if not agent:
        raise ValueError("agent must not be empty")
    if "" in candidates:
        raise ValueError("candidate must not be empty")
    if problem := selector.profile_error(profile):
        raise ValueError(problem)

    def fetch() -> dict:
        # One graph evaluation: the filter is a pure function over the ranked
        # features, so --features must not pay a second full pass.
        ranked = selector.rank_features(agent, candidates)
        filtered = selector.filter_features(ranked, profile)
        result = {
            "agent": agent,
            "agent_found": filtered["agent_found"],
            "profile": profile,
            "eligible": filtered["eligible"],
            "rejected": filtered["rejected"],
        }
        if include_features:
            result["features"] = ranked["features"]
        return result

    verdict = queries.with_graph_state(fetch, strict=True)
    if not verdict["agent_found"]:
        decision = "unresolved_identity"
    elif verdict["rejected"]:
        decision = "advisory_warn"
    else:
        decision = "advisory_allow"
    timestamp = created_at or datetime.now(UTC)
    artifact = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "run_id": run_id,
        "created_at": timestamp.isoformat(),
        "graph_generation": verdict["graph_generation"],
        "graph_instance_id": verdict["graph_instance_id"],
        "graph_state": verdict["graph_state"],
        "agent": agent,
        "agent_found": verdict["agent_found"],
        "profile": profile,
        "mode": "advisory",  # v1 emits advisory artifacts only
        "eligible": verdict["eligible"],
        "rejected": verdict["rejected"],
        "features": verdict.get("features", []),
    }
    artifact["decision"] = decision
    artifact = safe_artifact(artifact)
    # After safe_artifact, which refuses a credential-shaped key without showing it.
    _refuse_unpublishable_keys(artifact)
    return artifact


def _refuse_unpublishable_keys(artifact: dict) -> None:
    keys = set(artifact["eligible"])
    for row in artifact["rejected"]:
        keys.update(row.get("candidates", ()))
        if row.get("tool_key") is not None:
            keys.add(row["tool_key"])
    if bad := sorted(key for key in keys if not _TOOL_KEY.fullmatch(key)):
        raise ValueError(
            "a tool key needs one '::' between two non-empty names: " + ", ".join(map(repr, bad))
        )
