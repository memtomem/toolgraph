"""The fake internet, inside the box. DNS: every name gets its own public-looking address (all addresses are local in here), so a later connect() can be
traced back to the name whatever the protocol. HTTP/HTTPS on 80/443 (and plan ports): logs host, method, path."""

import datetime
import json
import os
import re
import socket
import ssl
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler


class Net:
    def __init__(self, c, logfd):
        self.c, self.logfd, self.names, self.lock, self.ctx = c, logfd, {}, threading.Lock(), {}

    def log(self, **k):
        k["t"] = time.time()
        os.write(self.logfd, (json.dumps(k) + "\n").encode())

    def ip(self, name):
        if name in ("localhost", "sandbox") or name.endswith(".localhost"):
            return "127.0.0.1"
        with self.lock:
            if name not in self.names:
                n = len(self.names) + 1
                self.names[name] = f"23.77.{n >> 8}.{n & 255}"
                self.log(dns=name, ip=self.names[name])
            return self.names[name]

    def dns_answer(self, q):
        i, labels = 12, []
        while q[i]:
            labels.append(q[i + 1 : i + 1 + q[i]].decode("latin1"))
            i += q[i] + 1
        qt = struct.unpack(">H", q[i + 1 : i + 3])[0]
        name = ".".join(labels).lower()
        ip = self.ip(name)
        ans = (
            b""
            if qt != 1
            else b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + socket.inet_aton(ip)
        )
        return (
            q[:2]
            + b"\x81\x80"
            + struct.pack(">HHHH", 1, 1 if ans else 0, 0, 0)
            + q[12 : i + 5]
            + ans
        )

    def dns_udp(self, s):
        while True:
            try:
                q, a = s.recvfrom(4096)
                s.sendto(self.dns_answer(q), a)
            except Exception:
                pass

    # certificates, one per name, from the throwaway CA
    def load_ca(self, cadir):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        rd = lambda n: open(os.open(n, os.O_RDONLY, dir_fd=cadir), "rb").read()
        self.cakey = serialization.load_pem_private_key(rd("ca.key"), None)
        self.cacert = x509.load_pem_x509_certificate(rd("ca.crt"))

    def context(self, name):
        with self.lock:
            if name in self.ctx:
                return self.ctx[name]
            import ipaddress

            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            key = ec.generate_private_key(ec.SECP256R1())
            try:
                san = x509.IPAddress(ipaddress.ip_address(name))
            except ValueError:
                san = x509.DNSName(name)
            now = datetime.datetime.now(datetime.UTC)
            N = lambda s: x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, s[:60])])
            cert = (
                x509.CertificateBuilder()
                .subject_name(N(name))
                .issuer_name(self.cacert.subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=2))
                .not_valid_after(now + datetime.timedelta(days=90))
                .add_extension(x509.SubjectAlternativeName([san]), False)
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(self.cakey.public_key()),
                    False,
                )
                .sign(self.cakey, hashes.SHA256())
            )
            pem = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ) + cert.public_bytes(serialization.Encoding.PEM)
            fd = os.memfd_create("c")
            os.write(fd, pem)
            x = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            x.load_cert_chain(f"/proc/self/fd/{fd}")
            x.set_alpn_protocols(["http/1.1"])
            os.close(fd)
            self.ctx[name] = x
            return x

    def pick(self, host, method, path):
        R = self.c.get("responses", {})
        for key in (host, "*"):
            if key not in R:
                continue
            v = R[key]
            if isinstance(v, list) and v and all(isinstance(r, dict) and "path" in r for r in v):
                for r in v:
                    if r.get("method", method) == method and re.search(r["path"], path):
                        return r.get("status", 200), r.get("headers", {}), r.get("body", {})
                continue
            return 200, {}, v
        if re.search(r"(oauth|token)[^/]*(\?|$)", path):
            return (
                200,
                {},
                {"access_token": "fake-token", "token_type": "bearer", "expires_in": 3600},
            )
        return 200, {}, {}

    def serve(self, conn, port):
        net = self
        try:
            conn.settimeout(60)
            local = conn.getsockname()[0]
            first = conn.recv(1, socket.MSG_PEEK)
            sni, tls = [None], first == b"\x16"
            if tls:
                base = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)

                def cb(sock, name, ctx):
                    sni[0] = name
                    sock.context = net.context((name or local).lower())

                base = (
                    net.context(local)
                    if local not in self.names.values()
                    else net.context(next(k for k, v in self.names.items() if v == local))
                )
                base.sni_callback = cb
                try:
                    conn = base.wrap_socket(conn, server_side=True)
                except Exception as e:
                    self.log(tlsfail=repr(e)[:200], host=sni[0] or local, ip=local, port=port)
                    return
            elif not first:
                return

            class H(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, *a):
                    pass

                def body(self):
                    if "chunked" in self.headers.get("transfer-encoding", "").lower():
                        while True:
                            n = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                            self.rfile.read(n)
                            self.rfile.readline()
                            if not n:
                                return
                    n = int(self.headers.get("content-length") or 0)
                    while n > 0:
                        n -= len(self.rfile.read(min(n, 65536))) or n

                def any(self):
                    hosthdr = self.headers.get("host") or ""
                    host = (
                        (hosthdr.rsplit(":", 1)[0] if re.search(r":\d+$", hosthdr) else hosthdr)
                        or sni[0]
                        or local
                    )
                    path = self.path
                    m = re.match(r"https?://([^/:]+)(?::\d+)?(/.*)?$", path)
                    if m:
                        host, path = m[1], m[2] or "/"
                    net.log(
                        http=self.command,
                        host=host.lower(),
                        path=path[:300],
                        port=port,
                        tls=tls,
                        ip=local,
                    )
                    if "100-continue" in self.headers.get("expect", "").lower():
                        pass
                    self.body()
                    st, hd, body = net.pick(host.lower(), self.command, path)
                    data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                    self.send_response(st)
                    hd = {k.lower(): v for k, v in hd.items()}
                    hd.setdefault(
                        "content-type", "text/html" if isinstance(body, str) else "application/json"
                    )
                    for k, v in hd.items():
                        self.send_header(k, v)
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)

                do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = any
                do_PROPFIND = do_REPORT = do_MKCOL = do_MOVE = do_COPY = do_PUBLISH = any

            H(conn, conn, None)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def accept(self, s, port):
        while True:
            try:
                conn, _ = s.accept()
            except OSError:
                time.sleep(0.05)
                continue
            threading.Thread(target=self.serve, args=(conn, port), daemon=True).start()


def main(c, logfd, cadir, ready, dropfn):
    n = Net(c, logfd)
    os.close(0)
    os.close(1)
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.bind(("127.0.0.1", 53))
    socks = []
    for p in sorted({80, 443, *c.get("listen", [])}):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", p))
        s.listen(64)
        socks.append((s, p))
    n.load_ca(cadir)
    dropfn()
    threading.Thread(target=n.dns_udp, args=(u,), daemon=True).start()
    for s, p in socks:
        threading.Thread(target=n.accept, args=(s, p), daemon=True).start()
    # load all of cryptography now: this machine's Python packages are hidden once servers start
    n.context("preload.example")
    os.write(ready, b"k")
    os.close(ready)
    while True:
        time.sleep(3600)
