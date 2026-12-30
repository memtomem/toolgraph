"""An interpreter that follows Python code without running it.

It walks the syntax tree with values that say where something comes from (``values.py``), takes both
sides of a branch it cannot decide, and notes every library call that reaches outside. What such a
call means is in ``libs.py``.
"""

import ast
import builtins
import re
import sys
import time
import warnings
from pathlib import Path

import values
from values import (
    DATA,
    EPOCH,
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
    derive,
    flat,
    fp,
    gap,
    is_str,
    mk,
    old,
    param,
    pieces,
    some,
    strings,
    taint,
    union,
)

warnings.filterwarnings("ignore", category=SyntaxWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
BUILTINS = frozenset(dir(builtins))
MAX_DEPTH = 60
MAX_FILE = 4_000_000
SKIP_DECORATORS = {"overload", "final", "override", "lru_cache", "cache", "alru_cache"}
MARKS = {
    "staticmethod": "static",
    "classmethod": "class",
    "property": "prop",
    "cached_property": "prop",
    "functools.cached_property": "prop",
    "contextmanager": "cm",
    "asynccontextmanager": "cm",
    "abstractmethod": "abstract",
    "abstractproperty": "prop",
    "computed_field": "prop",
    "hybrid_property": "prop",
}


class Budget(Exception):
    """Time is up."""


class CutShort(Exception):
    """One piece of start-up work takes too long, and registers no tool."""

    def __init__(self, frame):
        super().__init__()
        self.frame = frame


class Col:
    """What was found on the way: effects, gaps and the functions followed."""

    __slots__ = ("eff", "gaps", "fns", "hot", "made")

    def __init__(self):
        self.eff, self.gaps, self.fns, self.hot, self.made = {}, {}, {}, set(), {}

    def add(self, other):
        for k, e in other.eff.items():
            self.put(k, e)
        self.gaps.update(other.gaps)
        self.made.update(other.made)
        for k, f in other.fns.items():
            self.fns.setdefault(k, f)
        self.hot |= other.hot

    def put(self, k, e):
        """Keeps the first line that shows an effect, but a real read before a mere look."""
        have = self.eff.get(k)
        if (
            have is None
            or "metadata only" in (have["note"] or "")
            and "metadata only" not in (e["note"] or "")
        ):
            self.eff[k] = e


class Env:
    __slots__ = ("vars", "parent", "mod", "kind", "globs", "nonl", "cond")

    def __init__(self, vars_, parent, mod, kind):
        self.vars, self.parent, self.mod, self.kind = vars_, parent, mod, kind
        self.globs = self.nonl = ()
        self.cond = 0


class Frame:
    __slots__ = ("fn", "env", "mod", "rets", "yields", "loops", "me", "began", "clock")

    def __init__(self, fn, env, mod, me=None):
        self.fn, self.env, self.mod, self.me = fn, env, mod, me
        self.rets, self.yields, self.loops, self.began = [], [], [], 0


class Info:
    """Facts about one function that need a walk over its body."""

    __slots__ = ("gen", "globs", "nonl")

    def __init__(self, node):
        self.gen, self.globs, self.nonl = False, set(), set()
        todo = list(node.body) if isinstance(node.body, list) else [node.body]
        while todo:
            n = todo.pop()
            t = type(n)
            if t in (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda):
                continue
            if t is ast.Yield or t is ast.YieldFrom:
                self.gen = True
            elif t is ast.Global:
                self.globs.update(n.names)
            elif t is ast.Nonlocal:
                self.nonl.update(n.names)
            todo.extend(ast.iter_child_nodes(n))


class Interp:
    def __init__(self, root, paths, deps=None, deadline=None):
        self.root = Path(root)
        self.paths = [Path(p) for p in paths]
        self.deps = [Path(p) for p in deps or []]
        self.mods = {}
        self.order = []
        self.startup = Col()
        self.cur = self.startup
        self.frames = []
        self.node = None
        self.cond = 0
        self.depth = 0
        self.steps = 0
        self.deadline = deadline or time.monotonic() + 15
        self.cache = {}
        self.cache_on = False
        self.active = {}
        self.cut = 1 << 30
        self.keyobj = {}
        self.counts = {}
        self.cost = {}
        self.muts = 0
        self.info = {}
        self.log = []
        self.servers = []
        self.sinks = []
        self.heard = None
        self.stems = {}
        self.made = {}
        self.environ = {}
        self.needs = frozenset()
        self.sowing = False
        self.lifespans = []
        self.toolobjs = []
        self.ran = []
        self.errors = []
        self.unresolved = {}
        self.used = set()
        self.dynamic = None
        self.phase = "start"
        self.kids = {}
        self.anncache = {}
        self.commands = []
        self.inmodule = 0
        self.progress = 0
        self.clock = time.monotonic()
        self.relay = False
        self.timed = False
        self.logged = 0
        self._lifespan = None
        import libs

        self.lib = libs.Libs(self)
        self.EV = {
            getattr(ast, n[2:]): getattr(self, n)
            for n in dir(self)
            if n.startswith("e_") and hasattr(ast, n[2:])
        }
        self.EX = {
            getattr(ast, n[2:]): getattr(self, n)
            for n in dir(self)
            if n.startswith("x_") and hasattr(ast, n[2:])
        }

    # ----- notes

    def loc(self, node=None, mod=None):
        mod = mod or (self.frames[-1].mod if self.frames else None)
        node = node or self.node
        return f"{mod.rel if mod else '?'}:{getattr(node, 'lineno', 1)}"

    def text(self, node):
        try:
            t = ast.unparse(node)
        except Exception:
            return "?"
        t = " ".join(t.split())
        return t if len(t) <= 60 else t[:57] + "..."

    def effect(self, kind, target, param_=None, note=None):
        self.cur.put(
            (kind, target, param_),
            {
                "kind": kind,
                "target": target,
                "param": param_,
                "evidence": self.loc(),
                "how": "static",
                "note": note,
            },
        )
        self.touch()

    def gap(self, why, place=True):
        if place and self.frames:
            why = f"{why} at {self.loc()}"
        self.cur.gaps.setdefault(why, 1)
        self.touch()

    def touch(self):
        if self.frames and self.frames[-1].fn is not None:
            self.cur.hot.add(id(self.frames[-1].fn.node))

    def scratch(self, fn):
        """What *fn* gives, its effects thrown away."""
        keep, self.cur = self.cur, Col()
        try:
            return fn()
        finally:
            self.cur = keep

    def run_lifespans(self):
        """What the start-up hooks hand to the tools."""
        out = []
        for server, fn in self.lifespans:
            got = self.call(fn, [server])
            out.append(self.enter(got))
        self.lifespans = []
        if out:
            had = [self._lifespan] if self._lifespan is not None else []
            self._lifespan = union(*had, *out)

    def lifespan_value(self):
        if self._lifespan is not None:
            return self._lifespan
        return gap("what the start-up hook hands over")

    def tick(self, n=1):
        self.steps += n
        if self.steps & 255 < n and time.monotonic() > self.deadline:
            raise Budget

    # ----- modules

    def find(self, name):
        """The module *name* of the package (or of --deps), not run yet, or None."""
        if name in self.mods:
            return self.mods[name]
        found = None
        tail = name.replace(".", "/")
        for n, base in enumerate([*self.paths, *self.deps]):
            lib = n >= len(self.paths)
            for f in (base / tail / "__init__.py", base / f"{tail}.py"):
                if f.is_file():
                    found = N(name, f, self.rel(f, base, lib))
                    break
            else:
                d = base / tail
                if d.is_dir() and not lib and any(d.glob("**/*.py")):
                    found = N(name, None, self.rel(d, base, lib))
                    found.state = 2
            if found:
                found.lib = lib
                break
        self.mods[name] = found
        return found

    def nearby(self, name, mod):
        """A module that is found when the program runs from its own folder, or as ``src.x``."""
        if self.find(name.partition(".")[0]) is not None:
            return name
        at = (
            mod.name.split(".")
            if mod.file is None or mod.file.name == "__init__.py"
            else mod.name.split(".")[:-1]
        )
        tries = [".".join([*at[:n], name]) for n in range(len(at), 0, -1)]
        if name.startswith("src."):
            tries += [name[4:], *[".".join([*at[:n], name[4:]]) for n in range(len(at), 0, -1)]]
        root = name.partition(".")[0]
        if root in self.lib.known_roots() or root.lower() in self.needs:
            return name  # a library, also when a file of the package has its name

        def is_ours(t):
            m = self.find(t)
            return m is not None and m.file is not None and m is not mod

        for t in tries:
            if is_ours(t):
                return t
        same = self.stems.get(root, ())  # a folder of the package that the program puts on sys.path
        full = f"{same[0]}{name[len(root) :]}" if len(same) == 1 else name
        return full if is_ours(full) else name

    def rel(self, f, base, lib):
        if lib:
            return "site-packages/" + f.relative_to(base).as_posix()
        return f.relative_to(self.root).as_posix()

    def load(self, name):
        """The module, its top level followed. None when it is not in the package."""
        m = self.find(name)
        if m is None:
            return None
        if m.state == 0:
            if "." in name:
                self.load(name.rsplit(".", 1)[0])
            self.run_module(m)
        return m

    def parse(self, m):
        if m.tree is not None or m.file is None:
            return
        m.tree = ast.Module([], [])
        try:
            if m.file.stat().st_size > MAX_FILE:
                self.errors.append(f"{m.rel} is too large")
                return
            m.src = m.file.read_bytes().decode("utf-8", "replace").lstrip("\ufeff")
            m.tree = self.parse_text(m)
        except (SyntaxError, ValueError, RecursionError, MemoryError, OSError) as exc:
            line = getattr(exc, "lineno", None)
            self.errors.append(f"{m.rel} could not be parsed" + (f" (line {line})" if line else ""))
            return
        for n in ast.walk(m.tree):
            t = type(n)
            if t is ast.Global:
                m.globs.update(n.names)
            elif t is ast.Attribute and type(n.ctx) is ast.Store:
                self.kids[n.attr] = self.kids.get(n.attr, 0) + 1

    def parse_text(self, m):
        """The syntax tree. Of a file with syntax this Python does not know, the parts it does."""
        try:
            return ast.parse(m.src)
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", None)
        plain = re.sub(r"(?m)^(\s*except\*?)\s+([\w.]+(?:\s*,\s*[\w.]+)+)\s*:", r"\1 (\2):", m.src)
        plain = re.sub(r"""\b(?:t|tr|rt)(["'])""", r"f\1", plain).replace("\0", " ")
        try:
            return ast.parse(plain)
        except (SyntaxError, ValueError):
            pass
        self.errors.append(f"{m.rel} has syntax that was not understood (line {line})")
        rows, body, begin = plain.split("\n"), [], 0
        starts = [
            n
            for n, r in enumerate(rows)
            if re.match(r"(?!(?:else|elif|except|finally)\b)[A-Za-z_@]", r)
        ] + [len(rows)]
        for a, b in zip(starts, starts[1:], strict=False):
            if rows[a].startswith("@") or a > begin and rows[begin].startswith("@"):
                if rows[a].startswith("@") and not rows[begin].startswith("@"):
                    begin = a
                if rows[a].startswith("@"):
                    continue
            else:
                begin = a
            try:
                part = ast.parse("\n" * begin + "\n".join(rows[begin:b]))
                body += part.body
            except (SyntaxError, ValueError):
                pass
            begin = b
        return ast.Module(body, [])

    def run_module(self, m):
        m.state = 1
        self.parse(m)
        m.at["__name__"] = C(m.main or m.name)
        m.at["__file__"] = C("$PKG/" + m.rel)
        is_pkg = m.file is not None and m.file.name == "__init__.py"
        m.at["__package__"] = C(m.name if is_pkg else m.name.rpartition(".")[0])
        if is_pkg:
            m.at["__path__"] = L([C("$PKG/" + m.rel.rpartition("/")[0])])
        m.at["__doc__"] = DATA
        self.order.append(m)
        keep = (self.cur, self.cond, self.node, EPOCH[1], self.cut, self.cache_on)
        self.cur, self.cond, EPOCH[1], self.cache_on = self.startup, 0, 0, False
        env = Env(m.at, None, m, "mod")
        self.frames.append(Frame(None, env, m))
        self.inmodule += 1
        try:
            self.block(m.tree.body)
        finally:
            self.inmodule -= 1
            self.frames.pop()
            self.cur, self.cond, self.node, EPOCH[1], self.cut, self.cache_on = keep
            m.state = 2

    def member(self, m, name):
        """``module.name``, a submodule included."""
        v = m.at.get(name)
        if v is not None:
            return v
        sub = self.load(f"{m.name}.{name}")
        if sub is not None:
            if name not in m.at:
                m.at[name] = sub
            return m.at[name]
        if "__getattr__" in m.at and name != "__path__":
            got = self.call(m.at["__getattr__"], [C(name)])
            if some(got):
                return got
        if m.state == 1 and m.tree is not None:  # imported in a circle: take it from the source
            for st in m.tree.body:
                if getattr(st, "name", None) == name:
                    self.frames.append(Frame(None, Env(m.at, None, m, "mod"), m))
                    try:
                        self.scratch(lambda st=st: self.stmt(st))
                    finally:
                        self.frames.pop()
                    if name in m.at:
                        return m.at[name]
        return None

    def absolute(self, node, mod):
        name = node.module or ""
        if not node.level:
            return name
        base = mod.name.split(".")
        if not (mod.file is None or mod.file.name == "__init__.py"):
            base = base[:-1]
        if node.level > 1:
            base = base[: len(base) - node.level + 1]
        return ".".join([*base, name] if name else base)

    # ----- blocks and statements. A statement gives False when nothing after it runs.

    def block(self, body):
        ex = self.EX
        for st in body:
            self.node = st
            self.tick()
            if ex[type(st)](st) is False:
                return False
        return True

    def stmt(self, st):
        self.node = st
        return self.EX[type(st)](st)

    def x_Expr(self, st):
        self.eval(st.value)
        return not self.no_return(st.value)

    def no_return(self, e):
        while type(e) is ast.Await:
            e = e.value
        if type(e) is ast.Call:
            f = e.func
            if type(f) is ast.Attribute and type(f.value) is ast.Name:
                return (f.value.id, f.attr) in (("sys", "exit"), ("os", "_exit"))
            return type(f) is ast.Name and f.id in ("exit", "quit")
        return False

    def x_Pass(self, st):
        return True

    x_Nonlocal = x_Global = x_TypeAlias = x_Pass

    def x_Assert(self, st):
        self.eval(st.test)

    def x_Delete(self, st):
        return True

    def x_Assign(self, st):
        v = self.eval(st.value)
        for t in st.targets:
            self.assign(t, v)

    def x_AnnAssign(self, st):
        env = self.frames[-1].env
        if env.kind == "class" and type(st.target) is ast.Name:
            env.vars["__ann__"].append((st.target.id, st.annotation))
        if st.value is not None:
            v = self.eval(st.value)
            if type(v) is D and v.k in ("gap", "data"):
                v = self.typed(st.annotation, self.frames[-1].mod) or v
            self.assign(st.target, v)
        return True

    def x_AugAssign(self, st):
        v = self.eval(st.value)
        t = st.target
        now = self.eval(t)
        if type(st.op) is ast.Add:
            for q in flat(now):
                if type(q) is L:
                    els, rest = self.iter(v)
                    self.mutate(q)
                    q.els += [e for e in els if len(q.els) < 3000]
                    if rest is not None:
                        q.rest = union(q.rest, rest) if q.rest is not None else rest
                    return True
        elif type(st.op) is ast.BitOr:
            for q in flat(now):
                if type(q) is M:
                    self.lib.update(q, v)
                    return True
        self.assign(t, self.binop(type(st.op), now, v))
        return True

    def x_Return(self, st):
        v = self.eval(st.value) if st.value is not None else NONE
        self.frames[-1].rets.append(v)
        return False

    def x_Raise(self, st):
        if st.exc is not None:
            self.eval(st.exc)
        return False

    def x_Break(self, st):
        fr = self.frames[-1]
        if fr.loops:
            fr.loops[-1][0].append(dict(fr.env.vars))
        return False

    def x_Continue(self, st):
        fr = self.frames[-1]
        if fr.loops:
            fr.loops[-1][1].append(dict(fr.env.vars))
        return False

    # branches: the names are kept per branch and put together after it

    def setvars(self, env, new):
        env.vars.clear()
        env.vars.update(new)

    def merge(self, states):
        if len(states) == 1:
            return states[0]
        out = dict(states[0])
        for s in states[1:]:
            for k, v in s.items():
                o = out.get(k)
                if o is None:
                    out[k] = v
                elif o is not v:
                    out[k] = union(o, v) if type(v) is not list else v
        return out

    def x_If(self, st):
        t = self.eval(st.test)
        tr = self.truth(t)
        env = self.frames[-1].env
        doubt = tr is not False and self.doubtful(st)
        doubt = doubt and (
            self.phase == "tools" or type(st.body[-1]) is ast.Raise or self.quits(st.body[-1])
        )
        if doubt:
            tr = None
        if tr is True:
            self.narrow(st.test, True)
            return self.block(st.body)
        if tr is False:
            self.narrow(st.test, False)
            return self.block(st.orelse)
        before = dict(env.vars)
        ends = []
        self.cond += 1
        EPOCH[1] = self.cond
        main = self.phase == "start" and self.entry()
        whole, parts = self.cur, []
        for yes, body in ((True, st.body), (False, st.orelse)):
            self.setvars(env, before)
            ran = len(self.ran)
            part = self.cur = Col() if main else whole
            try:
                falls = (self.narrow(st.test, yes) or doubt and not yes) and self.block(body)
            except BaseException:
                whole.add(part)
                raise
            finally:
                self.cur = whole
            parts.append((part, len(self.ran) > ran, falls))
            if falls:
                ends.append(dict(env.vars))
        if main:  # another command of the program is not the start of the server
            served = any(r for _, r, _ in parts)
            for part, r, falls in parts:
                if r or not served and (falls or not ends):
                    whole.add(part)
        self.cond -= 1
        EPOCH[1] = self.cond
        if not ends:
            return False
        self.setvars(env, self.merge(ends))
        return True

    def entry(self):
        """Whether the program is still in its first functions, where it picks what to do."""
        return not self.inmodule and 0 < sum(f.fn is not None for f in self.frames) <= 3

    def quits(self, st):
        return type(st) is ast.Expr and self.no_return(st.value)

    def doubtful(self, st):
        """A test that ends the call early: a wrong "always true" would hide all that follows, so
        only a comparison with a fixed value, or a flag the caller passed, is believed."""
        if (
            type(st.body[-1]) not in (ast.Return, ast.Raise)
            and not self.quits(st.body[-1])
            or st.orelse
        ):
            return False
        test = st.test
        if (
            type(test) is ast.Compare
            and len(test.ops) == 1
            and type(test.ops[0]) in (ast.Eq, ast.In)
        ):
            return type(st.body[-1]) is ast.Raise
        if type(test) is ast.Name and type(st.body[-1]) is ast.Return:
            v = self.frames[-1].env.vars.get(test.id)
            args = self.frames[-1].fn.node.args if self.frames[-1].fn is not None else None
            return not (
                type(v) is C and args and test.id in [a.arg for a in (*args.args, *args.kwonlyargs)]
            )
        return not (
            type(test) is ast.Call and type(test.func) is ast.Name and test.func.id == "isinstance"
        )

    def narrow(self, test, yes):
        """Drops what the test rules out. False when nothing is left."""
        t = type(test)
        if t is ast.UnaryOp and type(test.op) is ast.Not:
            return self.narrow(test.operand, not yes)
        if t is ast.BoolOp:
            if (type(test.op) is ast.And) == yes:
                return all([self.narrow(q, yes) for q in test.values])
            return True
        env = self.frames[-1].env
        if t is ast.NamedExpr:
            test, t = test.target, ast.Name
        if t is ast.Name:
            v = env.vars.get(test.id)
            if type(v) is U:
                left = [q for q in v.vs if self.truth(q) is not (not yes)]
                if not left:
                    return False
                env.vars[test.id] = union(*left)
            return True
        if t is ast.Compare and len(test.ops) == 1 and type(test.left) is ast.Name:
            name, op = test.left.id, type(test.ops[0])
            v = env.vars.get(name)
            if v is None:
                return True
            if op in (ast.IsNot, ast.NotEq):
                op, yes = {ast.IsNot: ast.Is, ast.NotEq: ast.Eq}[op], not yes
            if op not in (ast.Is, ast.Eq):
                return True
            c = self.eval(test.comparators[0])
            if type(c) is not C:
                return True
            if type(v) is U:
                if yes:
                    left = [q for q in v.vs if not (type(q) is C and q.v != c.v)]
                    if c.v is None:
                        left = [q for q in left if type(q) in (C, D)]
                else:
                    left = [q for q in v.vs if not (type(q) is C and q.v == c.v)]
                if not left:
                    return False
                env.vars[name] = v = union(*left)
            if yes and type(v) is D and (type(c.v) is str or c.v is None) and v.k != "gap":
                env.vars[name] = c
        return True

    def x_Match(self, st):
        subj = self.eval(st.subject)
        env = self.frames[-1].env
        before, ends = dict(env.vars), []
        open_ = True
        self.cond += 1
        EPOCH[1] = self.cond
        for case in st.cases:
            self.setvars(env, before)
            got = self.match(case.pattern, subj)
            if got is False:
                continue
            if type(st.subject) is ast.Name and type(subj) is D and subj.k != "gap":
                vals = self.pattern_values(case.pattern)
                if vals:
                    env.vars[st.subject.id] = union(*vals)
            if case.guard is not None:
                g = self.truth(self.eval(case.guard))
                if g is False:
                    continue
                got = None if g is None else got
            if self.block(case.body):
                ends.append(dict(env.vars))
            if got is True:
                open_ = False
                break
        self.cond -= 1
        EPOCH[1] = self.cond
        if open_:
            ends.append(before)
        if not ends:
            return False
        self.setvars(env, self.merge(ends))
        return True

    def pattern_values(self, p):
        if type(p) is ast.MatchValue:
            v = self.eval(p.value)
            return [v] if type(v) is C else []
        if type(p) is ast.MatchOr:
            return [v for q in p.patterns for v in self.pattern_values(q)]
        return []

    def match(self, p, subj):
        t = type(p)
        if t is ast.MatchValue:
            return self.equal(self.eval(p.value), subj)
        if t is ast.MatchSingleton:
            return self.equal(C(p.value), subj)
        if t is ast.MatchOr:
            got = [self.match(q, subj) for q in p.patterns]
            return True if True in got else None if None in got else False
        if t is ast.MatchAs:
            got = self.match(p.pattern, subj) if p.pattern is not None else True
            if got is not False and p.name:
                self.frames[-1].env.vars[p.name] = subj
            return got
        for q in ast.walk(p):
            name = getattr(q, "name", None) or getattr(q, "rest", None)
            if type(name) is str:
                self.frames[-1].env.vars[name] = derive(subj)
        if t is ast.MatchClass:
            cls = self.eval(p.cls)
            got = self.isinstance(subj, cls)
            if got is False:
                return False
            for k, q in zip(p.kwd_attrs, p.kwd_patterns, strict=False):
                if type(q) is ast.MatchAs and q.name:
                    self.frames[-1].env.vars[q.name] = self.getattr(subj, k)
        if t is ast.MatchMapping:
            for k, q in zip(p.keys, p.patterns, strict=False):
                if type(q) is ast.MatchAs and q.name:
                    self.frames[-1].env.vars[q.name] = self.getitem(subj, self.eval(k))
        return None

    def x_For(self, st):
        it = self.eval(st.iter)
        els, rest = self.iter(it)
        env, fr = self.frames[-1].env, self.frames[-1]
        most = 400 if self.inmodule or self.phase == "start" else 40
        if len(els) > most:
            rest = union(*els[most:], *([rest] if rest is not None else []))
            els = els[:most]
        brk, falls = [], True
        for e in els:
            fr.loops.append(([], []))
            self.assign(st.target, e)
            ends = [dict(env.vars)] if self.block(st.body) else []
            b, c = fr.loops.pop()
            brk += b
            ends += c
            if not ends:
                falls = False
                break
            self.setvars(env, self.merge(ends))
        ends = []
        if falls:
            before = dict(env.vars)
            ends = [before]
            if rest is not None:
                self.cond += 1
                EPOCH[1] = self.cond
                fr.loops.append(([], []))
                self.assign(st.target, rest)
                if self.block(st.body):
                    ends.append(dict(env.vars))
                b, c = fr.loops.pop()
                brk += b
                ends += c
                self.cond -= 1
                EPOCH[1] = self.cond
            self.setvars(env, self.merge(ends))
            ends = [] if st.orelse and not self.block(st.orelse) else [dict(env.vars)]
        ends += brk
        if not ends:
            return False
        self.setvars(env, self.merge(ends))
        return True

    x_AsyncFor = x_For

    def x_While(self, st):
        env, fr = self.frames[-1].env, self.frames[-1]
        brk = []
        # a loop over a work list that is known: as many rounds as it takes
        for _ in range(400 if self.phase == "start" else 20):
            tr = self.truth(self.eval(st.test))
            if tr is not True or type(st.test) is ast.Constant:
                break
            self.narrow(st.test, True)
            fr.loops.append(([], []))
            falls = self.block(st.body)
            b, c = fr.loops.pop()
            brk += b
            ends = c + ([dict(env.vars)] if falls else [])
            if not ends:
                if not brk:
                    return False
                self.setvars(env, self.merge(brk))
                return True
            self.setvars(env, self.merge(ends))
        if tr is False:
            if st.orelse and not self.block(st.orelse) and not brk:
                return False
            self.setvars(env, self.merge([dict(env.vars), *brk]))
            return True
        before = dict(env.vars)
        self.cond += 1
        EPOCH[1] = self.cond
        fr.loops.append(([], []))
        self.narrow(st.test, True)
        falls = self.block(st.body)
        b, c = fr.loops.pop()
        ends = [*brk, *b]
        if type(st.test) is not ast.Constant:
            ends += [before, *c] + ([dict(env.vars)] if falls else [])
        self.cond -= 1
        EPOCH[1] = self.cond
        if not ends:
            return False
        self.setvars(env, self.merge(ends))
        return True

    def x_Try(self, st):
        env = self.frames[-1].env
        before = dict(env.vars)
        ends = []
        falls = self.block(st.body)
        after = dict(env.vars)
        if falls and (not st.orelse or self.block(st.orelse)):
            ends.append(dict(env.vars))
        self.cond += 1
        EPOCH[1] = self.cond
        for h in st.handlers:
            self.setvars(env, self.merge([before, after]))
            if h.name:
                env.vars[h.name] = O("exc")
            if self.block(h.body):
                ends.append(dict(env.vars))
        self.cond -= 1
        EPOCH[1] = self.cond
        self.setvars(env, self.merge(ends) if ends else after)
        if st.finalbody and not self.block(st.finalbody):
            return False
        return bool(ends)

    x_TryStar = x_Try

    def x_With(self, st):
        done, soft = [], False
        for item in st.items:
            v = self.eval(item.context_expr)
            self.node = st
            got = self.enter(v)
            done.append(v)
            soft = soft or any(type(q) is O and q.t == "suppress" for q in flat(v))
            if item.optional_vars is not None:
                self.assign(item.optional_vars, got)
        falls = self.block(st.body)
        self.node = st
        for v in reversed(done):
            for q in flat(v):
                if type(q) is I:
                    for n in ("__exit__", "__aexit__"):
                        f, _ = q.cls.find(n)
                        if type(f) is F:
                            self.call(f.bind(q), [NONE, NONE, NONE])
                elif type(q) is O:
                    self.lib.leave(q)
        return falls or soft

    x_AsyncWith = x_With

    def enter(self, v):
        out = []
        for q in flat(v):
            if type(q) is I:
                f = None
                for n in ("__aenter__", "__enter__"):
                    f = f or q.cls.find(n)[0]
                if type(f) is F:
                    got = self.call(f.bind(q), [])
                    out.append(got if some(got) else q)
                elif q.base is not None:
                    self.lib.enter(q.base)
                    out.append(q)
                else:
                    out.append(q)
            elif type(q) is O:
                out.append(self.lib.enter(q))
            elif type(q) is L and q.kind == "gen":
                out.append(union(*q.els, *([q.rest] if q.rest is not None else [])))
            else:
                out.append(q)
        return union(*out)

    def x_FunctionDef(self, st):
        f = self.function(st)
        v = f
        for dec in reversed(st.decorator_list):
            v = self.decorate(dec, v, f, st)
        if v is not None:
            self.bindname(st.name, v)

    x_AsyncFunctionDef = x_FunctionDef

    def function(self, st):
        fr = self.frames[-1]
        env = fr.env
        cls = None
        if env.kind == "class":
            cls, env = env.vars["__self_class__"], env.parent
        f = F(st, fr.mod, env, cls)
        if self.phase == "tools" and cls is None and type(st) is not ast.Lambda:
            self.cur.made[id(st)] = f
        a = st.args
        f.defaults = [self.eval(d) for d in a.defaults]
        f.kwdefaults = {
            q.arg: self.eval(d)
            for q, d in zip(a.kwonlyargs, a.kw_defaults, strict=True)
            if d is not None
        }
        return f

    def decorate(self, dec, v, f, st):
        self.node = dec
        if type(dec) is ast.Attribute and dec.attr in ("setter", "getter", "deleter"):
            have = self.frames[-1].env.vars.get(st.name)
            if type(have) is F:
                if dec.attr == "setter":
                    have.at["fset"] = v
                return None if dec.attr != "getter" else v
        d = self.eval(dec)
        self.node = dec
        if type(d) is X:
            last = d.path.rpartition(".")[2]
            if last in MARKS and type(v) is F:
                g = v.bind(v.me)
                g.marks = v.marks | {MARKS[last]}
                return g
            if last in SKIP_DECORATORS:
                return v
        got = self.lib.decorator(d, v)
        if got is None:
            got = self.call(d, [v])
        good = [q for q in flat(got) if type(q) in (F, P, I, B, K) or type(q) is O and q.uid]
        if not good:
            return v
        out = union(*good)
        if type(out) is F and type(v) is F and out.node is not v.node and out.of is None:
            out = out.bind(out.me)
            out.of = v
        return out

    def x_ClassDef(self, st):
        fr = self.frames[-1]
        bases = [self.eval(b) for b in st.bases if type(b) is not ast.Starred]
        kws = {k.arg: self.eval(k.value) for k in st.keywords if k.arg}
        k = K(st, fr.mod, st.name, bases)
        outer = fr.env.parent if fr.env.kind == "class" else fr.env
        k.env = outer
        k.at["__ann__"], k.at["__self_class__"] = k.ann, k
        env = Env(k.at, outer, fr.mod, "class")
        self.frames.append(Frame(fr.fn, env, fr.mod, fr.me))
        try:
            self.block(st.body)
        finally:
            self.frames.pop()
        k.at.pop("__self_class__", None)
        k.at.pop("__ann__", None)
        k.at.setdefault("__name__", C(st.name))
        k.at.setdefault("__qualname__", C(st.name))
        doc = ast.get_docstring(st)
        k.at.setdefault("__doc__", C(doc) if doc else NONE)
        if any(e.rpartition(".")[2] in ("Enum", "StrEnum", "IntEnum", "Flag") for e in k.ext):
            for n, v in list(k.at.items()):
                if type(v) in (C, S, L, M) and not n.startswith("_"):
                    if type(v) is C and type(v.v) in (str, int):
                        k.at[n] = C(v.v, enum=(n, k))
                    elif type(v) is L:
                        k.at[n] = O("enum", name=n, value=v)
        for b in k.mro[1:]:
            b.subs.append(k)
        for b in k.mro[1:]:
            hook = b.at.get("__init_subclass__")
            if type(hook) is F:
                self.call(hook.bind(k), [], kws)
                break
        v = k
        for dec in reversed(st.decorator_list):
            self.node = dec
            d = self.eval(dec)
            if type(d) is X:
                k.marks.add(d.path.rpartition(".")[2])
            elif type(d) is O and "deco" in d.p:
                k.marks.add(d.p["deco"].rpartition(".")[2])
            elif type(d) is not D:
                got = self.lib.decorator(d, v)
                if got is None:
                    got = self.call(d, [v])
                if any(type(q) in (K, F) for q in flat(got)):
                    v = got
        self.bindname(st.name, v)

    def x_Import(self, st):
        env = self.frames[-1].env
        for a in st.names:
            root = a.name.split(".")[0]
            near = self.nearby(a.name, self.frames[-1].mod)
            if near != a.name:
                env.vars[a.asname or root] = self.load(near)
                continue
            if self.find(root) is None:
                self.used.add(root)
                env.vars[a.asname or root] = X(a.name if a.asname else root)
                continue
            m = self.load(a.name)
            if m is None:
                self.unresolved[a.name] = self.loc(st)
                m = gap(f"missing module {a.name}")
            env.vars[a.asname or root] = m if a.asname else self.load(root)
            if not a.asname and "." in a.name:  # `import a.b` makes b an attribute of a
                m, name = self.load(root), root
                for part in a.name.split(".")[1:]:
                    name += "." + part
                    sub = self.load(name)
                    if type(m) is N and sub is not None:
                        m.at.setdefault(part, sub)
                    m = sub

    def x_ImportFrom(self, st):
        fr = self.frames[-1]
        env = fr.env
        name = self.absolute(st, fr.mod)
        if not st.level:
            name = self.nearby(name, fr.mod)
        m = self.load(name) if name else None
        if m is None:
            root = name.split(".")[0]
            inside = st.level or self.find(root) is not None
            if inside and root:
                self.unresolved[name] = self.loc(st)
            else:
                self.used.add(root)
            for a in st.names:
                if a.name == "*":
                    self.lib.star(name, env)
                elif inside:
                    self.bindname(a.asname or a.name, gap(f"missing module {name}"))
                else:
                    self.bindname(a.asname or a.name, X(f"{name}.{a.name}"))
            return
        for a in st.names:
            if a.name == "*":
                names = m.at.get("__all__")
                names = strings(L_or(names)) if names is not None else []
                for k, v in list(m.at.items()):
                    if (k in names) if names else not k.startswith("_"):
                        env.vars[k] = v
                continue
            v = self.member(m, a.name)
            self.bindname(a.asname or a.name, v if v is not None else gap(f"{name}.{a.name}"))

    # ----- names

    def bindname(self, name, v):
        env = self.frames[-1].env
        if env.kind == "fn":
            if name in env.globs:
                top = env.mod.at
                have = top.get(name)
                self.muts += 1
                unset = type(have) is C and not have.v and self.phase == "start"
                if have is not None and not unset and (self.cond or self.phase == "tools"):
                    v = union(v, have)
                if self.phase == "tools" and v is not have:
                    self.log.append((top, name))
                top[name] = v
                return
            if name in env.nonl:
                e = env.parent
                while e is not None and name not in e.vars:
                    e = e.parent
                if e is not None:
                    have = e.vars[name]
                    e.vars[name] = union(v, have) if type(have) is not list else v
                    return
        env.vars[name] = v

    def lookup(self, name):
        env = e = self.frames[-1].env
        if env.kind == "fn" and name in env.globs:
            e = Env(env.mod.at, None, env.mod, "mod")
        while e is not None:
            v = e.vars.get(name)
            if v is not None:
                if e.kind == "mod" and env.kind != "mod" and name in e.mod.globs:
                    return self.late(v, name)
                return v
            e = e.parent
        if name in BUILTINS:
            return X("builtins." + name)
        m = env.mod
        if m.state == 1:
            v = self.member(m, name)
            if v is not None:
                return v
        if env.kind == "fn" or name in ("__file__",):
            return gap(f"{name} has no value here")
        return gap(f"{name} not found")

    def late(self, v, name):
        """State that is empty now, and that other code sets while the server runs."""
        if self.phase == "start":  # start-up runs in order: the value is what it is
            return v
        for q in flat(v):
            if type(q) is C and not q.v:
                continue
            return v
        return union(v, gap(f"{name} is set while running"))

    def assign(self, t, v):
        k = type(t)
        if k is ast.Name:
            self.bindname(t.id, v)
        elif k is ast.Attribute:
            obj = self.eval(t.value)
            for q in flat(obj):
                self.setattr(q, t.attr, v)
        elif k is ast.Subscript:
            obj = self.eval(t.value)
            key = self.eval(t.slice) if type(t.slice) is not ast.Slice else None
            for q in flat(obj):
                self.setitem(q, key, v)
        elif k in (ast.Tuple, ast.List):
            n = len(t.elts)
            star = next((i for i, e in enumerate(t.elts) if type(e) is ast.Starred), None)
            cols = []
            for q in flat(v):
                if type(q) is C and q.v is None and type(v) is U:
                    continue
                els, rest = self.iter(q)
                if star is None:
                    if len(els) > n and type(q) is not L:
                        els = els[:n]
                    cols.append(
                        [els[i] if i < len(els) else rest or gap("unpacking") for i in range(n)]
                    )
                else:
                    tail = n - star - 1
                    mid = L(els[star : len(els) - tail], rest)
                    row = els[:star] + [mid] + (els[len(els) - tail :] if tail else [])
                    cols.append([row[i] if i < len(row) else rest or DATA for i in range(n)])
            for i, e in enumerate(t.elts):
                got = union(*[c[i] for c in cols]) if cols else DATA
                self.assign(e.value if type(e) is ast.Starred else e, got)
        elif k is ast.Starred:
            self.assign(t.value, v)

    def mutate(self, o):
        o.mut += 1
        self.muts += 1
        if o.ep != EPOCH[0] and self.phase == "tools":
            self.log.append((o, None))

    def weak(self, o):
        return self.cond > o.cond or (o.ep != EPOCH[0] and self.phase == "tools")

    def setattr(self, q, name, v):
        t = type(q)
        if t is I:
            f, _ = q.cls.find(name)
            if type(f) is F and "fset" in f.at and type(f.at["fset"]) is F:
                self.call(f.at["fset"].bind(q), [v])
                return
            have = q.at.get(name)
            if (
                have is not None
                and self.weak(q)
                and not (self.phase == "start" and type(have) is C and have.v is None)
            ):
                v = union(v, have)
                if fp(v) == fp(have):
                    return
            self.mutate(q)
            q.at[name] = v
            if q.base is not None and name not in q.at:
                self.lib.setattr(q.base, name, v)
        elif t is K:
            have = q.at.get(name)
            q.at[name] = union(v, have) if have is not None and self.weak(q) else v
            self.mutate(q)
        elif t is N:
            have = q.at.get(name)
            q.at[name] = union(v, have) if have is not None else v
            self.mutate(q)
        elif t is F:
            q.at[name] = v
            if name == "__wrapped__":
                q.of = v if type(v) is F else q.of
        elif t is O:
            self.lib.setattr(q, name, v)

    def setitem(self, q, key, v):
        t = type(q)
        if t is M:
            self.mutate(q)
            for k in flat(key) if key is not None else ():
                if type(k) is C and self.hashable(k.v):
                    have = q.d.get(k.v)
                    q.d[k.v] = union(v, have) if have is not None and self.weak(q) else v
                elif type(k) in (K, X, F):
                    q.d[self.keyof(k)] = v
                else:
                    q.rest = union(q.rest, v) if q.rest is not None else v
        elif t is L:
            self.mutate(q)
            i = values.const(key) if key is not None else None
            if type(i) is int and -len(q.els) <= i < len(q.els):
                q.els[i] = union(q.els[i], v)
            else:
                q.rest = union(q.rest, v) if q.rest is not None else v
        elif t is O:
            self.lib.setitem(q, key, v)
        elif t is I:
            f, _ = q.cls.find("__setitem__")
            if type(f) is F:
                self.call(f.bind(q), [key or DATA, v])

    def keyof(self, v):
        """A key for a class, function or object, that ``Libs.key`` can turn back."""
        k = fp(v)
        self.keyobj[k] = v
        return k

    @staticmethod
    def hashable(v):
        return isinstance(v, str | int | float | bool | bytes | None)

    def age(self):
        """After a tool: what it left in the server's memory is not its own parameter any more."""
        seen = set()

        def aged(v, d=0):
            t = type(v)
            if t is D:
                return old(v.n) if v.k == "param" else v
            if t is S:
                if any(type(p) is D and p.k == "param" for p in v.p):
                    return S(tuple(aged(p) if type(p) is D else p for p in v.p))
                return v
            if t is U:
                return union(*[aged(q, d) for q in v.vs])
            if d > 6 or id(v) in seen:
                return v
            if t is L:
                seen.add(id(v))
                v.els = [aged(q, d + 1) for q in v.els]
                v.rest = aged(v.rest, d + 1) if v.rest is not None else None
            elif t is M:
                seen.add(id(v))
                v.d = {k: aged(q, d + 1) for k, q in v.d.items()}
                v.rest = aged(v.rest, d + 1) if v.rest is not None else None
            elif t is I:
                seen.add(id(v))
                for k, q in v.at.items():
                    v.at[k] = aged(q, d + 1)
            elif t is O:
                seen.add(id(v))
                for k, q in v.p.items():
                    if isinstance(q, V):
                        v.p[k] = aged(q, d + 1)
            return v

        for o, k in self.log:
            if k is not None:
                o[k] = aged(o[k])
            else:
                aged(o)
        self.log = []

    def pace(self):
        """Leaves work that start-up does on the side, such as filling an index."""
        self.clock = time.monotonic()
        calls = [f for f in self.frames if f.fn is not None and f.began]
        for f in calls[2:]:
            work = self.steps - max(f.began, self.progress)
            if work > 450_000 or work > 50_000 and self.clock - f.clock > 3:
                raise CutShort(f)

    # ----- expressions

    def eval(self, e):
        self.steps += 1
        if self.steps & 255 == 0:
            if time.monotonic() > self.deadline:
                raise Budget
            if self.steps & 1023 == 0 and self.phase == "start":
                self.pace()
        f = self.EV.get(type(e))
        return f(e) if f is not None else DATA

    def e_Constant(self, e):
        v = e.value
        return C(v) if v is not Ellipsis else NONE

    def e_Name(self, e):
        return self.lookup(e.id)

    def e_Attribute(self, e):
        obj = self.eval(e.value)
        self.node = e
        return self.getattr(obj, e.attr)

    def e_JoinedStr(self, e):
        vs = [self.eval(q.value) if type(q) is ast.FormattedValue else C(q.value) for q in e.values]
        return concat(vs)

    e_TemplateStr = e_JoinedStr

    def e_FormattedValue(self, e):
        return self.eval(e.value)

    def e_List(self, e, kind="list"):
        els, rest = [], None
        for q in e.elts:
            if type(q) is ast.Starred:
                a, r = self.iter(self.eval(q.value))
                els += a
                if r is not None:
                    if not els:
                        els.append(r)
                    rest = union(rest, r) if rest is not None else r
            else:
                els.append(self.eval(q))
        return L(els, rest, kind)

    def e_Tuple(self, e):
        return self.e_List(e, "tuple")

    def e_Set(self, e):
        return self.e_List(e, "set")

    def e_Dict(self, e):
        m = M()
        for k, v in zip(e.keys, e.values, strict=True):
            val = self.eval(v)
            if k is None:
                self.lib.update(m, val)
                continue
            for q in flat(self.eval(k)):
                if type(q) is C and self.hashable(q.v):
                    m.d[q.v] = val
                elif type(q) in (K, X, F):
                    m.d[self.keyof(q)] = val
                else:
                    m.rest = union(m.rest, val) if m.rest is not None else val
        return m

    def e_BoolOp(self, e):
        out, yes = [], type(e.op) is ast.And
        for i, q in enumerate(e.values):
            v = self.eval(q)
            tr = self.truth(v)
            if i == len(e.values) - 1:
                out.append(v)
                break
            if tr is (not yes):
                out.append(v)
                break
            if tr is None:
                # `a or b`: the part of a that may be false is only itself when it is not a constant
                keep = [x for x in flat(v) if self.truth(x) is not yes] if yes else None
                if yes:
                    out += keep
                else:
                    out += [x for x in flat(v) if self.truth(x) is not False]
        return union(*out)

    def e_NamedExpr(self, e):
        v = self.eval(e.value)
        self.assign(e.target, v)
        return v

    def e_IfExp(self, e):
        tr = self.truth(self.eval(e.test))
        if tr is not None:
            return self.eval(e.body if tr else e.orelse)
        env = self.frames[-1].env
        before = dict(env.vars)
        out = []
        if self.narrow(e.test, True):
            out.append(self.eval(e.body))
        self.setvars(env, before)
        if self.narrow(e.test, False):
            out.append(self.eval(e.orelse))
        self.setvars(env, before)
        return union(*out)

    def e_UnaryOp(self, e):
        v = self.eval(e.operand)
        if type(e.op) is ast.Not:
            tr = self.truth(v)
            return DATA if tr is None else C(not tr)
        if type(e.op) is ast.USub and type(v) is C and type(v.v) in (int, float):
            return C(-v.v)
        return derive(v)

    def e_BinOp(self, e):
        a, b = self.eval(e.left), self.eval(e.right)
        self.node = e
        return self.binop(type(e.op), a, b)

    def binop(self, op, a, b):
        if op is ast.Add:
            if type(a) is C and type(b) is C and type(a.v) in (int, float, bytes):
                try:
                    return C(a.v + b.v)
                except TypeError:
                    return DATA
            la = [q for q in flat(a) if type(q) is L]
            lb = [q for q in flat(b) if type(q) is L]
            if la or lb:
                ea, ra = self.iter(la[0] if la else a)
                eb, rb = self.iter(lb[0] if lb else b)
                rest = [r for r in (ra, rb) if r is not None]
                return L(ea + eb, union(*rest) if rest else None, (la or lb)[0].kind)
            if any(type(q) in (C, S, D) for q in (*flat(a), *flat(b))):
                if any(type(q) is C and type(q.v) in (int, float) for q in (*flat(a), *flat(b))):
                    return union(derive(a), derive(b))
                return concat([a, b])
            return DATA
        if op is ast.Div:
            sides = (*flat(a), *flat(b))
            if any(type(q) is S or is_str(q) or type(q) is O and "text" in q.p for q in sides):
                return self.lib.join([a, b])
            if any(type(q) is D for q in flat(a)):
                return union(*[q for q in flat(a) if type(q) is D])
            for q in flat(a):
                if type(q) is I and q.cls.find("__truediv__")[0]:
                    return self.call(q.cls.find("__truediv__")[0].bind(q), [b])
            return DATA
        if op is ast.Mod and any(type(q) is S or is_str(q) for q in flat(a)):
            args = b.els if type(b) is L and b.kind == "tuple" else [b]
            return self.lib.percent(a, args)
        if op is ast.BitOr:
            ms = [q for q in (*flat(a), *flat(b)) if type(q) is M]
            if ms:
                m = M(ms[0].d, ms[0].rest)
                self.lib.update(m, b)
                return m
            if any(type(q) in (K, X) for q in (*flat(a), *flat(b))):
                return union(a, b)
        if type(a) is C and type(b) is C:
            try:
                if op is ast.Mult and type(a.v) in (int, float) and type(b.v) in (int, float):
                    return C(a.v * b.v)
                if op is ast.Sub:
                    return C(a.v - b.v)
                if op is ast.BitOr:
                    return C(a.v | b.v)
            except Exception:
                return DATA
        if op is ast.Mult and type(a) is L:
            return L(a.els, union(*a.els, a.rest) if a.els else a.rest, a.kind)
        if op is ast.Sub and type(a) is L and type(b) is L:
            drop = {fp(q) for q in b.els}
            return L([q for q in a.els if fp(q) not in drop], a.rest, a.kind)
        return union(derive(a), derive(b)) if taint(a) or taint(b) else DATA

    def equal(self, a, b):
        """True, False or None for not known."""
        got = set()
        for x in flat(a):
            for y in flat(b):
                tx, ty = type(x), type(y)
                if tx is C and ty is C:
                    got.add(x.v == y.v)
                elif tx in (F, K, M, L, I, N) and ty is C or ty in (F, K, M, L, I, N) and tx is C:
                    got.add(False)
                elif tx is K and ty is K:
                    got.add(x is y)
                elif tx is X and ty is X:
                    got.add(True if x.path == y.path else None)
                else:
                    got.add(None)
        return got.pop() if len(got) == 1 else None

    def e_Compare(self, e):
        left = self.eval(e.left)
        out = True
        for op, r in zip(e.ops, e.comparators, strict=True):
            right = self.eval(r)
            got = self.compare(type(op), left, right)
            left = right
            if got is False:
                return FALSE
            out = None if got is None else out
        return TRUE if out else DATA

    def compare(self, op, a, b):
        if op in (ast.Eq, ast.Is):
            return self.equal(a, b)
        if op in (ast.NotEq, ast.IsNot):
            got = self.equal(a, b)
            return None if got is None else not got
        if op in (ast.In, ast.NotIn):
            got = self.contains(b, a)
            return got if got is None or op is ast.In else not got
        if type(a) is C and type(b) is C:
            try:
                return {
                    ast.Lt: a.v < b.v,
                    ast.LtE: a.v <= b.v,
                    ast.Gt: a.v > b.v,
                    ast.GtE: a.v >= b.v,
                }[op]
            except TypeError:
                return None
        return None

    def contains(self, box, x):
        if type(x) is not C:
            return None
        got = set()
        for q in flat(box):
            t = type(q)
            if t is L:
                if any(type(e) is C and e.v == x.v for e in q.els):
                    got.add(None if q.may else True)
                elif q.rest is None and all(type(e) is C for e in q.els) and not self.stale(q):
                    got.add(False)
                else:
                    got.add(None)
            elif t is M:
                if x.v in q.d:
                    got.add(True)
                else:
                    got.add(False if q.rest is None and not self.stale(q) else None)
            elif is_str(q) and type(x.v) is str:
                got.add(x.v in q.v)
            elif t is K and q.at:
                got.add(None)
            else:
                got.add(None)
        return got.pop() if len(got) == 1 else None

    def stale(self, q):
        """An empty container from start-up may be filled by the time of a call."""
        return self.phase == "tools" and q.ep != EPOCH[0] and not (q.els if type(q) is L else q.d)

    def truth(self, v):
        t = type(v)
        if t is C:
            return bool(v.v)
        if t is U:
            got = {self.truth(q) for q in v.vs}
            return got.pop() if len(got) == 1 else None
        if t is S:
            return True if any(type(p) is str for p in v.p) else None
        if t is L:
            if v.els:
                return None if v.may else True
            return None if v.rest is not None or self.stale(v) or v.kind == "gen" else False
        if t is M:
            if v.d:
                return True
            return None if v.rest is not None or self.stale(v) else False
        if t in (F, K, N, P, B):
            return True
        if t is I:
            return None if v.cls.find("__bool__")[0] or v.cls.find("__len__")[0] else True
        if t is O:
            return True if v.uid else None
        return None

    def e_Lambda(self, e):
        return self.function(e)

    def e_Await(self, e):
        v = self.eval(e.value)
        self.node = e.value
        return self.lib.awaited(v)

    def e_Yield(self, e):
        v = self.eval(e.value) if e.value is not None else NONE
        self.frames[-1].yields.append(v)
        return DATA

    def e_YieldFrom(self, e):
        els, rest = self.iter(self.eval(e.value))
        self.frames[-1].yields += els[:200] + ([rest] if rest is not None else [])
        return DATA

    def e_Starred(self, e):
        return self.eval(e.value)

    def e_Slice(self, e):
        return DATA

    def e_Subscript(self, e):
        obj = self.eval(e.value)
        if type(e.slice) is ast.Slice:
            lo = values.const(self.eval(e.slice.lower)) if e.slice.lower else None
            hi = values.const(self.eval(e.slice.upper)) if e.slice.upper else None
            fixed = (e.slice.lower is None or type(lo) is int) and (
                e.slice.upper is None or type(hi) is int
            )
            out = []
            for q in flat(obj):
                if type(q) is L:
                    if fixed and not e.slice.step and q.rest is None:
                        out.append(L(q.els[lo:hi], None, q.kind))
                    else:
                        out.append(L([], union(*q.els, *([q.rest] if q.rest else [])), q.kind))
                elif is_str(q) and fixed and not e.slice.step:
                    out.append(C(q.v[lo:hi]))
                else:
                    out.append(q if type(q) is D else derive(q))
            return union(*out)
        key = self.eval(e.slice)
        self.node = e
        return self.getitem(obj, key)

    def getitem(self, obj, key):
        out = []
        for q in flat(obj):
            t = type(q)
            if t is M:
                for k in flat(key):
                    kk = k.v if type(k) is C and self.hashable(k.v) else None
                    if type(k) in (K, X, F, I):
                        kk = self.keyof(k)
                    if kk is not None and kk in q.d:
                        out.append(q.d[kk])
                    elif q.default is not None:
                        v = self.call(q.default, [])
                        if kk is not None:
                            q.d[kk] = v
                        out.append(v)
                    elif q.rest is not None:
                        out.append(self.pick(q.rest, k))
                    elif type(k) is not C and q.d:
                        out += list(q.d.values())[:60]
                    elif self.stale(q) or not q.d:
                        out.append(gap("a table that is filled while running"))
                    # a constant key that is not there raises
            elif t is L:
                i = values.const(key)
                if type(i) is int and -len(q.els) <= i < len(q.els):
                    out.append(q.els[i])
                elif q.els or q.rest is not None:
                    out.append(union(*q.els[:40], *([q.rest] if q.rest is not None else [])))
                else:
                    out.append(DATA)
            elif t is D:
                out.append(self.pick(q, key))
            elif t is K:
                if type(key) is C and type(key.v) is str and key.v in q.at:
                    out.append(q.at[key.v])
                else:
                    out.append(q)
            elif t is X:
                out.append(self.lib.x_item(q, key))
            elif t is O:
                out.append(self.lib.getitem(q, key))
            elif t is I:
                f, _ = q.cls.find("__getitem__")
                if type(f) is F:
                    out.append(self.call(f.bind(q), [key]))
                elif q.base is not None:
                    out.append(self.lib.getitem(q.base, key))
                else:
                    out.append(derive(union(*q.at.values())) if q.at else DATA)
            elif t in (S, C):
                out.append(derive(q))
            else:
                out.append(DATA)
        return union(*out) if out else gap("a key that is not in the table")

    def pick(self, q, key):
        """``arguments["path"]``: the parameter that a key of the arguments is."""
        if type(q) is D and q.k == "param" and q.n is None:
            names = strings(key)
            return union(*[param(n) for n in names]) if names else param(None)
        return q

    def comp(self, e, make):
        fr = self.frames[-1]
        env = Env({}, fr.env, fr.mod, "comp")
        env.globs, env.nonl = (), ()
        sub = Frame(fr.fn, env, fr.mod, fr.me)
        sub.yields, sub.rets = fr.yields, fr.rets
        if fr.env.kind == "class":
            env.parent = Env(dict(fr.env.vars), fr.env.parent, fr.mod, "fn")
        self.frames.append(sub)
        try:
            self.comp_loop(e.generators, 0, make, True)
        finally:
            self.frames.pop()

    def comp_loop(self, gens, i, make, sure):
        if i == len(gens):
            make(sure)
            return
        g = gens[i]
        src = self.eval(g.iter)
        els, rest = self.iter(src)
        sure = sure and not (type(src) is L and src.may)
        if len(els) > 300:
            rest = union(*els[300:], *([rest] if rest is not None else []))
            els = els[:300]
        env = self.frames[-1].env
        for e, known in [(x, sure) for x in els] + ([(rest, False)] if rest is not None else []):
            self.assign(g.target, e)
            ok = known
            for test in g.ifs:
                tr = self.truth(self.eval(test))
                if tr is False:
                    ok = "no"
                    break
                if tr is None:
                    ok = False
                self.narrow(test, True)
            if ok != "no":
                self.comp_loop(gens, i + 1, make, ok)
            env.vars.pop("", None)

    def e_ListComp(self, e, kind="list"):
        out = L([], None, kind)

        def make(sure):
            v = self.eval(e.elt)
            if (sure or type(v) not in (D, S)) and len(out.els) < 500:
                out.els.append(v)
                out.may = out.may or not sure
            else:
                out.rest = union(out.rest, v) if out.rest is not None else v

        self.comp(e, make)
        return out

    def e_SetComp(self, e):
        return self.e_ListComp(e, "set")

    def e_GeneratorExp(self, e):
        return self.e_ListComp(e, "gen")

    def e_DictComp(self, e):
        out = M()

        def make(sure):
            k = self.eval(e.key)
            v = self.eval(e.value)
            for q in flat(k):
                if type(q) is C and self.hashable(q.v):
                    out.d[q.v] = v
                elif type(q) in (K, X, F, I):
                    out.d[self.keyof(q)] = v
                else:
                    out.rest = union(out.rest, v) if out.rest is not None else v

        self.comp(e, make)
        return out

    def iter(self, v):
        """The elements that are known, and what any other element is (or None)."""
        t = type(v)
        if t is L:
            if not v.els and v.rest is None and self.stale(v):
                return [], gap("a list that is filled while running")
            return list(v.els), v.rest
        if t is M:
            return [self.lib.key(k) for k in v.d], DATA if v.rest is not None else None
        if t is D:
            return [], v
        if t is U:
            vs = some(v)
            if len(vs) == 1:
                return self.iter(vs[0])
            ls = [q for q in vs if type(q) is L]
            if len(ls) == 1 and all(type(q) is D and q.k == "data" for q in vs if q is not ls[0]):
                return self.iter(ls[0])
            els, rests, seen = [], [], set()
            for q in vs:
                a, rest = self.iter(q)
                for e in a[:1000]:
                    k = fp(e)
                    if k not in seen:
                        seen.add(k)
                        els.append(e)
                if rest is not None:
                    rests.append(rest)
            return els, union(*rests) if rests else None
        if t is C:
            if type(v.v) is str and len(v.v) <= 80 and self.phase == "start":
                return [C(q) for q in v.v], None
            return ([], DATA) if type(v.v) in (str, bytes) and v.v else ([], None)
        if t is S:
            return [], derive(v)
        if t is K:
            els = [q for n, q in v.at.items() if type(q) is C and q.enum or type(q) is O]
            return els, None if els else DATA
        if t is I:
            for n in ("__iter__", "__aiter__"):
                f, _ = v.cls.find(n)
                if type(f) is F:
                    got = self.call(f.bind(v), [])
                    if got is v:
                        break
                    return self.iter(got)
            nx = v.cls.find("__anext__")[0] or v.cls.find("__next__")[0]
            if type(nx) is F:
                return [], self.call(nx.bind(v), [])
            return [], DATA
        if t is O:
            return self.lib.iter(v)
        return [], DATA

    # ----- attributes

    def getattr(self, obj, name):
        t = type(obj)
        if t is U:
            out = []
            for q in obj.vs:
                if type(q) is C and q.v is None:
                    continue
                out.append(self.getattr(q, name))
            real = [q for q in out if not (type(q) is D and q.k == "gap")]
            return union(*(real or out))
        if t is I:
            return self.inst_attr(obj, name)
        if t is N:
            v = self.member(obj, name)
            if v is None:
                return gap(f"{obj.name}.{name}")
            if name in obj.globs and self.frames and self.frames[-1].fn is not None:
                return self.late(v, name)
            return v
        if t is X:
            return self.lib.x_attr(obj, name)
        if t is K:
            v, _ = obj.find(name)
            if v is not None:
                if type(v) is F and "class" in v.marks:
                    return v.bind(obj)
                return v
            if name == "__members__":
                return M({n: q for n, q in obj.at.items() if type(q) in (C, O)})
            if name == "__subclasses__":
                return B(obj, name)
            if name == "__annotations__":
                return M({n: DATA for n, _ in obj.ann})
            if name == "__dict__":
                return M(obj.at)
            if name == "__mro__":
                return L(obj.mro)
            if name == "__module__":
                return C(obj.mod.name)
            if name in ("model_fields", "__fields__"):
                return M({n: DATA for n, _ in obj.ann})
            return B(obj, name)
        if t is D:
            if obj.k == "param" and obj.n is None and not self.lib.is_method(name):
                return param(name)
            if obj.k == "gap":
                return obj
            return B(obj, name) if self.lib.is_method(name) else obj
        if t is F:
            if name in obj.at:
                return obj.at[name]
            if name == "__dict__":
                return M(obj.at)
            if name == "__name__" or name == "__qualname__":
                f = obj
                while f.of is not None and type(f.of) is F:
                    f = f.of
                return C(f.name)
            if name in ("fn", "__func__", "func"):
                return obj
            if name == "__wrapped__" and obj.of is not None:
                return obj.of
            if name == "__self__":
                return obj.me or NONE
            if name == "__doc__":
                try:
                    f = obj.of if type(obj.of) is F else obj
                    return C(ast.get_docstring(f.node) or "")
                except TypeError:
                    return C("")
            if name == "__module__":
                return C(obj.mod.name)
            return B(obj, name)
        if t is O:
            return self.lib.getattr(obj, name)
        if t is C:
            if obj.enum is not None:
                if name == "value":
                    return C(obj.v)
                if name == "name":
                    return C(obj.enum[0])
                f, _ = obj.enum[1].find(name)
                if type(f) is F:
                    f = f.bind(obj)
                    return self.call(f, []) if "prop" in f.marks else f
            if obj.v is None:
                return gap(f"{name} of None")
        if t in (C, S):
            return self.lib.str_attr(obj, name)
        if t is P:
            if name == "func":
                return obj.fn
            return self.getattr(obj.fn, name)
        if t is L and obj.kind == "modinfo" and name in ("name", "ispkg"):
            return obj.els[1 if name == "name" else 2]
        return B(obj, name)

    def inst_attr(self, obj, name):
        v = obj.at.get(name)
        if type(v) is D and v.k == "gap" and self.phase == "tools":
            ann = next((a for q in obj.cls.mro for n, a in q.ann if n == name), None)
            v = self.typed(ann, obj.cls.mod) or v
        if v is not None:
            if self.kids.get(name, 0) > 1 and self.phase == "tools":
                return self.late(v, name)
            return v
        v, k = obj.cls.find(name)
        if v is not None:
            if type(v) is F:
                if "static" in v.marks:
                    return v
                f = v.bind(obj.cls if "class" in v.marks else obj)
                if "prop" in v.marks:
                    return self.call(f, [])
                return f
            if type(v) is U:
                return union(*[q.bind(obj) if type(q) is F else q for q in v.vs])
            if type(v) is C and not v.v and self.kids.get(name, 0) and self.phase == "tools":
                return self.late(v, name)
            return v
        if name == "__class__":
            return obj.cls
        if name == "__dict__":
            return M(obj.at)
        if obj.base is not None:
            return self.lib.getattr(obj.base, name)
        f, _ = obj.cls.find("__getattr__")
        if type(f) is F and not name.startswith("__") and (id(f.node), name) not in self.active:
            self.active[(id(f.node), name)] = 1
            try:
                return self.call(f.bind(obj), [C(name)])
            finally:
                self.active.pop((id(f.node), name), None)
        for n, ann in ((n, a) for q in obj.cls.mro for n, a in q.ann):
            if n == name:
                got = self.typed(ann, obj.cls.mod)
                return got if got is not None else gap(f"{obj.cls.name}.{name}")
        if obj.cls.ext:
            self.lib.make_base(obj, [], {})
            if obj.base is not None:
                return self.lib.getattr(obj.base, name)
            return B(obj, name)
        if self.lib.is_method(name) and name not in ("open", "result", "update", "get"):
            return B(obj, name)
        return gap(f"{obj.cls.name}.{name} was not seen set")

    # ----- calls

    def e_Call(self, e):
        fn = e.func
        tf = type(fn)
        if tf is ast.Name and fn.id == "super" and not (e.args and len(e.args) == 1):
            fr = self.frames[-1]
            me = fr.me
            if me is None and e.args:
                me = self.eval(e.args[1])
            k = fr.fn.cls if fr.fn is not None else None
            return O("super", True, k=k, me=me) if k is not None and me is not None else DATA
        if tf is ast.Attribute:
            obj, f = self.eval(fn.value), None
        else:
            obj, f = None, self.eval(fn)
        args, kw, star, rest = [], {}, None, None
        for a in e.args:
            if type(a) is ast.Starred:
                els, r = self.iter(self.eval(a.value))
                args += els
                if r is not None:
                    star = r
            else:
                args.append(self.eval(a))
        for k in e.keywords:
            v = self.eval(k.value)
            if k.arg is not None:
                kw[k.arg] = v
                continue
            for q in some(v):
                if type(q) is M:
                    for n, x in q.d.items():
                        if type(n) is str:
                            kw[n] = union(kw[n], x) if n in kw else x
                    if q.rest is not None:
                        rest = q.rest
                elif type(q) is D:
                    rest = q
                elif type(q) is I:
                    kw.update({n: x for n, x in q.at.items() if n not in kw})
        self.node = e
        if f is None:
            return self.method(obj, fn.attr, args, kw, star, rest)
        return self.call(f, args, kw, star, rest)

    def method(self, obj, name, args, kw=None, star=None, rest=None):
        kw = kw or {}
        t = type(obj)
        if t is U:
            out, node = [], self.node
            vs = [q for q in obj.vs if not (type(q) is C and q.v is None)]
            solid = [q for q in vs if not (type(q) is D and q.k == "gap")]
            vs = solid or vs
            if len(vs) > 1:
                self.cond += 1
                EPOCH[1] = self.cond
            for q in vs:
                self.node = node
                out.append(self.method(q, name, args, kw, star, rest))
            if len(vs) > 1:
                self.cond -= 1
                EPOCH[1] = self.cond
            return union(*out)
        if t in (I, N, K, F, P):
            f = self.getattr(obj, name)
            if type(f) is B and f.recv is obj:
                return self.lib.own_method(obj, name, args, kw, rest)
            return self.call(f, args, kw, star, rest)
        if t is X:
            f = self.lib.x_attr(obj, name)
            return self.call(f, args, kw, star, rest)
        if t is C and obj.enum is not None:
            f, _ = obj.enum[1].find(name)
            if type(f) is F:
                return self.call(f.bind(obj), args, kw, star, rest)
        if t is O and obj.t == "super":
            return self.super_call(obj, name, args, kw, star, rest)
        if t is O and type(obj.p.get(name)) in (F, P):  # a method that the package replaced
            return self.call(obj.p[name], args, kw, star, rest)
        return self.lib.method(obj, name, args, kw, star, rest)

    def super_call(self, o, name, args, kw, star, rest):
        me, k = o.p["me"], o.p["k"]
        cls = me.cls if type(me) is I else me if type(me) is K else k
        mro = cls.mro
        at = mro.index(k) + 1 if k in mro else 1
        for q in mro[at:]:
            f = q.at.get(name)
            if type(f) is F:
                if "prop" in f.marks:
                    return self.call(self.call(f.bind(me), []), args, kw, star, rest)
                return self.call(f if "static" in f.marks else f.bind(me), args, kw, star, rest)
        if type(me) is I:
            if name == "__init__":
                if not self.fields(cls, me, args, kw, rest):
                    self.lib.make_base(me, args, kw)
                return NONE
            if name in ("__enter__", "__aenter__", "__exit__", "__aexit__", "__new__"):
                return me
            if me.base is None:
                self.lib.make_base(me, [], {})
            if me.base is not None:
                return self.lib.method(me.base, name, args, kw, star, rest)
            return self.lib.own_method(me, name, args, kw, rest)
        return DATA

    def call(self, f, args, kw=None, star=None, rest=None):
        kw = kw or {}
        t = type(f)
        if t is F:
            return self.call_fn(f, args, kw, star, rest)
        if t is X:
            return self.lib.call(f.path, args, kw, star, rest)
        if t is K:
            return self.make(f, args, kw, star, rest)
        if t is B:
            return self.lib.bound(f, args, kw, star, rest)
        if t is P:
            return self.call(f.fn, [*f.args, *args], {**f.kw, **kw}, star, rest)
        if t is U:
            vs = some(f)
            solid = [q for q in vs if type(q) is not D and type(q) is not C]
            vs = solid or vs
            out, node = [], self.node
            if len(vs) > 1:
                self.cond += 1
                EPOCH[1] = self.cond
            for q in vs:
                self.node = node
                out.append(self.call(q, args, kw, star, rest))
            if len(vs) > 1:
                self.cond -= 1
                EPOCH[1] = self.cond
            return union(*out)
        if t is I:
            g, _ = f.cls.find("__call__")
            if type(g) is F:
                return self.call(g.bind(f), args, kw, star, rest)
            if f.base is not None:
                return self.lib.call_obj(f.base, args, kw, star, rest)
            self.gap(f"call not followed: {f.cls.name} object")
            return DATA
        if t is O:
            return self.lib.call_obj(f, args, kw, star, rest)
        if t is D:
            what = self.text(self.node.func) if type(self.node) is ast.Call else "a value"
            self.gap(f"call not followed: {what}" + (f" ({f.w})" if f.w else ""))
            self.callbacks(args, kw)
            return DATA
        return DATA

    def callbacks(self, args, kw=None, deep=1):
        """Functions handed to code that is not followed are taken to be called."""
        for a in [*args, *(kw or {}).values()]:
            for q in flat(a):
                if type(q) in (F, P):
                    self.call(q, [], {}, DATA, DATA)
                elif type(q) is L and deep:
                    self.callbacks(q.els[:30], None, False)
                elif type(q) is M and deep and len(q.d) <= 30:
                    self.callbacks(q.d.values(), None, deep == 1 and 2)

    def facts(self, node):
        got = self.info.get(id(node))
        if got is None:
            got = self.info[id(node)] = Info(node)
        return got

    def bindargs(self, f, args, kw, star, rest):
        a = f.node.args
        vars_ = {}
        pos = [*a.posonlyargs, *a.args]
        args = list(args)
        if f.me is not None:
            args.insert(0, f.me)
        kw = dict(kw)
        nd = len(pos) - len(f.defaults)
        for i, q in enumerate(pos):
            if i < len(args):
                vars_[q.arg] = args[i]
            elif q.arg in kw:
                vars_[q.arg] = kw.pop(q.arg)
            else:
                v = None
                if star is not None:
                    v = star
                elif rest is not None:
                    v = self.pick(rest, C(q.arg))
                    if type(v) is D and v.k == "data" and i >= nd:
                        v = None
                if i >= nd and (v is None or type(v) is D and v.k in ("data", "gap")):
                    v = f.defaults[i - nd] if v is None else union(f.defaults[i - nd], v)
                vars_[q.arg] = v if v is not None else gap(f"argument {q.arg} of {f.name}")
        for q in a.kwonlyargs:
            if q.arg in kw:
                vars_[q.arg] = kw.pop(q.arg)
            else:
                v = self.pick(rest, C(q.arg)) if rest is not None else None
                if q.arg in f.kwdefaults and (v is None or type(v) is D and v.k == "data"):
                    v = f.kwdefaults[q.arg]
                vars_[q.arg] = v if v is not None else gap(f"argument {q.arg} of {f.name}")
        if a.vararg:
            vars_[a.vararg.arg] = L(args[len(pos) :], star, "tuple")
        if a.kwarg:
            vars_[a.kwarg.arg] = M(kw, rest)
        for q in (*pos, *a.kwonlyargs):  # a type annotation stands in for a value nobody saw
            v = vars_[q.arg]
            if q.annotation is not None and type(v) is D and v.k in ("gap", "data"):
                got = self.typed(q.annotation, f.mod)
                if got is not None:
                    vars_[q.arg] = got
        return vars_

    def call_fn(self, f, args, kw, star, rest):
        node = f.node
        vars_ = self.bindargs(f, args, kw, star, rest)
        nid = id(node)
        key = None
        startup = self.phase == "start"
        key = (nid, id(f.env), tuple([(k, fp(v)) for k, v in vars_.items()]))
        hit = self.cache.get(key)
        if hit is not None:
            ret, col, mut = hit
            if mut == -1 or getattr(ret, "mut", -1) == mut:
                self.cur.add(col)
                return ret
        deep = 5 if startup and self.cost.get(nid, 0) < 50_000 else 2
        if self.active.get(nid, 0) >= deep:
            depth = next(
                i for i, q in enumerate(self.frames) if q.fn is not None and q.fn.node is node
            )
            self.cut = min(self.cut, depth)
            return DATA
        n = self.counts[nid] = self.counts.get(nid, 0) + 1
        dear = self.cost.get(nid, 0) > (250_000 if startup else 120_000)
        if n > (3000 if startup else 60) or n > (20 if startup else 8) and dear:
            self.gap(f"{f.name} is used in more ways than were followed", False)
            return DATA
        if self.depth >= MAX_DEPTH:
            self.gap("calls nested too deep to follow")
            return DATA
        info = self.facts(node)
        env = Env(vars_, f.env, f.mod, "fn")
        env.globs, env.nonl = info.globs, info.nonl
        me = f.me
        if me is None and f.cls is not None and "static" not in f.marks and node.args.args:
            me = vars_.get(node.args.args[0].arg)
        fr = Frame(f, env, f.mod, me)
        keep, call, muts = self.cur, self.node, self.muts
        self.cur = col = Col()
        col.fns[nid] = f
        self.active[nid] = self.active.get(nid, 0) + 1
        self.depth += 1
        self.frames.append(fr)
        at = len(self.frames) - 1
        outer, self.cut = self.cut, 1 << 30
        steps = fr.began = self.steps
        fr.clock = self.clock
        cond = self.cond
        try:
            if type(node) is ast.Lambda:
                fr.rets.append(self.eval(node.body))
            elif self.block(node.body) is not False and not info.gen:
                fr.rets.append(NONE)
        except CutShort as cut:
            if cut.frame is not fr:
                raise
            self.cond = EPOCH[1] = cond
            fr.rets.append(DATA)
            self.progress = self.steps
            self.inmodule = 0
            col.gaps[f"{f.name} was not followed to its end"] = 1
        finally:
            self.frames.pop()
            self.depth -= 1
            self.active[nid] -= 1
            self.cost[nid] = self.cost.get(nid, 0) + self.steps - steps
            self.cur = keep
            self.node = call
            keep.add(col)
        if info.gen:
            ys = fr.yields
            ret = L([], union(*ys) if ys else None, "gen")
            known = [y for y in ys if type(y) not in (D, S)]
            if known and len(ys) <= 400:
                more = [y for y in ys if type(y) in (D, S)]
                ret = L(known, union(*more) if more else None, "gen")
                ret.may = True
            if "cm" in f.marks:
                ret = O("ctx", value=union(*ys) if ys else DATA)
        else:
            ret = union(*fr.rets) if fr.rets else gap(f"no way out of {f.name} was found")
        if type(ret) is D and ret.k in ("gap", "data") and getattr(node, "returns", None):
            ret = self.typed(node.returns, f.mod) or ret
        whole = self.cut >= at
        self.cut = outer if whole else min(outer, self.cut)
        if whole and (not startup or self.muts == muts):
            self.cache[key] = (ret, col, getattr(ret, "mut", -1))
        return ret

    def fields(self, k, inst, args, kw, rest):
        """Fills a data class or model. False when *k* is neither."""
        model = any(
            e.rpartition(".")[2]
            in (
                "BaseModel",
                "BaseSettings",
                "NamedTuple",
                "TypedDict",
                "SQLModel",
                "Struct",
                "RootModel",
            )
            for e in k.ext
        )
        data = any(
            "dataclass" in q.marks or "define" in q.marks or "attrs" in q.marks for q in k.mro
        )
        settings = any(e.endswith("BaseSettings") for e in k.ext)
        if not (model or data or settings):
            return False
        names = {}
        for q in reversed(k.mro):
            for n, ann in q.ann:
                names[n] = (ann, q)
        order = list(names)
        prefix = self.lib.env_prefix(k) if settings else ""
        if settings:
            self.lib.settings_file(k)
        for i, n in enumerate(order):
            ann, owner = names[n]
            if i < len(args) and not model:
                v = args[i]
            elif n in kw:
                v = kw[n]
            elif rest is not None and type(rest) is D and rest.k == "param":
                v = self.pick(rest, C(n))
            else:
                d = next((q.at[n] for q in k.mro if n in q.at), None)
                v = self.lib.field_default(d) if d is not None else None
                if settings:
                    env_name = self.lib.env_alias(d) or (prefix + n).upper()
                    if self.simple(ann):
                        self.lib.env(env_name)
                        v = union(v, cfg(env_name)) if v is not None else cfg(env_name)
                if v is None or (type(v) is D and v.k == "gap"):
                    v = self.typed(ann, owner.mod) or v or gap(f"{k.name}.{n} was not given")
            inst.at[n] = v
        for n, v in kw.items():
            if n not in inst.at and model:
                inst.at[n] = v
        for n in ("__post_init__", "model_post_init"):
            f, _ = k.find(n)
            if type(f) is F:
                self.call(f.bind(inst), [NONE] if n == "model_post_init" else [])
        if settings or model:
            for q in k.mro:
                for f in list(q.at.values()):
                    if type(f) is F and "after" in f.marks:
                        self.call(f.bind(inst), [])
        return True

    def simple(self, ann):
        t = self.text(ann)
        return not any(w in t for w in ("Settings", "Config"))

    def make(self, k, args, kw, star=None, rest=None):
        """An instance of the class."""
        if any(e.rpartition(".")[2] in ("Enum", "StrEnum", "IntEnum") for e in k.ext):
            for v in k.at.values():
                if type(v) is C and v.enum and args and self.equal(v, args[0]) is True:
                    return v
            return derive(args[0]) if args else DATA
        keep = None
        if self.phase == "tools":
            keep = (
                id(k),
                *[fp(a) for a in args],
                *[(n, fp(v)) for n, v in kw.items()],
                fp(rest) if rest else 0,
            )
            hit = self.cache.get(keep)
            if hit is not None and hit[0].mut == hit[2]:
                self.cur.add(hit[1])
                return hit[0]
        new, _ = k.find("__new__")
        inst = self.made[id(k)] = I(k)
        if type(new) is F and self.active.get(id(new.node), 0) < 1:
            got = self.call(new, [k, *args], kw, star, rest)
            mine = [q for q in flat(got) if type(q) is I]
            if mine:
                inst = mine[0]
        before, self.cur = self.cur, Col()
        depth_cut = self.cut
        self.cut = 1 << 30
        try:
            init, owner = k.find("__init__")
            if type(init) is F:
                self.call(init.bind(inst), args, kw, star, rest)
            elif not self.fields(k, inst, args, kw, rest):
                self.lib.make_base(inst, args, kw)
        finally:
            col, self.cur = self.cur, before
            before.add(col)
        whole = self.cut == 1 << 30
        self.cut = min(self.cut, depth_cut)
        if keep is not None and whole:
            self.cache[keep] = (inst, col, inst.mut)
        return inst

    # ----- annotations

    def typed(self, ann, mod, d=0):
        """A value of the annotated type, when the type says more than ``str`` does."""
        if ann is None or d > 4:
            return None
        key = (id(ann), self.phase, self.sowing)
        if key in self.anncache:
            return self.anncache[key]
        self.anncache[key] = None
        try:
            got = self.typed_(ann, mod, d)
        except RecursionError:
            got = None
        self.anncache[key] = got
        return got

    def ann_type(self, ann, mod):
        """The class or library name an annotation means, or None."""
        if type(ann) is ast.Constant and type(ann.value) is str:
            try:
                ann = ast.parse(ann.value.strip(), mode="eval").body
            except (SyntaxError, ValueError):
                return None, None
        t = type(ann)
        if t is ast.Subscript:
            base, _ = self.ann_type(ann.value, mod)
            name = base.path.rpartition(".")[2] if type(base) is X else ""
            if name in (
                "Optional",
                "Annotated",
                "Union",
                "Final",
                "ClassVar",
                "Mapped",
                "Awaitable",
            ):
                inner = ann.slice.elts if type(ann.slice) is ast.Tuple else [ann.slice]
                if name in ("Annotated",):
                    inner = inner[:1]
                for q in inner:
                    got, arg = self.ann_type(q, mod)
                    if got is not None and got is not NONE:
                        return got, arg
                return None, None
            return base, ann.slice
        if t is ast.BinOp:
            for q in (ann.left, ann.right):
                got, arg = self.ann_type(q, mod)
                if got is not None and got is not NONE:
                    return got, arg
            return None, None
        if t in (ast.Name, ast.Attribute):
            if t is ast.Name:
                v = mod.at.get(ann.id)
                if v is None and ann.id in BUILTINS:
                    v = X("builtins." + ann.id)
            else:
                base, _ = self.ann_type(ann.value, mod)
                if base is None:
                    return None, None
                v = self.scratch(lambda: self.getattr(base, ann.attr))
            for q in flat(v) if v is not None else ():
                if type(q) in (K, X):
                    return q, None
                if type(q) is N:
                    return q, None
            return None, None
        return None, None

    def typed_(self, ann, mod, d):
        got, arg = self.ann_type(ann, mod)
        if type(got) is K:
            if got.ext and any("Protocol" in e for e in got.ext) or "abstract" in str(got.marks):
                return None
            if any(
                e.rpartition(".")[2] in ("Enum", "StrEnum", "IntEnum", "TypedDict") for e in got.ext
            ):
                return None
            if self.phase == "start" and not self.sowing:
                return None
            return self.blank(got)
        if type(got) is X:
            last = got.path.rpartition(".")[2]
            box = {"list", "List", "Sequence", "Iterable", "set", "tuple"}
            if last in box and arg is not None and type(arg) is not ast.Tuple:
                el = self.typed(arg, mod, d + 1)
                return L([], el) if el is not None else None
            if (
                last in ("dict", "Dict", "Mapping")
                and type(arg) is ast.Tuple
                and len(arg.elts) == 2
            ):
                el = self.typed(arg.elts[1], mod, d + 1)
                return M({}, el) if el is not None else None
            return self.lib.of_type(got.path)
        return None

    def blank(self, k):
        """An instance whose making was not seen: its __init__ runs with unknown arguments."""
        key = ("blank", id(k))
        if key in self.cache:
            return self.cache[key][0]
        inst = I(k)
        self.cache[key] = (inst, Col(), 0)
        if self.active.get(id(k), 0):
            return inst
        self.active[id(k)] = 1
        try:
            init, _ = k.find("__init__")
            if type(init) is F:
                self.scratch(lambda: self.call(init.bind(inst), [], {}, None, DATA))
            else:
                self.scratch(lambda: self.fields(k, inst, [], {}, None))
        finally:
            self.active[id(k)] = 0
        return inst

    def tool_value(self, name, ann, mod, d=0):
        """What a tool parameter is: itself, or a model whose fields come from it."""
        got, arg = self.ann_type(ann, mod) if ann is not None else (None, None)
        if type(got) is K:
            if any(e.rpartition(".")[2] in ("Enum", "StrEnum", "IntEnum") for e in got.ext):
                return param(name)
            if d < 3 and (got.ann or got.ext):
                inst = I(got)
                for q in reversed(got.mro):
                    for n, a in q.ann:
                        inst.at[n] = self.tool_value(name, a, q.mod, d + 1)
                return inst
        if type(got) is X and arg is not None:
            last = got.path.rpartition(".")[2]
            if last in ("list", "List", "Sequence", "Iterable") and type(arg) is not ast.Tuple:
                el = self.tool_value(name, arg, mod, d + 1)
                if type(el) is I:
                    return L([], el)
        return param(name, self.number(got, arg, ann))

    def number(self, got, arg, ann):
        if type(got) is not X:
            return False
        last = got.path.rpartition(".")[2]
        return last in ("int", "float", "bool", "Decimal", "datetime", "date", "PositiveInt") or (
            last == "Literal"
        )

    def isinstance(self, v, cls):
        types = [q for c in flat(cls) for q in (c.els if type(c) is L else [c])]
        got = set()
        for q in flat(v):
            each = {self.is_a(q, c) for c in types}
            got.add(True if True in each else None if None in each or not each else False)
        return got.pop() if len(got) == 1 else None

    def is_a(self, q, c):
        t = type(q)
        if type(c) is K:
            if t is I:
                return c in q.cls.mro or (None if q.cls.ext else False)
            if t is C and q.enum is not None:
                return q.enum[1] is c
            return False if t in (C, L, M, F, S, N) else None
        name = c.path.rpartition(".")[2] if type(c) is X else ""
        plain = ("str", "int", "float", "bool", "bytes", "dict", "list", "tuple", "set")
        if name not in plain:
            return None
        if t is C:
            return type(q.v).__name__ == name or (name == "int" and type(q.v) is bool)
        if t is S:
            return None if name == "str" else False
        if t is M:
            return name == "dict"
        if t is L:
            return True if q.kind == name else None if name in plain[6:] else False
        return False if t is I and not q.cls.ext else None


def L_or(v):
    """The elements of a list as alternatives."""
    if type(v) is L and v.els:
        return U(tuple(v.els)) if len(v.els) > 1 else v.els[0]
    return NONE


__all__ = ["Budget", "Col", "Env", "Frame", "Interp", "cfg", "mk", "pieces", "sys"]
