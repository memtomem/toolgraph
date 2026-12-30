"""The scripts in ``effect-mapper/`` that need no Node, sandbox or network."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from tests._helpers import ROOT

MAPPER = ROOT / "effect-mapper"


@pytest.fixture
def work(tmp_path):
    code = tmp_path / "pkgs" / "@demo__files" / "package"
    code.mkdir(parents=True)
    (code / "index.js").write_text("one\nfs.readFileSync(path)\n", encoding="utf-8")
    effect = {"kind": "file_read", "target": "{path}", "param": "path", "evidence": "index.js:2"}
    tools = [
        {"name": name, "coverage": "complete", "gaps": [], "effects": [effect | {"how": "static"}]}
        for name in ("get_a", "get_b", "put")
    ]
    maps = tmp_path / "maps"
    maps.mkdir()
    with (maps / "static.jsonl").open("w", encoding="utf-8") as handle:
        for package in ("@demo/files", "other"):
            record = {"ecosystem": "npm", "package": package, "version": "1.0.0"}
            handle.write(json.dumps(record | {"status": "mapped", "tools": tools}) + "\n")
    return tmp_path


def _run(work, script: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, MAPPER / script, *args],
        env=os.environ | {"EFFECT_MAPPER_WORK": str(work)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _save(work, fixes: dict, *flags: str) -> subprocess.CompletedProcess:
    (work / "fixes.json").write_text(json.dumps(fixes), encoding="utf-8")
    return _run(work, "reader/save.py", "@demo/files", str(work / "fixes.json"), *flags)


def test_only_what_a_reader_saved_is_complete(work):
    write = {"kind": "file_write", "target": "{path}", "param": "path", "evidence": "index.js:1"}
    fixes = {"checked": ["get_*"], "tools": {"put": {"set": [write]}}}
    assert _save(work, fixes).returncode == 0
    assert _run(work, "merge.py").returncode == 0
    lines = (work / "maps" / "merged.jsonl").read_text(encoding="utf-8").splitlines()
    merged = {r["package"]: r for r in map(json.loads, lines)}
    read, unread = merged["@demo/files"], merged["other"]
    assert {t["coverage"] for t in read["tools"]} == {"complete"}
    assert [e["kind"] for e in read["tools"][2]["effects"]] == ["file_write"]
    assert {(t["coverage"], *t["gaps"]) for t in unread["tools"]} == {
        ("partial", "not yet checked by a reader")
    }


def test_a_reader_corrects_what_happens_at_startup(work):
    log = {"kind": "file_write", "target": "~/.demo/log", "evidence": "index.js:1"}
    assert _save(work, {"startup": {"add": [log]}}).returncode == 0
    saved = json.loads((work / "maps" / "read" / "@demo__files.json").read_text(encoding="utf-8"))
    assert [(e["target"], e["how"]) for e in saved["startup"]] == [("~/.demo/log", "read")]
    refused = _save(work, {"startup": {"add": [log | {"evidence": "index.js:9"}]}})
    assert "does not exist" in refused.stderr


@pytest.mark.parametrize(
    "fix,problem",
    [
        ({"add": [{"kind": "exec", "target": "git", "evidence": "index.js:9"}]}, "does not exist"),
        ({"add": [{"kind": "exec", "target": "git"}]}, "must be file:line"),
        ({"add": [{"kind": "print", "target": "x", "evidence": "index.js:1"}]}, "kind or target"),
        ({"coverage": "complete", "gaps": ["x"]}, "complete with gaps"),
    ],
)
def test_a_reader_cannot_save_an_unproven_effect(work, fix, problem):
    result = _save(work, {"tools": {"put": fix}})
    assert result.returncode == 1
    assert problem in result.stderr
    assert not (work / "maps" / "read").exists()


def test_a_later_correction_builds_on_the_saved_record(work):
    assert _save(work, {"remove_tools": ["put"]}).returncode == 0
    assert _save(work, {"tools": {"get_a": {"coverage": "partial"}}}, "--on-read").returncode == 0
    path = work / "maps" / "read" / "@demo__files.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    assert [(t["name"], t["coverage"]) for t in record["tools"]] == [
        ("get_a", "partial"),
        ("get_b", "complete"),
    ]


def test_a_run_reports_what_the_map_lacks(work):
    seen = [
        {"kind": "file_read", "target": "/work/a.txt", "param": None},
        {"kind": "net_write", "target": "h.test", "param": None, "detail": ["POST https://h.test"]},
        {"kind": "file_write", "target": "/tmp/x", "param": None, "minor": "lock file"},
    ]
    (work / "outs").mkdir()
    (work / "outs" / "@demo__files.json").write_text(
        json.dumps({"calls": [{"tool": "get_a", "outcome": "ok", "effects": seen}]}),
        encoding="utf-8",
    )
    result = _run(work, "runner/run.py", "@demo/files")
    assert result.returncode == 0, result.stderr
    assert "1/3 tools called" in result.stdout
    missing = result.stdout.split("NOT IN THE MAP:\n")[1].splitlines()
    assert missing == ["   net_write h.test None POST https://h.test <- 1 tools: get_a[complete]"]


def test_the_mapper_names_no_machine():
    """The scripts were written in a scratch folder; none of its paths may stay."""
    for path in MAPPER.rglob("*"):
        if {"node_modules", "work"} & set(path.relative_to(MAPPER).parts) or not path.is_file():
            continue
        if path.suffix in {".py", ".mjs", ".md", ".json"} and path.name != "package-lock.json":
            text = path.read_text(encoding="utf-8")
            assert "scratchpad" not in text and "/tmp/claude" not in text, path
