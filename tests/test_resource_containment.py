"""ADR-0018: Authored resource containment with inherited DENY.

Uses handwritten oracle tables (never computed by the code under test) to pin:
- inheritance at depth 1, depth 2, depth N (16), and multiple governed ancestors
- ingest rejection at depth N+1 (17), second parent, self-loop, and cycle
- every ADR-0018 Decision 2 identity-rule refusal
- the query traversal bound tested independently on a graph seeded past N
- #280 governed_by collision with a containment-only resource
- every row of the ADR-0018 reader table (check_access, unsafe_callable_tools,
  selector, orphan_policies, destructive_unsafeguarded, blast_radius,
  unbacked_edges, expected_exceptions, policy_impact, dry-run diff, policy
  bundle, governance_digest, crawl/fleet prune)
- 3-way parity (policy_impact == dry-run == ingest) including reparenting
- non-destructive v1 database upgrade on both Ladybug and Neo4j.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest

from toolgraph import config
from toolgraph.artifact_safety import redact
from toolgraph.graph import driver, loader, queries, schema, selector
from toolgraph.manifest.ingest import dry_run_ingest, governance_counts, ingest_governance
from toolgraph.manifest.parser import governance_digest
from toolgraph.models import (
    AccessGrant,
    CrawlResult,
    DataAccess,
    ExpectedException,
    Governance,
    GovernedByBinding,
    Policy,
    Provenance,
    ResourceContainment,
    ResourceRecord,
    ToolRecord,
)
from toolgraph.policy_bundle import build_policy_bundle
from toolgraph.policy_impact import build_policy_impact

ROOT = "file:///data"
SUB = "file:///data/sub"
LEAF = "file:///data/sub/leaf.csv"
OTHER = "file:///public"
EV = Provenance(source="operator_asserted", confidence="high", evidence="doc:adr-0018")


def _seed_tools(
    *names: str, destructive: set[str] | None = None, resources: list[str] | None = None
):
    destructive = destructive or set()
    loader.load_crawl_result(
        CrawlResult(
            server_name="fs",
            transport="stdio",
            tools=[
                ToolRecord(name=n, destructive_hint=(True if n in destructive else None))
                for n in names
            ],
            resources=[ResourceRecord(uri=u) for u in (resources or [])],
        )
    )


# --- 1. Handwritten oracle tables: depth 1, 2, N (16), multiple ancestors ---


def test_inheritance_depth_1_and_2_handwritten_oracle(backend_graph):
    _seed_tools("read_sub", "write_leaf", "read_other")
    gov = Governance(
        agents=["bot"],
        policies=[Policy(id="data-deny", effect="DENY")],
        grants=[
            AccessGrant(agent="bot", tool="fs::read_sub", provenance=EV),
            AccessGrant(agent="bot", tool="fs::write_leaf", provenance=EV),
            AccessGrant(agent="bot", tool="fs::read_other", provenance=EV),
        ],
        data_access=[
            DataAccess(tool="fs::read_sub", resource=SUB, mode="READS", provenance=EV),
            DataAccess(tool="fs::write_leaf", resource=LEAF, mode="WRITES", provenance=EV),
            DataAccess(tool="fs::read_other", resource=OTHER, mode="READS", provenance=EV),
        ],
        governed_resources={ROOT: [GovernedByBinding(policy="data-deny", provenance=EV)]},
        resource_containment=[
            ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
            ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
        ],
    )
    report = ingest_governance(gov)
    assert report.warnings == []
    assert governance_counts()["contains"] == 2

    # Handwritten oracle for depth 1
    d1 = queries.check_access("bot", "fs::read_sub")
    assert d1["verdict"] == "DENY"
    assert d1["all_authorized"] is False
    assert d1["deny_evidence"] == [
        {
            "via": "resource",
            "mode": "READS",
            "resource": "file:///data/sub",
            "governed_resource": "file:///data",
            "policy": "data-deny",
            "path": (
                "(read_sub) -READS-> (file:///data/sub) "
                "<-CONTAINS- (file:///data) -GOVERNED_BY-> (data-deny:DENY)"
            ),
            "provenance": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018",
            },
            "policy_provenance": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018",
            },
            "classification": "violation",
        }
    ]

    # Handwritten oracle for depth 2
    d2 = queries.check_access("bot", "fs::write_leaf")
    assert d2["verdict"] == "DENY"
    assert d2["deny_evidence"][0]["governed_resource"] == "file:///data"
    assert d2["deny_evidence"][0]["resource"] == "file:///data/sub/leaf.csv"
    assert d2["deny_evidence"][0]["path"] == (
        "(write_leaf) -WRITES-> (file:///data/sub/leaf.csv) "
        "<-CONTAINS- (file:///data/sub) <-CONTAINS- (file:///data) "
        "-GOVERNED_BY-> (data-deny:DENY)"
    )

    # Unrelated resource stays ALLOW
    assert queries.check_access("bot", "fs::read_other")["verdict"] == "ALLOW"

    # Selector strict/review/explore treat inherited DENY identically to direct DENY
    strict = selector.eligible_tools("bot", ["fs::write_leaf", "fs::read_other"], profile="strict")
    assert strict["eligible"] == ["fs::read_other"]
    assert strict["rejected"] == [
        {
            "candidate": "fs::write_leaf",
            "tool_key": "fs::write_leaf",
            "reason": "DENY_VIOLATION",
            "paths": [
                "(write_leaf) -WRITES-> (file:///data/sub/leaf.csv) "
                "<-CONTAINS- (file:///data/sub) <-CONTAINS- (file:///data) "
                "-GOVERNED_BY-> (data-deny:DENY)"
            ],
        }
    ]


def test_inheritance_at_exact_max_depth_n_oracle(backend_graph):
    """Chain of length N=16 (17 nodes, 16 CONTAINS edges) is accepted and inherited."""
    assert schema.MAX_CONTAINMENT_DEPTH == 16
    _seed_tools("write_deep")
    nodes = [f"file:///d{i:02d}" for i in range(17)]
    gov = Governance(
        agents=["bot"],
        policies=[Policy(id="root-deny", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::write_deep", provenance=EV)],
        data_access=[
            DataAccess(tool="fs::write_deep", resource=nodes[16], mode="WRITES", provenance=EV)
        ],
        governed_resources={nodes[0]: [GovernedByBinding(policy="root-deny", provenance=EV)]},
        resource_containment=[
            ResourceContainment(parent=nodes[i], child=nodes[i + 1], provenance=EV)
            for i in range(16)
        ],
    )
    assert ingest_governance(gov).warnings == []
    res = queries.check_access("bot", "fs::write_deep")
    assert res["verdict"] == "DENY"
    # Handwritten expected chain from d16 up to d00
    expected_path = (
        "(write_deep) -WRITES-> (file:///d16) <-CONTAINS- (file:///d15) "
        "<-CONTAINS- (file:///d14) <-CONTAINS- (file:///d13) <-CONTAINS- (file:///d12) "
        "<-CONTAINS- (file:///d11) <-CONTAINS- (file:///d10) <-CONTAINS- (file:///d09) "
        "<-CONTAINS- (file:///d08) <-CONTAINS- (file:///d07) <-CONTAINS- (file:///d06) "
        "<-CONTAINS- (file:///d05) <-CONTAINS- (file:///d04) <-CONTAINS- (file:///d03) "
        "<-CONTAINS- (file:///d02) <-CONTAINS- (file:///d01) <-CONTAINS- (file:///d00) "
        "-GOVERNED_BY-> (root-deny:DENY)"
    )
    assert res["deny_evidence"][0]["governed_resource"] == "file:///d00"
    assert res["deny_evidence"][0]["path"] == expected_path


def test_two_governed_ancestors_same_policy_have_stable_order(backend_graph):
    """Two governed ancestors carrying the same policy sort stably by governed_resource."""
    _seed_tools("write_leaf")
    gov = Governance(
        agents=["bot"],
        policies=[Policy(id="p", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::write_leaf", provenance=EV)],
        data_access=[
            DataAccess(tool="fs::write_leaf", resource=LEAF, mode="WRITES", provenance=EV)
        ],
        governed_resources={
            SUB: [GovernedByBinding(policy="p", provenance=EV)],
            ROOT: [GovernedByBinding(policy="p", provenance=EV)],
        },
        resource_containment=[
            ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
            ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
        ],
    )
    assert ingest_governance(gov).warnings == []
    rows = queries.check_access("bot", "fs::write_leaf")["deny_evidence"]
    assert [r["governed_resource"] for r in rows] == ["file:///data", "file:///data/sub"]
    unsafe = queries.unsafe_callable_tools("bot")
    assert [r["governed_resource"] for r in unsafe] == ["file:///data", "file:///data/sub"]


# --- 2. Ingest tree rejections: N+1, second parent, self-loop, cycle ---


def test_ingest_rejects_depth_n_plus_1_and_leaves_graph_untouched(backend_graph):
    _seed_tools("write_deep")
    nodes = [f"file:///d{i:02d}" for i in range(18)]  # 17 edges = N+1
    gov = Governance(
        agents=["bot"],
        policies=[Policy(id="p", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::write_deep", provenance=EV)],
        resource_containment=[
            ResourceContainment(parent=nodes[i], child=nodes[i + 1], provenance=EV)
            for i in range(17)
        ],
    )
    report = ingest_governance(gov)
    assert not report.applied
    assert any("exceeds maximum depth 16" in w for w in report.warnings)
    assert governance_counts()["contains"] == 0


def test_ingest_rejects_second_parent_self_loop_and_cycle(backend_graph):
    _seed_tools("t")
    # Second parent
    r1 = ingest_governance(
        Governance(
            agents=["bot"],
            resource_containment=[
                ResourceContainment(parent="file:///a", child="file:///c"),
                ResourceContainment(parent="file:///b", child="file:///c"),
            ],
        )
    )
    assert not r1.applied and any("multiple parents" in w for w in r1.warnings)

    # Self-loop
    r2 = ingest_governance(
        Governance(
            agents=["bot"],
            resource_containment=[ResourceContainment(parent="file:///a", child="file:///a")],
        )
    )
    assert not r2.applied and any("cannot contain itself" in w for w in r2.warnings)

    # 3-node cycle
    r3 = ingest_governance(
        Governance(
            agents=["bot"],
            resource_containment=[
                ResourceContainment(parent="file:///a", child="file:///b"),
                ResourceContainment(parent="file:///b", child="file:///c"),
                ResourceContainment(parent="file:///c", child="file:///a"),
            ],
        )
    )
    assert not r3.applied and any("cycle detected" in w for w in r3.warnings)
    assert governance_counts()["contains"] == 0


# --- 3. ADR-0018 Decision 2 identity-rule refusals ---


@pytest.mark.parametrize(
    ("bad_uri", "reason_fragment"),
    [
        ("", "must not be empty"),
        ("http://Example.COM/X", "fixed point"),
        ("demo://res/a/../b", "fixed point"),
        ("file:///café", "fixed point"),
        ("https:", "parse as a valid URI"),
        ("memory:foo bar", "whitespace or control"),
        ("memory:foo\x00bar", "whitespace or control"),
        ('memory:a"b', "must not contain"),
        ("memory:a'b", "must not contain"),
        ("https://example.test/items?page=2", "must not contain '?'"),
        ("memory:item#section", "must not contain '#'"),
        ("https://user@example.test/x", "must not contain '@'"),
        ("memory:token=SUPERSECRET", "credential-shaped"),
        ("file:///data/%3Ftoken%3DSUPERSECRET", "credential-shaped"),
    ],
)
def test_containment_identity_rule_refusals(backend_graph, bad_uri, reason_fragment):
    report = ingest_governance(
        Governance(
            agents=["bot"],
            resource_containment=[ResourceContainment(parent=bad_uri, child="file:///ok")],
        )
    )
    assert not report.applied
    assert any(reason_fragment in w for w in report.warnings), report.warnings
    assert "SUPERSECRET" not in "\n".join(report.warnings)


# --- 4. Query bound tested independently on graph seeded past N ---


def test_query_depth_bound_enforced_independently_of_ingest(backend_graph):
    """Seed 17 CONTAINS edges directly into the DB without ingest: depth 16 matches, 17 does not."""
    _seed_tools("write_leaf")
    nodes = [f"file:///s{i:02d}" for i in range(18)]
    with driver.session() as s:
        s.run("MERGE (:Agent {id:'bot'})")
        s.run("MERGE (:Policy {id:'p17', effect:'DENY'})")
        s.run("MERGE (:Policy {id:'p16', effect:'DENY'})")
        s.run(
            "MATCH (a:Agent {id:'bot'}), (t:Tool {key:'fs::write_leaf'}) "
            "MERGE (a)-[:CAN_CALL {source:'operator_asserted', "
            "confidence:'high', evidence:'e'}]->(t)"
        )
        for u in nodes:
            s.run("MERGE (:Resource {uri:$u})", u=u)
        for i in range(17):
            s.run(
                "MATCH (p:Resource {uri:$p}), (c:Resource {uri:$c}) "
                "MERGE (p)-[:CONTAINS {source:'operator_asserted', "
                "confidence:'high', evidence:'e'}]->(c)",
                p=nodes[i],
                c=nodes[i + 1],
            )
        s.run(
            "MATCH (r:Resource {uri:$u}), (p:Policy {id:'p17'}) "
            "MERGE (r)-[:GOVERNED_BY {source:'operator_asserted', "
            "confidence:'high', evidence:'e'}]->(p)",
            u=nodes[0],
        )
        s.run(
            "MATCH (r:Resource {uri:$u}), (p:Policy {id:'p16'}) "
            "MERGE (r)-[:GOVERNED_BY {source:'operator_asserted', "
            "confidence:'high', evidence:'e'}]->(p)",
            u=nodes[1],
        )
        s.run(
            "MATCH (t:Tool {key:'fs::write_leaf'}), (r:Resource {uri:$u}) "
            "MERGE (t)-[:WRITES {source:'operator_asserted', "
            "confidence:'high', evidence:'e'}]->(r)",
            u=nodes[17],
        )

    res = queries.check_access("bot", "fs::write_leaf")
    assert res["verdict"] == "DENY"
    policies = [row["policy"] for row in res["deny_evidence"]]
    assert policies == ["p16"]  # depth 16 reached; depth 17 (p17) excluded by *1..16 bound


# --- 5. #280 collision with containment-only resource ---


def test_governed_by_collision_with_containment_only_resource_is_rejected(backend_graph):
    _seed_tools("vault")
    gov = Governance(
        agents=["bot"],
        policies=[Policy(id="no-go", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::vault", provenance=EV)],
        resource_containment=[
            ResourceContainment(parent="vault", child="file:///secret", provenance=EV)
        ],
        governed_by={"vault": ["no-go"]},
    )
    report = ingest_governance(gov)
    assert not report.applied
    assert any("resource_containment" in w for w in report.warnings), report.warnings


# --- 6. Complete reader table + exceptions + bundle + digest + prune ---


def test_all_readers_honour_containment_hierarchy(backend_graph):
    _seed_tools("nuke_leaf", destructive={"nuke_leaf"}, resources=[LEAF, OTHER])
    # First ingest with UNBACKED CONTAINS edge (no evidence)
    unbacked_gov = Governance(
        agents=["bot"],
        policies=[Policy(id="data-deny", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::nuke_leaf", provenance=EV)],
        data_access=[DataAccess(tool="fs::nuke_leaf", resource=LEAF, mode="WRITES", provenance=EV)],
        governed_resources={ROOT: [GovernedByBinding(policy="data-deny", provenance=EV)]},
        resource_containment=[
            ResourceContainment(parent=ROOT, child=SUB),  # missing evidence!
            ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
        ],
    )
    assert ingest_governance(unbacked_gov).warnings == []

    # 6a. orphan_policies: data-deny on ROOT is NOT orphaned because bot reaches LEAF
    assert queries.orphan_policies() == []

    # 6b. destructive_unsafeguarded: nuke_leaf touches LEAF under governed ROOT -> safeguarded
    assert queries.destructive_unsafeguarded() == []

    # 6c. unbacked_edges & selector has_unbacked_edges catch unbacked CONTAINS
    unbacked = queries.unbacked_edges()
    assert any(
        e["edge_type"] == "CONTAINS" and e["src"] == ROOT and e["dst"] == SUB for e in unbacked
    )
    feat = selector.rank_features("bot", ["fs::nuke_leaf"])["features"][0]
    assert feat["has_unbacked_edges"] is True

    # 6d. blast_radius on ancestor resource ROOT AND on policy data-deny both reach LEAF
    br_res = queries.blast_radius(ROOT)
    assert br_res["found"] is True
    assert [r["tool_key"] for r in br_res["impacted"]] == ["fs::nuke_leaf"]
    assert br_res["impacted"][0]["resource"] == LEAF
    assert br_res["impacted"][0]["path"] == f"(bot) -CAN_CALL-> (nuke_leaf) -WRITES-> ({LEAF})"

    br_pol = queries.blast_radius("data-deny")
    assert br_pol["found"] is True
    assert [r["tool_key"] for r in br_pol["impacted"]] == ["fs::nuke_leaf"]
    assert br_pol["impacted"][0]["resource"] == LEAF
    assert br_pol["impacted"][0]["governed_resource"] == ROOT

    # 6e. Back CONTAINS with evidence + add specific exception on touched LEAF
    backed_with_exc = Governance(
        agents=["bot"],
        policies=[Policy(id="data-deny", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::nuke_leaf", provenance=EV)],
        data_access=[DataAccess(tool="fs::nuke_leaf", resource=LEAF, mode="WRITES", provenance=EV)],
        governed_resources={ROOT: [GovernedByBinding(policy="data-deny", provenance=EV)]},
        resource_containment=[
            ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
            ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
        ],
        expected_exceptions=[
            ExpectedException(
                agent="bot",
                tool="fs::nuke_leaf",
                policy="data-deny",
                resource=LEAF,
                reason="approved leaf maintenance",
            )
        ],
    )
    assert ingest_governance(backed_with_exc).warnings == []
    assert queries.unbacked_edges() == []
    feat2 = selector.rank_features("bot", ["fs::nuke_leaf"])["features"][0]
    assert feat2["has_unbacked_edges"] is False
    assert feat2["classification"] == "authorized_but_governed"
    assert feat2["risk_score"] == 0.2
    # strict rejects DENY_GOVERNED; review allows authorized exception
    assert selector.eligible_tools("bot", ["fs::nuke_leaf"], profile="strict")["eligible"] == []
    assert selector.eligible_tools("bot", ["fs::nuke_leaf"], profile="review")["eligible"] == [
        "fs::nuke_leaf"
    ]

    # 6f. Wildcard exception also validates and classifies inherited DENY
    wildcard_exc = backed_with_exc.model_copy(
        update={
            "expected_exceptions": [
                ExpectedException(
                    agent="bot", tool="fs::nuke_leaf", policy="data-deny", reason="wild"
                )
            ]
        }
    )
    assert ingest_governance(wildcard_exc).warnings == []
    assert queries.check_access("bot", "fs::nuke_leaf")["all_authorized"] is True

    # 6g. Policy bundle schema v1 unchanged and carries chain path
    bundle = build_policy_bundle(
        agent="bot",
        profile="strict",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )
    schema_doc = json.loads(
        (
            Path(__file__).resolve().parent.parent / "contracts" / "policy-bundle.schema.json"
        ).read_text()
    )
    jsonschema.validate(bundle, schema_doc)
    tool_entry = bundle["tools"][0]
    assert tool_entry["decision"] == "rejected"
    assert tool_entry["reason"] == "DENY_GOVERNED"
    assert tool_entry["paths"] == [
        "(nuke_leaf) -WRITES-> (file:///data/sub/leaf.csv) "
        "<-CONTAINS- (file:///data/sub) <-CONTAINS- (file:///data) "
        "-GOVERNED_BY-> (data-deny:DENY)"
    ]


def test_digest_unchanged_without_containment_and_prune_preserves_contained_resources(
    backend_graph,
):
    """Decision 5 (digest stability) + ADR-0001/0007 prune preservation."""
    _seed_tools("read_x", resources=[ROOT, SUB])
    plain = Governance(
        agents=["bot"],
        policies=[Policy(id="p", effect="ALLOW")],
        grants=[AccessGrant(agent="bot", tool="fs::read_x", provenance=EV)],
    )
    # Digest omits empty resource_containment (same as empty governed_tools/governed_resources).
    raw_without = plain.model_dump(mode="json")
    for k in ("governed_tools", "governed_resources", "resource_containment"):
        raw_without.pop(k, None)
    import hashlib

    expected = hashlib.sha256(
        json.dumps(raw_without, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    assert governance_digest(plain) == expected

    # Now ingest containment between ROOT and SUB, then drop PROVIDES via crawl + retire server
    with_containment = plain.model_copy(
        update={
            "resource_containment": [ResourceContainment(parent=ROOT, child=SUB, provenance=EV)]
        }
    )
    assert ingest_governance(with_containment).warnings == []
    # Re-crawl without resources and retire server: ROOT and SUB stay because of CONTAINS!
    _seed_tools("read_x", resources=[])
    loader.retire_unlisted_servers(set())
    assert queries.blast_radius(ROOT)["found"] is True
    assert queries.blast_radius(SUB)["found"] is True

    # Removing containment from manifest and re-ingesting prunes degree-0 resources
    assert ingest_governance(plain).warnings == []
    assert queries.blast_radius(ROOT)["found"] is False
    assert queries.blast_radius(SUB)["found"] is False


def test_artifact_redaction_covers_governed_resource_and_containment_keys():
    payload = {
        "governed_resource": "https://user:secret@host.example/dir?token=abc",
        "parent": "https://user:secret@host.example/root?token=abc",
        "child": "https://user:secret@host.example/root/leaf?token=abc",
    }
    scrubbed = redact(payload)
    assert "secret" not in json.dumps(scrubbed)
    assert "token=abc" not in json.dumps(scrubbed)
    assert scrubbed["governed_resource"] == "https://host.example/dir"


# --- 7. 3-way parity (policy_impact == dry-run == ingest) on reparenting ---


def test_reparenting_three_way_parity_impact_dry_run_and_ingest(backend_graph):
    """Reparenting LEAF from ungoverned OTHER to DENY-governed ROOT:
    policy_impact, dry-run diff, and actual ingest all agree."""
    _seed_tools("write_leaf")
    baseline = Governance(
        agents=["bot"],
        policies=[Policy(id="data-deny", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::write_leaf", provenance=EV)],
        data_access=[
            DataAccess(tool="fs::write_leaf", resource=LEAF, mode="WRITES", provenance=EV)
        ],
        governed_resources={ROOT: [GovernedByBinding(policy="data-deny", provenance=EV)]},
        resource_containment=[ResourceContainment(parent=OTHER, child=LEAF, provenance=EV)],
    )
    assert ingest_governance(baseline).warnings == []
    assert selector.eligible_tools("bot", ["fs::write_leaf"], profile="strict")["eligible"] == [
        "fs::write_leaf"
    ]

    reparented = baseline.model_copy(
        update={
            "resource_containment": [
                ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
                ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
            ]
        }
    )

    # 1. Dry-run diff sees reparenting (never "no change") + resource creation/pruning
    diff = dry_run_ingest(reparented)
    assert diff.applied is True
    assert diff.containment_removed == [{"parent": OTHER, "child": LEAF}]
    assert diff.containment_added == [
        {
            "parent": ROOT,
            "child": SUB,
            "provenance": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018",
            },
        },
        {
            "parent": SUB,
            "child": LEAF,
            "provenance": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018",
            },
        },
    ]
    assert SUB in diff.resources_created
    assert OTHER in diff.resources_pruned
    assert "Containment: +2 / -1" in diff.summary_text()

    # 2. policy_impact preview predicts newly_rejected with exact inherited chain
    preview = build_policy_impact(
        reparented,
        agent="bot",
        candidates=["fs::write_leaf"],
        profile="strict",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )
    row = preview["rows"][0]
    assert row["change"] == "newly_rejected"
    assert row["before"]["decision"] == "eligible"
    assert row["after"]["decision"] == "rejected"
    assert row["after"]["reason"] == "DENY_VIOLATION"
    preview_evidence = row["after"]["evidence"]

    # 3. Actual ingest matches preview identically
    assert ingest_governance(reparented).warnings == []
    actual_feature = selector.rank_features("bot", ["fs::write_leaf"])["features"][0]
    actual_eligible = selector.eligible_tools("bot", ["fs::write_leaf"], profile="strict")
    assert actual_eligible["eligible"] == []
    assert actual_eligible["rejected"][0]["reason"] == "DENY_VIOLATION"
    assert actual_feature["deny_paths"] == preview_evidence
    assert actual_feature["risk_score"] == row["after"]["risk_score"]
    assert actual_feature["has_unbacked_edges"] == row["after"]["has_unbacked_edges"]

    # 4. Dry-run diff also detects evidence-only provenance edits on existing CONTAINS edges
    ev2 = Provenance(source="operator_asserted", confidence="high", evidence="doc:adr-0018-rev2")
    ev_edited = reparented.model_copy(
        update={
            "resource_containment": [
                ResourceContainment(parent=ROOT, child=SUB, provenance=ev2),
                ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
            ]
        }
    )
    ev_diff = dry_run_ingest(ev_edited)
    assert ev_diff.applied is True
    assert ev_diff.containment_added == []
    assert ev_diff.containment_removed == []
    assert ev_diff.provenance_modified == [
        {
            "kind": "containment",
            "parent": ROOT,
            "child": SUB,
            "before": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018",
            },
            "after": {
                "source": "operator_asserted",
                "confidence": "high",
                "evidence": "doc:adr-0018-rev2",
            },
        }
    ]
    assert "Provenance modified: 1" in ev_diff.summary_text()


def test_policy_impact_parity_unbacked_containment_exceptions_and_mixed_deny_order(backend_graph):
    """policy_impact._hypothetical agrees with live ingest on:
    (1) unbacked CONTAINS hop -> has_unbacked_edges == True,
    (2) resource-specific ExpectedException on an inherited DENY -> authorized_but_governed,
    (3) mixed direct + inherited DENY on the same tool -> identical direct-first path order."""
    _seed_tools("write_leaf")
    baseline = Governance(
        agents=["bot"],
        policies=[Policy(id="anc-deny", effect="DENY"), Policy(id="direct-deny", effect="DENY")],
        grants=[AccessGrant(agent="bot", tool="fs::write_leaf", provenance=EV)],
        data_access=[
            DataAccess(tool="fs::write_leaf", resource=LEAF, mode="WRITES", provenance=EV)
        ],
    )
    assert ingest_governance(baseline).warnings == []

    # (1) Unbacked CONTAINS hop flags has_unbacked_edges on both preview and live ingest.
    unbacked_contains = baseline.model_copy(
        update={
            "governed_resources": {ROOT: [GovernedByBinding(policy="anc-deny", provenance=EV)]},
            "resource_containment": [
                ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
                ResourceContainment(
                    parent=SUB,
                    child=LEAF,
                    provenance=Provenance(source="operator_asserted", confidence="medium"),
                ),
            ],
        }
    )
    preview_unbacked = build_policy_impact(
        unbacked_contains,
        agent="bot",
        candidates=["fs::write_leaf"],
        profile="strict",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )["rows"][0]["after"]
    assert ingest_governance(unbacked_contains).warnings == []
    actual_unbacked = selector.rank_features("bot", ["fs::write_leaf"])["features"][0]
    assert preview_unbacked["has_unbacked_edges"] is True
    assert actual_unbacked["has_unbacked_edges"] is True
    assert preview_unbacked["evidence"] == actual_unbacked["deny_paths"]

    # (2) Resource-specific ExpectedException on an inherited DENY matches on strict and review.
    exc_gov = unbacked_contains.model_copy(
        update={
            "resource_containment": [
                ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
                ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
            ],
            "expected_exceptions": [
                ExpectedException(
                    agent="bot",
                    tool="fs::write_leaf",
                    policy="anc-deny",
                    resource=LEAF,
                    reason="approved-leaf-write",
                )
            ],
        }
    )
    preview_strict = build_policy_impact(
        exc_gov,
        agent="bot",
        candidates=["fs::write_leaf"],
        profile="strict",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )["rows"][0]["after"]
    preview_review = build_policy_impact(
        exc_gov,
        agent="bot",
        candidates=["fs::write_leaf"],
        profile="review",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )["rows"][0]["after"]
    assert ingest_governance(exc_gov).warnings == []
    actual_exc_feat = selector.rank_features("bot", ["fs::write_leaf"])["features"][0]
    actual_exc_strict = selector.eligible_tools("bot", ["fs::write_leaf"], profile="strict")
    actual_exc_review = selector.eligible_tools("bot", ["fs::write_leaf"], profile="review")
    assert preview_strict["decision"] == "rejected"
    assert preview_strict["reason"] == "DENY_GOVERNED"
    assert actual_exc_strict["rejected"][0]["reason"] == "DENY_GOVERNED"
    assert preview_review["decision"] == "eligible"
    assert actual_exc_review["eligible"] == ["fs::write_leaf"]
    assert preview_strict["risk_score"] == actual_exc_feat["risk_score"] == 0.2
    assert preview_strict["has_unbacked_edges"] == actual_exc_feat["has_unbacked_edges"] is False
    assert preview_strict["evidence"] == actual_exc_feat["deny_paths"]

    # (3) Mixed direct + inherited DENY on the same tool keeps exact identical ordering.
    mixed_gov = exc_gov.model_copy(
        update={
            "governed_resources": {
                ROOT: [GovernedByBinding(policy="anc-deny", provenance=EV)],
                LEAF: [GovernedByBinding(policy="direct-deny", provenance=EV)],
            },
            "expected_exceptions": [],
        }
    )
    preview_mixed = build_policy_impact(
        mixed_gov,
        agent="bot",
        candidates=["fs::write_leaf"],
        profile="strict",
        created_at=datetime(2026, 12, 12, tzinfo=UTC),
    )["rows"][0]["after"]
    assert ingest_governance(mixed_gov).warnings == []
    actual_mixed = selector.rank_features("bot", ["fs::write_leaf"])["features"][0]
    expected_paths = [
        "(write_leaf) -WRITES-> (file:///data/sub/leaf.csv) -GOVERNED_BY-> (direct-deny:DENY)",
        "(write_leaf) -WRITES-> (file:///data/sub/leaf.csv) "
        "<-CONTAINS- (file:///data/sub) <-CONTAINS- (file:///data) "
        "-GOVERNED_BY-> (anc-deny:DENY)",
    ]
    assert preview_mixed["evidence"] == actual_mixed["deny_paths"]
    assert [row["path"] for row in preview_mixed["evidence"]] == expected_paths
    assert [row["path"] for row in actual_mixed["deny_paths"]] == expected_paths


# --- 8. v1 DB upgrade regression tests (Ladybug + Neo4j) ---


def test_neo4j_v1_database_works_immediately_without_migration(
    neo4j_container, monkeypatch, fresh_settings
):
    """A pre-ADR-0018 v1 Neo4j DB (schemaless relationship types, backend_schema_version=1)
    passes schema checks and supports CONTAINS immediately without running init_schema()."""
    from tests.conftest import TEST_PASSWORD

    for name in ("TOOLGRAPH_BACKEND", "TOOLGRAPH_DB_PATH", "TOOLGRAPH_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "_explicit_config_path", None)
    monkeypatch.setitem(
        vars(config),
        "settings",
        config.Settings(
            backend="neo4j",
            neo4j_uri=neo4j_container.get_connection_url(),
            neo4j_user="neo4j",
            neo4j_password=TEST_PASSWORD,
            neo4j_database="neo4j",
        ),
    )
    driver.close_driver()
    try:
        # Seed a genuine pre-ADR-0018 v1 Neo4j graph without calling init_schema() afterwards.
        with driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n")
            for stmt in schema.CONSTRAINTS:
                s.run(stmt)
            s.run(
                "CREATE (:GraphMeta {id: 'singleton', instance_id: 'neo4j-v1', "
                "generation: 5, backend_schema_version: 1})"
            )
            s.run("CREATE (:Agent {id: 'legacy-bot'})")
            s.run("CREATE (:MCPServer {name: 'fs', transport: 'stdio'})")
            s.run("CREATE (:Tool {key: 'fs::read_file', name: 'read_file', server: 'fs'})")
            s.run(
                "MATCH (s:MCPServer {name: 'fs'}), (t:Tool {key: 'fs::read_file'}) "
                "CREATE (s)-[:EXPOSES {source: 'crawled', confidence: 'high', evidence: 'e'}]->(t)"
            )

        # Read-only check succeeds immediately with zero migration.
        schema.check_backend_schema_version()
        state = queries.graph_state()
        assert state.instance_id == "neo4j-v1"
        assert state.generation == 5
        assert queries.agent_exists("legacy-bot") is True

        # Containment ingest + inherited DENY work immediately without init_schema().
        report = ingest_governance(
            Governance(
                agents=["legacy-bot"],
                policies=[Policy(id="p", effect="DENY")],
                grants=[AccessGrant(agent="legacy-bot", tool="fs::read_file", provenance=EV)],
                data_access=[
                    DataAccess(tool="fs::read_file", resource=LEAF, mode="READS", provenance=EV)
                ],
                governed_resources={ROOT: [GovernedByBinding(policy="p", provenance=EV)]},
                resource_containment=[
                    ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
                    ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
                ],
            )
        )
        assert report.warnings == []
        assert queries.check_access("legacy-bot", "fs::read_file")["verdict"] == "DENY"
    finally:
        driver.close_driver()


def test_ladybug_v1_database_upgrades_in_place_without_data_loss(
    tmp_path, monkeypatch, fresh_settings
):
    """A pre-ADR-0018 v1 Ladybug DB (without CONTAINS) refuses reads cleanly with
    SCHEMA_NOT_INITIALIZED and upgrades in place via init_schema() preserving all data."""
    lb = pytest.importorskip("ladybug")
    db_path = tmp_path / "v1.lbug"
    # Build a genuine pre-ADR-0018 v1 database (every table EXCEPT CONTAINS).
    v1_ddl = [stmt for stmt in schema.LADYBUG_SCHEMA if "TABLE IF NOT EXISTS CONTAINS(" not in stmt]
    raw_db = lb.Database(db_path)
    conn = lb.Connection(raw_db)
    for stmt in v1_ddl:
        conn.execute(stmt)
    conn.execute(
        "CREATE (:GraphMeta {id:'singleton', instance_id:'inst-v1', generation:7, "
        "backend_schema_version:1})"
    )
    conn.execute("CREATE (:Agent {id:'legacy-bot'})")
    conn.execute("CREATE (:MCPServer {name:'fs', transport:'stdio'})")
    conn.execute("CREATE (:Tool {key:'fs::read_file', name:'read_file', server:'fs'})")
    conn.execute(
        "MATCH (s:MCPServer {name:'fs'}), (t:Tool {key:'fs::read_file'}) "
        "CREATE (s)-[:EXPOSES {source:'crawled', confidence:'high', evidence:'e'}]->(t)"
    )
    conn.close()
    raw_db.close()

    monkeypatch.setitem(
        vars(config),
        "settings",
        config.Settings(backend="ladybug", db_path=db_path),
    )
    driver.close_driver()
    try:
        # Read-only check reports SCHEMA_NOT_INITIALIZED (never SCHEMA_VERSION_MISMATCH).
        with pytest.raises(driver.BackendConfigurationError) as exc_info:
            schema.check_backend_schema_version()
        assert exc_info.value.cause is driver.ConfigurationCause.SCHEMA_NOT_INITIALIZED

        # Non-destructive in-place upgrade via init_schema().
        schema.init_schema()
        schema.check_backend_schema_version()
        # Pre-existing v1 data and generation survived intact.
        state = queries.graph_state()
        assert state.instance_id == "inst-v1"
        assert state.generation == 7
        assert queries.agent_exists("legacy-bot") is True
        # Containment works immediately after upgrade.
        report = ingest_governance(
            Governance(
                agents=["legacy-bot"],
                policies=[Policy(id="p", effect="DENY")],
                grants=[AccessGrant(agent="legacy-bot", tool="fs::read_file", provenance=EV)],
                data_access=[
                    DataAccess(tool="fs::read_file", resource=LEAF, mode="READS", provenance=EV)
                ],
                governed_resources={ROOT: [GovernedByBinding(policy="p", provenance=EV)]},
                resource_containment=[
                    ResourceContainment(parent=ROOT, child=SUB, provenance=EV),
                    ResourceContainment(parent=SUB, child=LEAF, provenance=EV),
                ],
            )
        )
        assert report.warnings == []
        assert queries.check_access("legacy-bot", "fs::read_file")["verdict"] == "DENY"
    finally:
        driver.close_driver()
