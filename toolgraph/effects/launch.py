"""Which published package a ``servers.yaml`` entry runs, read from its command line.

Nothing is executed or fetched. A form this module does not know in full is not
guessed at: an option such as ``--registry`` or ``--with`` can change which code
runs, so one that is not on the short list of harmless options makes the whole
entry unreadable. Messages never quote the entry, which may hold secrets.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath, PureWindowsPath

from toolgraph.models import ServerSpec

# npm lets a scope start with an underscore, and an unscoped name not.
NPM_NAME = re.compile(r"(?:@[a-z0-9_~-][a-z0-9._~-]*/)?[a-zA-Z0-9~-][a-zA-Z0-9._~-]*")
PYPI_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
# One exact release. A tag (`latest`) or a range (`^1.2`, `1`) names whatever
# the registry serves on the day the server starts.
_NPM_EXACT = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
_PYPI_EXACT = re.compile(r"\d[0-9A-Za-z.+!]*")
_MAX_PACKAGE_JSON_BYTES = 1_000_000

# Variables that can make the same command line load other code.
_CODE_ENV = re.compile(
    r"(?i)(npm_config_|bun_config_|uv_|pip_|pipx_|node_options$|node_path$|pythonpath$"
    r"|pythonstartup$|pythonhome$|ld_|dyld_)"
)


@dataclass(frozen=True)
class Launch:
    """The package an entry runs, or ``reason`` why none could be read."""

    ecosystem: str | None = None  # "npm" | "pypi"
    package: str | None = None
    version: str | None = None  # one exact version, else None
    # Why the running code may differ from the published package even when the
    # version matches. Set, the server is never fully known.
    caveat: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class _Runner:
    ecosystem: str
    flags: frozenset[str] = frozenset()  # harmless options without a value
    valued: frozenset[str] = frozenset()  # harmless options with one value
    package_options: frozenset[str] = frozenset()  # options that name the package


_NPX = _Runner(
    "npm",
    frozenset({"-y", "--yes", "-q", "--quiet", "--prefer-offline", "--prefer-online", "--"}),
    package_options=frozenset({"-p", "--package"}),
)
_BUNX = _Runner("npm", frozenset({"--bun", "--silent"}), package_options=frozenset({"-p"}))
_DLX = _Runner("npm", frozenset({"-q", "--quiet", "--silent"}))
_UVX = _Runner(
    "pypi",
    frozenset(
        {"-q", "--quiet", "--isolated", "--no-cache", "-n", "--offline", "--refresh"}
        | {"--no-progress", "--native-tls", "--no-config"}
    ),
    frozenset({"-p", "--python"}),
    frozenset({"--from"}),
)
_PIPX = _Runner(
    "pypi", frozenset({"-q", "--quiet", "--no-cache"}), package_options=frozenset({"--spec"})
)

# The words that start a runner, longest first.
_RUNNERS: tuple[tuple[tuple[str, ...], _Runner], ...] = (
    (("uv", "tool", "run"), _UVX),
    (("npm", "exec"), _NPX),
    (("npm", "x"), _NPX),
    (("pnpm", "dlx"), _DLX),
    (("yarn", "dlx"), _DLX),
    (("bun", "x"), _BUNX),
    (("pipx", "run"), _PIPX),
    (("npx",), _NPX),
    (("bunx",), _BUNX),
    (("uvx",), _UVX),
)
_NODE_FLAGS = frozenset({"--no-warnings", "--enable-source-maps", "--no-deprecation"})

NOT_STDIO = "a remote server; the package it runs is not visible from here"
NOT_A_RUNNER = "the command does not name a published package in a form this command reads"
UNKNOWN_OPTION = "an option before the package name is not one this command knows"
NOT_A_REGISTRY_NAME = "the package is not a plain registry name (a path, URL, alias or repository)"
NO_PACKAGE = "no package name after the runner"
CAVEAT_ENV = "an environment variable in servers.yaml can change which code runs"
CAVEAT_COMMAND = "the entry runs a command whose name differs from the package"
CAVEAT_EXTRAS = "the entry asks for package extras"
CAVEAT_ENTRY = "the script started is not one the installed package declares"


def program_name(command: str) -> str:
    """The bare lower-case program name of a command path."""
    name = PureWindowsPath(PurePosixPath(command).name).name.lower()
    return re.sub(r"\.(cmd|exe|bat|ps1)$", "", name)


def normalize_package(ecosystem: str, name: str) -> str:
    """The registry's own spelling, so two spellings of one PyPI name compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "pypi" else name


def _split_spec(ecosystem: str, spec: str) -> Launch:
    caveat = None
    if ecosystem == "npm":
        at = spec.find("@", 1)
        name, version = (spec, "") if at == -1 else (spec[:at], spec[at + 1 :])
        known, exact = NPM_NAME.fullmatch(name), _NPM_EXACT.fullmatch(version)
        if ":" in version or "/" in version:
            known = None  # `alias@npm:other@1`, a git URL
    else:
        name, separator, version = re.fullmatch(r"([^@=<>!~]*)(@|===?)?(.*)", spec, re.S).groups()
        name = name.strip()
        if extras := re.fullmatch(r"(.*?)\[[^\]]*\]", name):
            name, caveat = extras.group(1), CAVEAT_EXTRAS
        known = PYPI_NAME.fullmatch(name)
        exact = _PYPI_EXACT.fullmatch(version.strip()) if separator else None
        version = version.strip()
        if ":" in version or "/" in version:
            known = None  # `pkg @ https://…`
    if not known:
        return Launch(reason=NOT_A_REGISTRY_NAME)
    return Launch(ecosystem, normalize_package(ecosystem, name), version if exact else None, caveat)


def _read_runner(runner: _Runner, args: list[str]) -> Launch:
    packages: list[str] = []
    index = 0
    while index < len(args) and args[index].startswith("-"):
        option, equals, value = args[index].partition("=")
        index += 1
        if not equals and option in runner.flags:
            continue
        if option not in runner.valued and option not in runner.package_options:
            return Launch(reason=UNKNOWN_OPTION)
        if not equals:
            if index >= len(args):
                return Launch(reason=NO_PACKAGE)
            value = args[index]
            index += 1
        if option in runner.package_options:
            packages.append(value)
    if len(packages) > 1:
        return Launch(reason=UNKNOWN_OPTION)
    if index >= len(args):
        return Launch(reason=NO_PACKAGE)
    if not packages:
        return _split_spec(runner.ecosystem, args[index])
    launch = _split_spec(runner.ecosystem, packages[0])
    if launch.package is None:
        return launch
    # A package can hold several commands; only the one named after it is the
    # one a map entry is about.
    own_name = launch.package.rpartition("/")[2]
    if normalize_package(runner.ecosystem, args[index]) != own_name:
        return replace(launch, caveat=launch.caveat or CAVEAT_COMMAND)
    return launch


def _declared_scripts(package_json: dict) -> set[str]:
    declared = package_json.get("bin")
    values = list(declared.values()) if isinstance(declared, dict) else [declared]
    values.append(package_json.get("main"))
    return {str(PurePosixPath(v)) for v in values if isinstance(v, str)}


def _read_node(args: list[str], cwd: str | None) -> Launch:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        if args[index] not in _NODE_FLAGS:
            return Launch(reason=UNKNOWN_OPTION)
        index += 1
    if index >= len(args):
        return Launch(reason=NOT_A_RUNNER)
    parts = args[index].replace("\\", "/").split("/")
    if "node_modules" not in parts:
        return Launch(reason=NOT_A_RUNNER)
    at = len(parts) - 1 - parts[::-1].index("node_modules")
    size = 2 if parts[at + 1 : at + 2] and parts[at + 1].startswith("@") else 1
    name = "/".join(parts[at + 1 : at + 1 + size])
    script = str(PurePosixPath(*parts[at + 1 + size :])) if parts[at + 1 + size :] else ""
    if not NPM_NAME.fullmatch(name) or not script:
        return Launch(reason=NOT_A_RUNNER)
    launch = Launch("npm", name)
    folder = Path("/".join(parts[: at + 1 + size]))
    if not folder.is_absolute():
        if cwd is None:
            return launch
        folder = Path(cwd) / folder
    # The installed copy says its own version; nothing is run to learn it.
    try:
        with (folder / "package.json").open("rb") as handle:
            raw = handle.read(_MAX_PACKAGE_JSON_BYTES + 1)
        installed = json.loads(raw) if len(raw) <= _MAX_PACKAGE_JSON_BYTES else None
    except (OSError, ValueError, RecursionError):
        return launch
    if not isinstance(installed, dict) or installed.get("name") != name:
        return launch
    version = installed.get("version")
    if not isinstance(version, str) or not _NPM_EXACT.fullmatch(version):
        return launch
    caveat = None if script in _declared_scripts(installed) else CAVEAT_ENTRY
    return Launch("npm", name, version, caveat)


def read_launch(spec: ServerSpec) -> Launch:
    """The package *spec* runs, with an exact version only where one is certain."""
    if spec.transport != "stdio":
        return Launch(reason=NOT_STDIO)
    if not spec.command:
        return Launch(reason=NOT_A_RUNNER)
    # Some servers.yaml files hold the whole line in ``command``; splitting it
    # would be a guess about quoting, so it stays unread.
    words = [program_name(spec.command), *spec.args]
    if words[0] == "cmd" and len(words) > 2 and words[1].lower() == "/c":
        words = [program_name(words[2]), *words[3:]]
    if words[0] == "node":
        launch = _read_node(words[1:], spec.cwd)
    else:
        launch = Launch(reason=NOT_A_RUNNER)
        for start, runner in _RUNNERS:
            if tuple(words[: len(start)]) == start:
                launch = _read_runner(runner, words[len(start) :])
                break
    if launch.package is not None and any(_CODE_ENV.match(name) for name in spec.env):
        return replace(launch, caveat=launch.caveat or CAVEAT_ENV)
    return launch


def pin_hint(launch: Launch, version: str) -> str:
    """The package argument that pins *version*."""
    separator = "@" if launch.ecosystem == "npm" else "=="
    return f"{launch.package}{separator}{version}"
