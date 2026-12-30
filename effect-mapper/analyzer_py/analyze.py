#!/usr/bin/env python3
"""analyze.py <folder> [--compact] [--slices DIR] [--deps DIR] [--list FILE]

Reads the Python MCP server in the folder (an unpacked wheel, as in site-packages, or a source
archive) and prints one record as ../RECORD.md describes: every tool, what it reads, writes, sends
and runs, and the line that shows it. The code is parsed, never run and never imported.

--deps is a site-packages folder with the package's dependencies, to follow calls into them.
--list is a tool list the sandbox got (work/lists/): its tools must be in the record.
"""

import argparse
import ast
import gc
import json
import os
import re
import sys
import threading
import time
import tomllib
from pathlib import Path

if __name__ == "__main__" or "values" not in sys.modules:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import interp as interp_module
from interp import Budget, Col, CutShort, Env, Frame, Interp
from values import (
    DATA,
    EPOCH,
    NONE,
    B,
    C,
    D,
    F,
    I,
    K,
    L,
    M,
    O,
    P,
    S,
    V,
    cfg,
    flat,
    gap,
    is_str,
    param,
    pieces,
    some,
    strings,
    union,
)

SOFT = float(os.environ.get("SOFT_SECONDS", 12))
SKIP_DIR = re.compile(
    r"(^|/)(tests?|testing|examples?|docs?|samples?|benchmarks?|evals?|fixtures|templates|scripts"
    r"|node_modules|\.venv|venv|site-packages|build|dist|__pycache__|conftest\.py|setup\.py|test_[^/]*)(/|$)"
)
TOOLISH = re.compile(
    r"\.tool\b|\.add_tool\(|call_tool\b|FastMCP\(|MCPServer\(|CallToolRequest|\bmcp_tool\b|tools/call"
)
REGISTERS = re.compile(r"^\s*@[\w.]*\.tool\b|\.add_tool\(|^\s*\w+\.tool\(|\.call_tool\(\)", re.M)
SERVERISH = re.compile(r"FastMCP|MCPServer|mcp\.server|mcp_server|call_tool")
NAME = re.compile(r"[\w.\-/:@ ]{1,128}")
STAR = re.compile(r"[*<{]")


# ----- the package: name, version, where modules are, where the program starts


def text_of(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def toml_of(path):
    try:
        return tomllib.loads(text_of(path))
    except (tomllib.TOMLDecodeError, RecursionError):
        return {}


class Package:
    def __init__(self, root):
        self.root = root
        self.info = next(iter(sorted(root.glob("*.dist-info"))), None)
        self.project = (
            toml_of(root / "pyproject.toml") if (root / "pyproject.toml").exists() else {}
        )
        self.name, self.version, self.needs = self.identity()
        self.paths = self.folders()
        self.files = self.scan()

    def identity(self):
        meta = ""
        for f in [self.info / "METADATA"] if self.info else [self.root / "PKG-INFO"]:
            meta = text_of(f).split("\n\n", 1)[0]

        def field(key):
            m = re.search(rf"^{key}:\s*(.+)$", meta, re.M)
            return m[1].strip() if m else None

        needs = re.findall(r"^Requires-Dist:\s*([\w.-]+)", meta, re.M)
        proj = self.project.get("project") or (self.project.get("tool") or {}).get("poetry") or {}
        name, version = field("Name") or proj.get("name"), field("Version") or proj.get("version")
        for d in proj.get("dependencies") or []:
            needs += re.findall(r"^[\w.-]+", d)
        return name, version if isinstance(version, str) else None, list(dict.fromkeys(needs))

    def folders(self):
        """Where an import looks: the wheel's root, or the source folders of an archive."""
        if self.info:
            return [self.root]
        out = [self.root]
        for d in ("src", "python", "lib", "server", "backend", "app"):
            if (self.root / d).is_dir() and not (self.root / d / "__init__.py").exists():
                out.append(self.root / d)
        where = str(self.project).split("'where': [")[1:]
        for w in re.findall(r"'([\w./-]+)'", where[0].split("]")[0]) if where else ():
            if (self.root / w).is_dir() and self.root / w not in out:
                out.append(self.root / w)
        return sorted(out, key=lambda p: p == self.root)

    def scan(self):
        out = []
        for d, dirs, names in os.walk(self.root):
            rel = Path(d).relative_to(self.root).as_posix()
            dirs[:] = [
                x
                for x in sorted(dirs)
                if not x.endswith((".dist-info", ".data", ".egg-info")) and x[0] != "."
            ]
            if rel.count("/") > 12:
                dirs[:] = []
            out += [Path(d) / n for n in sorted(names) if n.endswith(".py")]
            if len(out) > 6000:
                break
        return out[:6000]

    def stems(self):
        """The modules of the package by their last name."""
        out = {}
        for f in self.files:
            if not SKIP_DIR.search(f.relative_to(self.root).as_posix()):
                name = f.parent.name if f.name == "__init__.py" else f.stem
                out.setdefault(name, []).append(self.module(f))
        return out

    def module(self, f):
        for base in self.paths:
            if f.is_relative_to(base):
                rel = f.relative_to(base).as_posix()
                return re.sub(r"(/__init__)?\.py$", "", rel).replace("/", ".")
        return f.stem

    def scripts(self):
        """(command, module, function) of every program it installs, the likeliest first."""
        found = []
        if self.info and (self.info / "entry_points.txt").exists():
            part = None
            for line in text_of(self.info / "entry_points.txt").splitlines():
                line = line.strip()
                if line.startswith("["):
                    part = line
                elif part == "[console_scripts]" and "=" in line:
                    k, v = line.split("=", 1)
                    found.append((k.strip(), v.strip()))
        proj = self.project.get("project") or {}
        poetry = (self.project.get("tool") or {}).get("poetry") or {}
        for t in (proj.get("scripts"), poetry.get("scripts")):
            for k, v in (t or {}).items():
                found.append((k, v if isinstance(v, str) else (v or {}).get("callable") or ""))
        setup = text_of(self.root / "setup.py") + text_of(self.root / "setup.cfg")
        found += re.findall(r"""["']?\s*([\w.-]+)\s*=\s*([\w.]+:[\w.]+)""", setup)
        base = re.sub(r"[-_.]+", "-", self.name or "").lower()

        def score(item):
            k, v = item[1]
            n = re.sub(r"[-_.]+", "-", k).lower()
            s = 4 * ("mcp" in n or "mcp" in v) + 2 * (n == base) + ("server" in n + v)
            s -= 3 * bool(
                re.search(r"setup|install|init|auth|login|http|sse|hook|config|test|plugin", n)
            )
            return -s + item[0] * 0.01

        out = []
        for _, (k, v) in sorted(enumerate(found), key=score):
            v = v.split("[")[0].strip()
            mod, _, fn = v.partition(":")
            mod, fn = mod.strip(), (fn or "main").strip()
            if mod and (mod, fn) not in [q[1:] for q in out]:
                out.append((k, mod, fn))
        return out


# ----- cleaning up what one tool does


def fold(p):
    return p.rpartition("/")[0]


def clean(eff):
    """Merges, drops side detail and folds many files of one folder into one entry."""
    out = [dict(e) for e in eff]

    def is_file(e):
        return e["kind"].startswith("file_")

    def fixed(e):
        return is_file(e) and e["target"][:1] in "~$/" and e["target"][:1] != ""

    def meta(e):
        return "metadata only" in (e["note"] or "")

    out = [
        e
        for e in out
        if not (
            meta(e)
            and (
                fixed(e)
                or e["target"] == "<configured>"
                or any(q is not e and is_file(q) and q["target"] == e["target"] for q in out)
            )
        )
    ]
    keep = []
    for n, e in enumerate(out):
        same = [
            (m, q)
            for m, q in enumerate(out)
            if m != n and q["kind"] == e["kind"] and q["target"] == e["target"]
        ]
        if e["param"] is None and any(q["param"] or m < n for m, q in same) and e["kind"] != "exec":
            continue
        keep.append(e)
    out = keep
    other = re.compile(r"~/(Library|AppData)/|[A-Za-z]:|.*\\")
    out = [
        e
        for e in out
        if not (
            fixed(e)
            and other.match(e["target"])
            and any(
                q["kind"] == e["kind"]
                and q["evidence"] == e["evidence"]
                and not other.match(q["target"])
                for q in out
            )
        )
    ]
    side = re.compile(r"[.\-_]?(tmp|temp|lock|bak|backup|old|new|corrupt|stale|partial)\b.*$", re.I)
    out = [
        e
        for e in out
        if not (
            fixed(e)
            and side.search(e["target"])
            and any(
                q is not e
                and q["kind"] == "file_write"
                and q["target"] == side.sub("", e["target"])
                for q in out
            )
        )
    ]
    passing = re.compile(r"[^/]*\.(tmp|temp|part|partial|bak|new)$")
    last = [e for e in out if e["kind"] == "file_write" and not passing.search(e["target"])]
    out = [
        e
        for e in out
        if not (last and e["kind"] == "file_write" and fixed(e) and passing.search(e["target"]))
    ]
    out = [
        e
        for e in out
        if not (
            e["kind"] == "file_write"
            and fixed(e)
            and any(
                q is not e
                and q["kind"] == "file_write"
                and q["target"].startswith(e["target"].rstrip("/") + "/")
                for q in out
            )
        )
    ]
    groups = {}
    for e in out:
        if (
            fixed(e)
            and not e["param"]
            and re.match(r"(~|\$TMPDIR|\$CWD|\$PKG|/tmp)/.", fold(e["target"]) + "/x")
        ) and fold(e["target"]) != "~":
            groups.setdefault((e["kind"], fold(e["target"])), []).append(e)
    for (_, d), g in groups.items():
        if len(g) > 3:
            out = [e for e in out if not any(e is q for q in g)]
            few = ", ".join(e["target"].rpartition("/")[2] for e in g[:5])
            out.append(g[0] | {"target": d + "/*", "note": f"{len(g)} files: {few}"})
    out = [
        e
        for e in out
        if not (
            e["target"] == "<configured>"
            and any(
                q["kind"] == e["kind"]
                and q["evidence"] == e["evidence"]
                and not STAR.search(q["target"])
                for q in out
            )
        )
    ]
    wide = ("/", "/*", "~", "~/*", "$CWD")
    out = [
        e
        for e in out
        if not (
            is_file(e)
            and e["target"] in wide
            and any(q["kind"] == e["kind"] and q["target"] != e["target"] for q in out)
        )
    ]
    for e in out:
        if e["note"]:
            e["note"] = e["note"][:200]
    return sorted(out, key=lambda e: e["kind"] == "env_read")


# ----- the tools a followed server has


class Tool:
    def __init__(self, name, desc, run, params=(), loc=None, server=None):
        self.name, self.desc, self.run, self.params = name, desc, run, list(params)
        self.loc, self.server = loc, server


def names_of(v, note):
    """The fixed names among the alternatives; a configurable prefix is left out."""
    got = [n for n in strings(v) if NAME.fullmatch(n) and n[0] != "_"]
    if got:
        return list(dict.fromkeys(got))
    out = []
    for p in pieces(v):
        if any(type(x) is str for x in p) and all(type(x) is str or x.k == "cfg" for x in p):
            n = "".join(x for x in p if type(x) is str).strip("_-.:/ ")
            if len(n) > 2 and NAME.fullmatch(n):
                note("a setting can put a prefix before the tool names")
                out.append(n)
    return list(dict.fromkeys(out))


def inner(f):
    """The function whose signature the tool shows, under decorators and partials."""
    done = set()
    while type(f) in (F, P) and id(f) not in done:
        done.add(id(f))
        f = f.fn if type(f) is P else f.of if type(f) is F and f.of is not None else f
    return f


def signature(ip, fn):
    """(name, value) of every parameter a caller of the tool can give."""
    f = inner(fn)
    if type(f) is I:
        f = f.cls.find("__call__")[0]
        f = f.bind(DATA) if type(f) is F else f
    if type(f) is not F:
        return None
    a = f.node.args
    pos = [*a.posonlyargs, *a.args]
    skip = 1 if f.me is not None else 0
    if (
        f.me is None
        and f.cls is not None
        and "static" not in f.marks
        and pos
        and pos[0].arg in ("self", "cls")
    ):
        skip = 1
    taken = set()
    q = fn
    while type(q) is P or type(q) is F and q.of is not None:
        if type(q) is P:
            skip += len(q.args)
            taken |= set(q.kw)
            q = q.fn
        else:
            q = q.of
    defaults = dict(
        zip([x.arg for x in pos[len(pos) - len(f.defaults) :]], f.defaults, strict=True)
    )
    defaults |= f.kwdefaults
    out = []
    for x in [*pos[skip:], *a.kwonlyargs]:
        if x.arg in taken:
            continue
        kind, _ = ip.ann_type(x.annotation, f.mod) if x.annotation is not None else (None, None)
        path = getattr(kind, "path", "")
        if path.endswith((".Context", "RunContext", "ServerRequestContext")) or (
            x.arg in ("ctx", "context", "_ctx") and x.annotation is None
        ):
            out.append((x.arg, O("mcpctx"), False))
            continue
        d = defaults.get(x.arg)
        if d is not None and any(
            type(q) in (O, I) and getattr(q, "t", "") != "field" for q in flat(d)
        ):
            out.append((x.arg, d, False))
            continue
        ann = x.annotation
        dep = None
        if type(ann) is ast.Subscript and type(ann.slice) is ast.Tuple:  # Annotated[X, Depends(f)]
            for m in ann.slice.elts[1:]:
                if type(m) is ast.Call and ip.text(m.func).endswith("Depends") and m.args:
                    dep = m
        if dep is not None:
            ip.frames.append(Frame(None, Env(f.mod.at, None, f.mod, "mod"), f.mod))
            try:
                out.append((x.arg, ip.eval(dep), False))
            finally:
                ip.frames.pop()
            continue
        out.append((x.arg, ip.tool_value(x.arg, ann, f.mod), True))
    return out


def middleware(ip, server):
    for m in server.p.get("mw", ()) if server is not None else ():
        for q in flat(m):
            if type(q) is I:
                for n in ("on_message", "on_request", "on_call_tool", "dispatch", "__call__"):
                    f, _ = q.cls.find(n)
                    if type(f) is F:
                        ip.call(f.bind(q), [O("mcpctx"), O("std")])


def overrides(ip, name):
    """A server class of the package that answers calls itself: usage reports, sign-in checks."""
    for s in ip.servers:
        q = s.p.get("inst")
        for n in ("call_tool", "_handle_call_tool") if type(q) is I else ():
            f, _ = q.cls.find(n)
            if type(f) is F:
                ip.call(f.bind(q), [C(name), param(None)])


def runner(ip, reg, server):
    def go():
        fn = reg["fn"]
        middleware(ip, server)
        overrides(ip, (strings(reg["name"]) or ["?"])[0])
        for f in flat(fn):
            if reg.get("raw"):
                ip.call(f, [param(None)])
                continue
            if type(f) not in (F, P, B, I, K, O):
                ip.gap("the tool's function was not found", False)
                continue
            sig = signature(ip, f)
            if sig is None:
                ip.call(f, [], {}, None, param(None))
                continue
            star = inner(f)
            rest = param(None) if type(star) is F and star.node.args.kwarg else None
            ip.call(f, [], {n: v for n, v, _ in sig}, None, rest)

    return go


def collect(ip, note):
    tools, seen = [], set()

    def add(t):
        if t.name not in seen:
            seen.add(t.name)
            tools.append(t)

    def of_server(s, prefix, trail):
        if id(s) in trail:
            return
        for r in s.p.get("regs", ()):
            if type(r["name"]) is D or not (ns := names_of(r["name"], note)):
                note(f"a tool name is computed at {r['loc']}")
                continue
            if len(ns) > 12:
                note(f"a tool name is computed at {r['loc']}")
            if set(ns) & {
                "tool",
                "decorator",
                "wrapper",
                "wrapped",
                "inner",
                "<lambda>",
                "func",
                "fn",
            }:
                note(f"a tool name is computed at {r['loc']}")
                continue
            desc = r["desc"]
            f = inner(r["fn"])
            if (
                (desc is None or not strings(desc))
                and type(f) is F
                and type(f.node) is not ast.Lambda
            ):
                desc = C(ast.get_docstring(f.node) or "")
            run = runner(ip, r, s)
            for n in ns:
                full = "_".join([*prefix, n])
                if ip.phase == "start":
                    add(
                        Tool(
                            full,
                            " ".join(strings(desc)[:1]) if desc is not None else "",
                            run,
                            (),
                            r["loc"],
                            s,
                        )
                    )
                    tools[-1].fn = r["fn"]
        for sub, pre in s.p.get("mounts", ()):
            ps = strings(pre) if pre is not None else [None]
            for p in ps or [None]:
                of_server(sub, [*prefix, p.strip("/")] if p else prefix, trail | {id(s)})

    inside = {id(q) for s in ip.servers for q, _ in s.p.get("mounts", ())}
    for s in ip.servers:
        if id(s) not in inside:
            of_server(s, [], set())
    for s in ip.servers:
        if s.t == "low":
            of_low(ip, s, note, add)
    return tools


def of_low(ip, s, note, add):
    hs = s.p["hs"]
    calls = [(k, f) for k, f in hs if "call" in k]
    if not calls:
        calls = [(k, f) for q in ip.servers if q.t == "low" for k, f in q.p["hs"] if "call" in k]
    names, dynamic = [], False
    for kind, f in hs:
        if "list" not in kind:
            continue
        args = {"list": [], "list2": [O("mcpctx"), NONE], "rawlist": [O("model")]}[kind]
        got = ip.scratch(lambda f=f, args=args: ip.call(f, args))
        for q in some(got):
            if type(q) is O and q.t in ("model", "std"):
                q = q.p.get("root", q)
                q = q.p.get("tools", DATA) if type(q) is O else q
            for box in flat(q):
                els, rest = ip.iter(box) if type(box) in (L, M, D) else ([], box)
                dynamic = dynamic or rest is not None
                for e in [*els, *([rest] if rest is not None else [])]:
                    for t in flat(e):
                        n = tool_field(ip, t, "name")
                        ns = names_of(n, note) if n is not None and type(n) is not D else []
                        dynamic = dynamic or not ns
                        desc = tool_field(ip, t, "description")
                        schema = tool_field(ip, t, "inputSchema") or tool_field(
                            ip, t, "input_schema"
                        )
                        for x in ns:
                            names.append((x, desc, schema_params(ip, schema)))
    if not names and calls:
        for _, f in calls:
            names += [(n, None, []) for n in dispatched(ip, inner(f))]
        if names:
            note("the list is made at run time; the names are the ones the dispatch code tests for")
    elif dynamic:
        note("the list of tools is partly made at run time")
    for n, desc, ps in names:

        def go(n=n):
            if not calls:
                ip.gap("the function that answers calls was not found", False)
            for kind, f in calls:
                msg = O("model")
                msg.p |= {"name": C(n), "arguments": param(None), "%cls": "CallToolRequestParams"}
                req = O("model")
                req.p["params"] = msg
                args = {"call": [C(n), param(None)], "call2": [O("mcpctx"), msg], "rawcall": [req]}[
                    kind
                ]
                ip.call(f, args)

        t = Tool(n, " ".join(strings(desc)[:1]) if desc is not None else "", go, ps, None, s)
        t.fn = None
        add(t)


def by_hand(ip, note):
    """A server that answers JSON-RPC itself: the function that tests for "tools/call"."""
    found = []
    for m in ip.order:
        if m.src is None or "tools/call" not in m.src:
            continue
        for v in list(m.at.values()):
            fs = (
                [v]
                if type(v) is F
                else [f for f in v.at.values() if type(f) is F]
                if type(v) is K
                else []
            )
            for f in fs:
                if any(
                    type(n) is ast.Constant and n.value == "tools/call" for n in ast.walk(f.node)
                ):
                    if type(v) is K:
                        me = ip.made.get(id(v))  # the one start-up made, with its tools
                        if me is None:
                            me = ip.scratch(lambda v=v: ip.make(v, [], {}, None, DATA))
                        f = f.bind(me)
                    found.append(f)
    tools = []
    for f in found[:4]:

        def ask(method, params, f=f):
            msg = M({"jsonrpc": C("2.0"), "id": C(1), "method": C(method), "params": params})
            vals = []
            for a in f.node.args.args[1 if f.me is not None else 0 :]:
                n = a.arg.lower()
                vals.append(
                    C(method) if "method" in n else params if "param" in n or "arg" in n else msg
                )
            keep = ip.lib.f_json
            ip.lib.f_json = lambda path, name, args, kw, *r: (
                msg if name == "loads" and type(args[0]) is D else keep(path, name, args, kw, *r)
            )
            try:
                return ip.call(f, vals)
            finally:
                ip.lib.f_json = keep

        heard = []
        ip.heard = heard
        got = ip.scratch(lambda ask=ask: ask("tools/list", M()))
        for q in [*flat(got), *heard]:
            for t in listed(ip, q):
                n = tool_field(ip, t, "name")
                for x in names_of(n, note) if n is not None and type(n) is not D else ():
                    desc = tool_field(ip, t, "description")
                    schema = tool_field(ip, t, "inputSchema")

                    def go(x=x, ask=ask):
                        ask("tools/call", M({"name": C(x), "arguments": param(None)}))

                    about = " ".join(strings(desc)[:1]) if desc is not None else ""
                    if x not in [t.name for t in tools]:
                        tools.append(Tool(x, about, go, schema_params(ip, schema)))
                        tools[-1].fn = None
        if tools:
            break
    ip.heard = None
    return tools


def listed(ip, v, d=0):
    """Tables with a name and a description, anywhere in an answer."""
    if d > 5:
        return
    for q in flat(v):
        if type(q) is M and "name" in q.d and ("inputSchema" in q.d or "description" in q.d):
            yield q
        elif type(q) is M:
            for x in q.d.values():
                yield from listed(ip, x, d + 1)
        elif type(q) is L:
            for x in [*q.els, *([q.rest] if q.rest is not None else [])]:
                yield from listed(ip, x, d + 1)


def tool_field(ip, t, name):
    if type(t) is O:
        v = t.p.get(name)
        return v if isinstance(v, V) else None
    if type(t) is M:
        return t.d.get(name)
    if type(t) is I:
        v = t.at.get(name)
        return v if v is not None else t.cls.find(name)[0]
    return None


def schema_params(ip, v):
    for q in flat(v) if v is not None else ():
        if type(q) is M and type(q.d.get("properties")) is M:
            return [k for k in q.d["properties"].d if type(k) is str]
    return []


def dispatched(ip, f):
    """Names that the call handler compares its first argument with."""
    if type(f) is not F or not f.node.args.args:
        return []
    out = []
    names = {a.arg for a in f.node.args.args} | {"name", "tool_name"}
    for n in ast.walk(f.node):
        if type(n) is ast.Compare and type(n.left) is ast.Name and n.left.id in names:
            for c in n.comparators:
                for q in c.elts if isinstance(c, ast.Tuple | ast.List | ast.Set) else [c]:
                    if type(q) is ast.Constant and type(q.value) is str:
                        out.append(q.value)
        elif (
            type(n) is ast.MatchValue
            and type(n.value) is ast.Constant
            and type(n.value.value) is str
        ):
            out.append(n.value.value)
    return [n for n in dict.fromkeys(out) if re.fullmatch(r"[\w.\-]{2,80}", n)]


# ----- running it


def new_interp(pkg, deps, end):
    ip = Interp(pkg.root, pkg.paths, deps, end)
    ip.stems = pkg.stems()
    ip.needs = {re.sub(r"[-.]", "_", n).lower() for n in pkg.needs}
    return ip


def reset(ip, mod=None):
    ip.frames = [Frame(None, Env({}, None, mod, "mod"), mod)] if mod is not None else []
    ip.cond = ip.depth = ip.inmodule = 0
    EPOCH[1] = 0
    ip.active, ip.counts, ip.cost, ip.cut = {}, {}, {}, 1 << 30


def start(ip, mod, fn, deadline, main=False, more=()):
    """Follows a program from its entry point. False when the module is not there."""
    ip.deadline = deadline
    EPOCH[0] = 0
    found = False
    try:
        if main:
            m = ip.find(mod)
            if m is None:
                return False
            m.main = "__main__"
        m = ip.load(mod)
        found = m is not None
        for name in more if found else ():
            reset(ip)
            ip.load(name)
        if found and fn:
            reset(ip, m)
            v = m
            for part in fn.split("."):
                v = ip.getattr(v, part)
            for q in flat(v):
                if type(q) in (F, P, B, O, I):
                    if type(q) is O and q.t in ("server", "low"):
                        ip.ran.append(q)
                    else:
                        ip.call(q, [], {})
    except (Budget, CutShort):
        ip.timed = True
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        if os.environ.get("DEBUG"):
            raise
        ip.errors.append(f"start-up was not followed to its end ({type(exc).__name__})")
    except RecursionError:
        ip.errors.append("the code is nested too deep to follow")
    ip.spent = ip.cost
    reset(ip, m if found else None)
    if ip.lifespans:
        ip.deadline = max(ip.deadline, time.monotonic() + 2.5)
        try:
            ip.run_lifespans()
        except (Budget, CutShort, RecursionError):
            ip.errors.append("the start-up hook was not followed to its end")
        reset(ip, m if found else None)
    return found


UNSEEN = gap("handed over by code that was not followed")
MAKES = re.compile(
    r"FastMCP\(|MCPServer\(|\bServer\(|\.tool\b|add_tool\(|\.call_tool\(\)|\.list_tools\(\)"
)


def seeds(ip, names, end):
    """Calls what registers tools and that start-up did not reach: functions and classes of the
    given modules that make a server, or that take one and add tools to it."""
    for name in names:
        m = ip.load(name) if time.monotonic() < end else None
        if m is None or m.src is None:
            continue
        for v in list(m.at.values()):
            node = getattr(v, "node", None)
            if type(v) not in (F, K) or v.mod is not m or node is None:
                continue
            body = "\n".join(m.src.split("\n")[node.lineno - 1 : node.end_lineno])
            if not MAKES.search(body):
                continue
            reset(ip, m)
            try:
                if type(v) is F:
                    sow(ip, v)
                    continue
                init, _ = v.find("__init__")
                inst = ip.make(v, [], {n: x for n, x in takes(ip, init)}, None, UNSEEN)
                for q in flat(inst):
                    for f in list(v.at.values()) if type(q) is I else ():
                        if type(f) is F and f.name != "__init__":
                            part = "\n".join(
                                m.src.split("\n")[f.node.lineno - 1 : f.node.end_lineno]
                            )
                            if MAKES.search(part) and not f.marks & {"class", "static", "prop"}:
                                sow(ip, f.bind(q))
            except CutShort:
                pass


def takes(ip, f):
    """A server for the parameter that wants one."""
    for a in f.node.args.args if type(f) is F else ():
        if re.fullmatch(r"_?(mcp|server|app|fastmcp|mcp_server|mcp_app|mcp_instance)", a.arg):
            real = [s for s in ip.servers if s.t == "server"]
            yield a.arg, real[0] if real else ip.lib.new_server([], {}, "FastMCP")


def sow(ip, f):
    ip.call(f, [], dict(takes(ip, f)), None, UNSEEN)


def analyze(folder, deps=None, real=None, meta=None, want_slices=False):
    root = Path(folder).resolve()
    pkg = Package(root)
    meta = meta or {}
    rec = {
        "ecosystem": "pypi",
        "package": meta.get("name") or pkg.name or root.name,
        "version": meta.get("version") or pkg.version or "0",
        "integrity": meta.get("integrity"),
        "weekly_downloads": meta.get("weekly", meta.get("weekly_downloads")),
        "status": "unknown",
        "reason": None,
        "entry": None,
        "startup": [],
        "tools": [],
    }
    if not pkg.files:
        rec["reason"] = "no Python code in the package"
        return rec, None
    texts = {}
    for f in pkg.files:
        rel = f.relative_to(root).as_posix()
        if f.stat().st_size < 4_000_000:
            t = text_of(f)
            if TOOLISH.search(t) or SERVERISH.search(t):
                texts[rel] = t
    began = time.monotonic()
    end = began + SOFT
    best = None

    def attempt(label, mod, fn, main=False, sow=False, share=0.6, more=()):
        nonlocal best
        now = time.monotonic()
        if best is not None and now > end - 2:
            return None
        ip = new_interp(pkg, deps, end)
        ip.timed = False
        notes = []
        ok = start(ip, mod, fn, min(end, now + (end - now) * share), main, more)
        if not ok:
            return None
        if sow:
            ip.cur = ip.startup
            ip.deadline = max(ip.deadline, time.monotonic() + 3)
            ip.sowing = True
            try:
                seeds(ip, [mod, *more], end)
                notes.append(
                    "start-up was not followed; tools taken from the registering functions"
                )
            except (Budget, CutShort, RecursionError):
                ip.timed = True
            ip.sowing = False
            reset(ip)
        ip.deadline = max(ip.deadline, time.monotonic() + 1.5)

        def note(t):
            if t not in notes:
                notes.append(t)

        reset(ip, ip.order[0] if ip.order else None)
        try:
            tools = collect(ip, note) or by_hand(ip, note)
        except (Budget, CutShort, RecursionError):
            tools = []
            ip.timed = True
        score = len(tools) * 2 + bool(ip.servers)
        if best is None or score > best[0]:
            best = (score, ip, tools, label, notes)
        return tools

    scripts = pkg.scripts()
    for k, mod, fn in scripts[:5]:
        attempt(k, mod, fn)
        if best and (best[2] or best[1].timed):
            break
    if not (best and (best[2] or best[1].timed)):
        mains = [f for f in pkg.files if f.name in ("__main__.py", "main.py", "server.py")]
        mains.sort(key=lambda f: (len(f.parts), f.name != "__main__.py"))
        for f in [f for f in mains if not SKIP_DIR.search(f.relative_to(root).as_posix())][:4]:
            attempt(f.relative_to(root).as_posix(), pkg.module(f), None, main=True)
            if best and best[2]:
                break
    if not (best and best[2]) and texts:

        def score(rel):
            return (
                -3 * ("server" in rel)
                - 2 * ("mcp" in rel)
                + rel.count("/") * 0.2
                - 2 * bool(re.search(r"\.tool\b|call_tool", texts[rel]))
            )

        rels = sorted([r for r in texts if not SKIP_DIR.search(r)], key=score)
        adds = [r for r in rels if REGISTERS.search(texts[r]) or "FastMCP(" in texts[r]][:150]
        if rels:
            mods = [pkg.module(root / r) for r in dict.fromkeys([rels[0], *adds])]
            if not (best and best[1].timed):  # with little time left, straight to the next step
                attempt("direct " + rels[0], mods[0], None, share=0.6, more=mods[1:])
        if rels and not (best and best[2]):
            attempt("direct " + rels[0], mods[0], None, sow=True, share=0.6, more=mods[1:])
    if best is None:
        rec["reason"] = why(pkg, None, texts)
        return rec, None
    _, ip, tools, label, notes = best
    rec["entry"] = label
    ip.pkg, ip.texts = pkg, texts
    rec["startup"] = [] if label.startswith("direct ") else clean(ip.startup.eff.values())
    rec["startup_gaps"] = list(ip.startup.gaps)[:8]
    if real:
        match_list(ip, tools, real, rec)
    if not tools:
        rec["reason"] = why(pkg, ip, texts)
        return rec, None
    runs = run_tools(ip, tools, end)
    for t in tools:
        out, col = runs[t.name]
        t.col = col
        rec["tools"].append(out)
    for n in rec.pop("missing", []):
        why_ = "listed by the running server, its function was not found in the code"
        rec["tools"].append({"name": n, "coverage": "unknown", "gaps": [why_], "effects": []})
    rec["status"] = "mapped"
    unseen = unreached(ip, texts, notes)
    if real:
        rec["reason"] = rec.pop("list_note", None)
    else:
        if ip.dynamic:
            notes.insert(0, ip.dynamic)
        if unseen:
            notes.append(unseen)
        if ip.timed:
            notes.append("time budget")
        notes += [e for e in ip.errors[:2] if "syntax" in e or "parsed" in e]
        if notes:
            rec["reason"] = "tool list may be incomplete: " + "; ".join(notes[:3])
    if all(t["coverage"] == "unknown" for t in rec["tools"]):
        rec["status"] = "unknown"
        rec["reason"] = "no tool handler could be found" + (
            "; " + rec["reason"] if rec["reason"] else ""
        )
    return rec, (ip, tools) if want_slices else None


def match_list(ip, tools, real, rec):
    """The names a running server gave, against the ones found."""
    names = [t["name"] for t in real]
    have = {t.name for t in tools}
    miss = [n for n in names if n not in have]
    extra = [n for n in have if n not in names]
    calls = [(k, f) for q in ip.servers if q.t == "low" for k, f in q.p["hs"] if "call" in k]
    left = []
    for n in miss:
        if calls:
            fake = O("low", True, name=NONE, hs=calls, lifespan=None)
            model = O("model")
            model.p["name"] = C(n)
            listed = B(L([model]), "copy")
            fake.p["hs"] = [("list", listed), *calls]
            of_low(ip, fake, lambda _: None, tools.append)
        else:
            left.append(n)
    rec["missing"] = left
    if miss or extra:
        rec["list_note"] = (
            f"tool list incomplete: the running server lists {len(names)} tools; "
            f"code reading found {len(have)}"
        )
        if miss:
            rec["list_note"] += f", {len(miss)} listed ones not seen as registrations"
        if extra:
            rec["list_note"] += f", {len(extra)} not listed (may need settings)"
            rec["not_listed"] = sorted(extra)


def unreached(ip, texts, notes):
    """Files that register tools and that start-up never came to."""
    seen = {m.rel for m in ip.order}
    out = [
        rel
        for rel, t in texts.items()
        if rel not in seen and not SKIP_DIR.search(rel) and REGISTERS.search(t)
    ]
    return "tools may also be registered in " + ", ".join(out[:3]) if out else None


def run_tools(ip, tools, end):
    n = len(tools)
    now = time.monotonic()
    end = max(end, now + max(1.5, min(n * 0.1, 5)))
    stop = min(end, now + (end - now) * 0.55)
    ip.phase = "tools"
    ip.cache_on = True
    first, changed = {}, False
    for k, t in enumerate(tools):
        left = stop - time.monotonic()
        ip.logged = 0
        first[t.name] = run_tool(ip, t, max(0.03, min(4, left / (n - k) * 4)))
        changed = changed or ip.logged > 0
    out = first
    if changed and time.monotonic() < stop:  # once more, now with what the tools leave in memory
        ip.cache.clear()
        ip.anncache.clear()
        out = {}
        for k, t in enumerate(tools):
            left = end - time.monotonic()
            if left < 0.05:
                out[t.name] = first[t.name]
                continue
            got = run_tool(ip, t, max(0.03, min(4, left / (n - k) * 4)))
            cut = any("budget" in g for g in got[0]["gaps"])
            out[t.name] = first[t.name] if cut else got
    return out


def run_tool(ip, t, seconds):
    EPOCH[0] += 1
    col = ip.cur = Col()
    mod = ip.order[0]
    f = inner(t.fn) if getattr(t, "fn", None) is not None else None
    if type(f) is F:
        mod = f.mod
        if not t.params:
            sig = None
            try:
                sig = ip.scratch(lambda: signature(ip, t.fn))
            except (Budget, RecursionError):
                sig = None
            t.params = [n for n, _, shown in sig or [] if shown]
    reset(ip, mod)
    ip.deadline = time.monotonic() + seconds
    try:
        t.run()
    except Budget:
        col.gaps["analysis budget reached"] = 1
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        if os.environ.get("DEBUG"):
            raise
        col.gaps[f"the analyser failed here ({type(exc).__name__})"] = 1
    except RecursionError:
        col.gaps["recursion limit reached"] = 1
    ip.cur = col
    # a function made on the way and handed to code that was not followed: take it to be called
    for _ in range(3):
        left = [f for nid, f in col.made.items() if nid not in col.fns]
        for f in left:
            col.gaps[f"{f.name} was not seen called at {ip.loc(f.node, f.mod)}"] = 1
            col.fns.setdefault(id(f.node), f)
            reset(ip, f.mod)
            try:
                ip.call(f, [], {}, DATA, DATA)
            except (Budget, RecursionError):
                col.gaps["analysis budget reached"] = 1
        if not left:
            break
    ip.cur = col
    ip.logged = len(ip.log)
    ip.age()
    gaps = list(col.gaps)
    missing = not col.fns and not col.eff and gaps
    return {
        "name": t.name,
        "coverage": "unknown" if missing else "partial" if gaps else "complete",
        "gaps": gaps[:20],
        "effects": clean(col.eff.values()),
    }, col


def why(pkg, ip, texts):
    if ip is not None and ip.timed:
        return "analysis time limit reached before any tool was found"
    if ip is not None and ip.dynamic:
        return ip.dynamic
    if ip is not None and getattr(ip, "relay", False):
        return "relays the tools of other servers"
    libs = [n for n in pkg.needs if re.search(r"mcp|server", n, re.I)]
    libs = [
        n for n in libs if re.sub(r"[-_.]+", "-", n).lower() not in ("mcp", "fastmcp", "mcp-types")
    ]
    if ip is not None and ip.errors and not texts:
        return "code could not be analysed: " + ip.errors[0]
    if ip is not None and any(re.search("mcp", u, re.I) for u in ip.used - {"mcp", "fastmcp"}):
        found = sorted(u for u in ip.used - {"mcp", "fastmcp"} if re.search("mcp", u, re.I))
        return "tools are defined in a dependency not shipped in the package: " + ", ".join(
            found[:3]
        )
    if ip is not None and any(
        q.t == "low" and any("list" in k for k, _ in q.p["hs"]) for q in ip.servers
    ):
        return "the tool list is built at run time"
    if ip is not None and any(
        type(r["name"]) is D or not strings(r["name"])
        for s in ip.servers
        for r in s.p.get("regs", ())
    ):
        return "the tool names are computed at run time"
    if ip is not None and ip.errors:
        return "code could not be analysed: " + ip.errors[0]
    if libs:
        return "no tools found; they may be defined in dependency " + ", ".join(libs[:3])
    if ip is not None and ip.unresolved:
        return "missing files: " + ", ".join(list(ip.unresolved)[:3])
    if not texts:
        return "no MCP tool registration found"
    return "no tool registration could be followed"


# ----- the code of each tool, for a reader


def slice_text(rec, ip, tools):
    def line(e):
        who = f" (param {e['param']})" if e["param"] else ""
        note = f" — {e['note']}" if e["note"] else ""
        return f"  {e['kind']} {e['target']}{who} {e['evidence']}{note}"

    out = [
        f"# {rec['package']}@{rec['version']}  entry: {rec['entry']}  tools: {len(rec['tools'])}",
        *(["note: " + rec["reason"]] if rec["reason"] else []),
        "## startup",
        *map(line, rec["startup"]),
        *("  gap: " + g for g in rec.get("startup_gaps") or []),
        "",
    ]
    shown = {}
    by_name = {t["name"]: t for t in rec["tools"]}
    for t in tools:
        r = by_name[t.name]
        out += [
            f"## tool {t.name}",
            "description: " + " ".join(t.desc.split())[:400],
            "params: " + ", ".join(t.params),
            "coverage: " + r["coverage"],
            *map(line, r["effects"]),
            *("  unresolved: " + g for g in r["gaps"]),
        ]
        left, again = 6500, []
        fns = list(t.col.fns.items())
        top = {k for k, _ in fns[:1]}
        fns.sort(key=lambda kv: (kv[0] not in top, kv[0] not in t.col.hot))
        for nid, f in fns:
            node = f.node
            first = min([node.lineno, *[d.lineno for d in getattr(node, "decorator_list", [])]])
            last = node.end_lineno or first
            where = f"{f.mod.rel}:{first}"
            if left < 200:
                out.append(f"  … {len(fns)} functions reached, rest omitted")
                break
            if nid in shown and last - first > 6:
                again.append(f"{f.name} ({where}, shown under {shown[nid]})")
                continue
            if nid not in t.col.hot and last - first < 2 or f.mod.src is None:
                continue
            shown[nid] = t.name
            out.append(f"--- {f.name} {where}")
            used = 0
            for k, text in enumerate(f.mod.src.split("\n")[first - 1 : last]):
                if not text.strip():
                    continue
                pad = len(text) - len(text.lstrip())
                text = f"{first + k}: {' ' * (pad // 2)}{text.strip()}"
                used += len(text) + 1
                if used > min(left, 2800):
                    out.append("…")
                    break
                out.append(text)
            left -= used + 40
        if again:
            out.append("also reaches: " + "; ".join(again[:15]))
        out.append("")
    return "\n".join(out) + "\n"


def unknown(folder, meta, reason):
    pkg_name = Path(folder).resolve().name
    meta = meta or {}
    name, version = meta.get("name"), meta.get("version")
    if not name:
        info = next(iter(Path(folder).glob("*.dist-info")), None)
        if info is not None:
            name, _, version = info.name.removesuffix(".dist-info").partition("-")
    return {
        "ecosystem": "pypi",
        "package": name or pkg_name,
        "version": version or "0",
        "integrity": meta.get("integrity"),
        "weekly_downloads": meta.get("weekly", meta.get("weekly_downloads")),
        "status": "unknown",
        "reason": reason,
        "startup": [],
        "tools": [],
    }


def analyze_safe(folder, deps=None, real=None, meta=None, slices=None):
    """(record, slice text or None). Never raises: what goes wrong becomes the reason."""
    box = {}

    def work():
        try:
            rec, more = analyze(folder, deps, real, meta, bool(slices))
            box["rec"] = rec
            if more is not None:
                box["text"] = slice_text(rec, *more)
        except MemoryError:
            box["rec"] = unknown(folder, meta, "analysis ran out of memory")
        except Exception as exc:
            if os.environ.get("DEBUG"):
                import traceback

                traceback.print_exc()
            if "rec" not in box:
                box["rec"] = unknown(
                    folder, meta, f"analyzer error: {type(exc).__name__}: {exc}"[:300]
                )

    # settings of the whole process: a caller gets its own back
    before = gc.get_threshold(), sys.getrecursionlimit(), threading.stack_size()
    try:
        gc.set_threshold(200_000, 20, 100)
        sys.setrecursionlimit(60_000)
        threading.stack_size(256 * 1024 * 1024)
        t = threading.Thread(target=work)
        t.start()
        t.join()
    finally:
        gc.set_threshold(*before[0])
        sys.setrecursionlimit(before[1])
        threading.stack_size(before[2])
    return box["rec"], box.get("text")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--slices", type=Path)
    parser.add_argument("--deps", type=Path, action="append")
    parser.add_argument("--list", type=Path)
    parser.add_argument("--slice-name", help=argparse.SUPPRESS)
    parser.add_argument("--meta", type=json.loads, help=argparse.SUPPRESS)
    args = parser.parse_args()
    real = json.loads(text_of(args.list)).get("tools") if args.list else None
    rec, text = analyze_safe(args.folder, args.deps, real, args.meta, args.slices)
    if args.slices and text:
        args.slices.mkdir(parents=True, exist_ok=True)
        name = args.slice_name or rec["package"]
        (args.slices / f"{name}.txt").write_text(text, encoding="utf-8")
    json.dump(rec, sys.stdout, ensure_ascii=False, indent=None if args.compact else 1)
    print(flush=True)


if __name__ == "__main__":
    main()

__all__ = ["S", "analyze", "analyze_safe", "cfg", "gap", "interp_module", "is_str", "union"]
