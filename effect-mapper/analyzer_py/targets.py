"""From a value to the target a record names: a file, a host, a program, a kind of SQL."""

import posixpath
import re

from values import DATA, D, pieces

BLANK = re.compile(r"|None|True|False|-?\d+")
HEAD = re.compile(r"(~|\$[A-Z]+)(.*)", re.S)
READ_SQL = re.compile(
    r"\s*(--[^\n]*\n\s*|/\*.*?\*/\s*)*\(?\s*(SELECT|SHOW|EXPLAIN|DESCRIBE|DESC|WITH|PRAGMA|VALUES|USE"
    r"|SET|BEGIN|START|COMMIT|ROLLBACK|LIST|LS|FROM|SUMMARIZE)\b",
    re.I | re.S,
)
WRITE_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|REPLACE|TRUNCATE|MERGE|GRANT|REVOKE|COPY|CALL|VACUUM"
    r"|ATTACH|INSTALL|EXECUTE|OPTIMIZE|KILL)\b",
    re.I,
)
CYPHER = re.compile(r"\s*(MATCH|CALL|UNWIND|OPTIONAL|RETURN|PROFILE)\b", re.I)
CYPHER_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|DROP|LOAD)\b", re.I)


def join_notes(*notes):
    return "; ".join(n for n in notes if n) or None


def norm(s):
    """An absolute path, or one that starts with ``~`` or ``$NAME``; else one in ``$CWD``."""
    m = HEAD.fullmatch(s)
    if m:
        tail = posixpath.normpath("/" + m[2].lstrip("/")) if m[2].strip("/") else ""
        return m[1] + ("" if tail == "/" else tail)
    if s.startswith("/"):
        return posixpath.normpath("/" + s.lstrip("/"))
    if re.match(r"[A-Za-z]:[\\/]", s):
        return s
    t = posixpath.normpath(s)
    return "$CWD" if t == "." else "$CWD/" + t


def pick(alts):
    """A parameter wins over a default, a fixed default over configuration."""
    p = [a for a in alts if a["k"] == "param"]
    if any(a.get("lead") for a in p):
        p = [a for a in p if a.get("lead")]
    if p:
        seen = {}
        for a in p:
            seen.setdefault(a["param"], a)
        return list(seen.values())
    fixed = [a for a in alts if a["k"] == "const"]
    conf = [a for a in alts if a["k"] == "cfg"]
    if fixed and conf and all(re.match(r"\$(PKG|CWD)", a["T"]) for a in fixed):
        fixed = []
    if fixed:
        if len(fixed) > 6 and "." in fixed[0]["T"] and "/" not in fixed[0]["T"]:
            fixed = [family(fixed)]
        if conf:
            fixed = [a | {"note": join_notes(a.get("note"), CHANGEABLE)} for a in fixed]
        return fixed
    for k in ("cfg", "old", "data"):
        if found := [a for a in alts if a["k"] == k]:
            return found[:1]
    return alts[:1]


def family(alts):
    """Many hosts from one table (a language, a country): the usual one, else their common end."""
    note = f"one of {len(alts)} hosts in the code"
    usual = [a for a in alts if re.match(r"(www|en|api|us|global)\.", a["T"])]
    ends = {a["T"].partition(".")[2] for a in alts}
    if usual or len(ends) > 1:
        return (usual or alts)[0] | {"note": note}
    return alts[0] | {"T": "*." + ends.pop(), "note": note}


CHANGEABLE = "default; config can change it"


def plain(p):
    """Numbers and flags a caller gives are only a detail of a name."""
    return tuple([DATA if type(x) is D and x.w == "number" else x for x in p])


def ending(last):
    """The file extension that closes a name with unknown parts."""
    m = re.search(r"\.\w+$", last) if type(last) is str and "/" not in last else None
    return m[0] if m else ""


def files(v):
    alts = []
    for p in pieces(v):
        p = plain(p)
        prm = next((x for x in p if type(x) is D and x.k == "param"), None)
        was = next((x for x in p if type(x) is D and x.k == "old"), None)
        first = p[0]
        pre = first if type(first) is str else ""
        if len(p) == 1 and pre is first:
            if BLANK.fullmatch(pre):
                alts.append({"k": "empty"})
            else:
                alts.append({"k": "const", "T": norm(pre)})
            continue
        if prm or was:
            note = None
            if not prm:
                note = "chosen by an earlier call"
            elif re.match(r"\$TMPDIR/", pre):
                alts.append({"k": "const", "T": "$TMPDIR/*" + ending(p[-1])})
                continue
            elif pre and pre != "/":
                note = "under " + norm(pre)
            alts.append(
                {
                    "k": "param" if prm else "old",
                    "lead": first is prm,
                    "T": "{path}",
                    "param": prm.n if prm else None,
                    "note": note,
                }
            )
            continue
        if type(first) is D:
            if first.k == "cfg":
                alts.append({"k": "cfg", "T": "<configured>"})
            elif first.k == "gap":
                alts.append({"k": "gap", "w": first.w})
            else:
                alts.append({"k": "data", "T": None})
            continue
        rest = next(x for x in p if type(x) is D)
        if pre.strip("/") == "" and rest.k != "cfg":
            alts.append({"k": "gap", "w": "folder not resolved"})
            continue
        q = norm(pre) + ("/" if pre.endswith("/") else "")
        if rest.k == "cfg" and re.fullmatch(r"(~|\$[A-Z]+|)/", q):
            alts.append({"k": "cfg", "T": "<configured>"})
            continue
        alts.append({"k": "const", "T": q + "*" + ending(p[-1])})
    good = [a for a in alts if a["k"] != "empty"]
    return pick(good) if good else [{"k": "gap", "w": "empty path"}]


HOSTISH = re.compile(r"[\w-]+(\.[\w-]+)+(:\d+)?(/|$)")


def hosts(v):
    alts = []
    for p in pieces(v):
        p = plain(p)
        first = p[0]
        if type(first) is D:
            tail = next((x for x in p[1:] if type(x) is str), "")
            m = re.match(r"([\w*-]*(\.[\w-]+)+\.[a-z]{2,})(:\d+)?(/|$)", "x" + tail)
            if first.k == "param":
                alts.append({"k": "param", "T": "*" + m[1][1:] if m else "*", "param": first.n})
            elif first.k == "old":
                alts.append({"k": "old", "T": "*", "note": "chosen by an earlier call"})
            elif first.k == "cfg":
                alts.append({"k": "cfg", "T": "<configured>"})
            elif first.k == "gap":
                alts.append({"k": "gap", "w": first.w})
            else:
                note = "address comes from fetched or stored data"
                alts.append({"k": "data", "T": "*", "note": note})
            continue
        m = re.match(r"\s*([a-zA-Z][\w+.-]*:)?//(.*)", first, re.S)
        if not m:
            if re.match(r"(data|blob|about|file|chrome):", first):
                alts.append({"k": "local"})
            elif HOSTISH.match(first) or first in ("localhost",):
                alts.append({"k": "const", "T": re.split(r"[/:]", first)[0].lower()})
            else:
                alts.append({"k": "empty"})
            continue
        if (m[1] or "").lower() == "file:":
            alts.append({"k": "local"})
            continue
        host, who = "", []
        lead = re.sub(r"^(https?:)?//", "", m[2])
        for i, x in enumerate(p):
            if type(x) is str:
                text = lead if i == 0 else re.sub(r"^https?://", "", x)
                cut = re.search(r"[/?#]", text)
                host += text[: cut.start()] if cut else text
                if cut:
                    break
            else:
                if re.search(
                    r"[\w*]\.[a-z]{2,}(:\d*)?$|^localhost(:\d*)?$|^[\d.]{7,}(:\d*)?$", host
                ):
                    break
                who.append(x)
                host += "*"
        host = host.rpartition("@")[2]
        bare = re.sub(r":[\d*]*$", "", host)
        bare = re.sub(r"^([\w-]+)\.\*(\.amazonaws\.com)", r"\1\2", bare)
        if re.match(r"(your|my)[-_.]|example\.(?!(com|org|net)$)|x{3,}", bare):
            alts.append({"k": "cfg", "T": "<configured>"})
            continue
        if not bare or bare == "None":
            alts.append({"k": "empty"})
        elif "*" not in bare:
            good = re.fullmatch(r"\[?[A-Za-z0-9_]([\w.:-]*[\w\]])?", bare)
            alts.append({"k": "const", "T": bare.lower().strip("[]")} if good else {"k": "empty"})
        else:
            end = re.search(r"\*(\.[\w.-]+\.\w+)$", bare)
            wide = "*" + end[1].lower() if end else "*"
            kinds = {x.k for x in who}
            if "param" in kinds:
                n = next(x.n for x in who if x.k == "param")
                alts.append({"k": "param", "T": wide, "param": n})
            elif "cfg" in kinds:
                note = bare if len(bare) > 3 else None
                if end:
                    alts.append({"k": "const", "T": wide, "note": "the account comes from config"})
                else:
                    alts.append({"k": "cfg", "T": "<configured>", "note": note})
            elif "gap" in kinds and not end:
                alts.append({"k": "gap", "w": next(x.w for x in who if x.k == "gap")})
            else:
                alts.append({"k": "data" if wide == "*" else "const", "T": wide})
    good = [a for a in alts if a["k"] != "empty"]
    return pick(good) if good else [{"k": "gap", "w": "address not resolved"}]


def sql_kinds(v, cypher=False):
    """(kinds, the parameter that is the statement or None, whether it was read from the code)."""
    out, prm, known = [], None, True
    for p in pieces(v):
        text = " ".join(x if type(x) is str else " ? " for x in p)
        first = p[0]
        if type(first) is D and not re.search(r"[A-Za-z]{4}", text):
            if first.k == "param":
                prm = prm or first
            else:
                known = False
            out += ["db_read", "db_write"]
        elif cypher:
            out += ["db_write"] if CYPHER_WRITE.search(text) else ["db_read"]
        elif type(first) is D and not (READ_SQL.match(text) or WRITE_SQL.search(text)):
            out += ["db_read", "db_write"]
            known = known and first.k == "param"
        elif READ_SQL.match(text):
            out.append("db_read")
            given = next((x for x in p if type(x) is D and x.k == "param"), None)
            head = first if type(first) is str else ""
            if given is not None and re.fullmatch(r"\s*EXPLAIN\b[^;]*?\)?\s*", head, re.I):
                prm = prm or given
                if re.search(r"ANALY[ZS]E", head, re.I):
                    out.append("db_write")
            if re.match(r"\s*WITH", text, re.I) and WRITE_SQL.search(text):
                out.append("db_write")
        elif WRITE_SQL.search(text):
            out.append("db_write")
        else:
            out.append("db_read")
    return list(dict.fromkeys(out)), prm, known
