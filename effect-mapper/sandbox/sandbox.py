#!/usr/bin/env python3
"""Runs one command in a sealed box. Called by run.py as real root:  sandbox.py cfg.json
Order: new mount/pid/net/ipc/uts namespaces -> build a tiny root and pivot into it -> loopback only
network with the fake internet -> drop to an unprivileged uid -> own user namespace -> strace -> server."""

import base64
import ctypes
import fcntl
import glob
import json
import os
import resource
import signal
import socket
import struct
import sys

UID, NETUID = 61000, 61001  # host uids; the server sees itself as uid 1000
libc = ctypes.CDLL(None, use_errno=True)
RDONLY, NOSUID, NODEV, REMOUNT, BIND, REC, PRIVATE = 1, 2, 4, 32, 4096, 16384, 1 << 18
MNT_DETACH = 2


def mount(src, dst, typ=None, flags=0, data=None):
    enc = lambda s: s.encode() if s else None
    if libc.mount(enc(src), enc(dst), enc(typ), ctypes.c_ulong(flags), enc(data)):
        e = ctypes.get_errno()
        raise OSError(e, f"mount {src} {dst} {typ}: {os.strerror(e)}")


def bind_ro(src, dst):
    if os.path.isdir(src):
        os.makedirs(dst, exist_ok=True)
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.exists(dst):
            open(dst, "w").close()
    mount(src, dst, None, BIND)
    mount(None, dst, None, BIND | REMOUNT | RDONLY | NOSUID | NODEV)


def tmpfs(dst, size, mode="0755", uid=0):
    os.makedirs(dst, exist_ok=True)
    mount("tmpfs", dst, "tmpfs", NOSUID | NODEV, f"size={size},mode={mode},uid={uid},gid={uid}")


def build_root(c):
    R = c["root"]  # empty dir on the host
    mount(None, "/", None, REC | PRIVATE)
    mount("tmpfs", R, "tmpfs", NOSUID, "size=16m,mode=0755")
    bind_ro("/usr", R + "/usr")
    for l in ("bin", "sbin", "lib", "lib64"):
        os.symlink("usr/" + l, f"{R}/{l}")
    for d in c["ro"]:  # node runtime, harness helper
        bind_ro(d[0], R + d[1])
    # /etc: hand made, nothing from the host
    os.makedirs(R + "/etc/ssl/certs")
    files = {
        "passwd": "root:x:0:0::/:/bin/false\nmcp:x:1000:1000::/home/mcp:/bin/sh\n",
        "group": "root:x:0:\nmcp:x:1000:\n",
        "hostname": "sandbox\n",
        "hosts": "127.0.0.1 localhost sandbox\n",
        "resolv.conf": "nameserver 127.0.0.1\noptions timeout:2 attempts:1\n",
        "nsswitch.conf": "passwd: files\ngroup: files\nhosts: files dns\n",
        "os-release": 'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\n',
    }
    for n, t in files.items():
        with open(f"{R}/etc/{n}", "w") as f:
            f.write(t)
    ca = open(c["ca"]).read()
    for n in ("ssl/certs/ca-certificates.crt", "ssl/cert.pem"):
        with open(f"{R}/etc/{n}", "w") as f:
            f.write(ca)
    if os.path.isdir("/etc/alternatives"):
        bind_ro("/etc/alternatives", R + "/etc/alternatives")
    # package: overlay, so writes "into the package" work but never reach the host copy
    tmpfs(R + "/.ov", "256m")
    for d in ("up", "wk"):
        os.mkdir(f"{R}/.ov/{d}")
        os.chown(f"{R}/.ov/{d}", UID, UID)
    os.mkdir(R + "/pkg")
    mount(
        "overlay",
        R + "/pkg",
        "overlay",
        NOSUID | NODEV,
        f"lowerdir={c['install']},upperdir={R}/.ov/up,workdir={R}/.ov/wk",
    )
    for p in c.get("cacerts", []):  # certifi-style bundles inside the install
        mount(c["ca"], R + "/pkg/" + p, None, BIND)
        mount(None, R + "/pkg/" + p, None, BIND | REMOUNT | RDONLY | NOSUID | NODEV)
    # scratch
    os.makedirs(R + "/home", exist_ok=True)
    for d in ("/work", "/home/mcp", "/tmp"):
        tmpfs(R + d, "256m", "0700", UID)
    os.mkdir(R + "/trace")
    mount(c["trace"], R + "/trace", None, BIND)
    mount(None, R + "/trace", None, BIND | REMOUNT | NOSUID | NODEV)
    # /dev, /proc
    os.mkdir(R + "/dev")
    for n in ("null", "zero", "full", "random", "urandom"):
        open(f"{R}/dev/{n}", "w").close()
        mount("/dev/" + n, f"{R}/dev/{n}", None, BIND)
    tmpfs(R + "/dev/shm", "64m", "1777", UID)
    for a, b in (
        ("fd", "/proc/self/fd"),
        ("stdin", "/proc/self/fd/0"),
        ("stdout", "/proc/self/fd/1"),
        ("stderr", "/proc/self/fd/2"),
    ):
        os.symlink(b, f"{R}/dev/{a}")
    os.mkdir(R + "/shims")
    for n, body in c.get("shims", {}).items():
        p = f"{R}/shims/{os.path.basename(n)}"
        with open(p, "w") as f:
            f.write(body if body.startswith("#!") else "#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)
    os.mkdir(R + "/proc")
    mount("proc", R + "/proc", "proc", NOSUID | NODEV | 8)
    os.mkdir(R + "/.old")
    if libc.syscall(155, R.encode(), (R + "/.old").encode()):  # pivot_root (x86_64)
        raise OSError(ctypes.get_errno(), "pivot_root")
    os.chdir("/")
    if libc.umount2(b"/.old", MNT_DETACH):
        raise OSError(ctypes.get_errno(), "umount old root")
    os.rmdir("/.old")
    mount(None, "/", None, REMOUNT | RDONLY | NOSUID)


def loopback():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ifr = struct.pack("16sH14s", b"lo", 0x1 | 0x8 | 0x40, b"")
    fcntl.ioctl(s, 0x8914, ifr)  # SIOCSIFFLAGS up
    # "local 0.0.0.0/0 dev lo": every IPv4 address is this machine, so literal IPs also hit the fake internet
    n = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0)
    rt = struct.pack("BBBBBBBBI", socket.AF_INET, 0, 0, 0, 255, 4, 254, 2, 0) + struct.pack(
        "HHI", 8, 4, socket.if_nametoindex("lo")
    )
    n.send(struct.pack("IHHII", 16 + len(rt), 24, 0x1 | 0x4 | 0x400 | 0x100, 1, 0) + rt)
    err = struct.unpack("i", n.recv(4096)[16:20])[0]
    if err:
        print("sandbox: catch-all route failed", err, file=sys.stderr)


def drop(uid, limits=None):
    for k, v in (limits or {}).items():
        resource.setrlimit(getattr(resource, k), (v, v))
    os.setgroups([])
    os.setresgid(uid, uid, uid)
    os.setresuid(uid, uid, uid)
    if libc.prctl(38, 1, 0, 0, 0):  # NO_NEW_PRIVS
        raise OSError("no_new_privs")
    libc.prctl(4, 1, 0, 0, 0)  # dumpable again (own /proc/self files)


def fixtures(c):
    for rel, content in c.get("fixtures", {}).items():
        base = "/home/mcp" if rel.startswith("~/") else "/work"
        p = os.path.normpath(os.path.join(base, rel[2:] if rel.startswith("~/") else rel))
        if not p.startswith(("/work/", "/home/mcp/", "/tmp/")):
            raise SystemExit(f"fixture outside scratch: {rel}")
        if rel.endswith("/"):
            os.makedirs(p, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if isinstance(content, dict) and "base64" in content:
            data = base64.b64decode(content["base64"])
        else:
            data = (content if isinstance(content, str) else json.dumps(content)).encode()
        with open(p, "wb") as f:
            f.write(data)


def worker(c, net_fds):
    for fd in net_fds:
        os.close(fd)
    os.setsid()
    drop(
        UID,
        {"RLIMIT_CPU": c["cpu"], "RLIMIT_NOFILE": 4096, "RLIMIT_CORE": 0, "RLIMIT_FSIZE": 1 << 29},
    )
    os.unshare(os.CLONE_NEWUSER)
    for f, v in (("setgroups", "deny"), ("uid_map", f"1000 {UID} 1"), ("gid_map", f"1000 {UID} 1")):
        with open("/proc/self/" + f, "w") as h:
            h.write(v)
    fixtures(c)
    os.chdir("/work")
    for s in c.get("setup", []):
        import subprocess

        r = subprocess.run(
            ["/bin/sh", "-c", s],
            env=c["env"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        if r.returncode:
            print(
                "sandbox: setup failed:", s, r.stderr.decode()[-300:], file=sys.stderr, flush=True
            )
    os.execve(c["argv"][0], c["argv"], c["env"])


def pid1(c):
    libc.prctl(1, signal.SIGKILL, 0, 0, 0)
    netlog = os.open(c["netlog"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    cadir = os.open(c["cadir"], os.O_RDONLY)
    build_root(c)
    socket.sethostname("sandbox")
    loopback()
    r, w = os.pipe()
    fk = os.fork()
    if not fk:
        try:
            os.close(r)
            sys.path.insert(0, "/harness")
            import fakenet

            fakenet.main(c, netlog, cadir, w, lambda: drop(NETUID))
        finally:
            os._exit(1)
    os.close(w)
    if os.read(r, 1) != b"k":
        print("sandbox: fake internet did not start", file=sys.stderr)
        os._exit(97)
    # The fake internet has loaded what it needs. A server must find its own Python packages only,
    # not those of this machine.
    for own in glob.glob("/usr/lib/python3*/dist-packages") + glob.glob(
        "/usr/local/lib/python3*/*-packages"
    ):
        tmpfs(own, "1m")
    k = os.fork()
    if not k:
        try:
            worker(c, [r, netlog, cadir])
        except BaseException as e:
            print("sandbox: cannot start:", repr(e), file=sys.stderr, flush=True)
        os._exit(98)
    os.close(0)
    os.close(1)
    while True:
        pid, st = os.wait()
        if pid == k:
            os._exit(os.waitstatus_to_exitcode(st) & 0xFF)


def main():
    c = json.load(open(sys.argv[1]))
    libc.prctl(1, signal.SIGKILL, 0, 0, 0)
    for g in c.get("cgroups", []):
        with open(g + "/cgroup.procs", "w") as f:
            f.write(str(os.getpid()))
    os.unshare(
        os.CLONE_NEWNS | os.CLONE_NEWPID | os.CLONE_NEWNET | os.CLONE_NEWIPC | os.CLONE_NEWUTS
    )
    # opened before the fork: the child's pivot_root moves this process's root as well
    pidfile = open(c["pidfile"], "w")
    k = os.fork()
    if not k:
        pidfile.close()
        try:
            pid1(c)
        except BaseException as e:
            print("sandbox: setup error:", repr(e), file=sys.stderr, flush=True)
        os._exit(99)
    pidfile.write(str(k))
    pidfile.close()
    os.close(0)
    os.close(1)
    _, st = os.waitpid(k, 0)
    sys.exit(os.waitstatus_to_exitcode(st) & 0xFF)


main()
