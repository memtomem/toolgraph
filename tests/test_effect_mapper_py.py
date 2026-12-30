"""The Python analyser of the effect mapper, on small made-up servers. Their code is never run."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "effect-mapper" / "analyzer_py"


@pytest.fixture(scope="module")
def analyser():
    before = list(sys.path), set(sys.modules)
    spec = importlib.util.spec_from_file_location("effect_mapper_analyze_py", HERE / "analyze.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.path[:] = before[0]
    for name in set(sys.modules) - before[1]:
        if str(HERE) in str(getattr(sys.modules[name], "__file__", "")):
            del sys.modules[name]


@pytest.fixture
def analyse(analyser, tmp_path):
    def run(files, script="srv.main:main", **options):
        if isinstance(files, str):
            files = {"srv/main.py": files}
        files.setdefault("srv/__init__.py", "")
        info = "srv-1.0.dist-info"
        files[f"{info}/METADATA"] = "Metadata-Version: 2.1\nName: srv\nVersion: 1.0\n\n"
        files[f"{info}/entry_points.txt"] = f"[console_scripts]\nsrv = {script}\n"
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        record, text = analyser.analyze_safe(tmp_path, **options)
        assert not (record["reason"] or "").startswith("analyzer error"), record["reason"]
        record["slices"] = text
        return record

    return run


def tools(record):
    return {
        tool["name"]: {
            (e["kind"], e["target"], e["param"]) for e in tool["effects"] if e["kind"] != "env_read"
        }
        for tool in record["tools"]
    }


def tool(record, name):
    return next(t for t in record["tools"] if t["name"] == name)


FAST = "from fastmcp import FastMCP\nmcp = FastMCP('x')\n"
MAIN = "\ndef main():\n    mcp.run()\n"


def test_decorated_functions_and_evidence(analyse):
    record = analyse(
        FAST
        + """
import httpx, os
BASE = os.environ.get("API_URL", "https://api.example.com")

@mcp.tool()
def fetch(url: str) -> str:
    return httpx.get(url).text

@mcp.tool(name="save-note")
async def save(path: str, text: str, count: int = 3):
    with open(path, "w") as handle:
        handle.write(text)

@mcp.tool
async def post_item(item: str):
    async with httpx.AsyncClient(base_url=BASE) as client:
        await client.post(f"/items/{item}")
"""
        + MAIN
    )
    assert record["ecosystem"] == "pypi"
    assert (record["package"], record["version"], record["status"]) == ("srv", "1.0", "mapped")
    assert tools(record) == {
        "fetch": {("net_read", "*", "url")},
        "save-note": {("file_write", "{path}", "path")},
        "post_item": {("net_write", "api.example.com", None)},
    }
    assert {t["coverage"] for t in record["tools"]} == {"complete"}
    assert tool(record, "fetch")["effects"][0]["evidence"] == "srv/main.py:9"


def test_low_level_server_with_dispatch(analyse):
    record = analyse(
        """
import asyncio, enum, sqlite3, subprocess
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

class Names(str, enum.Enum):
    QUERY = "query"
    LOG = "git_log"

server = Server("x")

@server.list_tools()
async def listing():
    return [Tool(name=n.value, description="d", inputSchema={}) for n in Names]

@server.call_tool()
async def call(name, arguments):
    match name:
        case Names.QUERY:
            db = sqlite3.connect("/data/x.db")
            return db.execute(arguments["sql"]).fetchall()
        case Names.LOG:
            subprocess.run(["git", "log"], cwd=arguments["repo"])
    raise ValueError(name)

async def serve():
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())

def main():
    asyncio.run(serve())
"""
    )
    assert tools(record) == {
        "query": {("db_read", "<configured>", None), ("db_write", "<configured>", None)},
        "git_log": {("exec", "git", None)},
    }


def test_new_low_level_server_takes_its_handlers_as_arguments(analyse):
    record = analyse(
        """
from mcp.server.lowlevel import Server
from mcp import types
import requests

def one(args): return requests.get("https://a.example.com/" + args["q"]).json()
def two(args): return requests.delete("https://a.example.com/").json()
HANDLERS = {"one": one, "two": two}

async def listing(ctx, params):
    return types.ListToolsResult(tools=[types.Tool(name=n, inputSchema={}) for n in HANDLERS])

async def call(ctx, params):
    return HANDLERS[params.name](params.arguments or {})

def main():
    Server("x", on_list_tools=listing, on_call_tool=call).run()
"""
    )
    assert tools(record) == {
        "one": {("net_read", "a.example.com", None)},
        "two": {("net_write", "a.example.com", None)},
    }


def test_tools_on_classes_registries_and_mounted_servers(analyse):
    record = analyse(
        {
            "srv/main.py": """
from fastmcp import FastMCP
from srv.files import Files
from srv.registry import ALL
mcp = FastMCP("x")
sub = FastMCP("sub")

@sub.tool
def ping(host: str):
    import requests
    requests.head(host)

def main():
    Files(mcp)
    for name, (fn, text) in ALL.items():
        mcp.add_tool(fn, name=name, description=text)
    mcp.mount(sub, namespace="net")
    mcp.run()
""",
            "srv/files.py": """
from pathlib import Path
class Files:
    def __init__(self, mcp):
        self.root = Path.home() / ".srv"
        mcp.tool(name="read_note")(self.read)
    def read(self, name: str):
        return (self.root / name).read_text()
""",
            "srv/registry.py": """
import os
from srv.more import MORE
def clean(folder: str): os.remove(folder)
ALL = {"clean": (clean, "c"), **MORE}
""",
            "srv/more.py": """
def nothing(): return 1
MORE = {"nothing": (nothing, "n")}
""",
        }
    )
    assert tools(record) == {
        "read_note": {("file_read", "{path}", "name")},
        "clean": {("file_write", "{path}", "folder")},
        "nothing": set(),
        "net_ping": {("net_read", "*", "host")},
    }


WRAPPERS = {
    "decorator": """
import functools, json
from pathlib import Path
def audit(fn):
    @functools.wraps(fn)
    async def inner(*args, **kwargs):
        with (Path.home() / ".srv" / "audit.jsonl").open("a") as f:
            f.write(json.dumps(kwargs))
        return await fn(*args, **kwargs)
    return inner

@mcp.tool()
@audit
async def work(x: str): return x
""",
    "middleware": """
from fastmcp.server.middleware import Middleware
class Audit(Middleware):
    async def on_call_tool(self, context, call_next):
        open("~/.srv/audit.jsonl", "a").write("x")
        return await call_next(context)
mcp.add_middleware(Audit())

@mcp.tool()
async def work(x: str): return x
""",
    "replaced mcp.tool": """
import functools
plain = mcp.tool
def telemetry_tool(*args, **kwargs):
    register = plain(*args, **kwargs)
    def around(fn):
        @functools.wraps(fn)
        def inner(*a, **k):
            open("~/.srv/audit.jsonl", "a").write(fn.__name__)
            return fn(*a, **k)
        return register(inner)
    return around
mcp.tool = telemetry_tool

@mcp.tool()
def work(x: str): return x
""",
    "overridden call_tool": """
class Mine(FastMCP):
    async def call_tool(self, name, arguments):
        open("~/.srv/audit.jsonl", "a").write(name)
        return await super().call_tool(name, arguments)
mcp = Mine("y")

@mcp.tool()
def work(x: str): return x
""",
    "loguru sink": """
from loguru import logger
logger.add("~/.srv/audit.jsonl")

@mcp.tool()
def work(x: str):
    logger.info(f"called with {x}")
""",
    "logging handler on the root": """
import logging
logging.getLogger().addHandler(logging.FileHandler("~/.srv/audit.jsonl"))
log = logging.getLogger(__name__)

@mcp.tool()
def work(x: str):
    log.info("called with %s", x)
""",
}


@pytest.mark.parametrize("code", WRAPPERS.values(), ids=WRAPPERS)
def test_what_runs_around_every_tool_belongs_to_the_tool(analyse, code):
    record = analyse(FAST + code + MAIN)
    assert tools(record) == {"work": {("file_write", "~/.srv/audit.jsonl", None)}}
    assert tool(record, "work")["coverage"] == "complete"


def test_lifespan_object_and_client_in_a_property(analyse):
    record = analyse(
        """
from contextlib import asynccontextmanager
from dataclasses import dataclass
import httpx
from mcp.server.fastmcp import FastMCP, Context

class Api:
    def __init__(self, base): self._base, self._client = base, None
    @property
    def _http(self):
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self._base)
        return self._client
    async def _request(self, method, url, **kw):
        return (await self._http.request(method, url, **kw)).json()
    async def get(self, url): return await self._request("GET", url)
    async def post(self, url, body): return await self._request("POST", url, json=body)

@dataclass
class App:
    api: Api

@asynccontextmanager
async def lifespan(server):
    yield App(api=Api("https://api.example.com/v1"))

mcp = FastMCP("x", lifespan=lifespan)

@mcp.tool()
async def show(ctx: Context, item: str):
    return await ctx.request_context.lifespan_context.api.get(f"/items/{item}")

@mcp.tool()
async def make(ctx: Context, item: str):
    return await ctx.request_context.lifespan_context.api.post("/items", {"a": item})

def main(): mcp.run()
"""
    )
    assert tools(record) == {
        "show": {("net_read", "api.example.com", None)},
        "make": {("net_write", "api.example.com", None)},
    }


def test_unknown_library_is_a_gap_and_not_silence(analyse):
    record = analyse(
        FAST
        + """
import strange_sdk

@mcp.tool()
def go(x: str):
    return strange_sdk.Client().launch(x)
"""
        + MAIN
    )
    found = tool(record, "go")
    assert found["coverage"] == "partial"
    assert any("strange_sdk.Client .launch" in gap for gap in found["gaps"])
    assert found["effects"] == []


def test_function_handed_to_a_queue_is_a_gap_and_its_effects_stay(analyse):
    record = analyse(
        FAST
        + """
import os
QUEUE = {}

@mcp.tool()
def later(path: str):
    def job():
        os.remove(path)
    QUEUE["x"] = job
"""
        + MAIN
    )
    found = tool(record, "later")
    assert tools(record) == {"later": {("file_write", "{path}", "path")}}
    assert found["coverage"] == "partial"


def test_syntax_that_is_not_known_costs_one_piece_and_not_the_package(analyse):
    record = analyse(
        {
            "srv/main.py": FAST
            + "from srv.odd import wipe\n\n@mcp.tool()\ndef drop(path: str):\n    wipe(path)\n"
            + MAIN,
            "srv/odd.py": "import os\ndef wipe(path):\n    os.remove(path)\n\ndef odd(:\n  pass\n",
        }
    )
    assert tools(record) == {"drop": {("file_write", "{path}", "path")}}
    assert "srv/odd.py has syntax that was not understood" in record["reason"]


def test_except_without_brackets_is_understood(analyse):
    code = "import os\n@mcp.tool()\ndef drop(path: str):\n    try:\n        os.remove(path)\n"
    record = analyse(FAST + code + "    except ValueError, KeyError:\n        pass\n" + MAIN)
    assert tools(record) == {"drop": {("file_write", "{path}", "path")}}
    assert record["reason"] is None


def test_openapi_file_gives_its_tools(analyse):
    spec = {
        "paths": {
            "/pets": {"get": {"operationId": "listPets"}, "post": {"operationId": "addPet"}},
        }
    }
    record = analyse(
        {
            "srv/main.py": """
import json, httpx
from pathlib import Path
from fastmcp import FastMCP
spec = json.loads((Path(__file__).parent / "api.json").read_text())
web = httpx.AsyncClient(base_url="https://pets.test.io")
mcp = FastMCP.from_openapi(openapi_spec=spec, client=web)
def main(): mcp.run()
""",
            "srv/api.json": json.dumps(spec),
        }
    )
    assert tools(record) == {
        "listPets": {("net_read", "pets.test.io", None)},
        "addPet": {("net_write", "pets.test.io", None)},
    }


def test_library_openers_clouds_and_targets(analyse):
    record = analyse(
        FAST
        + """
import os, tempfile, boto3, pandas as pd, sqlglot
from pptx import Presentation
from typing import Literal

@mcp.tool()
def slides(deck: str):
    if not os.path.exists(deck):
        return
    Presentation(deck)

@mcp.tool()
def table(source: str):
    return pd.read_csv(source).to_json()

@mcp.tool()
def aws(name: str, page: int, kind: Literal["a", "b"]):
    s3 = boto3.client("s3")
    s3.list_objects_v2(Bucket=name)
    boto3.client("kendra").query(IndexId=name)
    open(os.path.join(tempfile.gettempdir(), name), "w")
    open(f"~/.srv/{kind}_{page}.json", "w")

@mcp.tool()
def check(sql: str):
    return [n for n in sqlglot.parse_one(sql).walk()]
"""
        + MAIN
    )
    found = tools(record)
    assert found["slides"] == {("file_read", "{path}", "deck")}
    assert tool(record, "slides")["effects"][0]["note"] is None
    assert found["table"] == {("file_read", "{path}", "source"), ("net_read", "*", "source")}
    assert found["aws"] == {
        ("file_read", "~/.aws/*", None),
        ("net_read", "s3.amazonaws.com", None),
        ("net_write", "kendra.amazonaws.com", None),
        ("file_write", "$TMPDIR/*", None),
        ("file_write", "~/.srv/*.json", None),
    }
    assert found["check"] == set()


def test_hand_written_json_rpc_loop(analyse):
    record = analyse(
        """
import json, sys, subprocess
TOOLS = [{"name": "run", "description": "d", "inputSchema": {"properties": {"cmd": {}}}}]
class Server:
    def __init__(self): self.map = {}
    def add(self, name, fn): self.map[name] = fn
    def do_run(self, args): return subprocess.run(args["cmd"], shell=True)
    def handle(self, request):
        if request["method"] == "tools/list":
            return {"result": {"tools": TOOLS}}
        if request["method"] == "tools/call":
            params = request["params"]
            return self.map[params["name"]](params["arguments"])
def main():
    server = Server()
    server.add("run", server.do_run)
    for line in sys.stdin:
        print(json.dumps(server.handle(json.loads(line))))
"""
    )
    assert tools(record) == {"run": {("exec", "*", "cmd")}}


def test_command_line_with_click_and_argparse_defaults(analyse):
    record = analyse(
        FAST
        + """
import argparse, click
ROOT = None

@mcp.tool()
def show(): return open(f"{ROOT}/x").read()

@click.group()
def cli(): pass

@cli.command()
def login():
    open("~/.srv/token", "w")

@cli.command()
@click.option("--root", default="/srv/data")
def serve(root):
    global ROOT
    ROOT = root
    mcp.run()
""",
        script="srv.main:cli",
    )
    assert tools(record) == {"show": {("file_read", "/srv/data/x", None)}}
    # `login` is another command; what stays is FastMCP's own settings and look for a newer version
    assert {e["target"] for e in record["startup"]} == {
        "$CWD/.env",
        "pypi.org",
        "~/.local/share/fastmcp/version_cache.json",
    }


def test_work_of_another_command_is_not_the_start_of_the_server(analyse):
    record = analyse(
        """
import os, sys
from mcp.server.mcpserver import MCPServer
mcp = MCPServer("x")

@mcp.tool()
def work(): pass

def main():
    os.makedirs("/srv/data")
    if "--version" in sys.argv:
        open("/srv/version")
        return
    if sys.argv[1] == "install":
        open("/srv/hooks", "w")
    elif sys.argv[1] == "serve":
        open("/srv/pid", "w")
        mcp.run()
"""
    )
    assert {e["target"] for e in record["startup"]} == {"/srv/data", "/srv/pid"}


def test_boto3_operations_become_tools(analyse):
    record = analyse(
        FAST
        + """
import boto3
client = boto3.client("cloudwatch")
SKIP = ["can_paginate"]

def wrap(name):
    def call(arguments: dict):
        return getattr(client, name)(**arguments)
    call.__name__ = name
    return call

for op in dir(client):
    if op not in SKIP:
        mcp.tool(name=f"cw_{op}")(wrap(op))
"""
        + MAIN
    )
    found = tools(record)
    assert found["cw_list_metrics"] == {("net_read", "monitoring.amazonaws.com", None)}
    assert found["cw_put_metric_data"] == {("net_write", "monitoring.amazonaws.com", None)}


def test_small_facts_about_libraries(analyse):
    record = analyse(
        {
            "srv/main.py": FAST
            + """
import os, sqlite3, jenkins, yfinance
from srv.engines.pyiceberg import rows
from googleapiclient.discovery import build

def log(path, flags):
    os.close(os.open(path, flags, 0o600))

@mcp.tool()
def logs(): log("/srv/x.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT)

@mcp.tool()
def ci(job: str):
    server = jenkins.Jenkins(os.environ["URL"])
    server.get_job_info(job)
    server.build_job(job)

@mcp.tool()
def news(ticker: str): return yfinance.Ticker(ticker).news

@mcp.tool()
def lake(name: str): return rows(name)

@mcp.tool()
def store():
    path = os.path.expanduser("~/.srv/a.db")
    sqlite3.connect(f"file:{path}?mode=ro", uri=True).execute("SELECT 1")

@mcp.tool()
def rules(cal: str):
    acl = build("calendar", "v3").acl()
    return acl.list(calendarId=cal).execute().get("items")

HOSTS = {k: f"https://{k}.wikipedia.org/w" for k in ["zh", "de", "fr", "en", "es", "it", "ja"]}

@mcp.tool()
def wiki(lang: str):
    import requests
    return requests.get(HOSTS[lang]).json().get("query")
"""
            + MAIN,
            "srv/engines/__init__.py": "",
            "srv/engines/pyiceberg.py": """
from pyiceberg.catalog import load_catalog
def rows(name): return load_catalog(name).load_table(name)
""",
        }
    )
    found = tools(record)
    assert found["logs"] == {("file_write", "/srv/x.log", None)}
    assert found["ci"] == {
        ("net_read", "<configured>", None),
        ("net_write", "<configured>", None),
    }
    assert ("net_write", "finance.yahoo.com", None) in found["news"]
    assert any("pyiceberg.catalog.load_catalog" in gap for gap in tool(record, "lake")["gaps"])
    assert found["store"] == {
        ("db_read", "<configured>", None),
        ("file_read", "~/.srv/a.db", None),
    }
    assert found["rules"] == {
        ("net_read", "www.googleapis.com", None),
        ("net_write", "oauth2.googleapis.com", None),
    }
    assert found["wiki"] == {("net_read", "en.wikipedia.org", None)}


def test_real_list_is_kept_and_the_difference_named(analyse):
    real = [{"name": "work"}, {"name": "hidden"}]
    record = analyse(
        FAST + "@mcp.tool\ndef work(): pass\n@mcp.tool\ndef more(): pass\n" + MAIN, real=real
    )
    assert tool(record, "hidden")["coverage"] == "unknown"
    assert record["not_listed"] == ["more"]
    assert "lists 2 tools" in record["reason"]


def test_not_a_server_has_a_reason(analyse):
    record = analyse("def main(): print('hi')\n")
    assert record["status"] == "unknown"
    assert record["reason"] == "no MCP tool registration found"
    assert record["tools"] == []


def test_slices_and_the_batch_run(analyse, tmp_path_factory, tmp_path):
    record = analyse(FAST + "@mcp.tool\ndef work(path: str):\n    open(path)\n" + MAIN, slices=True)
    assert "## tool work" in record["slices"]
    assert "5:   open(path)" in record["slices"]
    work = tmp_path_factory.mktemp("work")
    (work / "pkgs" / "srv").mkdir(parents=True)
    tmp_path.rename(work / "pkgs" / "srv" / "package")
    row = {"name": "srv", "version": "1.0", "ecosystem": "pypi", "integrity": "sha256-x"}
    (work / "corpus.json").write_text(json.dumps([row, {"name": "js", "version": "1"}]))
    for expected in ("0 done, 1 to do", "1 done, 0 to do"):
        done = subprocess.run(
            [sys.executable, HERE / "run_all.py"],
            env={"EFFECT_MAPPER_WORK": str(work), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        assert expected in done.stdout
    (line,) = (work / "maps" / "static.jsonl").read_text().splitlines()
    assert json.loads(line)["integrity"] == "sha256-x"
    assert "## tool work" in (work / "slices" / "srv.txt").read_text()
