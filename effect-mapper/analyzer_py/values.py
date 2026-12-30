"""The values the interpreter works with. Nothing here is real data of a run.

``C`` constant, ``D`` something known only by where it comes from, ``S`` a string with unknown
pieces, ``L`` list, tuple, set or generator, ``M`` dictionary, ``F`` function, ``K`` class, ``I``
instance, ``N`` module, ``X`` a name in a library (``requests.get``), ``O`` an object a library
made, ``B`` a method of one, ``P`` a partial call, ``U`` one of several values.
"""

MAX_ALTS = 16


class V:
    __slots__ = ()


class C(V):
    __slots__ = ("v", "enum")

    def __init__(self, v, enum=None):
        self.v = v
        self.enum = enum


class D(V):
    """k: param (a tool argument), cfg (settings), data (anything computed), gap (not resolved)."""

    __slots__ = ("k", "n", "w")

    def __init__(self, k, n=None, w=None):
        self.k, self.n, self.w = k, n, w


class S(V):
    __slots__ = ("p",)

    def __init__(self, p):
        self.p = p


class Obj(V):
    """Something that can change: ``ep`` is the round it was made in, ``mut`` counts changes."""

    __slots__ = ("ep", "mut", "cond")

    def __init__(self):
        self.ep = EPOCH[0]
        self.cond = EPOCH[1]
        self.mut = 0


EPOCH = [0, 0]


class L(Obj):
    """``may``: some of the elements may be missing."""

    __slots__ = ("els", "rest", "kind", "may")

    def __init__(self, els=(), rest=None, kind="list"):
        super().__init__()
        self.els, self.rest, self.kind, self.may = list(els), rest, kind, False


class M(Obj):
    __slots__ = ("d", "rest", "default")

    def __init__(self, d=None, rest=None):
        super().__init__()
        self.d, self.rest, self.default = dict(d or {}), rest, None


class F(V):
    __slots__ = ("node", "mod", "env", "me", "cls", "defaults", "kwdefaults", "marks", "of", "at")

    def __init__(self, node, mod, env, cls=None):
        self.node, self.mod, self.env, self.cls = node, mod, env, cls
        self.me = None
        self.defaults, self.kwdefaults = [], {}
        self.marks = frozenset()
        self.of = None  # the function this one wraps
        self.at = {}  # attributes set on the function

    def bind(self, me):
        f = F(self.node, self.mod, self.env, self.cls)
        f.defaults, f.kwdefaults, f.marks = self.defaults, self.kwdefaults, self.marks
        f.of, f.at, f.me = self.of, self.at, me
        return f

    @property
    def name(self):
        return getattr(self.node, "name", "<lambda>")


class K(Obj):
    __slots__ = ("node", "mod", "name", "bases", "at", "env", "mro", "ext", "subs", "ann", "marks")

    def __init__(self, node, mod, name, bases):
        super().__init__()
        self.node, self.mod, self.name, self.bases = node, mod, name, bases
        self.at, self.subs, self.ann, self.marks = {}, [], [], set()
        self.env = None
        mro, ext = [self], []
        for b in bases:
            if isinstance(b, K):
                mro += [k for k in b.mro if k not in mro]
                ext += [e for e in b.ext if e not in ext]
            elif isinstance(b, X):
                ext.append(b.path)
            elif isinstance(b, U):
                for q in b.vs:
                    if isinstance(q, K):
                        mro += [k for k in q.mro if k not in mro]
                        ext += [e for e in q.ext if e not in ext]
                    elif isinstance(q, X):
                        ext.append(q.path)
        self.mro, self.ext = mro, ext

    def find(self, name):
        for k in self.mro:
            if name in k.at:
                return k.at[name], k
        return None, None


class I(Obj):  # noqa: E742
    __slots__ = ("cls", "at", "base")

    def __init__(self, cls):
        super().__init__()
        self.cls, self.at, self.base = cls, {}, None


class N(Obj):
    __slots__ = ("name", "file", "rel", "tree", "src", "at", "state", "globs", "main", "lib")

    def __init__(self, name, file, rel):
        super().__init__()
        self.name, self.file, self.rel = name, file, rel
        self.tree = self.src = None
        self.at = {}
        self.state = 0
        self.globs, self.main = set(), None
        self.lib = False


class X(V):
    __slots__ = ("path",)

    def __init__(self, path):
        self.path = path


class O(Obj):  # noqa: E742
    __slots__ = ("t", "p", "uid")

    def __init__(self, t, uid=False, **p):
        super().__init__()
        self.t, self.p, self.uid = t, p, uid


class B(V):
    __slots__ = ("recv", "name")

    def __init__(self, recv, name):
        self.recv, self.name = recv, name


class P(V):
    __slots__ = ("fn", "args", "kw")

    def __init__(self, fn, args, kw):
        self.fn, self.args, self.kw = fn, args, kw


class U(V):
    __slots__ = ("vs", "key")

    def __init__(self, vs):
        self.vs = vs
        self.key = None  # what ``fp`` gave, when no part of it can change


NONE, TRUE, FALSE = C(None), C(True), C(False)
DATA = D("data")
_known = {}


def param(name, number=False):
    """A tool argument. A number, a flag or one of a fixed set cannot pick a file or a host."""
    return _known.setdefault(("p", name, number), D("param", name, "number" if number else None))


def cfg(name=None):
    return _known.setdefault(("c", name), D("cfg", name))


def old(name=None):
    return _known.setdefault(("o", name), D("old", name))


def gap(why):
    return _known.setdefault(("g", why), D("gap", None, why))


_FIXED = frozenset((C, D, S, X, I, K, N))


def fp(v, d=0):
    """A key that is equal for values that behave alike."""
    t = type(v)
    if t is C:
        return ("c", v.v.__class__.__name__, v.v)
    if t is D:
        return ("d", id(v))
    if t is S:
        return ("s", *[p if type(p) is str else id(p) for p in v.p])
    if t is X:
        return ("x", v.path)
    if t is U:
        if v.key is None:
            key = ("u", frozenset([fp(q, d + 1) for q in v.vs]))
            if any(type(q) not in _FIXED for q in v.vs):
                return key
            v.key = key
        return v.key
    if t is F:
        return ("f", id(v.node), id(v.env), fp(v.me, d + 1) if v.me is not None else 0)
    if t is L:
        if d > 3 or len(v.els) > 12:
            return ("l", id(v), v.mut)
        rest = fp(v.rest, d + 1) if v.rest is not None else 0
        return ("L", v.kind, tuple([fp(q, d + 1) for q in v.els]), rest)
    if t is M:
        if d > 3 or len(v.d) > 16:
            return ("m", id(v), v.mut)
        rest = fp(v.rest, d + 1) if v.rest is not None else 0
        return ("M", tuple([(k, fp(q, d + 1)) for k, q in v.d.items()]), rest)
    if t is O and not v.uid and d < 4:
        return ("o", v.t, tuple([(k, _fpp(q, d + 1)) for k, q in v.p.items()]))
    if t is B:
        return ("b", fp(v.recv, d + 1), v.name)
    if t is P:
        kw = tuple([(k, fp(q, d + 1)) for k, q in v.kw.items()])
        return ("p", fp(v.fn, d + 1), tuple([fp(q, d + 1) for q in v.args]), kw)
    return ("i", id(v))


def _fpp(q, d):
    if isinstance(q, V):
        return fp(q, d)
    return q if isinstance(q, str | int | tuple | None) else id(q)


def union(*vs):
    out, seen = [], set()
    for v in vs:
        for q in v.vs if type(v) is U else (v,):
            if q is None:
                continue
            k = fp(q)
            if k not in seen:
                seen.add(k)
                out.append(q)
    if not out:
        return NONE
    if len(out) == 1:
        return out[0]
    if len(out) > MAX_ALTS:
        # objects and functions carry behaviour, plain data does not
        out.sort(key=lambda q: type(q) in (C, D, S) and not (type(q) is D and q.k == "param"))
        out = out[:MAX_ALTS]
    return U(tuple(out))


def flat(v):
    return v.vs if type(v) is U else (v,)


def some(v):
    """The alternatives that are not None."""
    return [q for q in flat(v) if not (type(q) is C and q.v is None)]


def is_str(v):
    return type(v) is C and type(v.v) is str


def const(v):
    """The one constant *v* is, or None."""
    return v.v if type(v) is C else None


def strings(v):
    """The constant strings among the alternatives."""
    return [q.v for q in flat(v) if is_str(q)]


def mk(parts):
    """A string value from pieces, neighbours joined."""
    out = []
    for p in parts:
        if type(p) is str:
            if not p:
                continue
            if out and type(out[-1]) is str:
                out[-1] += p
                continue
        elif out and out[-1] is p:
            continue
        out.append(p)
    if not out:
        return C("")
    if len(out) == 1:
        return C(out[0]) if type(out[0]) is str else out[0]
    if len(out) > 14:
        out = out[:14]
    if sum(len(p) for p in out if type(p) is str) > 20000:
        out = [p[:4000] if type(p) is str else p for p in out]
    return S(tuple(out))


def taint(v, d=0):
    """A tool parameter that takes part in *v*, or None."""
    t = type(v)
    if t is D:
        return v if v.k == "param" and v.w is None else None
    if d > 4:
        return None
    if t is S:
        return next((p for p in v.p if type(p) is D and p.k == "param" and p.w is None), None)
    if t is U:
        return next((q for q in (taint(x, d + 1) for x in v.vs) if q), None)
    if t is L:
        found = next((q for q in (taint(x, d + 1) for x in v.els[:40]) if q), None)
        return found or (taint(v.rest, d + 1) if v.rest is not None else None)
    if t is M:
        found = next((q for q in (taint(x, d + 1) for x in list(v.d.values())[:40]) if q), None)
        return found or (taint(v.rest, d + 1) if v.rest is not None else None)
    return None


def pieces(v):
    """Every alternative of a string value as a tuple of text and ``D`` pieces."""
    out = []
    for q in flat(v):
        t = type(q)
        if t is C:
            out.append(
                (q.v if type(q.v) is str else "" if q.v is None else str(q.v),)
                if type(q.v) is not bytes
                else (q.v.decode("utf-8", "replace"),)
            )
        elif t is S:
            out.append(q.p)
        elif t is D:
            out.append((q,))
        elif t is O and "text" in q.p:
            out += pieces(q.p["text"])
        else:
            out.append((taint(q) or DATA,))
    return out or [("",)]


def concat(vs):
    """Strings one after another, over the alternatives of each."""
    alts = [()]
    for v in vs:
        if type(v) is U and any(type(q) is C and q.v is None for q in v.vs):
            v = union(*some(v)) if some(v) else v
        if type(v) is U and any(
            type(q) is D for q in v.vs
        ):  # an empty default stands for "not set"
            v = union(*[q for q in v.vs if not (is_str(q) and not q.v)])
        more = pieces(v)
        if len(alts) * len(more) > 12:
            more = more[: max(1, 12 // len(alts))]
        alts = [a + m for a in alts for m in more]
    return union(*[mk(a) for a in alts])


def derive(v):
    """What a computation on *v* gives when it is not followed: its origin stays."""
    t = type(v)
    if t is D:
        return v
    if t is C:
        return DATA
    p = taint(v)
    if p:
        return p
    if t is S:
        return next((q for q in v.p if type(q) is D and q.k != "data"), DATA)
    if t is U:
        ds = [derive(q) for q in v.vs]
        ds = [d for d in ds if d.k != "data"] or [DATA]
        return union(*ds)
    return DATA
