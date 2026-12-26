"""`scripts/build_effect_map.py`: what it repairs, what it drops, and that it says so."""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys

import pytest

from tests._helpers import ROOT
from toolgraph.effects.effect_map import load_effect_map

spec = importlib.util.spec_from_file_location(
    "build_effect_map", ROOT / "scripts" / "build_effect_map.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

FIXTURE = ROOT / "tests" / "fixtures" / "effect-map.jsonl"


def _effect(kind: str, target: str, **fields) -> dict:
    return {"kind": kind, "target": target, "evidence": "a.js:1", "how": "static"} | fields


def _record(*tools: dict, **fields) -> dict:
    return {
        "ecosystem": "npm",
        "package": "demo",
        "version": "1.0.0",
        "status": "mapped",
        "tools": list(tools),
    } | fields


def _tool(*effects: dict, **fields) -> dict:
    return {"name": "t", "coverage": "complete", "effects": list(effects)} | fields


def _build(tmp_path, *records):
    source = tmp_path / "in.jsonl"
    source.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    kept, state, _ = builder.build(source)
    return kept, dict(state.changes)


@pytest.mark.parametrize(
    "kind,target,becomes,rule",
    [
        ("exec", "tool.exe ^", "tool.exe", "repaired: a line continuation after a program name"),
        ("net_read", "127.0.0.1:NaN", "127.0.0.1", "repaired: a port that was never a number"),
        ("net_read", "h.test:8080", "h.test:8080", None),
        (
            "file_write",
            "$TMPDIR*.jpg",
            "$TMPDIR/*.jpg",
            "repaired: a folder name ran into the pattern after it",
        ),
        ("env_read", "", "*", "widened: an empty target means any"),
        ("exec", "google chrome", "google chrome", None),
        ("exec", "/bin/ls", "/bin/ls", None),
    ],
)
def test_a_certain_repair_keeps_the_tool_complete(tmp_path, kind, target, becomes, rule):
    (record,), changes = _build(tmp_path, _record(_tool(_effect(kind, target))))
    assert [e["target"] for e in record["tools"][0]["effects"]] == [becomes]
    assert record["tools"][0]["coverage"] == "complete"
    assert changes == ({} if rule is None else {rule: 1})


@pytest.mark.parametrize("target", ["$session", "[Console]::Write", "query: find", "-"])
def test_an_unreadable_program_makes_a_tool_partial(tmp_path, target):
    tool = _tool(_effect("exec", target), _effect("exec", "powershell"))
    (record,), changes = _build(tmp_path, _record(tool))
    (built,) = record["tools"]
    assert built["coverage"] == "partial"
    assert built["gaps"] == ["starts a program whose name was not read"]
    assert [e["target"] for e in built["effects"]] == ["powershell"]
    assert changes == {"made partial: a program name that is not one": 1}


def test_complete_with_gaps_becomes_partial(tmp_path):
    (record,), changes = _build(tmp_path, _record(_tool(gaps=["x"])))
    assert record["tools"][0]["coverage"] == "partial"
    assert changes == {"made partial: marked complete with gaps": 1}


def test_what_cannot_be_repaired_is_dropped_and_counted(tmp_path):
    good = _record(_tool(), package="good")
    records, changes = _build(
        tmp_path,
        good,
        _record(_tool(name="a::b"), _tool(name="token=hunter2"), _tool(), package="tools"),
        _record(version="^1.0", package="range"),
        _record(package="twice"),
        _record(package="twice"),
        _record(package="twice"),
    )
    assert [(r["package"], [t["name"] for t in r["tools"]]) for r in records] == [
        ("good", ["t"]),
        ("tools", ["t"]),
    ]
    assert changes == {
        "dropped tool: name fails `not` in the schema": 1,
        "dropped tool: Value error, tool name must not contain credential-shaped data": 1,
        "dropped package: version fails `pattern` in the schema": 1,
        "dropped package: one version given more than once": 2,
    }


def test_the_file_is_sorted_and_the_same_every_time(tmp_path, monkeypatch, capsys):
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    outputs = []
    for name, order in (("a", lines), ("b", lines[::-1])):
        (tmp_path / f"{name}.jsonl").write_text("\n".join(order) + "\n", encoding="utf-8")
        output = tmp_path / f"{name}.gz"
        monkeypatch.setattr(
            sys, "argv", ["x", str(tmp_path / f"{name}.jsonl"), "--output", str(output)]
        )
        assert builder.main() == 0
        outputs.append(output.read_bytes())
    assert outputs[0] == outputs[1]
    assert outputs[0][4:8] == b"\0\0\0\0"  # no time in the header
    assert "changes: none" in capsys.readouterr().out
    versions = [json.loads(line)["version"] for line in gzip.decompress(outputs[0]).splitlines()]
    assert versions == ["1.2.3", "1.10.0", "1.0.0", "2.0.0", "0.4.0"]
    assert load_effect_map(output, {("npm", "demo-shell")}).versions(("npm", "demo-shell"))


def test_an_empty_or_broken_source_writes_nothing(tmp_path, monkeypatch, capsys):
    for text in ("", "{not json}\n"):
        (tmp_path / "in").write_text(text, encoding="utf-8")
        output = tmp_path / "out.gz"
        monkeypatch.setattr(sys, "argv", ["x", str(tmp_path / "in"), "--output", str(output)])
        assert builder.main() == 1
        assert "ERROR" in capsys.readouterr().err
        assert not output.exists()
