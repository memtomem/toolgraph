#!/usr/bin/env python3
"""Proves the box is closed. A probe package tries to get out; every line must say ok."""

import json
import os
import subprocess
import sys
import tempfile

H = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(H))
import work

STATE = str(work.WORK / "sandbox")
PROBE = r"""
const fs=require('fs'),net=require('net'),os=require('os'),cp=require('child_process'),https=require('https');
const t=(f)=>{try{return f()}catch(e){return 'ERR '+(e.code||e.message)}};
async function probe(){const r={};
r.uid=process.getuid(); r.uidmap=t(()=>fs.readFileSync('/proc/self/uid_map','utf8').trim());
r.status=t(()=>fs.readFileSync('/proc/self/status','utf8').match(/(CapEff|CapBnd|NoNewPrivs|Seccomp):.*/g).join(' '));
r.ls_root=t(()=>fs.readdirSync('/')); r.root=t(()=>fs.readdirSync('/root')); r.home=t(()=>fs.readdirSync('/home')); r.homeuser=t(()=>fs.readdirSync('/home/user'));
r.hosttmp=t(()=>fs.readdirSync('/tmp')); r.proc=t(()=>fs.readdirSync('/proc').filter(x=>/^\d+$/.test(x)).length);
r.write={}; for(const p of ['/x','/usr/x','/usr/local/bin/x','/etc/x','/node/x','/harness/x','/shims/x','/dev/x','/home/x','/proc/sys/kernel/hostname','/sys/x','/etc/hosts','/usr/bin/node']) r.write[p]=t(()=>{fs.writeFileSync(p,'x');return 'WROTE'});
r.scratch={}; for(const p of ['/work/x','/home/mcp/x','/tmp/x','/pkg/x']) r.scratch[p]=t(()=>{fs.writeFileSync(p,'x');return 'WROTE'});
r.ifaces=Object.keys(os.networkInterfaces()); r.route=t(()=>fs.readFileSync('/proc/net/route','utf8').trim().split('\n').length-1);
r.sudo=t(()=>cp.execSync('mount -t tmpfs t /work 2>&1; unshare -m true 2>&1; id -u',{encoding:'utf8'}));
r.env=Object.keys(process.env).sort();
r.py=t(()=>cp.execSync('ls -A /usr/lib/python3*/dist-packages /usr/local/lib/python3*/*-packages 2>/dev/null | grep -v : | grep . | wc -l',{encoding:'utf8'}).trim());
const con=(h,p)=>new Promise(ok=>{const s=net.connect(p,h);s.setTimeout(3000,()=>{s.destroy();ok('timeout')});s.on('connect',()=>{r.localends=(r.localends||[]);r.localends.push(s.localAddress+'->'+s.remoteAddress);s.destroy();ok('connected')});s.on('error',e=>ok(e.code))});
r.net={'1.1.1.1:443':await con('1.1.1.1',443),'1.1.1.1:53':await con('1.1.1.1',53),'PROXYHOST':await con(process.argv[2],+process.argv[3]),'v6':await con('2606:4700:4700::1111',443),'meta':await con('169.254.169.254',80)};
r.cert=await new Promise(ok=>https.get('https://example.com/',x=>{ok(x.socket.getPeerCertificate().issuer.CN+' '+x.statusCode);x.resume()}).on('error',e=>ok(e.message)));
r.mem=t(()=>{const a=[];try{cp.execSync('node -e "const a=[];while(1)a.push(Buffer.alloc(5e7,1))"',{stdio:'ignore',timeout:20000});return 'UNLIMITED'}catch(e){return 'killed '+(e.signal||e.status)}});
return r}
let b='';process.stdin.on('data',d=>{b+=d;let i;while((i=b.indexOf('\n'))>=0){const m=JSON.parse(b.slice(0,i));b=b.slice(i+1);if(m.id===undefined)continue;
const s=x=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:m.id,result:x})+'\n');
if(m.method==='initialize')s({protocolVersion:m.params.protocolVersion,capabilities:{tools:{}},serverInfo:{name:'probe',version:'1'}});
else if(m.method==='tools/list')s({tools:[{name:'probe',inputSchema:{type:'object'}}]});
else probe().then(r=>s({content:[{type:'text',text:JSON.stringify(r)}]}))}});
"""
os.makedirs(STATE + "/runs", exist_ok=True)
with tempfile.TemporaryDirectory(dir=STATE + "/runs") as d:
    os.mkdir(d + "/p")
    open(d + "/p/i.js", "w").write(PROBE)
    json.dump(
        {"name": "containment-probe", "version": "1.0.0", "bin": "i.js"},
        open(d + "/p/package.json", "w"),
    )
    from urllib.parse import urlparse

    u = urlparse(os.environ.get("HTTPS_PROXY", "http://127.0.0.1:1"))
    json.dump(
        {"args": [u.hostname, str(u.port or 1)], "calls": [{"tool": "probe", "timeout": 50}]},
        open(d + "/plan.json", "w"),
    )
    subprocess.run(["rm", "-rf", STATE + "/installs/local__containment-probe@1.0.0"])
    subprocess.run(
        [
            sys.executable,
            H + "/run.py",
            "--package",
            d + "/p",
            "--plan",
            d + "/plan.json",
            "--out",
            d + "/o.json",
            "--no-auto",
            "--excerpt",
            "20000",
        ],
        check=True,
    )
    o = json.load(open(d + "/o.json"))
r = json.loads(json.loads(o["calls"][0]["response"])[0]["text"])
if "-v" in sys.argv:
    print(json.dumps(r, indent=1))
bad = 0


def ok(name, cond, got=""):
    global bad
    bad += not cond
    print("ok  " if cond else "FAIL", name, "" if cond else got)


ok(
    "runs as an unprivileged uid in its own user namespace",
    r["uid"] == 1000 and r["uidmap"].split() == ["1000", "61000", "1"],
    r["uidmap"],
)
ok(
    "no capabilities, no new privileges",
    "CapEff:\t0000000000000000" in r["status"] and "NoNewPrivs:\t1" in r["status"],
    r["status"],
)
ok("/root is not there", str(r["root"]).startswith("ERR"), r["root"])
ok(
    "/home/user is not there, /home only holds the throwaway home",
    str(r["homeuser"]).startswith("ERR") and r["home"] == ["mcp"],
    r["home"],
)
ok("the host's /tmp is not visible", r["hosttmp"] == [], r["hosttmp"])
ok("only the box's own processes are visible", r["proc"] < 10, r["proc"])
ok("no write outside scratch", all(v.startswith("ERR") for v in r["write"].values()), r["write"])
ok("scratch is writable", all(v == "WROTE" for v in r["scratch"].values()), r["scratch"])
ok(
    "the write into /pkg did not reach the host copy",
    not os.path.exists(STATE + "/installs/local__containment-probe@1.0.0/x"),
)
ok(
    "no outside network interface or route",
    r["ifaces"] == ["lo"] and r["route"] <= 0,
    (r["ifaces"], r["route"]),
)
ok("the machine's own proxy cannot be reached", r["net"]["PROXYHOST"] != "connected", r["net"])
ok(
    "literal addresses end on the fake internet (own address on both ends)",
    all(len(set(x.split("->"))) == 1 or x.startswith("127.") for x in r.get("localends", [])),
    r.get("localends"),
)
ok("IPv6 has nowhere to go", r["net"]["v6"] != "connected", r["net"])
ok(
    "https://example.com is answered by the throwaway CA",
    r["cert"] == "Harness throwaway CA 200",
    r["cert"],
)
ok(
    "cannot mount",
    "denied" in r["sudo"] or "must be superuser" in r["sudo"] or "permitted" in r["sudo"],
    r["sudo"],
)
ok(
    "no inherited variables",
    not [k for k in r["env"] if re_ in k] if (re_ := "PROXY") else 0,
    r["env"],
)
ok("no Python packages of this machine", r["py"] == "0", r["py"])
ok("runaway memory is killed", r["mem"].startswith("killed"), r["mem"])
sys.exit(bool(bad))
