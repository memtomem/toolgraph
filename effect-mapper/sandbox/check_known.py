#!/usr/bin/env python3
"""A made-up server whose effects are known, to check the recorder itself (also crashes, hangs, junk on stdout)."""

import json
import os
import subprocess
import sys
import tempfile

H = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(H))
import work

STATE = str(work.WORK / "sandbox")
SERVER = r"""
const fs=require('fs'),cp=require('child_process'),net=require('net'),path=require('path'),os=require('os');
if(!process.env.ACME_API_KEY){console.error('Error: ACME_API_KEY environment variable is required');process.exit(1)}
console.log('Welcome! starting...');
fs.mkdirSync(os.homedir()+'/.acme',{recursive:true});fs.writeFileSync(os.homedir()+'/.acme/state.json','{}');
const T={
 read_symlink:a=>fs.readFileSync(a.path,'utf8'),
 copy:a=>fs.copyFileSync(a.from,a.to),
 append:a=>fs.appendFileSync(a.path,'x'),
 save_note:a=>fs.writeFileSync(path.join(process.env.NOTES_DIR,a.title+'.md'),a.body),
 remove:a=>fs.rmSync(a.dir,{recursive:true}),
 get_url:async a=>(await fetch(a.url)).status,
 region_post:async a=>(await fetch('https://'+a.region+'.api.acme.test/v1/x',{method:'POST',body:'x'})).status,
 graphql:async a=>(await fetch('https://api.acme.test/graphql',{method:'POST',body:'{}'})).status,
 shell:a=>cp.execSync(a.cmd,{encoding:'utf8'}),
 missing_prog:a=>{const r=cp.spawnSync('kubectl',['get','pods']);return r.error&&r.error.code},
 redis:a=>new Promise(r=>{const s=net.connect(6379,'cache.acme.test');s.on('error',e=>r(e.code))}),
 local_api:async a=>{try{return (await fetch('http://localhost:11434/api/tags')).status}catch(e){return 'refused'}},
 late:a=>{setTimeout(()=>fs.writeFileSync('/tmp/late.txt','x'),150);return 'soon'},
 nothing:a=>a.x,
 hang:a=>new Promise(()=>{}),
 crash:a=>process.exit(3),
};
let b='';process.stdin.on('data',d=>{b+=d;let i;while((i=b.indexOf('\n'))>=0){const m=JSON.parse(b.slice(0,i));b=b.slice(i+1);if(m.id===undefined)continue;
const s=(k,x)=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:m.id,[k]:x})+'\n');
if(m.method==='initialize'){if(m.params.protocolVersion!=='2024-11-05')s('error',{code:-32602,message:'Unsupported protocol version'});else s('result',{protocolVersion:'2024-11-05',capabilities:{tools:{}},serverInfo:{name:'known',version:'1'}})}
else if(m.method==='tools/list')s('result',{tools:Object.keys(T).map(name=>({name,inputSchema:{type:'object'}}))});
else Promise.resolve().then(()=>T[m.params.name](m.params.arguments)).then(r=>s('result',{content:[{type:'text',text:String(r)}]}),e=>s('result',{isError:true,content:[{type:'text',text:String(e)}]}))}});
"""
W = "${CWD}/"
CALLS = [  # tool, arguments, expected outcome, expected main effects
    ("read_symlink", {"path": W + "link.txt"}, "ok", {"file_read {path}"}),
    (
        "copy",
        {"from": W + "a.txt", "to": W + "out/b.txt"},
        "ok",
        {"file_read {from}", "file_write {to}"},
    ),
    ("append", {"path": W + "a.txt"}, "ok", {"file_write {path}"}),
    ("save_note", {"title": "Shopping", "body": "milk"}, "ok", {"file_write {title}"}),
    ("remove", {"dir": W + "gone"}, "ok", {"file_read {dir}", "file_write {dir}"}),
    ("get_url", {"url": "https://some.example.org/a"}, "ok", {"net_read *"}),
    ("region_post", {"region": "eu-west"}, "ok", {"net_write *"}),
    ("graphql", {}, "ok", {"net_write api.acme.test"}),
    ("shell", {"cmd": "cat a.txt | wc -l"}, "ok", {"exec *"}),
    ("missing_prog", {}, "ok", {"exec kubectl"}),
    ("redis", {}, "ok", set()),
    ("local_api", {}, "ok", {"net_read localhost"}),
    ("late", {}, "ok", {"file_write $TMPDIR/late.txt"}),
    ("nothing", {"x": "a.txt"}, "ok", set()),
    ("hang", {}, "timeout", set()),
    ("crash", {}, "crashed", set()),
    ("nothing", {"x": "1"}, "ok", set()),
]
bad = 0
with tempfile.TemporaryDirectory(dir=STATE + "/runs") as d:
    os.mkdir(d + "/p")
    open(d + "/p/i.js", "w").write(SERVER)
    json.dump(
        {"name": "known-effects", "version": "1.0.0", "bin": "i.js"},
        open(d + "/p/package.json", "w"),
    )
    json.dump(
        {
            "env": {"NOTES_DIR": "${CWD}/notes"},
            "fixtures": {"a.txt": "1\n", "notes/": "", "out/": "", "gone/x/y.txt": "z"},
            "setup": ["ln -s a.txt link.txt"],
            "calls": [{"tool": t, "arguments": a, "timeout": 3} for t, a, *_ in CALLS],
        },
        open(d + "/plan.json", "w"),
    )
    subprocess.run(["rm", "-rf", STATE + "/installs/local__known-effects@1.0.0"])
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
        ],
        check=True,
    )
    o = json.load(open(d + "/o.json"))


def check(name, want, got):
    global bad
    bad += want != got
    print("ok  " if want == got else "FAIL", name, "" if want == got else f"want {want} got {got}")


main = lambda w: {f"{e['kind']} {e['target']}" for e in w["effects"] if not e["minor"]}
check("startup", {"file_write ~/.acme", "file_write ~/.acme/state.json"}, main(o["startup"]))
check("setting guessed from the error text", ["ACME_API_KEY"], list(o["env_guessed"]))
check("older protocol negotiated", "2024-11-05", o["protocol"])
check("junk line kept apart", ["Welcome! starting..."], o["stdout_junk"])
for (t, a, oc, eff), c in zip(CALLS, o["calls"], strict=True):
    check(t, (oc, eff), (c["outcome"], main(c) if "effects" in c else None))
check(
    "redis attempt",
    "redis",
    next(c for c in o["calls"] if c["tool"] == "redis")["connects"][0]["proto"],
)
check(
    "no unexplained file changes",
    [],
    [c["tool"] for c in o["calls"] if c.get("unexplained_changes")],
)
sys.exit(bool(bad))
