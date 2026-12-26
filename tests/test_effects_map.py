"""Loading an effect map: untrusted input, indexed by package (ADR-0019)."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

import jsonschema
import pytest

from tests._helpers import ROOT
from toolgraph.effects.effect_map import (
    WITHHELD_EVIDENCE,
    EffectMapError,
    load_effect_map,
    safe_text,
    version_order,
)

FIXTURE = ROOT / "tests" / "fixtures" / "effect-map.jsonl"
BUNDLED = files("toolgraph.effects").joinpath("data", "effect-map.jsonl")
SCHEMA = json.loads((ROOT / "contracts" / "effect-map.schema.json").read_text(encoding="utf-8"))
FILES = ("npm", "@demo/server-files")


def _record(**fields) -> dict:
    return {
        "ecosystem": "npm",
        "package": "demo",
        "version": "1.0.0",
        "status": "mapped",
        "startup": [],
        "tools": [],
    } | fields


def _tool(**fields) -> dict:
    return {"name": "t", "coverage": "complete", "gaps": [], "effects": []} | fields


def _effect(**fields) -> dict:
    return {"kind": "file_read", "target": "{path}", "evidence": "a.js:1", "how": "static"} | fields


def _write(path: Path, *records) -> Path:
    path.write_text(
        "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records),
        encoding="utf-8",
    )
    return path


def test_only_the_wanted_packages_are_loaded():
    loaded = load_effect_map(FIXTURE, {FILES, ("pypi", "demo-mcp-web"), ("npm", "absent")})
    assert set(loaded.versions(FILES)) == {"1.2.3", "1.10.0"}
    # PyPI treats `demo_mcp-Web` and `demo-mcp-web` as one name.
    assert set(loaded.versions(("pypi", "demo-mcp-web"))) == {"0.4.0"}
    assert loaded.versions(("npm", "absent")) == {}
    assert loaded.versions(("npm", "demo-shell")) == {}


@pytest.mark.parametrize("path", [FIXTURE, BUNDLED], ids=["fixture", "bundled"])
def test_every_line_of_a_shipped_map_is_valid(path):
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    validator = jsonschema.Draft202012Validator(SCHEMA)
    seen, wanted = set(), set()
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        validator.validate(record)
        identity = (record["ecosystem"], record["package"], record["version"])
        assert identity not in seen
        seen.add(identity)
        name = record["package"]
        if record["ecosystem"] == "npm":
            wanted.add(("npm", name))
    with_reader = load_effect_map(None if path is BUNDLED else path, wanted)
    assert not with_reader.unreadable
    assert set(with_reader.records) == wanted


def test_a_name_inside_another_record_does_not_hide_or_add_one(tmp_path):
    other = _record(package="other", reason='"package": "demo"', x={"package": "demo"})
    path = _write(tmp_path / "m.jsonl", other, _record(tools=[_tool(name="package")]))
    loaded = load_effect_map(path, {("npm", "demo")})
    assert [t.name for t in loaded.versions(("npm", "demo"))["1.0.0"].tools] == ["package"]
    assert set(loaded.records) == {("npm", "demo")}


@pytest.mark.parametrize(
    "bad",
    [
        _record(version="1.0.0\n"),
        _record(version=1),
        _record(status="fine"),
        _record(tools=[_tool(coverage="full")]),
        _record(tools=[_tool(name="a::b")]),
        _record(tools=[_tool(name="")]),
        _record(tools=[_tool(name="a\x1b[31m")]),
        _record(tools=[_tool(name="token=hunter2")]),
        _record(tools=[_tool(), _tool()]),
        _record(tools=[_tool(effects=[{"kind": "file_read"}])]),
        _record(tools=[_tool(effects="none")]),
    ],
)
def test_a_malformed_record_withdraws_the_whole_package(tmp_path, bad):
    path = _write(tmp_path / "m.jsonl", _record(version="0.9.0"), bad)
    loaded = load_effect_map(path, {("npm", "demo")})
    assert loaded.versions(("npm", "demo")) == {}
    assert loaded.unreadable == {("npm", "demo")}


def test_one_version_given_twice_withdraws_the_package(tmp_path):
    path = _write(tmp_path / "m.jsonl", _record(), _record(tools=[_tool()]))
    assert load_effect_map(path, {("npm", "demo")}).unreadable == {("npm", "demo")}


@pytest.mark.parametrize(
    "line,message",
    [
        ('{"package": "demo", token=hunter2', "not valid JSON"),
        ('["package", {"package": "demo"}]', "not a JSON object"),
    ],
)
def test_a_broken_line_is_an_error_that_does_not_quote_it(tmp_path, line, message):
    with pytest.raises(EffectMapError, match=message) as caught:
        load_effect_map(_write(tmp_path / "m.jsonl", line), {("npm", "demo")})
    assert "hunter2" not in str(caught.value)


def test_an_oversized_line_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("toolgraph.effects.effect_map.MAX_RECORD_BYTES", 50)
    with pytest.raises(EffectMapError, match="size limit"):
        load_effect_map(_write(tmp_path / "m.jsonl", _record()), set())


@pytest.mark.parametrize(
    "evidence,stored",
    [
        ("dist/index.js:74", "dist/index.js:74"),
        ("a.js:1\u202e", "a.js:1\\u202e"),
        ("a.js token=hunter2", WITHHELD_EVIDENCE),
        ("Bearer abcdef", WITHHELD_EVIDENCE),
        ("https://u:p@h/x", WITHHELD_EVIDENCE),
        ("http://[broken", WITHHELD_EVIDENCE),
        ("http%3A//[broken", WITHHELD_EVIDENCE),
        ("x" * 301, WITHHELD_EVIDENCE),
        ("  ", WITHHELD_EVIDENCE),
    ],
)
def test_evidence_is_stored_whole_or_withheld(tmp_path, evidence, stored):
    record = _record(tools=[_tool(effects=[_effect(evidence=evidence)])])
    loaded = load_effect_map(_write(tmp_path / "m.jsonl", record), {("npm", "demo")})
    effect = loaded.versions(("npm", "demo"))["1.0.0"].tools[0].effects[0]
    assert effect.evidence == stored


def test_free_text_is_scrubbed_bounded_and_on_one_line():
    assert "hunter2" not in safe_text("password=hunter2 is read")
    assert safe_text("a\nb\x1b[0m") == "a\\nb\\u001b[0m"
    assert len(safe_text("x" * 5000)) == 300


def test_versions_sort_by_number_with_a_prerelease_first():
    versions = ["1.10.0", "1.9.0", "1.10.0-rc.1", "0.9"]
    assert sorted(versions, key=version_order) == ["0.9", "1.9.0", "1.10.0-rc.1", "1.10.0"]
