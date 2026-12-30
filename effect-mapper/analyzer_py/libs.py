"""What a call into a library does: files, network, databases, programs, settings.

``Libs.call`` takes a dotted name (``requests.get``), ``Libs.method`` a method of an object that a
library made. A call that no table knows becomes a gap that names it.
"""

import ast
import json
import re
import tomllib

import aws_table
import tables as T
import targets
from services import Services
from values import (
    DATA,
    FALSE,
    NONE,
    TRUE,
    B,
    C,
    D,
    F,
    I,
    K,
    L,
    M,
    N,
    O,
    P,
    S,
    U,
    V,
    X,
    cfg,
    concat,
    const,
    derive,
    flat,
    gap,
    is_str,
    mk,
    param,
    pieces,
    some,
    strings,
    taint,
    union,
)

SERVER = re.compile(r"(mcp|fastmcp)\b.*\.(FastMCP|MCPServer|FastMCPProxy)$")
LOWSERVER = re.compile(r"mcp\.server\b.*\.Server$")
STRFN = {
    "lower",
    "upper",
    "strip",
    "lstrip",
    "rstrip",
    "title",
    "capitalize",
    "casefold",
    "swapcase",
    "replace",
    "removeprefix",
    "removesuffix",
    "zfill",
    "ljust",
    "rjust",
    "center",
    "expandtabs",
}
WHOLE = {
    "startswith",
    "endswith",
    "isdigit",
    "isupper",
    "islower",
    "isalnum",
    "isspace",
    "isalpha",
    "isidentifier",
    "count",
    "find",
    "encode",
}
CONSTS = {
    "sys.executable": C("python"),
    "sys.platform": DATA,
    "sys.argv": None,
    "os.name": DATA,
    "os.sep": C("/"),
    "os.path.sep": C("/"),
    "os.pathsep": C(":"),
    "os.linesep": C("\n"),
    "os.devnull": C("/dev/null"),
    "os.curdir": C("."),
    "typing.TYPE_CHECKING": FALSE,
    "typing_extensions.TYPE_CHECKING": FALSE,
    "string.ascii_letters": C("abc"),
    "tempfile.tempdir": C("$TMPDIR"),
}
TASKS = {
    "asyncio.run",
    "asyncio.create_task",
    "asyncio.ensure_future",
    "asyncio.wait_for",
    "asyncio.shield",
    "asyncio.run_coroutine_threadsafe",
    "trio.run_sync",
    "nest_asyncio.run",
    "typing.cast",
    "copy.copy",
    "copy.deepcopy",
    "asgiref.sync.async_to_sync",
    "asgiref.sync.sync_to_async",
    "inspect.unwrap",
    "contextlib.closing",
    "contextlib.aclosing",
    "contextlib.nullcontext",
    "anyio.wait_all_tasks_blocked",
    "asyncstdlib.scoped_iter",
}
RUNNERS = {  # name: where the function is among the arguments
    "asyncio.to_thread": 0,
    "anyio.run": 0,
    "anyio.to_thread.run_sync": 0,
    "trio.run": 0,
    "anyio.from_thread.run": 0,
    "anyio.from_thread.run_sync": 0,
    "trio.to_thread.run_sync": 0,
    "starlette.concurrency.run_in_threadpool": 0,
    "fastapi.concurrency.run_in_threadpool": 0,
    "contextvars.copy_context.run": 0,
    "atexit.register": 0,
    "signal.signal": 1,
    "click.testing.CliRunner.invoke": 0,
    "typer.run": 0,
}
OBJMETHODS = {
    "start_soon": 0,
    "start": 0,
    "create_task": 0,
    "submit": 0,
    "run_in_executor": 1,
    "run_sync": 0,
    "call_soon": 0,
    "call_later": 1,
    "call_soon_threadsafe": 0,
    "run": 0,
    "add_job": 0,
    "add_task": 0,
    "run_in_threadpool": 0,
    "apply_async": 0,
    "apply": 0,
    "spawn": 0,
}


def rel(path):
    return path[5:] if path.startswith("$PKG/") else None


class Libs(Services):
    """Dispatch, the built-ins and the standard library; the services are in ``services.py``."""

    def __init__(self, interp):
        self.i = interp
        self.roots = None

    # ----- small things

    def known_roots(self):
        if self.roots is None:
            self.roots = T.STDLIB | T.PURE | T.HTTP | T.SQLDB | set(T.NOSQL) | set(T.SDK)
            self.roots |= {
                "mcp",
                "fastmcp",
                "pandas",
                "docx",
                "pptx",
                "git",
                "playwright",
                "boto3",
                "google",
            }
        return self.roots

    def arg(self, args, kw, i, *names):
        for n in names:
            if n in kw:
                return kw[n]
        return args[i] if i is not None and i < len(args) else None

    def key(self, k):
        return C(k) if not isinstance(k, tuple) else self.i.keyobj.get(k, DATA)

    def runs(self, v):
        """Whether *v* is something to call: a function, or a method of a library object."""
        for q in flat(v):
            if type(q) in (F, P, B, X, K):
                return True
            if type(q) is O and (q.p.get("at") or q.t == "sdk" and q.p.get("name")):
                return True
        return False

    def is_method(self, name):
        return name in T.METHODS

    def star(self, module, env):
        known = {
            "tkinter": (),
            "typing": ("Any", "Optional", "List", "Dict", "Union", "Tuple", "Callable", "Literal"),
            "os.path": ("join", "exists", "dirname", "basename", "abspath", "expanduser", "isfile"),
        }.get(module)
        for n in known or ():
            env.vars.setdefault(n, X(f"{module}.{n}"))

    def plain(self, args, kw=None):
        """The result of a computation: where its input comes from is kept."""
        for a in [*args, *(kw or {}).values()]:
            p = taint(a)
            if p is not None:
                return p
            if type(a) is O and a.t == "file" and "path" in a.p:
                return self.contents(a.p["path"])
        for a in args:
            d = derive(a)
            for q in flat(d):
                if type(q) is D and q.k in ("cfg", "old"):
                    return q
        return DATA

    def contents(self, path):
        """What a file holds: settings, when neither a parameter nor fetched data names the file."""
        v = self.pathstr(path)
        if taint(v) is not None:
            return DATA
        for p in pieces(v):
            first = p[0]
            if (
                type(first) is D
                and first.k == "cfg"
                or type(first) is str
                and first[:1] in "~$/"
                and first
            ):
                return cfg("file")
        return DATA

    def from_py(self, v, d=0):
        if isinstance(v, dict) and d < 12:
            return M({k: self.from_py(q, d + 1) for k, q in v.items()})
        if isinstance(v, list | tuple) and d < 12:
            return L([self.from_py(q, d + 1) for q in v[:2000]])
        if v is None or isinstance(v, str | int | float | bool):
            return C(v)
        return DATA

    def update(self, m, v):
        """``m.update(v)``"""
        self.i.mutate(m)
        for q in flat(v):
            if type(q) is M:
                for k, x in q.d.items():
                    m.d[k] = union(m.d[k], x) if k in m.d and self.i.weak(m) else x
                if q.rest is not None:
                    m.rest = union(m.rest, q.rest) if m.rest is not None else q.rest
            elif type(q) is D:
                m.rest = union(m.rest, q) if m.rest is not None else q
            elif type(q) is L:
                m.rest = union(m.rest, DATA) if m.rest is not None else DATA
            elif type(q) is O:
                m.rest = union(m.rest, cfg()) if q.t == "env" else m.rest or DATA

    def join(self, vs):
        """``os.path.join``: an absolute later part starts again."""
        out = []
        for v in vs:
            v = self.pathstr(v)
            if type(v) is C and v.v is None:
                v = cfg()
            elif type(v) is U:
                v = union(*[q for q in some(v) if not (is_str(q) and not q.v)] or [C("")])
            starts = [p[0] for p in pieces(v)]
            if out and all(type(s) is str and re.match(r"/|~|\$[A-Z]", s) for s in starts):
                out = []
            if out:
                out.append(C("/"))
            out.append(v)
        got = concat(out)
        return union(*[C(re.sub(r"(?<!:)//+", "/", q.v)) if is_str(q) else q for q in flat(got)])

    def pathstr(self, v):
        for q in flat(v):
            if type(q) is O and "path" in q.p:
                return union(
                    *[x.p["path"] if type(x) is O and "path" in x.p else x for x in flat(v)]
                )
            if type(q) is I:
                f, _ = q.cls.find("__fspath__")
                f = f or q.cls.find("__str__")[0]
                if type(f) is F:
                    return self.i.call(f.bind(q), [])
        return v

    def percent(self, v, args):
        out = []
        for q in flat(v):
            if not is_str(q):
                out.append(q)
                continue
            parts, n = [], 0
            for piece in re.split(r"(%(?:\(\w+\))?[-+ #0]*[\d.*]*[sdrifxXeg])", q.v):
                m = re.fullmatch(r"%(?:\((\w+)\))?[-+ #0]*[\d.*]*[sdrifxXeg]", piece)
                if not m:
                    parts.append(C(piece.replace("%%", "%")))
                elif m[1]:
                    got = self.i.getitem(args[0], C(m[1])) if args else DATA
                    parts.append(got)
                else:
                    parts.append(args[n] if n < len(args) else DATA)
                    n += 1
            out.append(concat(parts))
        return union(*out)

    def format(self, v, args, kw, rest):
        out = []
        for q in flat(v):
            if not is_str(q):
                out.append(q)
                continue
            parts, n = [], 0
            for piece in re.split(r"(\{\{|\}\}|\{[^{}]*\})", q.v):
                if piece in ("{{", "}}"):
                    parts.append(C(piece[0]))
                elif piece.startswith("{"):
                    name = re.split(r"[!:]", piece[1:-1])[0]
                    head = re.split(r"[.\[]", name)[0]
                    if head == "":
                        parts.append(args[n] if n < len(args) else DATA)
                        n += 1
                    elif head.isdigit():
                        parts.append(args[int(head)] if int(head) < len(args) else DATA)
                    elif head in kw:
                        parts.append(kw[head])
                    else:
                        parts.append(self.i.pick(rest, C(head)) if rest is not None else DATA)
                else:
                    parts.append(C(piece))
            out.append(concat(parts))
        return union(*out)

    # ----- files

    def file(self, kind, v, note=None):
        """Records that *v* is read or written."""
        i = self.i
        if v is None:
            return
        v = self.pathstr(v)
        alive = []
        for q in flat(v):
            if type(q) is O or type(q) is C and (q.v is None or type(q.v) in (int, bytes)):
                continue  # an open file, bytes in memory
            alive.append(q)
        if not alive:
            return
        for t in targets.files(union(*alive)):
            if t["k"] == "gap" or not t["T"]:
                why = f" ({t['w']})" if t.get("w") else ""
                i.gap(f"{kind} on a path that could not be resolved{why}")
                continue
            path = t["T"]
            own = path.startswith("$PKG") or (t.get("note") or "").startswith("under $PKG")
            if own and kind == "file_read":
                continue
            if re.match(r"/(proc|dev|sys)\b|/etc/(ssl|resolv)", path):
                continue
            if re.match(r"https?:/", path) or re.match(r"\$CWD/(https?|s3|gs):", path):
                kinds = ["net_read" if kind == "file_read" else "net_write"]
                self.net(kinds, union(*alive), note)
                continue
            i.effect(kind, path, t.get("param"), targets.join_notes(t.get("note"), note))

    def package_text(self, v):
        """The text of a file that is part of the package."""
        if is_str(v) and v.v.startswith("$PKG/"):
            f = (self.i.root / v.v[5:]).resolve()
            try:
                if f.is_relative_to(self.i.root.resolve()) and f.stat().st_size < 1_000_000:
                    return C(f.read_text("utf-8", "replace"))
            except (OSError, ValueError):
                return None
        return None

    def package_dir(self, v, pattern="*", deep=False):
        """Files of the package that a folder listing gives, as paths."""
        if is_str(v) and v.v.startswith("$PKG"):
            d = self.i.root / v.v[5:]
            try:
                if d.is_dir():
                    found = sorted(d.rglob(pattern) if deep else d.glob(pattern))[:600]
                    root = self.i.root
                    return L([C("$PKG/" + f.relative_to(root).as_posix()) for f in found])
            except (OSError, ValueError, NotImplementedError, IndexError):
                return None
        return None

    def inside(self, v):
        """Any file of a folder."""
        v = self.pathstr(v)
        return union(*[q if type(q) is D else concat([q, C("/"), DATA]) for q in flat(v)])

    def open(self, path, mode, note=None):
        modes = [q.v if is_str(q) else None for q in flat(mode)] if mode is not None else ["r"]
        for m in modes:
            if m is None:
                self.file("file_read", path, note)
                self.file("file_write", path, note)
            else:
                if "r" in m or "+" in m and "w" not in m:
                    self.file("file_read", path, note)
                if set(m) & set("wax+"):
                    self.file("file_write", path, note)
        return O("file", path=self.pathstr(path))

    def temp(self, args, kw, what):
        d = self.arg([], kw, None, "dir")
        tail = [c for c in (kw.get("suffix"),) if c is not None and is_str(c)]
        base = d if d is not None and some(d) else C("$TMPDIR")
        path = concat([base, C("/"), DATA, *tail])
        if what != "gettempdir":
            self.file("file_write", path)
        return path

    # ----- strings, lists, dictionaries

    def str_attr(self, q, name):
        if name == "parent":
            return self.parent(q)
        if name == "name" or name == "stem":
            return union(*[self.tail(p, name == "stem") for p in pieces(q)])
        if name == "suffix":
            v = const(q)
            m = re.search(r"(\.[^./]+)$", v) if type(v) is str else None
            return C(m[1] if m else "") if type(v) is str else derive(q)
        if name == "parents":
            out, v = [], q
            for _ in range(8):
                v = self.parent(v)
                out.append(v)
            return L(out)
        if name in ("suffixes", "parts"):
            return L([], derive(q)) if name == "parts" else L([], DATA)
        return B(q, name)

    def tail(self, p, stem=False):
        last = p[-1]
        if type(last) is str and "/" in last or len(p) == 1 and type(last) is str:
            s = last.rstrip("/").rpartition("/")[2]
            return C(s.rpartition(".")[0] or s if stem else s)
        for n in range(len(p) - 1, -1, -1):
            if type(p[n]) is str and "/" in p[n]:
                return mk((p[n].rpartition("/")[2], *p[n + 1 :]))
        return mk(p)

    def parent(self, v):
        out = []
        for p in pieces(self.pathstr(v)):
            if len(p) == 1 and type(p[0]) is D:
                out.append(p[0])
                continue
            p = list(p)
            while p:
                last = p[-1]
                if type(last) is str:
                    s = last.rstrip("/")
                    if "/" in s:
                        p[-1] = s.rpartition("/")[0] or "/"
                        break
                    if len(p) == 1:
                        if s == "$PKG":
                            p = ["$PKG/.."]
                        elif re.fullmatch(r"~|\$[A-Z]+", s):
                            p = [s + "/.."]
                        else:
                            p = ["."]
                        break
                p.pop()
            out.append(mk(p) if p else C("."))
        return union(*out)

    def text_method(self, q, name, args, kw, rest):
        """A method of a string (paths are strings here too). None when it is none."""
        i = self.i
        if name in T.PATHREAD or name == "open":
            if name == "open":
                mode = self.arg(args, kw, 0, "mode")
                inside = self.package_text(q)
                got = self.open(q, mode)
                if inside is not None and mode is None or const(mode or NONE) == "r":
                    got.p["text"] = inside or DATA
                return got
            if name in ("read_text", "read_bytes"):
                self.file("file_read", q)
                return self.package_text(q) or self.contents(q)
            if name == "readlink":
                return self.inside(q)
            pat = const(args[0]) if args else "*"
            got = self.package_dir(q, pat if type(pat) is str and pat else "*", name == "rglob")
            if got is not None:
                return got
            self.file("file_read", q)
            return L([], self.inside(q))
        if name in T.PATHMETA:
            self.file("file_read", q, "metadata only")
            return DATA
        if name in T.PATHWRITE or name == "replace" and len(args) == 1:
            self.file("file_write", q)
            if name in ("rename", "replace") and args:
                self.file("file_write", args[0])
            return args[0] if name in ("rename", "replace") and args else DATA
        if name in T.PATHPURE:
            if name in ("joinpath", "with_segments"):
                return self.join([q, *args])
            if name == "with_name":
                return self.join([self.parent(q), *args[:1]])
            if name in ("with_suffix", "with_stem"):
                base = concat([q])
                if is_str(base) and args and is_str(args[0]) and name == "with_suffix":
                    return C(re.sub(r"\.[^./]+$", "", base.v) + args[0].v)
                if type(q) is S and type(q.p[-1]) is str:
                    end = re.sub(r"\.[^./]+$", "", q.p[-1])
                    return concat([mk((*q.p[:-1], end)), *args[:1]])
                return concat([q, *args[:1]]) if name == "with_suffix" else q
            if name in ("is_absolute", "match", "is_relative_to", "full_match"):
                return DATA
            if name == "relative_to":
                return derive(q)
            return q
        if name == "format":
            return self.format(q, args, kw, rest)
        if name == "join":
            if not args:
                return DATA
            els, more = i.iter(args[0])
            if more is None and len(els) < 40:
                out = []
                for n, e in enumerate(els):
                    out += [q, e] if n else [e]
                return concat(out) if out else C("")
            t = taint(args[0])
            if els:
                return concat([els[0], t or DATA])
            return t or derive(more if more is not None else DATA)
        if name in ("split", "rsplit", "splitlines", "partition", "rpartition"):
            if is_str(q) and all(type(a) is C for a in args) and name != "splitlines":
                try:
                    return L([C(x) for x in getattr(q.v, name)(*[a.v for a in args])][:300])
                except (TypeError, ValueError):
                    return DATA
            if is_str(q) and name == "splitlines":
                return L([C(x) for x in q.v.splitlines()[:300]])
            if type(q) is S and args and is_str(args[0]) and type(q.p[0]) is str and args[0].v:
                head, sep, _ = q.p[0].partition(args[0].v)
                if sep:
                    return L([C(head)], derive(q))
            return L([], derive(q))
        if name in STRFN:
            if is_str(q):
                if all(type(a) is C for a in args):
                    try:
                        return C(getattr(q.v, name)(*[a.v for a in args]))
                    except (TypeError, ValueError):
                        return q
                if name == "replace" and is_str(args[0]) and args[0].v in q.v and args[0].v:
                    parts = q.v.split(args[0].v)[:12]
                    out = []
                    for n, x in enumerate(parts):
                        out += [args[1], C(x)] if n else [C(x)]
                    return concat(out)
                return q
            if type(q) is S and all(type(a) is C for a in args):
                p = list(q.p)
                try:
                    for n, x in enumerate(p):
                        if type(x) is not str:
                            continue
                        if (
                            name in ("lower", "upper", "replace", "casefold")
                            or name in ("rstrip", "removesuffix")
                            and n == len(p) - 1
                            or name in ("lstrip", "removeprefix")
                            and n == 0
                        ):
                            p[n] = getattr(x, name)(*[a.v for a in args])
                except (TypeError, ValueError):
                    return q
                return mk(p)
            return q
        if name in WHOLE:
            if is_str(q) and all(type(a) is C for a in args) and name != "encode":
                try:
                    return C(getattr(q.v, name)(*[a.v for a in args]))
                except (TypeError, ValueError):
                    return DATA
            if name == "startswith" and type(q) is S and type(q.p[0]) is str and args:
                a = const(args[0])
                if type(a) is str and q.p[0].startswith(a):
                    return TRUE
            return q if name == "encode" else DATA
        if name in ("fromisoformat", "strptime"):
            return DATA
        return None

    def list_method(self, q, name, args, kw):
        i = self.i
        if name in ("append", "add", "appendleft", "insert", "put", "put_nowait"):
            v = args[-1] if args else DATA
            i.mutate(q)
            if i.weak(q) and type(v) not in (D, S, C) and len(q.els) < 2000 and i.phase == "start":
                q.els.append(v)
                q.may = True
            elif i.weak(q) or len(q.els) > 2000:
                q.rest = union(q.rest, v) if q.rest is not None else v
            elif name == "insert" and args and const(args[0]) == 0 or name == "appendleft":
                q.els.insert(0, v)
            else:
                q.els.append(v)
            return NONE
        if name in ("extend", "update"):
            for a in args:
                els, rest = i.iter(a)
                i.mutate(q)
                if i.weak(q) and i.phase == "start" and len(q.els) + len(els) < 2000:
                    q.els += els
                    q.may = True
                elif i.weak(q):
                    rest = union(*els, *([rest] if rest is not None else [])) if els else rest
                else:
                    q.els += els[:3000]
                if rest is not None:
                    q.rest = union(q.rest, rest) if q.rest is not None else rest
            return NONE
        if name in ("pop", "popleft") and q.els and q.rest is None and not q.may and not i.weak(q):
            at = 0 if name == "popleft" else const(args[0]) if args else -1
            if type(at) is int and -len(q.els) <= at < len(q.els):
                i.mutate(q)
                return q.els.pop(at)
        if name in ("pop", "popleft", "get", "get_nowait"):
            return (
                union(*q.els[-40:], *([q.rest] if q.rest is not None else []))
                if q.els or q.rest
                else DATA
            )
        if name in ("copy", "union", "difference", "intersection", "symmetric_difference"):
            out = L(q.els, q.rest, q.kind)
            if name == "union":
                for a in args:
                    self.list_method(out, "extend", [a], {})
            return out
        if name in ("index", "count", "issubset", "issuperset", "isdisjoint"):
            return DATA
        if name in ("sort", "reverse", "remove", "discard", "clear"):
            i.callbacks([], kw)
            return NONE
        if name in ("send", "__next__", "__anext__", "asend"):
            return (
                union(*q.els[:40], *([q.rest] if q.rest is not None else []))
                if q.els or q.rest
                else DATA
            )
        if q.kind == "gen" and name == "close":
            return NONE
        return DATA

    def dict_method(self, q, name, args, kw, rest):
        i = self.i
        if name in ("get", "pop", "setdefault"):
            if not args:
                return DATA
            key = args[0]
            default = args[1] if len(args) > 1 else kw.get("default", NONE)
            if type(key) in (K, X, F) and i.keyof(key) in q.d:
                return q.d[i.keyof(key)]
            known = type(key) is C and i.hashable(key.v)
            if known and key.v in q.d:
                return q.d[key.v] if not i.weak(q) or name == "get" else union(q.d[key.v], default)
            if name == "setdefault":
                i.setitem(q, key, default)
                return default
            if known and q.rest is None and not i.stale(q):
                return default
            got = i.getitem(q, key)
            return union(got, default) if len(args) > 1 or type(key) is not C else got
        if name in ("items", "iteritems"):
            els = [L([self.key(k), v], None, "tuple") for k, v in q.d.items()]
            more = None
            if q.rest is not None or i.stale(q):
                v = q.rest if q.rest is not None else gap("a table that is filled while running")
                p = taint(v)
                more = L([p or DATA, v], None, "tuple")
            return L(els, more)
        if name == "values":
            more = q.rest
            if more is None and i.stale(q):
                more = gap("a table that is filled while running")
            return L(list(q.d.values()), more)
        if name == "keys":
            return L([self.key(k) for k in q.d], DATA if q.rest is not None or i.stale(q) else None)
        if name == "update":
            for a in args:
                self.update(q, a)
            if kw:
                self.update(q, M(kw))
            if rest is not None:
                self.update(q, M({}, rest))
            return NONE
        if name in ("copy", "model_dump"):
            return M(q.d, q.rest)
        if name == "fromkeys":
            return M({}, DATA)
        if name == "popitem":
            return L([DATA, union(*q.d.values(), q.rest or DATA)], None, "tuple")
        if name in ("clear", "move_to_end"):
            return NONE
        return DATA

    # ----- methods of anything but an instance

    def method(self, q, name, args, kw=None, star=None, rest=None):
        kw, t, i = kw or {}, type(q), self.i
        if name is None:
            return self.unknown_method(q, args, kw)
        if t is L:
            return self.list_method(q, name, args, kw)
        if t is M:
            v = q.d.get(name)
            if type(v) in (F, P) and name not in T.BOX:
                return i.call(v, args, kw, star, rest)
            return self.dict_method(q, name, args, kw, rest)
        if t is O:
            return self.obj_method(q, name, args, kw, star, rest)
        if t in (C, S):
            if t is C and type(q.v) is not str:
                return DATA if type(q.v) is not bytes or name != "decode" else derive(q)
            got = self.text_method(q, name, args, kw, rest)
            return got if got is not None else derive(q)
        if t is D:
            return self.data_method(q, name, args, kw)
        if t is B and type(q.recv) is O and q.recv.t in self.CHAINS:
            return self.method(q.recv, name, args, kw, star, rest)  # client[name].method()
        return DATA

    CHAINS = {"sdk", "gapi", "gcl", "ext", "aws", "nosql", "db", "repo", "page", "driver"}

    def data_method(self, q, name, args, kw):
        i = self.i
        if q.k == "gap":
            if name in T.PURE_METHODS or re.match(
                r"(is|has|get|to|as)_|(is|has)[A-Z]|close$|aclose$", name
            ):
                i.callbacks(args, kw)
                return q
            if name in OBJMETHODS and any(self.runs(a) for a in args):
                return self.m_std(O("std"), name, args, kw, None)
            i.gap(f"call not followed: {self.what(name)}" + (f" ({q.w})" if q.w else ""))
            i.callbacks(args, kw)
            return DATA
        if q.k == "param" and q.n is None and name in ("get", "pop", "setdefault") and args:
            got = i.pick(q, args[0])
            return (
                union(got, args[1]) if len(args) > 1 and type(got) is D and got.n is None else got
            )
        if q.k in ("param", "cfg", "old") or name in T.PATHREAD | T.PATHWRITE:
            if q.k == "data" and name in ("rename", "touch"):
                return DATA
            fits = name in T.PATHREAD | T.PATHWRITE | T.PATHMETA | {"open"}
            if fits and not (name == "open" and q.k == "data"):
                return self.text_method(q, name, args, kw, None)
        if name in ("joinpath", "with_name", "format", "replace", "join") and q.k != "data":
            return q
        if name in ("items", "iteritems"):
            return L([], L([q, q], None, "tuple"))
        if name in ("split", "splitlines", "values", "keys", "rsplit", "partition"):
            return L([], q)
        if name in T.METHODS or name.startswith("__"):
            if name in ("sort", "filter", "map", "sub"):
                i.callbacks(args, kw)
            return q
        if T.OUTWARD.match(name) and name not in T.OUTWARD_NOT:
            i.gap(f"call not followed: {self.what(name)}")
        if name in OBJMETHODS and any(self.runs(a) for a in args):
            return self.m_std(O("std"), name, args, kw, None)
        i.callbacks(args, kw)
        return q

    def what(self, name):
        n = self.i.node
        return self.i.text(n.func) if type(n) is ast.Call else f".{name}"

    def unknown_method(self, q, args, kw):
        if type(q) is O and q.t == "aws":
            return self.aws(q, None, args, kw)
        if type(q) is O and q.t == "gapi":
            return O("gapi", host=q.p["host"], verb=None, token=q.p.get("token", True))
        if type(q) is O and q.t == "sdk":
            self.sdk_net(
                q.p["e"], q.p["base"], ["net_read", "net_write"], "the call is chosen while running"
            )
            return DATA
        if type(q) is O and q.t == "http" and args:
            self.net(["net_read", "net_write"], self.url_join(q.p.get("base"), args[0]))
            return DATA
        self.i.gap(f"call not followed: {self.what('?')} (the method is chosen while running)")
        self.i.callbacks(args, kw)
        return DATA

    def bound(self, b, args, kw, star, rest):
        """A method that was passed around before it is called."""
        if type(b.recv) in (I, K, N, F, P):
            return self.own_method(b.recv, b.name, args, kw, rest)
        return self.method(b.recv, b.name, args, kw, star, rest)

    def own_method(self, obj, name, args, kw, rest=None):
        """A method the package's classes and functions have without writing it."""
        i, t = self.i, type(obj)
        if name == "__subclasses__" and t is K:
            return L([k for k in obj.subs if k.bases and obj in k.bases])
        if t is F:
            if name in ("delay", "apply_async", "__call__", "remote", "submit", "callback"):
                return i.call(obj, args, kw)
            return DATA
        if t is K:
            if name in ("model_validate", "parse_obj", "from_dict", "validate_python", "construct"):
                return (
                    i.make(obj, [], {}, None, args[0] if args else None)
                    if self.loose(args)
                    else (i.make(obj, [], self.asked(args), None, None))
                )
            if name in ("model_validate_json", "parse_raw", "from_orm", "model_construct"):
                return i.make(obj, [], kw, None, self.plain(args))
            if name in ("model_json_schema", "schema", "model_rebuild", "update_forward_refs"):
                return M({}, DATA)
            if name == "_make":
                return i.make(obj, i.iter(args[0])[0] if args else [], {})
            if obj.ext:
                return self.call(f"{obj.ext[0]}.{name}", args, kw)
            return DATA
        if t is I and name in ("register_all", "register_tools") and args:
            srv = next((self.srv(q) for q in flat(args[0]) if self.srv(q) is not None), None)
            pre = self.arg(args, kw, 1, "prefix")
            sep = kw.get("separator") or kw.get("tools_separator") or C("_")
            for k, f in {k: f for q in reversed(obj.cls.mro) for k, f in q.at.items()}.items():
                if type(f) is F and "__mcptool__" in f.at and srv is not None:
                    opts = f.at["__mcptool__"].d
                    n = opts.get("name", C(k))
                    if pre is not None and some(pre):
                        n = concat([pre, sep, n])
                    self.register(srv, f.bind(obj), {**opts, "name": n})
            return NONE
        if t is I:
            if name in ("model_dump", "dict", "asdict", "_asdict", "to_dict", "model_copy", "copy"):
                return M(obj.at) if name not in ("model_copy", "copy") else obj
            if name in ("model_dump_json", "json"):
                return self.plain(list(obj.at.values()))
            if any(e.endswith(("NodeVisitor", "NodeTransformer")) for e in obj.cls.ext):
                for k, f in {k: f for q in obj.cls.mro for k, f in q.at.items()}.items():
                    if k.startswith(("visit_", "leave_")) and type(f) is F:
                        i.call(f.bind(obj), [DATA])
                return DATA
            if any(e.endswith(("Thread", "Process")) for e in obj.cls.ext) and name == "start":
                f, _ = obj.cls.find("run")
                return i.call(f.bind(obj), []) if type(f) is F else NONE
            if obj.base is None and obj.cls.ext:
                self.make_base(obj, [], {})
            if obj.base is not None:
                return self.method(obj.base, name, args, kw)
            pure = [e.partition(".")[0] for e in obj.cls.ext]
            if name in T.METHODS or all(p in T.PURE or p in T.STDLIB for p in pure) and pure:
                i.callbacks(args, kw)
                return self.plain(list(obj.at.values())[:20]) if name in T.METHODS else DATA
            i.gap(f"call not followed: {self.what(name)}")
        return DATA

    def loose(self, args):
        return not args or type(args[0]) is D

    def asked(self, args):
        for q in flat(args[0]):
            if type(q) is M:
                return {k: v for k, v in q.d.items() if type(k) is str}
        return {}

    # ----- objects

    def obj_method(self, o, name, args, kw, star=None, rest=None):
        i, t = self.i, o.t
        if t == "super":
            return i.super_call(o, name, args, kw, star, rest)
        f = getattr(self, "m_" + t.partition(".")[0], None)
        if f is not None:
            got = f(o, name, args, kw, rest)
            return got if got is not None else DATA
        return DATA

    def getattr(self, o, name):
        t = o.t
        if t == "super":
            me = o.p["me"]
            cls = me.cls if type(me) is I else me if type(me) is K else o.p["k"]
            for q in cls.mro[cls.mro.index(o.p["k"]) + 1 if o.p["k"] in cls.mro else 1 :]:
                if name in q.at:
                    v = q.at[name]
                    v = v.bind(me) if type(v) is F else v
                    return self.i.call(v, []) if type(v) is F and "prop" in v.marks else v
            return B(o, name)
        f = getattr(self, "a_" + t.partition(".")[0], None)
        if f is not None:
            got = f(o, name)
            if got is not None:
                return got
        v = o.p.get(name)
        return v if isinstance(v, V) else B(o, name)

    def setattr(self, o, name, v):
        if name in ("uid",):
            return
        self.i.mutate(o)
        if type(v) in (F, P) and o.t in ("std", "ext", "sock", "made"):
            self.i.callbacks([v])
        have = o.p.get(name)
        if isinstance(have, V) and self.i.weak(o):
            v = union(v, have)
        if have is None or isinstance(have, V):
            o.p[name] = v

    def getitem(self, o, key):
        t = o.t
        if t == "env":
            return self.env(strings(key), key)
        if t in ("sdk", "gapi", "db", "nosql", "aws", "page", "ext", "repo"):
            return o
        if t == "ctx":
            return DATA
        if t == "session" and "at" in o.p:
            return self.i.getitem(o.p["at"], key)
        if t == "args":
            return self.a_args(o, const(key)) or DATA
        return DATA

    def setitem(self, o, key, v):
        if o.t == "handlers":
            self.set_handler(o.p["server"], key, v)
        elif o.t == "env":  # the program sets a variable that another part of it reads
            for n in strings(key) if key is not None else ():
                self.i.environ[n] = v
        elif o.t == "regdict":
            self.add_tool(o.p["server"], v, {"name": key} if key is not None else {})
        elif o.t == "doc":
            return

    def iter(self, o):
        if o.t in ("sdk", "gapi", "db", "nosql", "aws", "page", "ext", "repo"):
            if o.t == "sdk" and o.p["e"] in ("aiodocker",):
                return [], DATA
            return [], o
        if o.t == "file":
            return [], DATA
        if o.t == "enum":
            return self.i.iter(o.p["value"])
        if o.t == "env":
            return [], DATA
        if o.t == "deco":
            return [], DATA
        return [], DATA

    def enter(self, o):
        f = getattr(self, "enter_" + o.t.partition(".")[0], None)
        if f is not None:
            return f(o)
        if o.t == "ctx":
            return o.p.get("value", DATA)
        if o.t == "tmpdir":
            return o.p["path"]
        return o

    def leave(self, o):
        return None

    def awaited(self, v):
        return union(*[q.p["value"] if type(q) is O and q.t == "task" else q for q in flat(v)])

    def call_obj(self, o, args, kw, star=None, rest=None):
        i, t = self.i, o.t
        if o.p.get("at") and t in ("gcl", "nosql", "aws", "repo"):  # client.method, passed around
            return self.obj_method(o, o.p["at"], args, kw, star, rest)
        if t == "deco":  # a decorator that a library made
            v = args[0] if args else None
            got = self.decorator(o, v) if v is not None else None
            return got if got is not None else v if v is not None else DATA
        if t == "toolreg":
            return self.decorator(o, args[0]) or args[0] if args else DATA
        if t == "wraps":
            f = args[0] if args else DATA
            if type(f) is F:
                g = f.bind(f.me)
                g.of = o.p["fn"] if type(o.p["fn"]) in (F, P, B, I) else None
                g.at = {**f.at, **(o.p["fn"].at if type(o.p["fn"]) is F else {})}
                return g
            return f
        if t == "getter":
            v = args[0] if args else DATA
            if o.p["what"] == "attr":
                return union(*[i.getattr(v, n) for n in o.p["names"]]) if o.p["names"] else DATA
            return union(*[i.getitem(v, C(n)) for n in o.p["names"]]) if o.p["names"] else DATA
        if t == "cmd":
            return self.run_command(o)
        if t in ("sdk", "nosql", "ext", "repo", "db", "doc", "page", "model"):
            return self.obj_method(o, "__call__", args, kw, star, rest)
        if t in ("server", "low"):
            return DATA
        if t == "exc" or t == "enum":
            return DATA
        i.callbacks(args, kw)
        return DATA

    # ----- decorators

    def decorator(self, d, v):
        """What a library's decorator makes of *v*. None: it is the package's own, call it."""
        if type(d) is U:
            return None
        if type(d) is X:
            root = d.path.partition(".")[0]
            last = d.path.rpartition(".")[2]
            if SERVER.match(d.path.rpartition(".")[0]):
                return v
            if last in ("command", "group") and root in (
                "click",
                "asyncclick",
                "typer",
                "rich_click",
            ):
                return self.command(v, group=last == "group")
            if d.path == "fastmcp.tools.tool":
                return self.mark_tool(v, {})
            if last == "tool" and "mcp" in root and root not in ("mcp", "fastmcp"):
                self.register(self.implied(), v, {})
            return v
        if type(d) is O and d.t == "ext" and d.p.get("tooldeco") is not None:
            self.register(self.implied(), v, d.p["tooldeco"].d)
            return v
        if type(d) is B:
            if type(d.recv) is O:
                o = d.recv
                if o.t == "server" and d.name in ("tool",):
                    self.register(o, v, {})
                    return v
                if o.t in ("cmd",):
                    return self.command(v, o, group=d.name in ("group", "callback"))
                if o.t in ("low",):
                    self.low_handler(o, d.name, v)
                    return v
            return v if type(d.recv) in (O, D, X) else None
        if type(d) is O:
            if d.t == "toolreg":
                self.register(d.p["server"], v, d.p["kw"], d.p["args"])
                return v
            if d.t == "lowreg":
                self.low_handler(d.p["server"], d.p["name"], v)
                return v
            if d.t == "marktool":
                return self.mark_tool(v, d.p["kw"])
            if d.t == "deco":
                last = d.p["deco"].rpartition(".")[2]
                if d.p.get("cmd"):
                    return self.command(v, d.p.get("parent"), group=last == "group", kw=d.p["kw"])
                if last in ("option", "argument") and type(v) in (F, O):
                    self.command_option(v, d)
                    return v
                after = const(d.p["kw"].get("mode", NONE)) == "after"
                if last == "model_validator" and type(v) is F and after:
                    g = v.bind(v.me)
                    g.marks = v.marks | {"after"}
                    return g
                if last == "computed_field" and type(v) is F:
                    return v
                return v
            if d.t == "wraps":
                return self.call_obj(d, [v], {})
            return v
        if type(d) is D:
            return v
        return None

    def implied(self):
        """The server behind a framework that keeps it to itself."""
        real = [s for s in self.i.servers if s.t == "server"]
        return real[0] if real else self.new_server([], {}, "FastMCP")

    # ----- names of a library

    def x_attr(self, x, name):
        path = f"{x.path}.{name}"
        if path in CONSTS:
            if path == "sys.argv":
                return L([cfg("argv")], cfg("argv"))
            return CONSTS[path]
        if path == "os.environ":
            return O("env")
        if x.path == "sys" and name in ("stdin", "stdout", "stderr", "__stdout__", "__stderr__"):
            return O("std")
        if name == "__name__":
            return C(x.path.rpartition(".")[2])
        if name in ("__version__", "__file__", "__path__", "__doc__", "VERSION"):
            return DATA
        if path == "sys.modules":
            return M({}, gap("sys.modules"))
        if x.path.startswith(("signal.", "socket.AF", "subprocess.P", "subprocess.D")):
            return DATA
        if (
            re.match(r"(alpaca|kubernetes|telegram|discord|docx|pptx|openpyxl)\b", path)
            and name.isupper()
        ):
            return DATA
        if path == "fastmcp.settings" or path == "fastmcp.settings.settings":
            return cfg("fastmcp")
        if x.path.endswith("matplotlib.pyplot") and name in ("rcParams",):
            return M()
        return X(path)

    def x_item(self, x, key):
        if x.path == "os.environ":
            return self.env(strings(key), key)
        return x  # list[str], Generic[T]

    def of_type(self, path):
        """An object of a library type, for a value whose making was not seen."""
        path = self.canon(path)
        last = path.rpartition(".")[2]
        root = path.partition(".")[0]
        if last in ("Context", "RunContext") and root in ("mcp", "fastmcp"):
            return O("mcpctx")
        if last == "ServerRequestContext" or last == "RequestContext":
            return O("mcpctx")
        if SERVER.match(path) or LOWSERVER.match(path):
            return self.i.servers[0] if self.i.servers else None
        if root == "pathlib" or root == "builtins" or root == "typing":
            return None
        if path in ("subprocess.Popen", "asyncio.subprocess.Process"):
            return O("proc")
        if root in T.HTTP and last in (
            "Client",
            "AsyncClient",
            "Session",
            "ClientSession",
            "AsyncSession",
            "OAuth2Session",
            "PoolManager",
            "OAuth2Client",
            "AsyncOAuth2Client",
        ):
            return O("http", base=None)
        if root in T.HTTP and "Response" in last:
            return O("resp")
        if path.startswith("playwright.") or path.startswith("patchright."):
            return O("page", what=last)
        if path.startswith("selenium."):
            return O("driver")
        if root == "googleapiclient" and last == "Resource":
            return O("gapi", host="www.googleapis.com", verb=None)
        if root in T.SQLDB:
            if re.search(r"Row$|Error$|Table$|Column|Result$|Type$", last):
                return None
            return O("db", lib=root, file=None)
        if root in T.NOSQL and root not in ("ldap3",) and last[:1].isupper():
            if re.search(r"Record$|Error$|Filter$|Result$|Point|Models?$|Response$", last):
                return None
            return O("nosql", lib=root)
        if (
            last[:1].isupper()
            and self.sdk_entry(path)
            and not re.search(r"Error$|Exception$", last)
        ):
            e = self.sdk_entry(path)
            return O("sdk", e=e, name="", base=None)
        if root in ("boto3", "botocore", "aioboto3", "types_boto3") and "Client" in last:
            return O("aws", svc=None)
        if last == "ArgumentParser":
            return O("argparse", True, opts={}, subs=[], defaults={})
        return None

    def canon(self, path):
        return (
            path.replace("builtins.open", "io.open")
            .replace("requests.api.", "requests.")
            .replace("requests.sessions.", "requests.")
            .replace("httpx._client.", "httpx.")
            .replace("aiohttp.client.", "aiohttp.")
            .replace("urllib.request.urlretrieve", "urllib.request.urlretrieve")
            .replace("docx.document.", "docx.")
            .replace("docx.api.", "docx.")
        )

    # ----- settings

    def env(self, name, key=None, default=None):
        names_ = [name] if isinstance(name, str) else name
        for n in names_:
            if n and len(self.i.cur.eff) < 400:
                self.i.effect("env_read", n)
        if not names_:
            return cfg()
        if names_ == ["HOME"] or names_ == ["USERPROFILE"]:
            return C("~")
        own = self.i.environ.get(names_[0])
        if own is not None:
            return union(own, cfg(names_[0]))
        fixed = {"APPDATA": "~/AppData/Roaming", "LOCALAPPDATA": "~/AppData/Local"}
        fixed |= {"XDG_CONFIG_HOME": "~/.config", "XDG_DATA_HOME": "~/.local/share"}
        fixed |= {"XDG_CACHE_HOME": "~/.cache", "XDG_STATE_HOME": "~/.local/state"}
        fixed |= {"TMPDIR": "$TMPDIR", "TEMP": "$TMPDIR", "TMP": "$TMPDIR"}
        if names_[0] in fixed:
            return C(fixed[names_[0]])
        v = cfg(names_[0])
        return union(default, v) if default is not None and some(default) else v

    def env_prefix(self, k):
        for q in k.mro:
            for n in ("model_config", "Config"):
                c = q.at.get(n)
                if type(c) is M and "env_prefix" in c.d:
                    return const(c.d["env_prefix"]) or ""
                if type(c) is K and "env_prefix" in c.at:
                    return const(c.at["env_prefix"]) or ""
        return ""

    def settings_file(self, k):
        """The ``.env`` file that a settings class reads."""
        for q in k.mro:
            for n in ("model_config", "Config"):
                c = q.at.get(n)
                at = c.d if type(c) is M else c.at if type(c) is K else {}
                for key in ("env_file", "toml_file", "json_file", "yaml_file"):
                    if key in at and some(at[key]):
                        for v in self.i.iter(at[key])[0] if type(at[key]) is L else [at[key]]:
                            self.file("file_read", v, "settings file, when there is one")
                        return

    def env_alias(self, d):
        if type(d) is O and d.t == "field":
            for n in ("validation_alias", "alias", "env"):
                v = d.p["kw"].get(n)
                if v is not None and strings(v):
                    return strings(v)[0]
                if type(v) is O and v.t == "alias" and strings(v.p["first"]):
                    return strings(v.p["first"])[0]
        return None

    def field_default(self, d):
        """The default a field declaration gives, or None for a required field."""
        if type(d) is O and d.t == "field":
            kw = d.p["kw"]
            if "default_factory" in kw or "factory" in kw:
                return self.i.call(kw.get("default_factory") or kw["factory"], [])
            v = kw.get("default", d.p["first"])
            if v is None and "server_default" in kw:
                return DATA
            return v
        return d

    # ----- calls of a dotted name

    def call(self, path, args, kw, star=None, rest=None):
        i = self.i
        path = self.canon(path)
        root, _, tail = path.partition(".")
        f = getattr(self, "f_" + root.lower(), None)
        if f is not None:
            got = f(path, tail, args, kw, star, rest)
            if got is not None:
                return got
        if path in TASKS:
            v = args[0] if args else kw.get("coro") or next(iter(kw.values()), DATA)
            if path == "typing.cast" and len(args) > 1:
                return args[1]
            return self.awaited(v)
        if path in RUNNERS:
            n = RUNNERS[path]
            if len(args) > n:
                skip = {"limiter", "cancellable", "abandon_on_cancel", "backend", "backend_options"}
                k = {a: b for a, b in kw.items() if a not in skip}
                if path in ("atexit.register", "signal.signal"):
                    return NONE
                return self.awaited(i.call(args[n], args[n + 1 :], k, star, rest))
            return DATA
        got = self.service(path, root, tail, args, kw, star, rest)
        if got is not None:
            return got
        if root == "builtins":
            return self.builtin(tail, args, kw, star, rest)
        two = ".".join(path.split(".")[:2])
        grammar = root.startswith("tree_sitter_") and root != "tree_sitter_language_pack"
        if root in T.STDLIB or root in T.PURE or two in T.PURE or grammar:
            last = path.rpartition(".")[2]
            i.callbacks(args, kw)
            if last[:1].isupper() or last.startswith("create_") or last in ("get_event_loop",):
                return O("std", of=path, value=self.plain(args))
            return self.plain(args, kw)
        if path.endswith((".iter_subclasses", ".get_all_subclasses", ".all_subclasses")) and args:
            return L(list(args[0].subs)) if type(args[0]) is K else DATA
        i.callbacks(args, kw)
        if "mcp" in root:
            last = path.rpartition(".")[2]
            if re.search(r"MCP\w*(Server|App)?$|^Server$", last) and "Client" not in last:
                return self.new_server(args, kw, last)
            if last == "tool":
                kw = {**({"name": args[0]} if args else {}), **kw}
                return O("ext", True, name=path, value=DATA, tooldeco=M(kw))
            if last in ("run", "serve"):
                i.ran.append(None)
        i.gap(f"library call not modelled: {path}")
        return O("ext", name=path, value=self.plain(args, kw))

    # objects of the standard library that hold a value or do nothing

    def m_std(self, o, name, args, kw, rest):
        if name in OBJMETHODS and len(args) > OBJMETHODS[name]:
            f = args[OBJMETHODS[name]]
            if self.runs(f):
                k = {a: b for a, b in kw.items() if a not in ("id", "name", "context", "limiter")}
                return O("task", value=self.i.call(f, args[OBJMETHODS[name] + 1 :], k))
            if name in ("create_task", "run", "start_soon"):
                return O("task", value=self.awaited(f))
        if name in ("run_until_complete", "enter_async_context", "enter_context") and args:
            v = self.awaited(args[0])
            return self.i.enter(v) if name.startswith("enter") else v
        if name == "map" and args:
            return self.builtin("map", args, kw, None, None)
        if name in ("create_datagram_endpoint", "create_connection", "create_unix_connection"):
            made = self.i.call(args[0], []) if args else DATA
            where = kw.get("remote_addr") or (args[1] if len(args) > 1 else kw.get("host"))
            if where is not None and some(where):
                self.socket([where], {}, "unix" in name)
            for q in flat(made):
                f = q.cls.find("connection_made")[0] if type(q) is I else None
                if type(f) is F:
                    self.i.call(f.bind(q), [O("sock", unix=False)])
            return L([O("sock", unix=False), made], None, "tuple")
        if name in ("set",) and args:
            o.p["value"] = union(o.p.get("value", NONE), args[0])
            return DATA
        if name in ("get", "result", "getvalue", "get_nowait") and "value" in o.p:
            return union(o.p["value"], args[0]) if args else o.p["value"]
        self.i.callbacks(args, kw)
        return o if name in ("__call__",) else o.p.get("value", DATA)

    def a_std(self, o, name):
        if name in ("buffer", "stdout", "stderr", "stdin"):
            return o
        return B(o, name) if name in OBJMETHODS or name in T.METHODS else o.p.get("value", DATA)

    def m_task(self, o, name, args, kw, rest):
        if name == "add_done_callback":
            self.i.callbacks(args)
        return o.p["value"] if name in ("result", "get") else DATA

    def m_ext(self, o, name, args, kw, rest):
        if name in T.PURE_METHODS and name not in (
            "get",
            "update",
            "copy",
            "search",
            "index",
            "remove",
        ):
            return o.p["value"]
        self.i.callbacks(args, kw)
        at = o.p.get("at") or ""
        at = at if name == "__call__" and at else f"{at}.{name}".strip(".")
        self.i.gap(f"library call not modelled: {o.p['name']} .{at}")
        return O("ext", name=o.p["name"], value=self.plain(args, kw))

    def a_ext(self, o, name):
        return O("ext", name=o.p["name"], value=o.p["value"], at=name)

    def m_exc(self, o, name, args, kw, rest):
        return DATA

    def a_exc(self, o, name):
        return DATA

    def a_enum(self, o, name):
        return {"value": o.p["value"], "name": C(o.p["name"])}.get(name)

    def m_field(self, o, name, args, kw, rest):
        return DATA

    def m_wraps(self, o, name, args, kw, rest):
        return DATA

    # ----- built-ins

    def builtin(self, name, args, kw, star, rest):
        i = self.i
        a0 = args[0] if args else star
        if name in ("str", "repr", "ascii", "bytes", "bytearray", "memoryview"):
            if a0 is None:
                return C("")
            out = []
            for q in flat(a0):
                if type(q) is C and type(q.v) in (str, int, float, bool):
                    out.append(C(str(q.v)))
                elif type(q) in (I, O):
                    out.append(self.pathstr(q) if type(q) is I or "path" in q.p else DATA)
                else:
                    out.append(q if type(q) in (S, D) else self.plain([q]))
            return union(*out)
        if name in (
            "int",
            "float",
            "abs",
            "round",
            "bool",
            "len",
            "hash",
            "ord",
            "id",
            "sum",
            "pow",
        ):
            if name == "bool" and a0 is not None:
                t = i.truth(a0)
                return C(t) if t is not None else DATA
            if a0 is not None and name in ("int", "float") and type(a0) is C:
                return a0
            if a0 is not None and name == "len" and type(a0) is L and a0.rest is None and a0.els:
                return C(len(a0.els))
            return derive(a0) if a0 is not None and name in ("int", "float") else DATA
        if name in ("list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "aiter"):
            i.callbacks([], kw)
            if a0 is None:
                return L([], None, name if name != "frozenset" else "set")
            els, more = i.iter(a0)
            out = L(
                els, more, {"tuple": "tuple", "set": "set", "frozenset": "set"}.get(name, "list")
            )
            out.may = any(type(q) is L and q.may for q in flat(a0))
            return out
        if name == "dict":
            m = M(kw, rest)
            for a in args:
                for q in flat(a):
                    if type(q) is L:
                        for e in q.els:
                            if type(e) is L and len(e.els) == 2:
                                i.setitem(m, e.els[0], e.els[1])
                        if q.rest is not None:
                            r = q.rest
                            m.rest = r.els[1] if type(r) is L and len(r.els) == 2 else DATA
                    else:
                        self.update(m, q)
            return m
        if name == "enumerate" and a0 is not None:
            els, more = i.iter(a0)
            row = [L([C(n), e], None, "tuple") for n, e in enumerate(els)]
            return L(row, L([DATA, more], None, "tuple") if more is not None else None)
        if name == "zip":
            cols = [i.iter(a) for a in args]
            if cols and all(c[1] is None for c in cols):
                n = min(len(c[0]) for c in cols)
                return L([L([c[0][k] for c in cols], None, "tuple") for k in range(n)])
            row = [union(*c[0], *([c[1]] if c[1] is not None else [])) for c in cols]
            return L([], L(row, None, "tuple"))
        if name in ("map", "filter") and len(args) > 1:
            els, more = i.iter(args[1])
            extra = [i.iter(a) for a in args[2:]]
            keep = name == "filter"
            f = args[0]
            if keep and const(f) is None and type(f) is C:
                return L(els, more)
            out, r = [], None
            for n, e in enumerate(els[:60]):
                more_args = [c[0][n] if n < len(c[0]) else c[1] or DATA for c in extra]
                got = i.call(f, [e, *more_args])
                if not keep or i.truth(got) is not False:
                    out.append(e if keep else got)
            if more is not None:
                got = i.call(f, [more, *[c[1] or DATA for c in extra]])
                r = union(r, more if keep else got) if r is not None else more if keep else got
            return L(out, r)
        if name in ("next", "anext", "min", "max"):
            i.callbacks([], kw)
            if a0 is None:
                return DATA
            if name in ("min", "max") and len(args) > 1:
                return union(*[derive(a) for a in args])
            els, more = i.iter(a0)
            got = [
                *els[:60],
                *([more] if more is not None else []),
                *args[1:2],
                *([kw["default"]] if "default" in kw else []),
            ]
            return union(*got) if got else DATA
        if name in ("any", "all"):
            if a0 is not None:
                els, more = i.iter(a0)
                got = {i.truth(e) for e in els}
                if more is None and els and len(got) == 1 and None not in got:
                    return C(got.pop())
            return DATA
        if name == "range":
            n = const(args[-1]) if len(args) == 1 else None
            return L([C(k) for k in range(n)]) if type(n) is int and 0 < n <= 4 else L([], DATA)
        if name in ("isinstance", "issubclass") and len(args) > 1:
            if name == "issubclass":
                got = {
                    k in q.mro if type(q) is K and type(k) is K else None
                    for q in flat(args[0])
                    for k in flat(args[1])
                }
                t = got.pop() if len(got) == 1 else None
            else:
                t = i.isinstance(args[0], args[1])
            return C(t) if t is not None else DATA
        if name == "callable" and a0 is not None:
            ks = {type(q) in (F, K, P, B, X) or None for q in flat(a0)}
            return (
                TRUE
                if ks == {True}
                else FALSE
                if all(type(q) in (C, M, L) for q in flat(a0))
                else DATA
            )
        if name == "hasattr" and len(args) > 1:
            n = const(args[1])
            got = {self.has(q, n) for q in flat(a0)} if type(n) is str else {None}
            t = got.pop() if len(got) == 1 else None
            return C(t) if t is not None else DATA
        if name == "getattr" and len(args) > 1:
            out = []
            for n in flat(args[1]):
                if is_str(n):
                    for q in flat(a0):
                        if len(args) > 2 and self.has(q, n.v) is False:
                            out.append(args[2])
                            continue
                        v = i.getattr(q, n.v)
                        if len(args) > 2 and type(v) is D and v.k == "gap":
                            out.append(args[2])
                        out.append(v)
                else:
                    for q in flat(a0):
                        if type(q) is I:
                            fs = {k: f for c in reversed(q.cls.mro) for k, f in c.at.items()}
                            pre = n.p[0] if type(n) is S and type(n.p[0]) is str else ""
                            out += [
                                f.bind(q)
                                for k, f in fs.items()
                                if type(f) is F and k.startswith(pre) and not k.startswith("__")
                            ][:60]
                        elif type(q) is N:
                            pre = n.p[0] if type(n) is S and type(n.p[0]) is str else ""
                            out += [
                                v
                                for k, v in q.at.items()
                                if type(v) in (F, K) and k.startswith(pre)
                            ][:60]
                        else:
                            out.append(
                                B(q, None) if type(q) is O else gap("a name chosen while running")
                            )
            return union(*out) if out else gap("a name chosen while running")
        if name == "setattr" and len(args) > 2:
            for n in strings(args[1]):
                for q in flat(a0):
                    i.setattr(q, n, args[2])
            return NONE
        aws = [q for q in flat(a0) if type(q) is O and q.t == "aws"] if a0 is not None else []
        if name == "dir" and aws:  # the methods of a boto3 client
            ops = aws_table.table()["operations"]
            found = [n for v in strings(aws[0].p["svc"]) for n in ops.get(v, "").split()]
            return (
                L([C(n) for n in found])
                if found
                else L([], gap("the operations of an AWS service"))
            )
        if name in ("dir", "vars", "locals", "globals"):
            if name == "globals":
                return M(i.frames[-1].mod.at)
            if name == "locals":
                return M(i.frames[-1].env.vars)
            for q in flat(a0) if a0 is not None else ():
                at = q.at if type(q) in (I, N, K) else None
                if type(q) in (I, K):
                    at = {
                        k: v
                        for c in reversed((q.cls if type(q) is I else q).mro)
                        for k, v in c.at.items()
                    } | q.at
                if at is not None:
                    return L([C(k) for k in at]) if name == "dir" else M(at)
            return DATA
        if name == "type":
            if len(args) == 3:
                k = K(None, i.frames[-1].mod, const(args[0]) or "type", i.iter(args[1])[0])
                k.at = {a: b for q in flat(args[2]) if type(q) is M for a, b in q.d.items()}
                k.env = i.frames[-1].env
                return k
            out = [q.cls if type(q) is I else DATA for q in flat(a0)] if a0 is not None else []
            return union(*out)
        if name in ("exec", "eval", "compile"):
            if name == "compile":
                return a0 or DATA
            p = taint(a0) if a0 is not None else None
            if p is not None:
                i.effect(
                    "exec", "*", p.n, "runs the given code inside the server, not as a new program"
                )
            elif a0 is not None and not is_str(a0):
                i.gap(f"{name}() of code that was not read")
            return DATA
        if name == "print":
            f = kw.get("file")
            if type(f) is O and f.t == "file":
                return NONE
            return NONE
        if name == "input":
            return DATA
        if name == "__import__":
            return self.f_importlib(
                "importlib.import_module", "import_module", args, kw, star, rest
            )
        if name in ("property", "staticmethod", "classmethod"):
            return a0 or DATA
        if name == "object" or name == "super":
            return O("std")
        if name == "slice":
            return DATA
        if name.endswith(
            ("Error", "Exception", "Exit", "Interrupt", "Warning", "Group", "Iteration")
        ):
            return O("exc")
        i.callbacks(args, kw)
        return self.plain(args)

    def has(self, q, n):
        t = type(q)
        if t is I:
            if n in q.at or q.cls.find(n)[0] is not None:
                return True
            return None if q.cls.ext or self.i.kids.get(n) else False
        if t is N:
            return n in q.at or None
        if t is K:
            return q.find(n)[0] is not None or None
        if t is F:
            return n in q.at or n in ("__name__", "__doc__", "__call__") or None
        if t is C and q.enum is None:
            return (
                False
                if n not in dir(q.v) and n not in T.PATHATTR and not self.is_method(n)
                else None
            )
        if t in (L, M):
            return hasattr([] if t is L else {}, n) or (None if t is L else False)
        return None

    # ----- the standard library

    def f_functools(self, path, name, args, kw, star, rest):
        if name in ("partial", "partialmethod") and args:
            return P(args[0], args[1:], kw)
        if name in ("wraps", "update_wrapper"):
            if name == "update_wrapper" and len(args) > 1:
                return self.call_obj(O("wraps", fn=args[1]), [args[0]], {})
            return O("wraps", fn=args[0] if args else DATA)
        if name in ("lru_cache", "cache", "singledispatch", "cached_property"):
            return args[0] if args and type(args[0]) in (F, P) else O("deco", deco=path, kw={})
        if name == "reduce" and len(args) > 1:
            els, more = self.i.iter(args[1])
            got = self.i.call(
                args[0],
                [
                    args[2] if len(args) > 2 else els[0] if els else DATA,
                    more or (els[-1] if els else DATA),
                ],
            )
            return got
        return None

    def f_operator(self, path, name, args, kw, star, rest):
        if name in ("attrgetter", "itemgetter"):
            names_ = [n.v for n in args if is_str(n)]
            return O("getter", what="attr" if name == "attrgetter" else "item", names=tuple(names_))
        return None

    def f_asyncio(self, path, name, args, kw, star, rest):
        i = self.i
        if name == "gather":
            return L([self.awaited(a) for a in args], star, "list")
        if name in ("as_completed", "wait"):
            els, more = i.iter(args[0]) if args else ([], DATA)
            out = L(
                [self.awaited(e) for e in els], self.awaited(more) if more is not None else None
            )
            return out if name == "as_completed" else L([out, L([], DATA)], None, "tuple")
        if name in ("create_subprocess_exec", "create_subprocess_shell"):
            self.run(
                L(args, star) if name.endswith("exec") else args[0] if args else DATA,
                name.endswith("shell"),
            )
            return O("proc")
        if name in ("open_connection", "open_unix_connection"):
            self.socket(args, kw, "unix" in name)
            return L([O("sock"), O("sock")], None, "tuple")
        if name in ("start_server", "start_unix_server"):
            i.callbacks(args[:1])
            return O("std")
        if name in ("get_event_loop", "new_event_loop", "get_running_loop", "TaskGroup", "Runner"):
            return O("std")
        if name in ("Queue", "Lock", "Semaphore", "Event", "Condition", "BoundedSemaphore"):
            return L([], DATA) if name == "Queue" else O("std")
        return None

    def f_threading(self, path, name, args, kw, star, rest):
        if name in ("Thread", "Timer"):
            f = kw.get("target") or kw.get("function") or (args[1] if len(args) > 1 else None)
            a = kw.get("args") or (args[2] if name == "Timer" and len(args) > 2 else None)
            k = kw.get("kwargs")
            return O("thread", fn=f, args=a, kw=k)
        return O("std")

    def f_multiprocessing(self, path, name, args, kw, star, rest):
        if name.endswith("Process"):
            return O("thread", fn=kw.get("target"), args=kw.get("args"), kw=kw.get("kwargs"))
        return O("std")

    def m_thread(self, o, name, args, kw, rest):
        if name in ("start", "run") and o.p["fn"] is not None and not o.p.get("ran"):
            o.p["ran"] = self.i.phase == "start"
            a = self.i.iter(o.p["args"]) if o.p["args"] is not None else ([], None)
            k = o.p["kw"].d if type(o.p["kw"]) is M else {}
            self.i.call(o.p["fn"], a[0], {n: v for n, v in k.items() if type(n) is str}, a[1])
        return DATA

    def f_contextlib(self, path, name, args, kw, star, rest):
        if name == "suppress":
            return O("suppress")
        if name in ("redirect_stdout", "redirect_stderr", "AsyncExitStack", "ExitStack"):
            return O("std")
        return None

    def f_contextvars(self, path, name, args, kw, star, rest):
        if name == "ContextVar":
            return O("std", value=kw.get("default", NONE))
        return O("std")

    def f_collections(self, path, name, args, kw, star, rest):
        if name == "defaultdict":
            m = M(kw, rest)
            m.default = args[0] if args else None
            for a in args[1:]:
                self.update(m, a)
            return m
        if name in ("OrderedDict", "ChainMap", "Counter"):
            return self.builtin("dict", args, kw, star, rest) if name != "Counter" else M({}, DATA)
        if name == "deque":
            return self.builtin("list", args[:1], {}, star, rest)
        if name == "namedtuple" and len(args) > 1:
            k = K(None, self.i.frames[-1].mod, const(args[0]) or "tuple", [X("typing.NamedTuple")])
            names_ = strings(args[1])[0].replace(",", " ").split() if strings(args[1]) else []
            names_ = names_ or [e.v for e in self.i.iter(args[1])[0] if is_str(e)]
            k.ann = [(n, None) for n in names_]
            k.env = self.i.frames[-1].env
            return k
        return None

    def f_itertools(self, path, name, args, kw, star, rest):
        if name.startswith("chain"):
            src = (
                [e for a in args for e in self.i.iter(a)[0]]
                if name.endswith("from_iterable")
                else args
            )
            out = L()
            for a in src:
                self.list_method(out, "extend", [a], {})
            return out
        return None

    def f_enum(self, path, name, args, kw, star, rest):
        return DATA if name == "auto" else None

    def f_dataclasses(self, path, name, args, kw, star, rest):
        if name == "field":
            return O("field", first=None, kw=kw)
        if name == "dataclass":
            return args[0] if args else O("deco", deco=path, kw=kw)
        if name in ("asdict", "astuple") and args:
            return (
                self.own_method(args[0], "asdict", [], {})
                if type(args[0]) is I
                else self.plain(args)
            )
        if name == "replace" and args:
            out = []
            for q in flat(args[0]):
                if type(q) is I:
                    new = I(q.cls)
                    new.at, new.base = {**q.at, **kw}, q.base
                    q = new
                out.append(q)
            return union(*out)
        return None

    def f_attr(self, path, name, args, kw, star, rest):
        if name in ("ib", "field", "attrib"):
            return O("field", first=None, kw=kw)
        return O("deco", deco="attrs.define", kw=kw)

    f_attrs = f_attr

    def f_pydantic(self, path, name, args, kw, star, rest):
        name = name.rpartition(".")[2]
        if name == "Field":
            first = args[0] if args else None
            return O("field", first=first, kw=kw)
        if name in ("AliasChoices", "AliasPath"):
            return O("alias", first=args[0] if args else DATA)
        if name in ("ConfigDict", "SettingsConfigDict"):
            return M(kw, rest)
        if name == "PrivateAttr":
            return self.field_default(O("field", first=args[0] if args else None, kw=kw)) or NONE
        if name in (
            "field_validator",
            "model_validator",
            "validator",
            "root_validator",
            "computed_field",
            "field_serializer",
            "model_serializer",
        ):
            return O("deco", deco="pydantic." + name, kw=kw)
        if name == "create_model":
            k = K(
                None,
                self.i.frames[-1].mod,
                const(args[0]) if args else "Model",
                [X("pydantic.BaseModel")],
            )
            k.ann = [(n, None) for n in kw]
            k.env = self.i.frames[-1].env
            return k
        if name == "validate_call":
            return args[0] if args else O("deco", deco="pydantic.validate_call", kw=kw)
        if name == "SecretStr":
            return args[0] if args else DATA
        return self.plain(args)

    f_pydantic_settings = f_pydantic

    def f_json(self, path, name, args, kw, star, rest):
        a = args[0] if args else None
        if name in ("load", "loads") and a is not None:
            text = a
            if type(a) is O:
                text = a.p.get("text") or (
                    self.package_text(a.p["path"]) if "path" in a.p else None
                )
            if text is not None and is_str(text):
                try:
                    return self.from_py(json.loads(text.v))
                except (ValueError, RecursionError):
                    return DATA
            return self.plain([a])
        if self.i.heard is not None and args:
            self.i.heard.append(args[0])
        return NONE if name == "dump" else None

    def f_tomllib(self, path, name, args, kw, star, rest):
        a = args[0] if args else None
        text = a
        if type(a) is O:
            text = a.p.get("text") or (self.package_text(a.p["path"]) if "path" in a.p else None)
        if text is not None and is_str(text):
            try:
                return self.from_py(tomllib.loads(text.v))
            except (ValueError, RecursionError):
                return DATA
        return DATA

    f_tomli = f_tomllib

    # inspect.signature: enough for wrappers that bind their arguments to the wrapped function

    def sig_names(self, f):
        while type(f) in (F, P) and (type(f) is P or f.of is not None):
            f = f.fn if type(f) is P else f.of
        if type(f) is K:
            f = f.find("__init__")[0]
        if type(f) is not F:
            return None
        a = f.node.args
        out = [q.arg for q in (*a.posonlyargs, *a.args)]
        if f.me is not None or f.cls is not None and out[:1] in (["self"], ["cls"]):
            out = out[1:]
        return out + [q.arg for q in a.kwonlyargs]

    def a_sig(self, o, name):
        if name == "parameters":
            names_ = self.sig_names(o.p["fn"])
            if names_ is None:
                return M({}, DATA)
            return M({n: O("std", value=DATA, name=C(n)) for n in names_})
        return None if name in ("bind", "bind_partial", "replace") else DATA

    def m_sig(self, o, name, args, kw, rest):
        if name == "replace":
            return o
        if name in ("bind", "bind_partial"):
            m = M(kw, rest)
            for n, v in zip(self.sig_names(o.p["fn"]) or [], args, strict=False):
                m.d.setdefault(n, v)
            return O("bound", arguments=m)
        return DATA

    def a_bound(self, o, name):
        if name == "arguments" or name == "kwargs":
            return o.p["arguments"]
        return L() if name == "args" else None

    def m_bound(self, o, name, args, kw, rest):
        return NONE

    def f_inspect(self, path, name, args, kw, star, rest):
        if name == "signature" and args:
            return O("sig", fn=args[0])
        if name == "BoundArguments" and len(args) > 1:
            return O("bound", arguments=args[1])
        if name in ("getmembers", "getmembers_static") and args:
            out = []
            for q in flat(args[0]):
                at = {}
                if type(q) in (I, K):
                    for c in reversed((q.cls if type(q) is I else q).mro):
                        at |= c.at
                elif type(q) is N:
                    at = q.at
                want = (
                    strings(C(args[1].path.rpartition(".")[2]))
                    if len(args) > 1 and type(args[1]) is X
                    else []
                )
                for k in sorted(k for k in at if type(k) is str):
                    v = at[k]
                    if type(v) is F and type(q) is I and "static" not in v.marks:
                        v = v.bind(q)
                    if want == ["isclass"] and type(v) is not K:
                        continue
                    if (
                        want
                        and want[0]
                        in (
                            "isfunction",
                            "ismethod",
                            "iscoroutinefunction",
                            "isroutine",
                        )
                        and type(v) is not F
                    ):
                        continue
                    own = len(args) > 1 and type(args[1]) is F
                    if own and self.i.truth(self.i.call(args[1], [v])) is False:
                        continue
                    out.append(L([C(k), v], None, "tuple"))
            return L(out)
        if name == "isclass" and args:
            return C(type(args[0]) is K) if type(args[0]) in (K, F, C, M, L, I) else DATA
        if name in ("isfunction", "ismethod", "isroutine") and args:
            return C(type(args[0]) is F) if type(args[0]) in (K, F, C, M, L, I) else DATA
        if name in ("iscoroutinefunction", "isasyncgenfunction") and args and type(args[0]) is F:
            return C(type(args[0].node) is ast.AsyncFunctionDef)
        if name in ("isawaitable", "iscoroutine", "isasyncgen", "isgenerator"):
            return DATA
        if name == "isabstract" and args and type(args[0]) is K:
            fs = {k: f for c in reversed(args[0].mro) for k, f in c.at.items()}
            return C(any(type(f) is F and "abstract" in f.marks for f in fs.values()))
        if name == "getmodule" and args and type(args[0]) in (F, K):
            return args[0].mod
        if name == "getdoc" and args:
            return self.i.getattr(args[0], "__doc__")
        return DATA

    def f_importlib(self, path, name, args, kw, star, rest):
        i = self.i
        if name in ("import_module", "__import__"):
            out = []
            for q in flat(args[0]) if args else ():
                if is_str(q):
                    n = q.v
                    if n.startswith("."):
                        pkg = (
                            const(self.arg(args, kw, 1, "package") or NONE) or i.frames[-1].mod.name
                        )
                        up = len(n) - len(n.lstrip("."))
                        base = pkg.split(".")
                        base = base[: len(base) - up + 1]
                        n = ".".join([*base, n.lstrip(".")])
                    m = i.load(n)
                    if m is not None:
                        out.append(m)
                    elif i.find(n.partition(".")[0]) is None:
                        i.used.add(n.partition(".")[0])
                        out.append(X(n))
                    else:
                        out.append(gap(f"missing module {n}"))
                elif type(q) is S and type(q.p[0]) is str and q.p[0].endswith("."):
                    out += self.submodules(q.p[0].strip("."), False)
                else:
                    if taint(q) is not None:
                        i.effect("exec", "*", taint(q).n, "loads the named code into the server")
                    out.append(gap("a module chosen while running"))
            return union(*out) if out else DATA
        if name.startswith("resources."):
            f = name.partition(".")[2]
            if f in ("files", "path", "read_text", "open_text"):
                m = args[0] if args else NONE
                if is_str(m):
                    m = i.find(m.v)
                if type(m) is N:
                    d = "$PKG/" + (m.rel.rpartition("/")[0] if m.file else m.rel)
                    got = C(d) if f == "files" else self.join([C(d), *args[1:2]])
                    if f == "path":
                        return O("ctx", value=got)
                    return got if f == "files" else self.package_text(got) or DATA
                return C("$PKG/data")
            return args[0] if args else DATA
        if name == "metadata.entry_points":
            i.dynamic = i.dynamic or "tools may come from plug-ins that are installed separately"
            return L([], gap("a plug-in that is installed separately"))
        if name.startswith("metadata"):
            return DATA
        if name.startswith("util."):
            if name.endswith("spec_from_file_location") and len(args) > 1:
                p = taint(args[1])
                if p is not None:
                    i.effect("exec", "*", p.n, "loads the named file into the server")
                return O("spec", file=args[1])
            if (
                name.endswith("module_from_spec")
                and args
                and type(args[0]) is O
                and args[0].t == "spec"
            ):
                out = []
                for q in flat(args[0].p["file"]):
                    if is_str(q) and q.v.startswith("$PKG/") and q.v.endswith(".py"):
                        m = i.load(self.dotted(q.v[5:]))
                        if m is not None:
                            out.append(m)
                return union(*out) if out else gap("a module loaded from a file")
            return DATA
        if name == "reload" and args:
            return args[0]
        return DATA

    def dotted(self, rel_):
        for base in self.i.paths:
            try:
                r = (self.i.root / rel_).relative_to(base).as_posix()
            except ValueError:
                continue
            return re.sub(r"(/__init__)?\.py$", "", r).replace("/", ".")
        return re.sub(r"\.py$", "", rel_).replace("/", ".")

    def m_spec(self, o, name, args, kw, rest):
        return NONE

    def a_spec(self, o, name):
        return o

    def submodules(self, name, load=False):
        out = []
        m = self.i.find(name)
        if m is None:
            return out
        d = m.file.parent if m.file is not None else self.i.root / m.rel
        for f in sorted(d.iterdir())[:300]:
            n = f.stem if f.suffix == ".py" else f.name if (f / "__init__.py").is_file() else None
            if n and n != "__init__":
                got = self.i.load(f"{name}.{n}")
                if got is not None:
                    out.append(got)
        return out

    def f_pkgutil(self, path, name, args, kw, star, rest):
        if name in ("iter_modules", "walk_packages"):
            src = self.arg(args, kw, 0, "path")
            prefix = self.arg(args, kw, 1, "prefix")
            els = self.i.iter(src)[0] if src is not None else []
            out = []
            for q in els:
                for pth in strings(q):
                    if not pth.startswith("$PKG"):
                        continue
                    d = self.i.root / pth[5:]
                    if not d.is_dir():
                        continue
                    for f in sorted(d.iterdir())[:300]:
                        pkg = (f / "__init__.py").is_file()
                        n = f.stem if f.suffix == ".py" else f.name if pkg else None
                        if not n or n == "__init__":
                            continue
                        full = concat([prefix, C(n)]) if prefix is not None else C(n)
                        out.append(L([DATA, full, C(pkg)], None, "modinfo"))
            return L(out)
        if name == "get_data":
            return DATA
        return None

    def f_glob(self, path, name, args, kw, star, rest):
        if name in ("glob", "iglob") and args:
            v = self.pathstr(args[0])
            if is_str(v) and v.v.startswith("$PKG"):
                d, _, pat = v.v.rpartition("/")
                got = self.package_dir(C(d.replace("/**", "")), pat, "**" in v.v)
                if got is not None:
                    return got
            base = []
            for p in pieces(v):
                first = p[0]
                if type(first) is str and "*" in first:
                    base.append(C(first[: first.index("*")].rpartition("/")[0] or "."))
                else:
                    base.append(mk([x.split("*")[0] if type(x) is str else x for x in p]))
            d = union(*base)
            root = kw.get("root_dir")
            if root is not None and some(root):
                d = root
            self.file("file_read", d)
            return L([], self.inside(d))
        return None

    def f_pathlib(self, path, name, args, kw, star, rest):
        name = name.rpartition(".")[2] if name.count(".") else name
        if name in (
            "Path",
            "PurePath",
            "PosixPath",
            "PurePosixPath",
            "WindowsPath",
            "PureWindowsPath",
        ):
            return self.join(args) if args else C(".") if star is None else derive(star)
        if name == "home":
            return C("~")
        if name == "cwd":
            return C("$CWD")
        return DATA

    def f_tempfile(self, path, name, args, kw, star, rest):
        if name in ("gettempdir", "gettempprefix"):
            return C("$TMPDIR")
        got = self.temp(args, kw, name)
        if name == "TemporaryDirectory":
            return O("tmpdir", path=got)
        if name == "mkdtemp":
            return got
        if name == "mkstemp":
            return L([DATA, got], None, "tuple")
        return O("file", path=got, name=got)

    def a_tmpdir(self, o, name):
        return o.p["path"] if name == "name" else None

    def m_tmpdir(self, o, name, args, kw, rest):
        return DATA

    def f_os(self, path, name, args, kw, star, rest):
        i = self.i
        a0 = (
            args[0]
            if args
            else next((kw[k] for k in ("path", "src", "file", "name") if k in kw), None)
        )
        if a0 is not None and any(k in kw and some(kw[k]) for k in ("dir_fd", "src_dir_fd")):
            p = taint(a0)
            a0 = p if p is not None else gap("relative to an open folder")
            args = [a0, *args[1:]]
        if name == "getenv":
            return self.env(
                strings(a0) if a0 is not None else [], a0, self.arg(args, kw, 1, "default")
            )
        if name.startswith("environ."):
            return self.m_env(O("env"), name[8:], args, kw, rest)
        if name.startswith("path."):
            return self.os_path(name[5:], args, kw)
        if name in ("getcwd", "getcwdb"):
            return C("$CWD")
        if name in T.OSREAD:
            v = a0 if a0 is not None else C(".")
            got = self.package_dir(v) if name in ("listdir", "scandir") else None
            if got is not None:
                return L([self.str_attr(e, "name") for e in got.els]) if name == "listdir" else got
            self.file("file_read", v)
            if name in ("walk", "fwalk"):
                return L([], L([self.inside(v), L([], DATA), L([], DATA)], None, "tuple"))
            if name == "listdir":
                return L([], DATA)
            return L([], O("entry", path=self.inside(v)))
        if name in T.OSMETA:
            self.file("file_read", a0, "metadata only")
            return DATA
        if name in T.OSWRITE:
            self.file("file_write", a0)
            return NONE
        if name in T.OSTWO:
            self.file("file_write", a0)
            self.file("file_write", self.arg(args, kw, 1, "dst"))
            return NONE
        if name in ("symlink", "link"):
            self.file("file_write", self.arg(args, kw, 1, "dst"))
            return NONE
        if name == "open":
            flags = args[1] if len(args) > 1 else kw.get("flags")
            names_ = (
                [q.path.rpartition(".")[2] for q in flat(flags) if type(q) is X] if flags else []
            )
            text = (
                i.text(i.node.args[1]) if type(i.node) is ast.Call and len(i.node.args) > 1 else ""
            )
            names_ += re.findall(r"O_\w+", text)
            known = names_ or const(flags or NONE) == 0
            if set(names_) & {"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC"}:
                self.file("file_write", a0)
            elif known:
                self.file("file_read", a0)
            else:  # as an ``opener`` it gets the flags of the open() that calls it
                i.gap("a file opened with flags that were not read")
            return O("file", path=self.pathstr(a0) if a0 is not None else DATA)
        if name == "fdopen":
            return O("file", path=DATA)
        if name in ("system", "popen"):
            self.run(a0, True)
            return O("proc") if name == "popen" else DATA
        if re.match(r"(exec[lv]|spawn[lv])", name):
            at = 1 if name.startswith("spawn") else 0
            if name[5:6] == "l" or name[4:5] == "l":
                self.run(L(args[at:]), False)
            else:
                self.run(args[at] if len(args) > at else DATA, False)
            return DATA
        if name == "startfile":
            i.effect("exec", "open", None, "opens the default app")
            return NONE
        if name == "fspath":
            return self.pathstr(a0)
        if name in ("putenv", "unsetenv", "chdir"):
            return NONE
        return DATA

    def os_path(self, name, args, kw):
        a0 = args[0] if args else kw.get("path")
        if a0 is None:
            return DATA
        if name == "join":
            return self.join(args)
        if name in ("abspath", "realpath", "normpath", "expanduser", "expandvars", "normcase"):
            return self.pathstr(a0)
        if name == "dirname":
            return self.parent(a0)
        if name == "basename":
            return union(*[self.tail(p) for p in pieces(self.pathstr(a0))])
        if name in T.PATHMOD:
            self.file("file_read", a0, "metadata only")
            return DATA
        if name in ("split", "splitext"):
            v = const(a0)
            if type(v) is str:
                a, dot, b = v.rpartition("." if name == "splitext" else "/")
                return L(
                    [
                        C(a or v if name == "splitext" else a),
                        C(dot + b if name == "splitext" else b),
                    ],
                    None,
                    "tuple",
                )
            if name == "split":
                return L([self.parent(a0), derive(a0)], None, "tuple")
            return L([derive(a0) if type(a0) is not S else a0, DATA], None, "tuple")
        if name in ("relpath", "commonpath", "commonprefix"):
            return self.plain(args)
        return DATA

    def a_entry(self, o, name):
        return o.p["path"] if name == "path" else DATA if name == "name" else None

    def m_entry(self, o, name, args, kw, rest):
        return DATA

    def m_env(self, o, name, args, kw, rest):
        if name in ("get", "pop", "setdefault") and args:
            return self.env(strings(args[0]), args[0], self.arg(args, kw, 1, "default"))
        if name in ("copy",):
            return M({}, cfg())
        if name in ("items", "values", "keys"):
            return L([], L([DATA, cfg()], None, "tuple") if name == "items" else cfg())
        return NONE

    def f_dotenv(self, path, name, args, kw, star, rest):
        name = name.rpartition(".")[2]
        if name in ("load_dotenv", "dotenv_values", "set_key"):
            p = self.arg(args, kw, 0, "dotenv_path")
            p = p if p is not None and some(p) else C(".env")
            self.file(
                "file_write" if name == "set_key" else "file_read",
                p,
                "settings file, when there is one",
            )
            return M({}, cfg()) if name == "dotenv_values" else DATA
        return C(".env") if name == "find_dotenv" else DATA

    def f_decouple(self, path, name, args, kw, star, rest):
        return self.env(strings(args[0]) if args else [], None, self.arg(args, kw, 1, "default"))

    def f_shutil(self, path, name, args, kw, star, rest):
        src, dst = self.arg(args, kw, 0, "src", "path"), self.arg(args, kw, 1, "dst")
        if name in ("copy", "copy2", "copyfile", "copytree"):
            self.file("file_read", src)
            self.file("file_write", dst)
            return dst or DATA
        if name == "move":
            self.file("file_write", src)
            self.file("file_write", dst)
            return dst or DATA
        if name in ("rmtree", "chown", "copystat", "copymode"):
            self.file("file_write", src if name in ("rmtree", "chown") else dst)
            return NONE
        if name == "make_archive":
            self.file("file_read", self.arg(args, kw, 2, "root_dir"))
            self.file("file_write", self.arg(args, kw, 0, "base_name"))
            return self.arg(args, kw, 0, "base_name") or DATA
        if name == "unpack_archive":
            self.file("file_read", self.arg(args, kw, 0, "filename"))
            self.file("file_write", self.arg(args, kw, 1, "extract_dir"))
            return NONE
        if name == "which":
            return union(self.arg(args, kw, 0, "cmd") or DATA, NONE)
        if name in ("copyfileobj", "disk_usage"):
            return DATA
        return DATA

    # A log file set up at start is written by every call that logs. ``sinks``: (logger, effects)

    LOGS = re.compile(r"(info|warning|warn|error|exception|critical|log|success|fatal)$")

    def sink(self, name, go):
        """Follows *go*, which opens a log file, and remembers what it did for logger *name*."""
        i = self.i
        before, i.cur = i.cur, type(i.cur)()
        try:
            out = go()
        finally:
            got, i.cur = i.cur, before
            before.add(got)
        files = [e for e in got.eff.values() if e["kind"] == "file_write"]
        if files and name is not None:
            i.sinks.append((name, files))
        return out, files

    def logged(self, name):
        """A logger is used."""
        i = self.i
        if i.phase != "tools":
            return
        for at, files in i.sinks:
            if at == name or at == "" and name != "loguru" or name.startswith(at + "."):
                for e in files:
                    i.cur.put((e["kind"], e["target"], e["param"]), e)

    def f_logging(self, path, name, args, kw, star, rest):
        last = name.rpartition(".")[2]
        if "FileHandler" in last:
            f = self.arg(args, kw, 0, "filename")
            _, files = self.sink(None, lambda: self.file("file_write", f, "log file"))
            return O("handler", True, files=files)
        if last == "basicConfig":
            if "filename" in kw:
                self.sink("", lambda: self.file("file_write", kw["filename"], "log file"))
            for h in self.i.iter(kw["handlers"])[0] if "handlers" in kw else ():
                self.handler("", h)
            return NONE
        if last == "getLogger":
            n = args[0] if args else kw.get("name")
            n = (strings(n) or ["?"])[0] if n is not None and some(n) else ""
            return O("logger", name=n)
        if last == "LoggerAdapter" and args:
            return args[0]
        if last == "dictConfig" and args:
            return self.log_table(args[0])
        if self.LOGS.match(last) and name == last:
            self.logged("")
            return NONE
        return O("std")

    def handler(self, name, h):
        for q in flat(h):
            q = q.base if type(q) is I and q.base is not None else q
            if type(q) is O and q.t == "handler" and q.p["files"]:
                self.i.sinks.append((name, q.p["files"]))

    def log_table(self, m):
        """``logging.config.dictConfig``: file handlers of the table."""
        hs = m.d.get("handlers") if type(m) is M else None
        for h in hs.d.values() if type(hs) is M else ():
            if type(h) is M and "filename" in h.d:
                f = h.d["filename"]
                self.sink("", lambda f=f: self.file("file_write", f, "log file"))
        return NONE

    def m_logger(self, o, name, args, kw, rest):
        if name == "addHandler" and args:
            self.handler(o.p["name"], args[0])
        elif name == "getChild" and args:
            return O("logger", name=f"{o.p['name']}.{(strings(args[0]) or ['?'])[0]}")
        elif self.LOGS.match(name):
            self.logged(o.p["name"])
        return DATA

    def m_handler(self, o, name, args, kw, rest):
        return NONE

    def f_loguru(self, path, name, args, kw, star, rest):
        last = name.rpartition(".")[2]
        if last == "add" and args:
            v = args[0]
            if any(type(q) in (C, S, D) for q in flat(v)):
                self.sink("loguru", lambda: self.file("file_write", v, "log file"))
        elif self.LOGS.match(last):
            self.logged("loguru")
        return X("loguru.logger")

    def f_argparse(self, path, name, args, kw, star, rest):
        if name in ("ArgumentParser",):
            return O("argparse", True, opts={}, subs=[], defaults={})
        if name == "Namespace":
            return M(kw, rest)
        return DATA

    def m_argparse(self, o, name, args, kw, rest):
        opts = o.p.setdefault("opts", {})
        if name == "add_argument":
            names_ = [a.v for a in args if is_str(a)]
            dest = const(kw.get("dest", NONE)) or None
            if dest is None:
                long = [n for n in names_ if n.startswith("--")]
                dest = (long or names_ or ["?"])[0].lstrip("-").replace("-", "_")
            act = const(kw.get("action", NONE))
            v = kw.get("default")
            if v is None and act in ("store_true", "store_false"):
                v = C(act == "store_false")
            opts[dest] = v if v is not None else NONE
            return O("std")
        if name in ("add_argument_group", "add_mutually_exclusive_group"):
            return o
        if name == "add_subparsers":
            d = const(kw.get("dest", NONE))
            if d:
                opts[d] = NONE
            return O("subparsers", True, of=o)
        if name == "set_defaults":
            for k, v in kw.items():
                o.p["defaults"][k] = v
            return NONE
        if name in ("parse_args", "parse_known_args", "parse_intermixed_args"):
            ns = O("args", True, of=o)
            return ns if name != "parse_known_args" else L([ns, L([], cfg("argv"))], None, "tuple")
        return NONE

    def m_subparsers(self, o, name, args, kw, rest):
        p = O("argparse", True, opts=o.p["of"].p["opts"], subs=[], defaults={})
        o.p["of"].p["subs"].append(p)
        return p

    def a_args(self, o, name):
        src = o.p["of"]
        if type(name) is not str:
            return cfg()
        got = [q.p["defaults"][name] for q in [src, *src.p["subs"]] if name in q.p["defaults"]]
        if got:
            return union(*got)
        if name in src.p["opts"]:
            return union(src.p["opts"][name], cfg(name))
        return cfg(name)

    def m_args(self, o, name, args, kw, rest):
        return self.i.call(self.a_args(o, name), args, kw)

    def f_datetime(self, path, name, args, kw, star, rest):
        return DATA

    f_uuid = f_time = f_random = f_secrets = f_hashlib = f_math = f_datetime
    f_hmac = f_statistics = f_calendar = f_zoneinfo = f_decimal = f_locale = f_datetime

    def f_platform(self, path, name, args, kw, star, rest):
        return DATA

    def f_getpass(self, path, name, args, kw, star, rest):
        return DATA

    def f_re(self, path, name, args, kw, star, rest):
        self.i.callbacks(args, kw)
        if name in ("sub", "subn") and len(args) > 2:
            return derive(args[2]) if not is_str(args[2]) else DATA
        if name == "compile":
            return O("std")
        return derive(args[1]) if len(args) > 1 and not is_str(args[1]) else DATA

    def f_io(self, path, name, args, kw, star, rest):
        if name in ("StringIO", "BytesIO"):
            return O("std", value=DATA)
        return None

    def f_queue(self, path, name, args, kw, star, rest):
        return L([], DATA)

    def f_concurrent(self, path, name, args, kw, star, rest):
        if name.endswith("as_completed") and args:
            els, more = self.i.iter(args[0])
            return L(els, more)
        return O("std")

    def f_socket(self, path, name, args, kw, star, rest):
        if name in ("socket",):
            unix = "AF_UNIX" in self.i.text(self.i.node) if type(self.i.node) is ast.Call else False
            return O("sock", unix=unix)
        if name in ("create_connection",):
            self.socket(args, kw)
            return O("sock", unix=False)
        if name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
            v = args[0] if args else None
            p = taint(v) if v is not None else None
            if p is not None:
                self.i.effect("net_read", "*", p.n, "name lookup")
            return DATA
        return DATA

    def f_webbrowser(self, path, name, args, kw, star, rest):
        self.i.effect("exec", "open", None, "opens the default browser")
        return DATA

    def f_keyring(self, path, name, args, kw, star, rest):
        self.i.gap("uses the system's key store (keyring)", False)
        return cfg("keyring")

    # ----- command lines: click, typer, fire

    def f_click(self, path, name, args, kw, star, rest):
        name = name.rpartition(".")[2]
        if name in ("command", "group"):
            if args and type(args[0]) is F:
                return self.command(args[0], group=name == "group")
            return O("deco", deco="click." + name, kw=kw, cmd=True)
        if name in (
            "option",
            "argument",
            "version_option",
            "pass_context",
            "password_option",
            "pass_obj",
        ):
            if name.startswith("pass_") and args:
                return args[0]
            n = "option" if name in ("option", "argument") else name
            return O("deco", deco="click." + n, kw=kw, names=tuple(a.v for a in args if is_str(a)))
        if name in ("get_app_dir",):
            return self.join([C("~/.config"), args[0] if args else DATA])
        if name in ("Group", "CommandCollection"):
            return O("cmd", True, fn=None, subs=[], opts={})
        if name == "launch":
            self.i.effect("exec", "open", None, "opens the default app")
        return DATA

    f_asyncclick = f_rich_click = f_click

    def f_typer(self, path, name, args, kw, star, rest):
        if name == "Typer":
            return O("cmd", True, fn=None, subs=[], opts={})
        if name in ("Option", "Argument"):
            first = args[0] if args else kw.get("default", NONE)
            env = kw.get("envvar")
            return union(first, cfg(strings(env)[0] if env is not None and strings(env) else None))
        if name == "run" and args:
            return self.run_command(self.command(args[0]))
        if name == "get_app_dir":
            return self.join([C("~/.config"), args[0] if args else DATA])
        return DATA

    def f_fire(self, path, name, args, kw, star, rest):
        if args:
            self.i.gap("start-up through python-fire")
            for q in flat(args[0]):
                if type(q) is F:
                    self.i.call(q, [], {}, None, cfg())
                elif type(q) in (K, I):
                    q = self.i.make(q, [], {}, None, cfg()) if type(q) is K else q
                    for f in list(q.cls.at.values()):
                        if type(f) is F and not f.name.startswith("_") and not f.marks:
                            self.i.call(f.bind(q), [], {}, None, cfg())
        return DATA

    def command(self, v, parent=None, group=False, kw=None):
        if type(v) is O and v.t == "cmd":
            c = v
        else:
            c = O(
                "cmd",
                True,
                fn=v,
                subs=[],
                opts=dict(v.at.get("__opts__", {})) if type(v) is F else {},
            )
        if parent is not None:
            if group and parent.p["fn"] is None and type(v) is F and kw is not None and not kw:
                parent.p["fn"] = v
                return v
            parent.p["subs"].append(c)
        return c if parent is None or type(v) is not F else c if group else c

    def command_option(self, v, d):
        store = (
            v.p["opts"]
            if type(v) is O and v.t == "cmd"
            else v.at.setdefault("__opts__", {})
            if type(v) is F
            else {}
        )
        names_ = d.p.get("names") or ()
        plain = [n for n in names_ if not n.startswith("-")]
        long = [n for n in names_ if n.startswith("--")]
        dest = (plain or [max(long, key=len) if long else "?"])[0]
        dest = dest.split("/")[0].lstrip("-").replace("-", "_").lower()
        k = d.p["kw"]
        dv = k.get("default")
        if dv is None and "is_flag" in k:
            dv = FALSE
        ev = strings(k["envvar"])[0] if "envvar" in k and strings(k["envvar"]) else dest
        store[dest] = union(dv, cfg(ev)) if dv is not None else union(NONE, cfg(ev))

    def m_cmd(self, o, name, args, kw, rest):
        if name in ("command", "group", "callback", "result_callback"):
            if args and type(args[0]) in (F,):
                return self.command(args[0], o, group=name != "command")
            return O(
                "deco",
                deco="click." + ("group" if name != "command" else name),
                kw=kw,
                cmd=True,
                parent=o,
            )
        if name in ("add_command", "add_typer"):
            for q in flat(args[0]) if args else ():
                if type(q) is O and q.t == "cmd":
                    o.p["subs"].append(q)
            return NONE
        if name in ("main", "__call__", "invoke", "callback"):
            return self.run_command(o)
        return DATA

    def run_command(self, o, seen=None):
        """Follows a command and its subcommands; only those that start a server count."""
        i = self.i
        seen = seen if seen is not None else set()
        if id(o) in seen:
            return DATA
        seen.add(id(o))
        fn = o.p["fn"]
        if type(fn) is F:
            kw = {}
            names_ = [a.arg for a in (*fn.node.args.args, *fn.node.args.kwonlyargs)]
            for n in names_:
                if n in o.p["opts"]:
                    kw[n] = o.p["opts"][n]
            skip = {n: O("std") for n in names_[:1] if n in ("ctx", "context")}
            i.call(fn, [], {**skip, **kw}, None, cfg() if len(kw) < len(names_) else None)
        elif type(fn) in (P, B):
            i.call(fn, [])
        subs = o.p["subs"]

        def rank(c):
            f = c.p["fn"]
            n = f.name.lower() if type(f) is F else ""
            good = [w for w in ("mcp", "serve", "server", "stdio", "run", "start") if w in n]
            return -len(good)

        for c in sorted(subs, key=rank)[:30]:
            before, ran = i.cur, len(i.ran)
            regs = len(i.servers)
            i.cur = type(before)()
            i.cond += 1
            try:
                self.run_command(c, seen)
            finally:
                got, i.cur = i.cur, before
                i.cond -= 1
            if len(i.ran) > ran or len(i.servers) > regs:
                before.add(got)
            if len(i.ran) > ran and any(s.p.get("regs") or s.p.get("hs") for s in i.servers):
                break
        return DATA

    # ----- base classes from a library

    def make_base(self, inst, args, kw):
        """The library's part of an instance whose class extends a library class."""
        if inst.base is not None:
            return
        for path in inst.cls.ext:
            path = self.canon(path)
            root, last = path.partition(".")[0], path.rpartition(".")[2]
            two = ".".join(path.split(".")[:2])
            if SERVER.match(path) or LOWSERVER.match(path):
                inst.base = self.call(path, args, kw)
                inst.base.p["inst"] = inst
                return
            if root in T.HTTP and last in ("Session", "Client", "AsyncClient", "ClientSession"):
                inst.base = self.call(path, args, kw)
                return
            if last == "MCPMixin":
                return
            if root in ("mcp", "fastmcp") and last in ("Tool", "FunctionTool"):
                got = self.call(path, args, kw)
                inst.base = got if type(got) is O else None
                return
            if root in T.STDLIB or root in T.PURE or two in T.PURE or root in T.HTTP:
                continue
            if last in ("Exception",) or last.endswith("Error"):
                return
            got = self.i.scratch(lambda p=path: self.call(p, args, kw))
            if type(got) is O:
                inst.base = got
                return

    # used by services.py
    _param = staticmethod(param)
