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


_AWS = "repaired: an AWS client name, not the service's address"


@pytest.mark.parametrize(
    "kind,target,becomes,rule",
    [
        ("exec", "tool.exe ^", "tool.exe", "repaired: a line continuation after a program name"),
        ("net_read", "127.0.0.1:NaN", "127.0.0.1", "repaired: a port that was never a number"),
        ("net_read", "cloudwatch.amazonaws.com", "monitoring.amazonaws.com", _AWS),
        ("net_write", "ses.eu-west-1.amazonaws.com", "email.eu-west-1.amazonaws.com", _AWS),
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


# --- the unchecked tier ----------------------------------------------------


def _unchecked(tmp_path, *records, checked=frozenset()):
    source = tmp_path / "in.jsonl"
    lines = [r if isinstance(r, str) else json.dumps(r) for r in records]
    source.write_text("\n".join(lines), encoding="utf-8")
    kept, state, _ = builder.build_unchecked([source], set(checked))
    return kept, dict(+state.changes)


def test_an_unchecked_record_keeps_what_a_draft_uses(tmp_path):
    tool = _tool(
        _effect("file_read", "{path}", param="path", note="long story"),
        _effect("file_read", "{path}", param="path", evidence="b.js:2"),
        _effect("env_read", "HOME"),
        _effect("local_state", "x"),
        gaps=[],
    )
    partial = _tool(name="p", coverage="partial", gaps=["x at a/b.js:1", "x at a/b.js:2", "y", "z"])
    startup = [_effect("net_read", "h.test")]
    (record,), changes = _unchecked(
        tmp_path, _record(tool, partial, startup=startup, integrity="sha512-x", weekly_downloads=1)
    )
    assert record["tools"] == [
        {
            "name": "t",
            "coverage": "partial",
            "gaps": ["not checked by a reader yet"],
            "effects": [_effect("file_read", "{path}", param="path")],
        },
        {"name": "p", "coverage": "partial", "gaps": ["x", "y"], "effects": []},
    ]
    assert record["startup"] == []
    assert not {"integrity", "weekly_downloads"} & record.keys()
    assert changes == {
        "left out: notes": 1,
        "left out: the same effect at another line": 1,
        "left out: env_read effects": 1,
        "left out: local_state effects": 1,
        "left out: effects at startup": 1,
        "left out: gaps after the second": 1,
        "made partial: no reader has checked it": 1,
    }


def test_each_package_is_kept_once_and_every_loss_is_counted(tmp_path):
    long = _record(_tool(), _tool(name="u"), package="cut")
    records, changes = _unchecked(
        tmp_path,
        _record(package="same"),
        _record(package="same"),
        _record(package="cut", status="unknown", reason="time limit"),
        long,
        _record(package="old", version="1.10.0"),
        _record(package="old", version="1.9.0"),
        _record(package="known"),
        _record(package="bad", version="^1"),
        '{"ecosystem": "npm", "pack',  # a file still being written
        checked={("npm", "known")},
    )
    assert [(r["package"], r["version"], len(r["tools"])) for r in records] == [
        ("cut", "1.0.0", 2),
        ("old", "1.10.0", 0),
        ("same", "1.0.0", 0),
    ]
    changes.pop("made partial: no reader has checked it")
    assert changes == {
        "left out: the same record twice": 1,
        "left out: the shorter of two answers for one version": 1,
        "left out: an older version of the same package": 1,
        "left out: packages the checked map has": 1,
        "dropped package: version fails `pattern` in the schema": 1,
        "dropped line: not a record": 1,
    }


def test_a_very_large_record_keeps_its_widest_effects(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "MAX_UNCHECKED_RECORD", 2_000)
    effects = [_effect("net_read", f"h{i}.test") for i in range(100)]
    big = _tool(*effects, _effect("exec", "git"), _effect("file_read", "{path}", param="p"))
    (record,), changes = _unchecked(tmp_path, _record(big))
    (tool,) = record["tools"]
    assert [e["target"] for e in tool["effects"][:2]] == ["{path}", "git"]
    assert len(tool["effects"]) == 10
    assert tool["gaps"][-1] == "some effects were left out for size"
    assert changes["left out: effects of very large records"] == 92
    many = [_tool(name=f"tool{i}") for i in range(100)]
    (record,), changes = _unchecked(tmp_path, _record(*many))
    assert (record["status"], record["tools"]) == ("unknown", [])
    assert changes["tools left out: a record too large even when trimmed"] == 1


def test_blocks_read_as_one_file_and_by_index(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(builder, "BLOCK", 300)
    monkeypatch.setattr(builder, "checked_packages", set)
    sources = []
    for part in range(2):
        sources.append(tmp_path / f"{part}.jsonl")
        records = [_record(_tool(), package=f"p{i:02}") for i in range(part, 40, 2)]
        sources[-1].write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
    output = tmp_path / "x.jsonl.gz"
    argv = ["x", "--unchecked", *map(str, sources), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", argv)
    assert builder.main() == 0
    assert "read 40 record(s), wrote 40" in capsys.readouterr().out
    lines = gzip.decompress(output.read_bytes()).splitlines()
    assert [json.loads(line)["package"] for line in lines] == [f"p{i:02}" for i in range(40)]
    index = json.loads((tmp_path / "x.index.json").read_text(encoding="utf-8"))
    assert len(index["blocks"]) > 5
    assert load_effect_map(output, {("npm", "p17")}).versions(("npm", "p17"))
