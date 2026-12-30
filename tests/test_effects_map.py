"""Loading an effect map: untrusted input, indexed by package (ADR-0019)."""

from __future__ import annotations

import gzip
import hashlib
import json
from importlib.resources import files
from pathlib import Path

import jsonschema
import pytest

from tests._helpers import ROOT
from toolgraph.effects.effect_map import (
    BUNDLED_MAP,
    UNCHECKED_INDEX,
    UNCHECKED_MAP,
    WITHHELD_EVIDENCE,
    EffectMapError,
    load_effect_map,
    map_lines,
    normalize_package,
    safe_text,
    version_order,
)

FIXTURE = ROOT / "tests" / "fixtures" / "effect-map.jsonl"
BUNDLED = files("toolgraph.effects").joinpath("data", BUNDLED_MAP)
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


def test_the_fixture_map_and_the_schema_agree():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        jsonschema.Draft202012Validator(SCHEMA).validate(json.loads(line))


def _key(record) -> tuple[str, str]:
    """As the loader compares packages: PyPI takes `a_b` and `a-b` for one name."""
    return record["ecosystem"], normalize_package(record["ecosystem"], record["package"])


def test_the_bundled_map_is_whole():
    """Every record loads, in order, and none is there twice.

    ``scripts/build_effect_map.py`` checks each one against the schema, which
    takes too long here; a part of them is checked again.
    """
    with BUNDLED.open("rb") as handle:
        records = [json.loads(line) for line in map_lines(handle)]
    assert len(records) > 500
    identities = [(*_key(r), r["version"]) for r in records]
    assert len(set(identities)) == len(identities)
    assert [i[:2] for i in identities] == sorted(i[:2] for i in identities)
    loaded = load_effect_map(None, {i[:2] for i in identities})
    assert not loaded.unreadable
    assert {(*key, v) for key, versions in loaded.records.items() for v in versions} == set(
        identities
    )
    validator = jsonschema.Draft202012Validator(SCHEMA)
    for record in records[::60]:
        validator.validate(record | {"tools": record["tools"][:5]})


def _keys(path) -> list[tuple[str, str]]:
    with path.open("rb") as handle:
        return [_key(record) for record in map(json.loads, map_lines(handle))]


def test_the_unchecked_map_is_whole_and_claims_nothing():
    data = files("toolgraph.effects").joinpath("data")
    checked = set(_keys(BUNDLED))
    with data.joinpath(UNCHECKED_MAP).open("rb") as handle:
        records = [json.loads(line) for line in map_lines(handle)]
    keys = [_key(record) for record in records]
    assert len(keys) > 5000
    assert keys == sorted(set(keys))
    assert not checked & set(keys)
    for record in records:
        assert record["status"] == "mapped" or record["reason"]
        assert all(tool["coverage"] != "complete" for tool in record["tools"])
    validator = jsonschema.Draft202012Validator(SCHEMA)
    for record in records[::200]:
        validator.validate(record | {"tools": record["tools"][:5]})
    # The index finds the first, the last and some in between.
    wanted = {keys[0], keys[-1], *keys[:: len(keys) // 40]}
    loaded = load_effect_map(None, wanted)
    assert (loaded.records.keys(), loaded.unchecked, loaded.unreadable) == (wanted, wanted, set())


def test_the_unchecked_map_answers_only_where_the_checked_one_is_silent():
    known, more = _keys(BUNDLED)[0], _keys(files("toolgraph.effects") / "data" / UNCHECKED_MAP)[0]
    absent = [("npm", "0"), ("npm", "zzzz-no-such-package"), ("pypi", "no-such")]
    loaded = load_effect_map(None, [known, more, *absent])
    assert loaded.records.keys() == {known, more}
    assert loaded.unchecked == {more}
    assert loaded.unchecked_digest
    alone = load_effect_map(None, [known])
    assert (alone.unchecked, alone.unchecked_digest) == (set(), None)


@pytest.fixture
def tiers(tmp_path, monkeypatch):
    """Bundled files made for one test: ``tiers(checked=[...], unchecked=[...])``."""

    def write(checked: list, unchecked: list) -> None:
        data = tmp_path / "data"
        data.mkdir(exist_ok=True)
        _write(data / BUNDLED_MAP, *checked)
        payload = b"".join(
            gzip.compress(json.dumps(record).encode() + b"\n") for record in unchecked
        )
        (data / UNCHECKED_MAP).write_bytes(payload)
        at, blocks = 0, []
        for record in unchecked:
            blocks.append([record["ecosystem"], record["package"], at])
            at += len(gzip.compress(json.dumps(record).encode() + b"\n"))
        digest = f"sha256:{hashlib.sha256(payload).hexdigest()}"
        index = {"schema_version": 1, "digest": digest, "blocks": blocks}
        (data / UNCHECKED_INDEX).write_text(json.dumps(index), encoding="utf-8")

    monkeypatch.setattr("toolgraph.effects.effect_map.files", lambda _: tmp_path)
    return write


@pytest.mark.parametrize(
    "checked", [_record(status="unknown", reason="minified"), _record(status="broken")]
)
def test_any_record_in_the_checked_map_keeps_the_other_out(tiers, checked):
    tiers([checked], [_record(tools=[_tool()], version="2.0.0")])
    loaded = load_effect_map(None, {("npm", "demo")})
    assert "2.0.0" not in loaded.versions(("npm", "demo"))
    assert not loaded.unchecked


def test_a_block_is_opened_only_for_a_wanted_package(tiers, tmp_path):
    tiers([], [_record(package=name) for name in ("a", "c", "e")])
    path = tmp_path / "data" / UNCHECKED_MAP
    one = len(gzip.compress(json.dumps(_record(package="a")).encode() + b"\n"))
    broken = path.read_bytes()[: one + 12] + b"x" * 5 + path.read_bytes()[one + 17 :]
    path.write_bytes(broken)
    index = tmp_path / "data" / UNCHECKED_INDEX
    value = json.loads(index.read_text(encoding="utf-8"))
    value["digest"] = f"sha256:{hashlib.sha256(broken).hexdigest()}"
    index.write_text(json.dumps(value), encoding="utf-8")
    assert load_effect_map(None, {("npm", "e"), ("npm", "a")}).unchecked == {
        ("npm", "a"),
        ("npm", "e"),
    }
    with pytest.raises(EffectMapError):
        load_effect_map(None, {("npm", "d")})  # would be in the block of `c`


@pytest.mark.parametrize("index", ["", "{}", '{"digest": "sha256:0", "blocks": []}', "[]"])
def test_an_index_of_another_map_is_refused(tiers, tmp_path, index):
    tiers([], [_record()])
    (tmp_path / "data" / UNCHECKED_INDEX).write_text(index, encoding="utf-8")
    with pytest.raises(EffectMapError, match="do not belong together"):
        load_effect_map(None, {("npm", "demo")})


@pytest.mark.parametrize("name", ["map.jsonl", "map.jsonl.gz"])
def test_the_bytes_decide_whether_a_map_is_compressed(tmp_path, name):
    plain = FIXTURE.read_bytes()
    for payload in (plain, gzip.compress(plain)):
        (tmp_path / name).write_bytes(payload)
        loaded = load_effect_map(tmp_path / name, {FILES})
        assert set(loaded.versions(FILES)) == {"1.2.3", "1.10.0"}
        # Of the file as stored, so it can be compared with `sha256sum`.
        assert loaded.digest == f"sha256:{hashlib.sha256(payload).hexdigest()}"


@pytest.mark.parametrize("lines", [1, 3000], ids=["one line", "many lines"])
def test_a_small_archive_cannot_unpack_without_limit(tmp_path, monkeypatch, lines):
    monkeypatch.setattr("toolgraph.effects.effect_map.MAX_RECORD_BYTES", 100_000)
    monkeypatch.setattr("toolgraph.effects.effect_map.MAX_MAP_BYTES", 1_000_000)
    size = 30_000_000 // lines
    payload = gzip.compress((b" " * (size - 1) + b"\n") * lines)
    assert len(payload) < 100_000
    (tmp_path / "m.gz").write_bytes(payload)
    with pytest.raises(EffectMapError, match="size limit"):
        load_effect_map(tmp_path / "m.gz", {FILES})


@pytest.mark.parametrize("damage", ["cut", "changed", "not gzip after the magic"])
def test_a_damaged_archive_is_one_error(tmp_path, damage):
    payload = bytearray(gzip.compress(FIXTURE.read_bytes()))
    if damage == "cut":
        payload = payload[: len(payload) // 2]
    elif damage == "changed":
        payload[-6] ^= 0xFF
    else:
        payload = bytearray(b"\x1f\x8bnothing")
    (tmp_path / "m.gz").write_bytes(bytes(payload))
    with pytest.raises(EffectMapError, match="damaged gzip"):
        load_effect_map(tmp_path / "m.gz", {FILES})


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
