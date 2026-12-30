#!/usr/bin/env python3
"""Sandbox recorder for MCP servers. See README.md.
run.py --package <npm name[@version] | pypi:name[@version] | dir> [--plan plan.json] [--list] --out out.json"""

import argparse
import fcntl
import glob
import gzip
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time

H = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, H)
import effects as fx

sys.path.insert(0, os.path.dirname(H))
import work

STATE = str(work.WORK / "sandbox")

# Folders of the node releases a server may run on; bin/node inside each.
NODES = {
    22: os.environ.get("EFFECT_MAPPER_NODE22", "/opt/node22"),
    24: os.environ.get("EFFECT_MAPPER_NODE24", "/opt/node24"),
}


def pick_node(inst, want):
    """node 22 unless the plan or the package's "engines" asks for more"""
    if not want and inst["ecosystem"] == "npm":
        e = json.load(open(f"{inst['dir']}/node_modules/{inst['name']}/package.json")).get(
            "engines"
        )
        lows = [
            int(x)
            for x in re.findall(
                r">=?\s*v?(\d+)", str((e or {}).get("node", "") if isinstance(e, dict) else "")
            )
        ]
        want = 24 if lows and min(lows) > 22 else 22
    return NODES.get(int(want or 22)) or NODES[22]


TRACE = (
    "%file,%network,clone,clone3,fork,vfork,execve,execveat,write,pwrite64,writev,pwritev,pwritev2,ftruncate,fallocate,"
    "fchmod,fchown,copy_file_range,sendfile,splice,fchdir,getdents,getdents64,io_uring_setup"
)
ENV = {
    "HOME": "/home/mcp",
    "TMPDIR": "/tmp",
    "PATH": "/shims:/node/bin:/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "USER": "mcp",
    "LOGNAME": "mcp",
    "SHELL": "/bin/sh",
    "TERM": "dumb",
    "NODE_EXTRA_CA_CERTS": "/etc/ssl/cert.pem",
    "SSL_CERT_FILE": "/etc/ssl/cert.pem",
    "REQUESTS_CA_BUNDLE": "/etc/ssl/cert.pem",
    "CURL_CA_BUNDLE": "/etc/ssl/cert.pem",
    "GIT_SSL_CAINFO": "/etc/ssl/cert.pem",
    "UV_USE_IO_URING": "0",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONUNBUFFERED": "1",
    "PYTHONNOUSERSITE": "1",
}


def ca():
    d = STATE + "/ca"
    if not os.path.exists(d + "/ca.crt"):
        os.makedirs(d, exist_ok=True)
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-days",
                "365",
                "-subj",
                "/CN=Harness throwaway CA",
                "-addext",
                "keyUsage=critical,keyCertSign,cRLSign",
                "-keyout",
                d + "/ca.key",
                "-out",
                d + "/ca.crt",
            ],
            check=True,
            capture_output=True,
        )
        os.chmod(d + "/ca.key", 0o600)
    return d


MCP_1_ONLY = re.compile(
    rb"mcp\.server\.fastmcp|from mcp\.server import [^\n]*\bFastMCP\b"
    rb"|@[\w.]+\.(?:list_tools|call_tool|list_prompts|list_resources)\(\)"
)
NEEDS_MCP_2 = re.compile(
    r"^Requires-Dist: mcp(?:\[[^\]]*\])?[^;\n]*(?:>=|==|~=|>) ?2", re.MULTILINE | re.IGNORECASE
)


def wants_mcp_1(site, name):
    """Written for version 1 of the MCP library, installed with 2, which it does not rule out"""
    if not glob.glob(site + "/mcp-[2-9]*.dist-info"):
        return False
    norm = re.sub(r"[-_.]+", "_", name).lower()
    for record in glob.glob(site + "/*.dist-info/RECORD"):
        dist = os.path.basename(os.path.dirname(record))[:-10].rsplit("-", 1)[0]
        if re.sub(r"[-_.]+", "_", dist).lower() == norm:
            with open(os.path.join(os.path.dirname(record), "METADATA"), encoding="utf-8") as f:
                if NEEDS_MCP_2.search(f.read()):
                    return False
            for line in open(record, encoding="utf-8"):
                path = os.path.join(site, line.split(",")[0])
                in_tests = {"test", "tests"} & set(line.split("/")[:-1])
                if path.endswith(".py") and not in_tests and os.path.isfile(path):
                    with open(path, "rb") as f:
                        if MCP_1_ONLY.search(f.read()):
                            return True
    return False


def install(spec, timeout):
    """-> dict(dir, ecosystem, name, version, root (path inside /pkg), argv prefix candidates)"""
    os.makedirs(STATE + "/installs", exist_ok=True)
    pypi = spec.startswith("pypi:")
    local = not pypi and os.path.isdir(spec)
    if local:
        src = os.path.abspath(spec)
        meta = json.load(open(src + "/package.json"))
        name, ver = meta["name"], meta.get("version", "0")
        key = f"local__{name.replace('/', '__')}@{ver}"
    else:
        m = re.match(r"^(?:pypi:)?(@?[^@=]+)(?:(?:@|==)(.+))?$", spec)
        if not m or re.search(r"[:,\s]", m[1] + (m[2] or "")):
            raise SystemExit("bad package name")
        name, ver = m[1], m[2]
        key = ("pypi__" if pypi else "") + name.replace("/", "__") + (f"@{ver}" if ver else "")
    d = f"{STATE}/installs/{key}"
    lock = open(f"{STATE}/installs/{key}.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # two runs of one package must not install over each other
    if not os.path.exists(d + "/.ok"):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        env = {k: v for k, v in os.environ.items() if not k.startswith("npm_")}
        if pypi:
            cmds = [
                [
                    "uv",
                    "pip",
                    "install",
                    "-q",
                    "--only-binary",
                    ":all:",
                    "--python",
                    "/usr/local/bin/python3",
                    "--target",
                    d + "/site",
                    name + (f"=={ver}" if ver else ""),
                ]
            ]
        else:
            open(d + "/package.json", "w").write('{"name":"sandbox-host","private":true}')
            base = [
                "npm",
                "install",
                "--ignore-scripts",
                "--script-shell=/bin/false",
                "--git=/bin/false",
                "--omit=dev",
                "--no-audit",
                "--no-fund",
                "--loglevel=error",
            ]
            if local:  # never hand npm a directory: it runs "prepare" even with --ignore-scripts
                with tarfile.open(d + "/src.tgz", "w:gz") as tf:
                    tf.add(src, "package")
            what = ["file:" + d + "/src.tgz"] if local else [name + (f"@{ver}" if ver else "")]
            cmds = [base + what, base + ["--legacy-peer-deps"] + what]
        t0 = time.time()
        for c in cmds:
            try:
                r = subprocess.run(
                    c,
                    cwd=d,
                    env=env,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=max(5, timeout - (time.time() - t0)),
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"install timed out after {timeout}s") from None
            if r.returncode == 0:
                break
        else:
            raise RuntimeError("install failed: " + (r.stderr or r.stdout)[-600:])
        if pypi and wants_mcp_1(d + "/site", name):
            shutil.rmtree(d + "/site")
            r = subprocess.run(
                [*cmds[0], "mcp<2"],
                cwd=d,
                env=env,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=timeout,
            )
            if r.returncode:
                raise RuntimeError("install with mcp<2 failed: " + (r.stderr or r.stdout)[-600:])
        if local:
            os.unlink(d + "/src.tgz")
        for root, dirs, files in os.walk(d):
            for n in [root] + [os.path.join(root, f) for f in files]:
                os.lchown(n, 61000, 61000)
        open(d + "/.ok", "w").close()
    if pypi:
        norm = re.sub(r"[-_.]+", "_", name).lower()
        di = next(
            (
                x
                for x in glob.glob(d + "/site/*.dist-info")
                if re.sub(
                    r"[-_.]+", "_", os.path.basename(x).rsplit("-", 1)[0].removesuffix(".dist-info")
                )
                .lower()
                .startswith(norm)
                and re.sub(r"[-_.]+", "_", os.path.basename(x)[:-10].rsplit("-", 1)[0]).lower()
                == norm
            ),
            None,
        )
        if not di:
            raise RuntimeError("installed package metadata not found")
        ver = os.path.basename(di)[:-10].rsplit("-", 1)[1]
        bins, sec = {}, None
        if os.path.exists(di + "/entry_points.txt"):
            for l in open(di + "/entry_points.txt"):
                l = l.strip()
                if l.startswith("["):
                    sec = l
                elif sec == "[console_scripts]" and "=" in l:
                    k, v = l.split("=", 1)
                    bins[k.strip()] = v.split("[")[0].strip()
        return dict(dir=d, ecosystem="pypi", name=name, version=ver, root="/pkg/site", bins=bins)
    pj = json.load(open(f"{d}/node_modules/{name}/package.json"))
    b = pj.get("bin") or {}
    if isinstance(b, str):
        b = {name.split("/")[-1]: b}
    if not b and pj.get("main"):
        b = {"(main)": pj["main"]}
    pl = json.load(open(d + "/package-lock.json"))
    integ = pl.get("packages", {}).get("node_modules/" + name, {}).get("integrity")
    return dict(
        dir=d,
        ecosystem="npm",
        name=name,
        version=pj["version"],
        integrity=integ,
        root=f"/pkg/node_modules/{name}",
        bins=b,
    )


def command(inst, want):
    b = inst["bins"]
    if not b:
        raise RuntimeError("package has no executable entry point")
    short = inst["name"].split("/")[-1]
    k = want if want in b else None
    if want and not k:
        raise RuntimeError(f"no bin {want}; has {sorted(b)}")
    if not k:
        k = (
            next(iter(b))
            if len(b) == 1
            else next((x for x in b if x == short), None)
            or next((x for x in b if "mcp" in x), None)
            or next(iter(b))
        )
    if inst["ecosystem"] == "pypi":
        mod, _, fn = b[k].partition(":")
        return k, [
            "/usr/local/bin/python3",
            "-P",
            "-c",
            f"import sys; sys.argv[0]={k!r}; from {mod} import {fn.split('.')[0]}; sys.exit({fn}())",
        ]
    f = os.path.normpath(b[k])
    host = f"{inst['dir']}/node_modules/{inst['name']}/{f}"
    if not os.path.exists(host) and os.path.exists(host + ".js"):
        host, f = host + ".js", f + ".js"
    if os.path.isdir(host):
        f += "/index.js"
        host += "/index.js"
    if not os.path.exists(host):
        raise RuntimeError(f"entry point {f} is missing from the package")
    with open(host, "rb") as h:
        head = h.read(200)
    box = inst["root"] + "/" + f
    sh = head.split(b"\n")[0].decode("latin1") if head.startswith(b"#!") else ""
    if head[:4] == b"\x7fELF":
        os.chmod(host, 0o755)
        return k, [box]
    if re.search(r"\b(ba|da|z)?sh\b", sh) and "node" not in sh:
        return k, ["/bin/sh", box]
    if "bun" in sh:
        return k, ["/usr/local/bin/bun", box]
    opts = re.findall(r"\s(--[\w=-]+)", sh.split("node", 1)[1]) if "node" in sh else []
    return k, ["/node/bin/node", *opts, box]


def subst(v):
    if isinstance(v, str):
        for a, b in (("${CWD}", "/work"), ("${HOME}", "/home/mcp"), ("${TMPDIR}", "/tmp")):
            v = v.replace(a, b)
        return v
    if isinstance(v, dict):
        return {k: subst(x) for k, x in v.items()}
    return [subst(x) for x in v] if isinstance(v, list) else v


class Box:
    """one sealed run of the server, speaking MCP over stdio"""

    seq = 0

    def __init__(self, rd, inst, argv, plan, env, listen, cpu):
        Box.seq += 1
        self.n, self.rd, self.plan = Box.seq, rd, plan
        self.id = f"{os.getpid()}-{self.n}"
        self.d = d = f"{rd}/box{self.n}"
        os.makedirs(d + "/root")
        os.makedirs(d + "/trace")
        open(
            d + "/trace/t", "w"
        ).close()  # the one host file the box can write; its folder is root's
        os.chown(d + "/trace/t", 61000, 61000)
        self.cg = []
        for ctl, lim in (
            ("memory", {"memory.limit_in_bytes": 3 << 30}),
            ("pids", {"pids.max": 400}),
        ):
            g = f"/sys/fs/cgroup/{ctl}/mcph-{self.id}"
            try:
                os.mkdir(g)
                for k, v in lim.items():
                    open(f"{g}/{k}", "w").write(str(v))
                self.cg.append(g)
            except OSError as e:
                print("no cgroup", ctl, e, file=sys.stderr)
        cadir = ca()
        certs = [
            os.path.relpath(p, inst["dir"])
            for p in glob.glob(inst["dir"] + "/site/**/cacert.pem", recursive=True)
        ]
        cfg = dict(
            root=d + "/root",
            trace=d + "/trace",
            netlog=d + "/net.log",
            pidfile=d + "/pid",
            ca=cadir + "/ca.crt",
            cadir=cadir,
            install=inst["dir"],
            ro=[
                [pick_node(inst, plan.get("node")), "/node"],
                [H + "/fakenet.py", "/harness/fakenet.py"],
            ],
            cacerts=certs,
            shims=plan.get("shims", {}),
            fixtures=plan.get("fixtures", {}),
            setup=plan.get("setup", []),
            responses=plan.get("responses", {}),
            listen=listen,
            cpu=cpu,
            cgroups=self.cg,
            env=env,
            argv=[
                "/usr/bin/strace",
                "-f",
                "--seccomp-bpf",
                "-qqq",
                "-ttt",
                "-yy",
                "-s",
                "300",
                "-e",
                "signal=none",
                "-e",
                "inject=io_uring_setup:error=ENOSYS",
                "-e",
                "trace=" + TRACE,
                "-o",
                "/trace/t",
                "--",
                *argv,
            ],
        )
        json.dump(cfg, open(d + "/cfg.json", "w"))
        self.p = subprocess.Popen(
            [sys.executable, "-I", "sandbox.py", d + "/cfg.json"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={},
            cwd=H,
        )
        self.q, self.junk, self.asked, self.eof = queue.Queue(), [], [], False
        self.lock, self.idn = threading.Lock(), 0
        threading.Thread(target=self.reader, daemon=True).start()
        self.et = threading.Thread(
            target=self.errcopy, daemon=True
        )  # a pipe: the box never holds a host file
        self.et.start()

    def errcopy(self):
        n = 0
        with open(self.d + "/stderr", "wb", 0) as f:
            while x := os.read(self.p.stderr.fileno(), 65536):
                n += len(x)
                if n < 1 << 22:
                    f.write(x)

    def reader(self):
        for line in self.p.stdout:
            t = time.time()
            try:
                m = json.loads(line)
                assert isinstance(m, dict) and "jsonrpc" in m
            except Exception:
                if line.strip():
                    self.junk.append(line[:200].decode("utf8", "replace").strip())
                continue
            if "method" in m and "id" in m:
                self.asked.append(m["method"])
                self.reply(m)
            elif "id" in m:
                self.q.put((t, m))
        self.eof = True
        self.q.put((time.time(), None))

    def reply(self, m):
        k = m["method"]
        r = {
            "roots/list": {"roots": [{"uri": "file:///work", "name": "work"}]},
            "ping": {},
            "elicitation/create": {"action": "decline"},
            "sampling/createMessage": {
                "role": "assistant",
                "model": "fake",
                "content": {"type": "text", "text": "ok"},
                "stopReason": "endTurn",
            },
        }.get(k)
        self.send(
            {
                "jsonrpc": "2.0",
                "id": m["id"],
                **(
                    {"result": r}
                    if r is not None
                    else {"error": {"code": -32601, "message": "not supported"}}
                ),
            }
        )

    def send(self, m):
        try:
            with self.lock:
                self.p.stdin.write((json.dumps(m) + "\n").encode())
                self.p.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def rpc(self, method, params, timeout):
        """-> (message|None, reason, response time)"""
        self.idn += 1
        i = self.idn
        self.send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        end = time.time() + timeout
        while True:
            try:
                t, m = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                return None, "timeout", time.time()
            if m is None:
                return None, "exited", t
            if m["id"] == i:
                return m, None, t

    def settle(self, quiet=0.3, most=3.0):
        """wait until the trace stops growing"""
        f, last, t0 = self.d + "/trace/t", -1, time.time()
        since = t0
        while time.time() - t0 < most:
            s = os.path.getsize(f) if os.path.exists(f) else 0
            if s != last:
                last, since = s, time.time()
            elif time.time() - since >= quiet:
                return True
            time.sleep(0.05)
        return False

    def snap(self):
        out = {}
        try:
            base = f"/proc/{int(open(self.d + '/pid').read())}/root"
        except Exception:
            return out
        for d, shown in (
            ("/work", "/work"),
            ("/home/mcp", "/home/mcp"),
            ("/tmp", "/tmp"),
            ("/.ov/up", "/pkg"),
        ):
            st = [(base + d, shown)]
            while st:
                a, b = st.pop()
                try:
                    for e in os.scandir(a):
                        s = e.stat(follow_symlinks=False)
                        isdir = e.is_dir(follow_symlinks=False)
                        if isdir and shown == "/pkg":  # copy-up makes these
                            st.append((a + "/" + e.name, b + "/" + e.name))
                            continue
                        out[b + "/" + e.name] = (
                            "dir" if isdir else (s.st_size, s.st_mtime_ns, s.st_ino)
                        )
                        if isdir and len(out) < 20000:
                            st.append((a + "/" + e.name, b + "/" + e.name))
                except OSError:
                    pass
        return out

    def stderr(self, n=1500):
        try:
            return open(self.d + "/stderr", errors="replace").read()[-n:]
        except OSError:
            return ""

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(1)
        except subprocess.TimeoutExpired:
            self.p.kill()  # pid 1 of the box dies with it, and everything inside
            self.p.wait()
        self.code = self.p.returncode
        self.et.join(2)
        for g in self.cg:
            for _ in range(40):
                try:
                    os.rmdir(g)
                    break
                except OSError:
                    time.sleep(0.05)


def diff(a, b):
    return dict(
        created=sorted(k for k in b if k not in a),
        changed=sorted(k for k in b if k in a and a[k] != b[k]),
        deleted=sorted(k for k in a if k not in b),
    )


DUMMY = [
    (r"URL|URI|ENDPOINT|BASE|HOST|DOMAIN|SERVER", "https://configured.example.test"),
    (r"PATH|DIR|FOLDER|ROOT|FILE", "/work/configured"),
    (r"PORT", "8099"),
    (r"MAIL", "a@example.test"),
    (r"", "dummy000000000000000000000000000"),
]


def missing_env(text, have):
    """settings the server complains about -> dummy values; at most one of X and X_FILE"""
    pat, bad = (
        r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b",
        r"^(ERR|MODULE|NODE|MCP_ERROR|UV|EADDR|HTTP|JSON|DEP|D1)_|_ERROR$|_BIN$",
    )
    lines = [
        l
        for l in text.splitlines()
        if re.search(
            r"requir|missing|must|not set|not defined|not found|provide|please|expected|undefined|invalid|environment|need|export|\bset\b|api.?key|token",
            l,
            re.I,
        )
    ]
    out = {}
    for n in re.findall(pat, "\n".join(lines)):
        stem = re.sub(r"_(FILE|PATH|COMMAND)$", "", n)
        if (
            n not in have
            and not re.search(bad, n)
            and not (stem != n and (stem in out or stem in have or stem in text.replace(n, "")))
        ):
            out[n] = next(v for r, v in DUMMY if re.search(r, n))
    return dict(list(out.items())[:8])


def subcommand(text):
    """a CLI that prints its help: the command that starts the MCP server, if one is listed"""
    if not re.search(r"usage|commands", text, re.I):
        return None
    c = re.findall(
        r"^\s+(?:[\w./@-]+\s+)?((?:mcp|serve|server|start|stdio)(?:[-:](?:mcp|serve|server|start|stdio))*)(?=\s|$)",
        text,
        re.M,
    )
    rank = lambda x: (x not in ("mcp",), "mcp" not in x, x != "stdio", x != "serve")
    return sorted(set(c), key=rank)[0] if c else None


def session(rd, inst, argv, plan, env, listen, calls, deadline, A):
    """start the server, list, make calls until one kills it -> (info, call results, windows, box)"""
    left = lambda cap: max(1, min(cap, deadline - time.time()))
    b = Box(rd, inst, argv, plan, env, listen, A.cpu)
    info = dict(status="error", error=None, tools=None)
    res = []
    try:
        proto = plan.get("protocol", "2025-06-18")
        caps = plan.get("capabilities", {})
        tries = [proto] + [x for x in ("2024-11-05",) if x != proto]
        for v in tries:  # grows with the versions a refusal names
            m, why, t = b.rpc(
                "initialize",
                {
                    "protocolVersion": v,
                    "capabilities": caps,
                    "clientInfo": {"name": "sandbox-recorder", "version": "1"},
                },
                left(A.start_timeout),
            )
            if m is None or "result" in m:
                break
            tries += [
                x
                for x in re.findall(r"\b20\d\d-\d\d-\d\d\b", json.dumps(m["error"]))
                if x not in tries
            ][:3]
        if m is None:
            b.settle()
            info["error"] = (
                "no answer to initialize over stdio (timeout)"
                if why == "timeout"
                else "server exited before initialize"
            )
            return info, res, b
        if "error" in m:
            info["error"] = "initialize refused: " + json.dumps(m["error"])[:300]
            return info, res, b
        info.update(
            status="started",
            server=m["result"].get("serverInfo"),
            protocol=m["result"].get("protocolVersion"),
            capabilities=list(m["result"].get("capabilities", {})),
        )
        b.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools, cur = [], None
        for _ in range(30):
            m, why, t = b.rpc("tools/list", {"cursor": cur} if cur else {}, left(15))
            if m is None or "error" in m:
                info["error"] = f"tools/list: {why or json.dumps(m['error'])[:300]}"
                break
            tools += m["result"].get("tools", [])
            cur = m["result"].get("nextCursor")
            if not cur:
                break
        if not info["error"]:
            info["status"] = "listed"
            info["tools"] = tools
        info["startup_quiet"] = b.settle(A.settle * 2, 4)
        before = b.snap()
        for c in calls:
            if deadline - time.time() < 2:
                break
            if b.eof:
                info["error"] = "server exited by itself before the call"
                break
            t0 = time.time()
            r = dict(tool=c["tool"], arguments=c.get("arguments", {}), t0=t0)
            m, why, t = b.rpc(
                "tools/call",
                {"name": c["tool"], "arguments": c.get("arguments", {})},
                left(c.get("timeout", A.call_timeout)),
            )
            r["ms"] = round((t - t0) * 1000)
            r["quiet"] = b.settle(c.get("settle", A.settle))
            if m is None:
                r["outcome"] = "timeout" if why == "timeout" else "crashed"
            elif "error" in m:
                r["outcome"], r["response"] = "rpc_error", json.dumps(m["error"])[: A.excerpt]
            else:
                r["outcome"] = "tool_error" if m["result"].get("isError") else "ok"
                r["response"] = json.dumps(m["result"].get("content", m["result"]))[: A.excerpt]
            after = b.snap()
            if after or not before:
                r["fs_diff"] = {k: v[:40] for k, v in diff(before, after).items() if v}
                before = after
            r["t1"] = time.time()
            res.append(r)
            if r["outcome"] == "crashed":
                break
        if any(r["outcome"] in ("ok", "tool_error", "rpc_error") for r in res):
            info["status"] = "called"
        return info, res, b
    finally:
        info["closed_at"] = time.time()
        b.close()


def analyse(b, info, res, nzargs, listening):
    trace = b.d + "/trace/t"
    ops = fx.raw_ops(trace) if os.path.exists(trace) else []
    net = (
        [json.loads(l) for l in open(b.d + "/net.log")] if os.path.exists(b.d + "/net.log") else []
    )
    names = {r["ip"]: r["dns"] for r in net if "dns" in r}
    own = {o["port"] for o in ops if o["op"] == "listen"}
    written = {
        o["path"]
        for o in ops
        if o.get("op") == "write" and o["path"].startswith("/pkg/") and not o.get("err")
    }
    nz = fx.Normaliser(*nzargs, written)
    end = info.get("closed_at", 9e18)
    starts = [r["t0"] for r in res] + [end]
    w = lambda a, z, p: fx.window(ops, net, a, z, p, nz, names, own, listening, 0)
    startup = w(0, starts[0], [])
    for i, r in enumerate(res):
        ww = w(r["t0"], starts[i + 1], list(fx.flat(r["arguments"])))
        r.update(ww)
        # self-check: what changed on disk must be explained by a recorded write
        wr = [
            o["path"] for o in ops if o["op"] == "write" and r["t0"] <= o["t"] < starts[i + 1]
        ] + [o.get("real") for o in ops if o["op"] == "write" and o.get("real")]
        ch = [p for k in ("created", "changed", "deleted") for p in r.get("fs_diff", {}).get(k, [])]
        un = [p for p in ch if p not in wr and not any(x and p.startswith(x + "/") for x in wr)]
        if un:
            r["unexplained_changes"] = un
            r["gaps"].append("files changed without a traced write (memory-mapped or background)")
        if not r.pop("quiet", True):
            r["gaps"].append("still active when the window closed")
        if any("tlsfail" in n and r["t0"] <= n["t"] < starts[i + 1] for n in net):
            r["gaps"].append("a TLS client refused the fake certificate")
        r.pop("t1", None)
        r.pop("t0", None)
    ports = {
        c["port"]
        for x in [startup, *res]
        for c in x["connects"]
        if c["proto"] == "tcp"
        and c["port"] not in listening
        and 0 < c["port"] < 65536
        and c["port"] != 53
    }
    dst = f"{b.rd}/trace{b.n}.gz"
    if os.path.exists(trace):
        with open(trace, "rb") as f, gzip.open(dst, "wb", 5) as g:
            shutil.copyfileobj(f, g)
    if os.path.exists(b.d + "/net.log"):
        shutil.copy(b.d + "/net.log", f"{b.rd}/net{b.n}.log")
    shutil.copy(b.d + "/stderr", f"{b.rd}/stderr{b.n}.txt")
    shutil.rmtree(b.d, ignore_errors=True)
    return startup, ports, dst


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--package", required=True)
    p.add_argument("--plan")
    p.add_argument("--list", action="store_true")
    p.add_argument("--install-only", action="store_true")
    p.add_argument("--out", required=False)
    p.add_argument("--bin")
    p.add_argument("--isolate", action="store_true", help="a fresh box for every call")
    p.add_argument(
        "--clean",
        action="store_true",
        help="delete the install afterwards (about 70 MB per package)",
    )
    p.add_argument(
        "--no-auto",
        action="store_true",
        help="no dummy settings or subcommand guessed, no second run with refused ports opened",
    )
    p.add_argument("--settle", type=float, default=0.3)
    p.add_argument("--call-timeout", type=float, default=15)
    p.add_argument("--start-timeout", type=float, default=25)
    p.add_argument("--install-timeout", type=float, default=90)
    p.add_argument("--max-seconds", type=float, default=80, help="for the sandbox part")
    p.add_argument("--cpu", type=int, default=60)
    p.add_argument("--excerpt", type=int, default=600)
    A = p.parse_args()
    plan = subst(json.load(open(A.plan))) if A.plan else {}
    calls = [] if A.list else plan.get("calls", [])
    out = dict(package=A.package, status="error", error=None)
    tm, inst = {}, None

    def done(code=0):
        if A.clean and inst:
            shutil.rmtree(inst["dir"], ignore_errors=True)
        out["timing"] = tm
        txt = json.dumps(out, indent=1, ensure_ascii=False)
        if A.out:
            open(A.out, "w").write(txt + "\n")
            print(
                f"{out['package']} {out.get('version', '')}: {out['status']}"
                + (f" ({out['error']})" if out["error"] else "")
                + f"; {len(out.get('tools') or [])} tools, calls: "
                + (", ".join(f"{c['tool']}={c['outcome']}" for c in out.get("calls", [])) or "none")
                + f"; {tm}"
            )
        else:
            print(txt)
        sys.exit(code)

    t = time.time()
    try:
        inst = install(A.package, A.install_timeout)
        tm["install_s"] = round(time.time() - t, 1)
        out.update(
            ecosystem=inst["ecosystem"],
            package=inst["name"],
            version=inst["version"],
            integrity=inst.get("integrity"),
        )
        binname, argv = command(inst, A.bin or plan.get("bin"))
        out["bin"] = binname
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        out["error"] = f"install: {e}"
        done(1)
    if A.install_only:
        out["status"] = "installed"
        done()
    args = [str(x) for x in plan.get("args", [])]
    env = {
        **ENV,
        **({"PYTHONPATH": "/pkg/site"} if inst["ecosystem"] == "pypi" else {}),
        **{k: str(v) for k, v in plan.get("env", {}).items()},
    }
    rd = f"{STATE}/runs/{inst['name'].replace('/', '__')}-{time.strftime('%H%M%S')}-{os.getpid()}"
    os.makedirs(rd)
    os.chmod(rd, 0o755)
    t = time.time()
    deadline = t + A.max_seconds
    listen, added = sorted(int(x) for x in plan.get("listen", [])), {}
    for attempt in range(4):
        out.update(calls=[], traces=[], tools=None, error=None, status="error")
        todo, first, ports = list(calls), True, set()
        while first or todo:
            info, res, b = session(
                rd,
                inst,
                argv + args,
                plan,
                env,
                listen,
                todo[:1] if A.isolate else todo,
                deadline,
                A,
            )
            extra = {k: v for k, v in env.items() if k not in ENV and k != "PYTHONPATH"}
            try:
                startup, pp, tr = analyse(
                    b, info, res, (extra, args, inst["root"]), {80, 443, *listen}
                )
            except Exception as e:  # a recorder bug must not look like a quiet server
                import traceback

                traceback.print_exc()
                out.update(
                    status="error", error=f"harness: analysis failed: {e!r}", calls=[], box=b.d
                )
                tm["sandbox_s"] = round(time.time() - t, 1)
                done(2)
            ports |= pp
            errtail = open(f"{rd}/stderr{b.n}.txt", errors="replace").read()[-1500:]
            for r in res:
                r["trace"] = tr
            out["traces"].append(tr)
            if first:
                out.update(
                    {
                        k: info.get(k)
                        for k in ("server", "protocol", "capabilities", "tools", "error", "status")
                    },
                    startup=startup,
                )
                out.update(
                    stderr_tail=errtail,
                    stdout_junk=b.junk[:10],
                    server_requests=sorted(set(b.asked)),
                    exit_code=b.code,
                )
            elif info["status"] == "called":
                out["status"] = "called"
            out["calls"] += res
            first = False
            if not res:
                break
            todo = todo[len(res) :]
            out["error"] = out["error"] or (info["error"] if todo else None)
            if deadline - time.time() < 3:
                break
        for c in todo:
            out["calls"].append(
                dict(tool=c["tool"], arguments=c.get("arguments", {}), outcome="not_run")
            )
        if A.no_auto or deadline - time.time() < 8:
            break
        if out["status"] == "error" and out.get("error", "").startswith("server exited"):
            new = missing_env(errtail + "\n".join(b.junk), env)
            if new:
                env.update(new)
                added.update(new)
                continue
            sub = subcommand(
                open(f"{rd}/stderr{b.n}.txt", errors="replace").read()
                + "\n"
                + "\n".join("  " + x for x in b.junk)
            )
            if sub and not args:
                args, out["subcommand_guessed"] = [sub], sub
                continue
        if ports - set(listen) and out["status"] != "error":
            listen = sorted(set(listen) | set(list(ports)[:20]))
            continue
        break
    out["env_guessed"], out["ports_opened"] = added, listen
    tm["sandbox_s"], tm["runs"] = round(time.time() - t, 1), Box.seq
    done()


main()
