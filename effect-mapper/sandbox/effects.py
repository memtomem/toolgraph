"""strace log + fake internet log -> SPEC effects, per time window."""

import functools
import os
import re
import shlex
from urllib.parse import unquote, urlparse

HOME, CWD, TMP = "/home/mcp", "/work", "/tmp"
DBPORTS = {
    5432: "postgres",
    6432: "postgres",
    3306: "mysql",
    6379: "redis",
    27017: "mongodb",
    1433: "mssql",
    1521: "oracle",
    9042: "cassandra",
    7687: "neo4j",
    5672: "amqp",
    9092: "kafka",
    11211: "memcached",
}
LINE = re.compile(r"^(\d+)\s+(\d+\.\d+) (.*)$")
CALL = re.compile(r"^(\w+)\((.*)\)\s+= (.*)$", re.S)
FD = re.compile(r"^(?:-?\d+|AT_FDCWD)<(.*)>(?:\(deleted\))?$", re.S)
RUNTIME = (
    "/usr/",
    "/lib/",
    "/lib64/",
    "/bin/",
    "/sbin/",
    "/etc/",
    "/proc/",
    "/sys/",
    "/dev/",
    "/node/",
    "/harness/",
    "/shims/",
    "/trace/",
    "/run/nscd",
    "/var/run/nscd",
)
HOME_NOISE = re.compile(
    r"^/home/mcp/(\.npm(/|$)|\.npmrc$|\.node_modules|\.node_libraries|\.node_repl|\.cache/(node|npm|uv|pip|fontconfig|corepack)(/|$)|\.local/(lib/python|share/uv|share/fonts)|\.fonts|\.pki)"
)
MINOR_TMP = re.compile(r"\.(lock|tmp|break|swp|moving)$|/\.git/.*\.lock$")
GIT_NOISE = re.compile(r"^/home/mcp/(\.gitconfig|\.config/git(/|$)|\.git-credentials)")
SHELL_NOISE = re.compile(r"^/home/mcp/\.(bashrc|profile|bash_profile|bash_login)$")
META = {
    "stat",
    "lstat",
    "newfstatat",
    "statx",
    "access",
    "faccessat",
    "faccessat2",
    "readlink",
    "readlinkat",
    "getxattr",
    "lgetxattr",
    "listxattr",
    "llistxattr",
    "statfs",
    "inotify_add_watch",
    "stat64",
    "lstat64",
}
# syscall -> (index of path args, kind)
WR = {
    "unlink": [0],
    "rmdir": [0],
    "mkdir": [0],
    "chmod": [0],
    "chown": [0],
    "lchown": [0],
    "truncate": [0],
    "creat": [0],
    "utime": [0],
    "utimes": [0],
    "mknod": [0],
    "rename": [0, 1],
    "link": [0, 1],
    "symlink": [1],
    "unlinkat": [1],
    "mkdirat": [1],
    "fchmodat": [1],
    "fchmodat2": [1],
    "fchownat": [1],
    "utimensat": [1],
    "mknodat": [1],
    "renameat": [1, 3],
    "renameat2": [1, 3],
    "linkat": [1, 3],
    "symlinkat": [2],
    "setxattr": [0],
    "lsetxattr": [0],
}
FDW = {
    "write",
    "pwrite64",
    "writev",
    "pwritev",
    "pwritev2",
    "ftruncate",
    "fallocate",
    "fchmod",
    "fchown",
}


def split(s):
    """top-level comma split of strace arguments"""
    out, cur, dep, q, i = [], [], 0, False, 0
    while i < len(s):
        ch = s[i]
        if q:
            cur.append(ch)
            if ch == "\\":
                i += 1
                cur.append(s[i] if i < len(s) else "")
            elif ch == '"':
                q = False
        elif ch == '"':
            q = True
            cur.append(ch)
        elif ch in "([{<":
            dep += 1
            cur.append(ch)
        elif ch in ")]}>" and not (ch == ">" and cur and cur[-1] in "-="):
            dep -= 1
            cur.append(ch)
        elif ch == "," and dep <= 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur).strip())
    return out


def unesc(s):
    try:
        return (
            s.encode("latin1", "backslashreplace")
            .decode("unicode_escape")
            .encode("latin1")
            .decode("utf-8", "replace")
        )
    except Exception:
        return s


def lit(a):
    m = re.match(r'^"(.*)"(\.\.\.)?$', a, re.S)
    return unesc(m[1]) if m else None


def fdpath(a):
    m = FD.match(a)
    if not m:
        return None
    p = re.sub(r"<char [\d:]+>$", "", m[1])
    return unesc(p)


def events(path):
    """yield (ts, pid, name, args list, result string, error)"""
    pend = {}
    with open(path, errors="replace") as f:
        for line in f:
            m = LINE.match(line.rstrip("\n"))
            if not m:
                continue
            pid, ts, rest = int(m[1]), float(m[2]), m[3]
            if rest.endswith("<unfinished ...>"):
                pend[pid] = (ts, rest[: -len("<unfinished ...>")].rstrip())
                continue
            r = re.match(r"^<\.\.\. (\w+) resumed>(.*)$", rest, re.S)
            if r:
                if pid not in pend:
                    continue
                ts, head = pend.pop(pid)
                rest = head + r[2]
            if rest.startswith(("+++", "---")):
                yield ts, pid, rest[:3], [rest], "", None
                continue
            c = CALL.match(rest)
            if not c:
                continue
            res = c[3]
            e = re.match(r"^-1 (E\w+)", res)
            yield ts, pid, c[1], split(c[2]), res, (e[1] if e else None)
    # calls still blocked at the end: keep connects and execs
    for pid, (ts, head) in pend.items():
        c = re.match(r"^(\w+)\((.*)$", head, re.S)
        if c:
            yield ts, pid, c[1], split(c[2]), "?", None


def raw_ops(trace):
    """-> list of dicts: t, pid, op(read|list|meta|write|exec|connect|udp|unix|listen|iouring), path/..., err, via"""
    out, cwdg, prog, wrote, tg, dirs, listed, started = [], {}, {}, set(), {}, set(), set(), False
    child, parent = set(), {}
    evs = list(events(trace))
    for (
        _,
        pid,
        n,
        a,
        res,
        _,
    ) in evs:  # a child's first lines can come before its parent's clone returns
        m = re.match(r"^(\d+)", res) if n in ("clone", "clone3", "fork", "vfork") else None
        if m:
            parent[int(m[1])] = (pid, "CLONE_THREAD" in " ".join(a))

    class Cwd(dict):  # threads share a working directory
        def get(self, k, d=None):
            return cwdg.get(tg.get(k, k), d)

        def __setitem__(self, k, v):
            cwdg[tg.get(k, k)] = v

    cwd = Cwd()
    known = set()

    def meet(k):
        if k in known:
            return
        known.add(k)
        if k in parent:
            up, thread = parent[k]
            meet(up)
            prog[k] = prog.get(up)
            if up in child:
                child.add(k)
            if thread:
                tg[k] = tg.get(up, up)
            else:
                cwdg[k] = cwd.get(up, CWD)

    for ts, pid, n, a, res, err in evs:
        meet(pid)
        if n in ("clone", "clone3", "fork", "vfork"):
            continue
        for x in a[:4]:
            if x.startswith("AT_FDCWD<"):
                cwd[pid] = fdpath(x) or cwd.get(pid, CWD)

        def ab(i, at=True):
            p = lit(a[i]) if i < len(a) else None
            if p is None or p == "":
                return fdpath(a[i - 1]) if p == "" and at and i else None
            if not p.startswith("/"):
                base = (
                    fdpath(a[i - 1]) if at and i and not a[i - 1].startswith("AT_FDCWD") else None
                )
                p = os.path.join(base or cwd.get(pid, CWD), p)
            return os.path.normpath(p)

        ev = dict(t=ts, pid=pid, err=err, via=prog.get(pid), sc=n, child=pid in child)
        if n in ("chdir",):
            if not err:
                cwd[pid] = ab(0, False)
        elif n in ("open", "openat", "openat2", "creat"):
            i = 0 if n in ("open", "creat") else 1
            flags = a[i + 1] if len(a) > i + 1 else ""
            p = ab(i)
            real = fdpath(res.split(" (")[0].strip()) if not err else None
            if p is None:
                continue
            ev["path"] = p
            if real and real != p and real.startswith("/"):
                ev["real"] = real
            if "O_PATH" in flags:
                ev["op"] = "meta"
            elif n == "creat" or re.search(r"O_WRONLY|O_TRUNC|O_APPEND|O_TMPFILE|O_EXCL", flags):
                ev["op"] = "write"
            elif "O_RDWR" in flags:
                ev["op"] = "read"
                ev["rw"] = True
            else:
                ev["op"] = "read"
                if "O_DIRECTORY" in flags and not err:
                    dirs.add(real or p)
            out.append(ev)
        elif n in ("getdents", "getdents64"):
            p = fdpath(a[0])
            if p and (pid, p, int(ts)) not in listed:
                listed.add((pid, p, int(ts)))
                dirs.add(p)
                out.append({**ev, "op": "list", "path": p})
        elif n in FDW:
            p = fdpath(a[0]) if a else None
            if p and p.startswith("/") and not err and (pid, p) not in wrote:
                # one entry per path and second is plenty
                key = (p, int(ts * 5))
                if key not in wrote:
                    wrote.add(key)
                    out.append({**ev, "op": "write", "path": p})
        elif n in ("copy_file_range", "sendfile", "splice"):
            j = 2 if n != "sendfile" else 0
            p = fdpath(a[j]) if len(a) > j else None
            if p and p.startswith("/") and not err:
                out.append({**ev, "op": "write", "path": p})
        elif n in WR:
            if err == "EEXIST" and n in ("mkdir", "mkdirat"):
                out.append({**ev, "op": "meta", "path": ab(WR[n][0], n.endswith("at"))})
                continue
            for i in WR[n]:
                p = ab(i, "at" in n and n not in ("truncate",))
                if p:
                    out.append({**ev, "op": "write", "path": p})
        elif n in META:
            i = (
                1
                if n
                in (
                    "newfstatat",
                    "statx",
                    "faccessat",
                    "faccessat2",
                    "readlinkat",
                    "inotify_add_watch",
                )
                else 0
            )
            p = ab(i, i == 1)
            if p and lit(a[i]) != "":
                out.append({**ev, "op": "meta", "path": p})
        elif n in ("execve", "execveat"):
            i = 0 if n == "execve" else 1
            p = lit(a[i]) or ""
            argv = (
                [lit(x) or "" for x in split(a[i + 1].strip()[1:-1])]
                if len(a) > i + 1 and a[i + 1].startswith("[")
                else []
            )
            if not err:
                by = prog.get(pid)
                prog[pid] = os.path.basename(p)
                if not started:  # the server itself
                    started = True
                    continue
                child.add(pid)
                ev["via"] = by
            out.append({**ev, "op": "exec", "path": p, "argv": argv})
        elif n == "connect":
            m = re.search(
                r"sin6?_port=htons\((\d+)\).*?(?:inet_addr\(\"([^\"]+)\"\)|inet_pton\(AF_INET6, \"([^\"]+)\")",
                " ".join(a),
            )
            if m:
                if "UDP" in a[0]:
                    continue
                out.append(
                    {
                        **ev,
                        "op": "connect",
                        "port": int(m[1]),
                        "ip": (m[2] or m[3]).replace("::ffff:", ""),
                    }
                )
            else:
                m = re.search(r'sun_path=(@?)"([^"]*)"', " ".join(a))
                if m:
                    out.append({**ev, "op": "unix", "path": m[1] + m[2]})
        elif n in ("sendto", "sendmsg", "sendmmsg") and "UDP" in a[0]:
            s = " ".join(a)
            m = re.search(r"->([\d.]+):(\d+)", a[0]) or None
            ip, port = (m[1], m[2]) if m else (None, None)
            if not m:
                m = re.search(r"sin_port=htons\((\d+)\), sin_addr=inet_addr\(\"([^\"]+)\"", s)
                ip, port = (m[2], m[1]) if m else (None, None)
            if ip and port != "53":
                out.append({**ev, "op": "udp", "ip": ip, "port": int(port)})
        elif n == "bind" and "TCP" in a[0]:
            m = re.search(r"sin6?_port=htons\((\d+)\)", " ".join(a))
            if m:
                out.append({**ev, "op": "listen", "port": int(m[1])})
        elif n == "listen" and "TCP" in a[0]:
            m = re.search(r":(\d+)\]", a[0])
            if m:
                out.append({**ev, "op": "listen", "port": int(m[1])})
    out.sort(key=lambda e: e["t"])
    for o in out:  # opening a directory is not reading it; getdents is
        if "path" in o and o["op"] in ("write", "read", "meta", "list"):
            dirs.add(os.path.dirname(o["path"]))
    for o in out:
        if o["op"] == "read" and not o.get("err") and (o.get("real") or o["path"]) in dirs:
            o["op"] = "meta"
    return out


def flat(v, name=None):
    """argument leaves as (top-level parameter name, string)"""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from flat(x, name or k)
    elif isinstance(v, list):
        for x in v:
            yield from flat(x, name)
    elif isinstance(v, (str, int)) and not isinstance(v, bool):
        yield name, str(v)


def as_path(v):
    v = v.strip()
    if v.startswith("file://"):
        v = unquote(urlparse(v).path)
    if not v or "\n" in v or len(v) > 1000 or re.match(r"^\w+://", v):
        return None
    if v == "~" or v.startswith("~/"):
        return os.path.normpath(HOME + v[1:])
    return os.path.normpath(os.path.join(CWD, v))


def pathlike(v):
    return (
        v.startswith(("/", "~", "./", "../", "file://"))
        or "/" in v
        or re.search(r"\.\w{1,10}$", v)
        or v in (".", "..")
    )


class Normaliser:
    def __init__(self, env, args, pkgroot, pkg_written):
        self.pkgroot, self.pkg_written = pkgroot, pkg_written
        self.cfg_paths, self.cfg_hosts = [], set()
        for name, v in [*env.items(), *(("argument", x) for x in args)]:
            for part in {v, v.split("=", 1)[-1], *v.split(",")}:
                p = as_path(part)
                if (
                    p
                    and pathlike(part)
                    and p not in ("/", HOME, TMP)
                    and name not in ("HOME", "TMPDIR", "PATH")
                ):
                    self.cfg_paths.append((p, name))
                h = host_of(part)
                if h:
                    self.cfg_hosts.add(h)
        self.cfg_paths.sort(key=lambda x: -len(x[0]))
        self.known_roots = (CWD, HOME, TMP)

    def noise(self, p, via, keep):
        if keep:
            return False
        if p.startswith("/pkg/") or p == "/pkg":
            return p not in self.pkg_written
        if p in (
            "/",
            "/usr",
            "/etc",
            "/home",
            "/dev",
            "/proc",
            "/node",
            "/trace",
            "/harness",
            "/shims",
        ) or p.startswith(RUNTIME):
            return True
        if (
            HOME_NOISE.match(p)
            or ((via or "").startswith("git") or via == "rg")
            and GIT_NOISE.match(p)
            or via in ("sh", "bash", "dash")
            and SHELL_NOISE.match(p)
        ):
            return True
        return bool(
            re.search(r"/node_modules(/|$)", p)
            or p.endswith(("/__pycache__", "/openssl.cnf"))
            or "/__pycache__/" in p
        )

    def path(self, p, params):
        """-> (target, param, note)"""
        best = None
        for name, v in params:
            q = as_path(v)
            if not q or q == "/" and p != "/":
                continue
            inside = q == p or (p.startswith(q + "/") and pathlike(v))
            if inside and (best is None or len(q) > best[0]):
                best = (len(q), name)
        cfg = next(((c, n) for c, n in self.cfg_paths if p == c or p.startswith(c + "/")), None)
        # an argument naming the whole working dir says less than a configured path below it
        if best and not (cfg and len(cfg[0]) > best[0]):
            return "{%s}" % best[1], best[1], None
        for name, v in params:
            v2 = v.strip().lstrip("/")
            if len(v2) < 3 or "\n" in v2 or not re.search(r"[A-Za-z]", v2):
                continue
            if (
                p.endswith("/" + v2)
                or os.path.splitext(os.path.basename(p))[0] == v2
                or ("/" + v2 + "/") in p
                and "/" in v2
            ):
                base = "<configured>" if cfg else self.fixed(p, short=True)
                return "{%s}" % name, name, f"named by the parameter, under {base}"
        if cfg:
            return "<configured>", None, f"from {cfg[1]}"
        return self.fixed(p), None, None

    def fixed(self, p, short=False):
        if p.startswith(self.pkgroot):
            q = "<package>" + p[len(self.pkgroot) :]
        elif p.startswith("/pkg/"):
            q = "<install>" + p[4:]
        elif p == HOME or p.startswith(HOME + "/"):
            q = "~" + p[len(HOME) :]
        elif p == TMP or p.startswith(TMP + "/"):
            q = "$TMPDIR" + re.sub(
                r"(?<=[-_.])(?=[a-z]*[A-Z0-9])[A-Za-z0-9]{6}(?=/|$)|(?<=/tmp)[a-z0-9_]{8}(?=/|$)",
                "*",
                re.sub(
                    r"(?<=[-_./])(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,}(?=[/.\-_]|$)", "*", p[len(TMP) :]
                ),
            )
        elif p == CWD or p.startswith(CWD + "/"):
            q = "$CWD" + p[len(CWD) :]
        else:
            q = p
        q = re.sub(
            r"(?<=\.)\d+(?=\.tmp$)|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{10,}|[0-9a-f]{16,}",
            "*",
            q,
        )
        return os.path.dirname(q) if short else q

    def host(self, h, params):
        for name, v in params:
            if host_of(v) == h or v.strip().lower() == h:
                return "*", name
        for name, v in params:
            if re.search(r"https?://" + re.escape(h) + r"\b", v.lower()):
                return "*", name
        if h in self.cfg_hosts:
            return "<configured>", None
        for name, v in params:  # e.g. region or subdomain picked by a parameter
            if len(v) >= 3 and re.fullmatch(r"[\w-]+", v) and v.lower() in h.split("."):
                return "*", name
        return h, None


def host_of(v):
    v = v.strip().lower()
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^/@\s]*@)?\[?([^/:\s\]?#]+)", v) or re.match(
        r"^(?:[\w.-]+@)?((?:[a-z0-9-]+\.)+[a-z]{2,}|localhost|\d+\.\d+\.\d+\.\d+)(?::\d+)?(?:[:/]\S*)?$",
        v,
    )
    return m[1] if m else None


def window(ops, net, t0, t1, params, nz, names, own_ports, listening, first_exec):
    """effects of one window"""
    params = [(n, v) for n, v in params if n and v and len(v) > 0]
    eff, connects, listens, gaps = {}, {}, set(), set()

    def add(kind, target, param, note, detail, weak=False, via=None, minor=None):
        e = eff.setdefault(
            (kind, target, param, weak),
            dict(
                kind=kind,
                target=target,
                param=param,
                evidence="sandbox",
                how="observed",
                note=note,
                detail=[],
                count=0,
                weak=weak,
                via=set(),
                minor=set(),
            ),
        )
        e["minor"].add(minor)
        e["count"] += 1
        if (
            note is None
            or e["note"]
            and len(note or "") < len(e["note"])
            and "failed" in (e["note"] or "")
        ):
            e["note"] = note
        if detail not in e["detail"] and len(e["detail"]) < 6:
            e["detail"].append(detail)
        if via:
            e["via"].add(via)

    argpaths = [q for q in (as_path(v) for _, v in params if pathlike(v)) if q and q != "/"]
    execfail = {}
    for o in ops:
        if not (t0 <= o["t"] < t1) or o["t"] < first_exec:
            continue
        op, via = o["op"], o.get("via")
        if op in ("read", "list", "meta", "write"):
            p = o["path"]
            keep = any(p == q or p.startswith(q + "/") for q in argpaths) and not p.startswith(
                ("/pkg/node_modules", "/proc/self")
            )
            if nz.noise(p, via, keep):
                r = o.get("real")
                if not r or nz.noise(r, via, False):
                    continue
                p = r
            if op == "meta":
                if p in (CWD, HOME, TMP) and not keep:
                    continue
                if not (p.startswith((CWD + "/", HOME + "/", TMP + "/", "/pkg/")) or keep):
                    continue
            target, param, note = nz.path(p, params)
            if op == "read" and o.get("err") == "EISDIR":
                op = "meta"
            if o.get("err"):
                note = f"attempt failed: {o['err']}" + (f"; {note}" if note else "")
            kind = "file_write" if op == "write" else "file_read"
            if op == "meta":
                note = "metadata only" + (f"; {note}" if note else "")
            elif op == "list":
                note = note or "lists directory"
            minor = (
                f"done by the started program {via}"
                if o.get("child")
                else "temporary or lock file"
                if MINOR_TMP.search(p)
                else "only tried, not there"
                if o.get("err")
                else "metadata only"
                if op == "meta"
                else None
            )
            add(kind, target, param, note, p, weak=op == "meta", via=via, minor=minor)
            if (
                o.get("real")
                and not nz.noise(o["real"], via, False)
                and o["real"] != p
                and nz.path(o["real"], params)[0] != target
            ):
                t2, p2, _ = nz.path(o["real"], params)
                add(
                    kind,
                    t2,
                    p2,
                    "through a symlink",
                    o["real"],
                    via=via,
                    minor=minor or "the file behind a symlink",
                )
        elif op == "exec":
            name = os.path.basename(o["path"])
            if o.get("err"):
                if o["err"] == "ENOENT" or o["err"] == "EACCES":
                    execfail.setdefault((o["pid"], name), o)
                continue
            execfail.pop((o["pid"], name), None)
            addexec(
                functools.partial(
                    add,
                    minor=f"started by the program {via}"
                    if o.get("child") and via not in ("sh", "bash", "dash")
                    else None,
                ),
                name,
                o,
                params,
                None,
            )
        elif op in ("connect", "udp"):
            h = names.get(o["ip"], o["ip"])
            if o["ip"] in ("0.0.0.0", "::") or op == "connect" and o["port"] in (53, 0):
                continue
            c = connects.setdefault((h, o["port"], op), 0)
            connects[(h, o["port"], op)] = c + 1
        elif op == "unix":
            if (
                "nscd" not in o["path"]
                and o["path"] != "/dev/log"
                and not o["path"].startswith("/tmp/.X")
            ):
                connects[("unix:" + o["path"], 0, "unix")] = (
                    connects.get(("unix:" + o["path"], 0, "unix"), 0) + 1
                )
        elif op == "listen" and o["port"]:
            listens.add(o["port"])
    for (pid, name), o in execfail.items():
        addexec(add, name, o, params, "attempt failed: program not found")
    seen = set()
    for r in net:
        if "http" not in r or not (t0 <= r["t"] < t1):
            continue
        kind = "net_read" if r["http"] in ("GET", "HEAD", "OPTIONS", "PROPFIND") else "net_write"
        h = r["host"]
        seen.add((h, r["port"]))
        seen.add((names.get(r["ip"], r["ip"]), r["port"]))
        t, p = nz.host(h, params)
        add(
            kind,
            t,
            p,
            None,
            f"{r['http']} {'https' if r['tls'] else 'http'}://{h}{'' if r['port'] in (80, 443) else ':%d' % r['port']}{r['path']}",
        )
    clist = []
    for (h, port, proto), n in connects.items():
        if (h, port) in seen or h in ("127.0.0.1", "::1") and port in own_ports:
            continue
        label = h if h != "127.0.0.1" else "localhost"
        d = dict(host=label, port=port, proto=proto, count=n)
        if proto == "connect":
            d["proto"] = DBPORTS.get(port, "tcp")
            if port in DBPORTS:
                gaps.add(
                    f"{DBPORTS[port]} connection attempt to {label}:{port}; queries not observable"
                )
            elif port in listening:
                gaps.add(
                    f"connected to {label}:{port} but no HTTP request was seen (refused certificate or other protocol)"
                )
            else:
                gaps.add(f"connection to {label}:{port} refused in the sandbox; method not seen")
            t, p = nz.host(h if h != "127.0.0.1" else "localhost", params)
            d["target"], d["param"] = t, p
        elif proto == "unix":
            gaps.add(f"connects to {h}")
        else:
            gaps.add(f"UDP to {label}:{port}")
        clist.append(d)
    if any(e["kind"] == "exec" and e["target"] == "*" for e in eff.values()):
        for e in eff.values():
            if (
                e["kind"] == "exec"
                and e["target"] != "*"
                and e["via"]
                and e["via"] <= {"sh", "bash", "dash", "zsh"}
            ):
                e["minor"] = {"part of the command the parameter chose"}
    strong = {e["target"] for e in eff.values() if not e["weak"]}
    strongd = {d for e in eff.values() if not e["weak"] for d in e["detail"]}
    weakd = {d for e in eff.values() if e["weak"] for d in e["detail"]}
    res = []
    for e in eff.values():
        if e["weak"]:
            if e["target"] in strong:
                continue
            e["detail"] = [
                d
                for d in e["detail"]
                if d not in strongd and not any(x.startswith(d + "/") for x in strongd | weakd)
            ]
            if not e["detail"]:
                continue
        e["via"] = sorted(e["via"])
        if e["weak"] and e["param"] and "failed" not in (e["note"] or ""):
            e["minor"] = {None}  # looking up a file the caller named is what the tool does
        e["minor"] = None if None in e["minor"] else sorted(e["minor"])[0]
        if not e["weak"]:
            del e["weak"]
        res.append(e)
    return dict(effects=res, connects=clist, listens=sorted(listens - {0}), gaps=sorted(gaps))


def addexec(add, name, o, params, note):
    argv, via = o.get("argv") or [], o.get("via")
    line = " ".join(argv)[:400]
    cmd = (
        argv[2]
        if name in ("sh", "bash", "dash", "zsh") and len(argv) > 2 and argv[1] in ("-c", "-lc")
        else None
    )
    probe = cmd if cmd is not None else line
    for pn, v in params:
        w = v.strip()
        first = (shlex_first(w) or "").rsplit("/", 1)[-1]
        if len(w) >= 2 and (
            (
                cmd is not None
                and (
                    cmd.strip() == w
                    or cmd.strip().startswith(w)
                    or (len(w) > 6 and " " in w and w in cmd)
                )
            )
            or first
            and first == name
            and (o["path"].endswith(w) or " " in w or w == name)
        ):
            add(
                "exec",
                "*",
                pn,
                "command chosen by the parameter" + (f"; {note}" if note else ""),
                probe,
                via=via,
            )
            return
    if cmd is not None:
        inner = (shlex_first(cmd) or name).rsplit("/", 1)[-1]
        add("exec", inner, None, note or f"through {name} -c", cmd[:400], via=via)
        return
    add("exec", name, None, note, line, via=via)


def shlex_first(s):
    try:
        for w in shlex.split(s):
            if not re.match(r"^\w+=", w):
                return w
    except ValueError:
        return s.split()[0] if s.split() else None
